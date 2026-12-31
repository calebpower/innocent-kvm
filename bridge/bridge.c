/*
 * bridge: relays bytes between a browser and a DSR switch.
 *
 * A browser can only open HTTP and WebSocket connections; the switch expects
 * plain TCP on two ports. This program accepts WebSocket connections on
 *
 *     /session   relayed to the switch's session port    (2068)
 *     /video     relayed to the switch's video port      (8192)
 *     /manage    relayed to the switch's management port (3211), see below
 *
 * and serves the files of the web page for every other path. It does not log
 * in, decrypt or interpret anything: what the browser sends inside binary
 * WebSocket messages goes to the switch byte for byte, and what the switch
 * sends comes back the same way. See notes/design.md for why.
 *
 * It is written to run on the switch itself one day: one file, one process,
 * no threads, no libraries beyond the C library, nothing newer than POSIX
 * 2001. Please keep it that way.
 *
 * The management port is the one place where relaying blindly is not safe.
 * The switch treats a management client that connects from the switch itself
 * as an administrator, with no password. Relayed from another machine, a
 * client gets what the network would give it anyway. Relayed from the switch
 * to itself, every browser that can reach this bridge would be an
 * administrator. So /manage is refused when the switch's address is this
 * machine's own loopback, unless -M says that is really wanted.
 * See notes/management-protocol.md.
 *
 *     bridge [-l port] [-w webroot] [-s port] [-v port] [-m port] [-a] [-M] <switch-address>
 *
 *     -l  port to listen on (default 8080)
 *     -w  directory holding the web page (default ./web)
 *     -s, -v, -m  the switch's session, video and management ports
 *     -a  accept WebSocket connections from pages served by anyone (default:
 *         only from pages this bridge served itself)
 *     -M  relay /manage even though the switch is this machine itself
 */

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <netdb.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>

#define MAX_LINKS 16
#define HEADER_MAX 4096
#define BUFFER 32768            /* per direction, per link */

/* ---- SHA-1 and base64, for the WebSocket handshake only ---- */

static unsigned long rol(unsigned long v, int n)
{
    v &= 0xFFFFFFFFUL;
    return ((v << n) | (v >> (32 - n))) & 0xFFFFFFFFUL;
}

static void sha1(const unsigned char *data, size_t length, unsigned char out[20])
{
    unsigned long h[5] = { 0x67452301UL, 0xEFCDAB89UL, 0x98BADCFEUL, 0x10325476UL, 0xC3D2E1F0UL };
    unsigned char block[64];
    size_t total = length, offset = 0;
    int finished = 0, appended = 0, i;

    while (!finished) {
        size_t take = length - offset;
        if (take > 64) take = 64;
        memset(block, 0, sizeof block);
        memcpy(block, data + offset, take);
        offset += take;
        if (take < 64) {
            if (!appended) { block[take] = 0x80; appended = 1; }
            if (take < 56) {
                unsigned long bits_hi = (unsigned long)((total >> 29) & 0xFFFFFFFFUL);
                unsigned long bits_lo = (unsigned long)((total << 3) & 0xFFFFFFFFUL);
                for (i = 0; i < 4; i++) {
                    block[56 + i] = (unsigned char)(bits_hi >> (24 - 8 * i));
                    block[60 + i] = (unsigned char)(bits_lo >> (24 - 8 * i));
                }
                finished = 1;
            }
        }
        {
            unsigned long w[80], a = h[0], b = h[1], c = h[2], d = h[3], e = h[4], f, k, t;
            for (i = 0; i < 16; i++)
                w[i] = ((unsigned long)block[4 * i] << 24) | ((unsigned long)block[4 * i + 1] << 16) |
                       ((unsigned long)block[4 * i + 2] << 8) | (unsigned long)block[4 * i + 3];
            for (i = 16; i < 80; i++)
                w[i] = rol(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1);
            for (i = 0; i < 80; i++) {
                if (i < 20)      { f = (b & c) | (~b & d);          k = 0x5A827999UL; }
                else if (i < 40) { f = b ^ c ^ d;                   k = 0x6ED9EBA1UL; }
                else if (i < 60) { f = (b & c) | (b & d) | (c & d); k = 0x8F1BBCDCUL; }
                else             { f = b ^ c ^ d;                   k = 0xCA62C1D6UL; }
                t = (rol(a, 5) + (f & 0xFFFFFFFFUL) + e + k + w[i]) & 0xFFFFFFFFUL;
                e = d; d = c; c = rol(b, 30); b = a; a = t;
            }
            h[0] = (h[0] + a) & 0xFFFFFFFFUL; h[1] = (h[1] + b) & 0xFFFFFFFFUL;
            h[2] = (h[2] + c) & 0xFFFFFFFFUL; h[3] = (h[3] + d) & 0xFFFFFFFFUL;
            h[4] = (h[4] + e) & 0xFFFFFFFFUL;
        }
    }
    for (i = 0; i < 5; i++) {
        out[4 * i] = (unsigned char)(h[i] >> 24); out[4 * i + 1] = (unsigned char)(h[i] >> 16);
        out[4 * i + 2] = (unsigned char)(h[i] >> 8); out[4 * i + 3] = (unsigned char)h[i];
    }
}

static void base64(const unsigned char *in, size_t length, char *out)
{
    static const char table[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    size_t i;
    for (i = 0; i < length; i += 3) {
        unsigned long v = (unsigned long)in[i] << 16;
        if (i + 1 < length) v |= (unsigned long)in[i + 1] << 8;
        if (i + 2 < length) v |= in[i + 2];
        *out++ = table[(v >> 18) & 63];
        *out++ = table[(v >> 12) & 63];
        *out++ = i + 1 < length ? table[(v >> 6) & 63] : '=';
        *out++ = i + 2 < length ? table[v & 63] : '=';
    }
    *out = 0;
}

/* ---- one browser connection, and the switch connection it is relayed to ---- */

enum state { FREE, READING_REQUEST, CONNECTING, RELAYING, SENDING_REPLY };

struct link {
    enum state state;
    int browser, backend;                 /* sockets; backend is -1 for a plain HTTP reply */
    int file;                             /* file being sent, or -1 */

    char request[HEADER_MAX];
    size_t request_length;

    unsigned char to_backend[BUFFER];     /* unmasked payload from the browser */
    size_t to_backend_length;
    unsigned char to_browser[BUFFER + 16];/* frames (or an HTTP reply) for the browser */
    size_t to_browser_length;

    /* WebSocket frame parser, browser to bridge */
    unsigned char frame_header[14];
    size_t frame_header_length;
    unsigned long frame_remaining;        /* payload bytes of the current frame still to come */
    unsigned char mask[4];
    unsigned long mask_position;
    int opcode;                           /* of the frame being read */
    unsigned char control[125];           /* payload of a ping or close */
    size_t control_length;

    int closing;                          /* stop reading; close once to_browser is flushed */
    char accept_key[32];
};

static struct link links[MAX_LINKS];
static const char *switch_host;
static const char *webroot = "web";
static const char *session_port = "2068", *video_port = "8192", *management_port = "3211";
static int any_origin = 0;
static int relay_management = 1;

static void nonblocking(int fd)
{
    int flags = fcntl(fd, F_GETFL, 0);
    if (flags >= 0) fcntl(fd, F_SETFL, flags | O_NONBLOCK);
}

static void drop(struct link *l)
{
    if (l->browser >= 0) close(l->browser);
    if (l->backend >= 0) close(l->backend);
    if (l->file >= 0) close(l->file);
    l->state = FREE;
    l->browser = l->backend = l->file = -1;
}

static void reply(struct link *l, const char *status, const char *type, const char *body)
{
    int n = snprintf((char *)l->to_browser, sizeof l->to_browser,
                     "HTTP/1.1 %s\r\nContent-Type: %s\r\nContent-Length: %lu\r\nConnection: close\r\n\r\n%s",
                     status, type, (unsigned long)strlen(body), body);
    l->to_browser_length = n > 0 ? (size_t)n : 0;
    l->state = SENDING_REPLY;
    l->closing = 1;
}

/* Copies the value of a request header into `out`. Returns `out`, or NULL if the
 * header is absent or does not fit. The request itself is left untouched. */
static char *header(const char *request, const char *name, char *out, size_t size)
{
    size_t length = strlen(name);
    const char *line = request;
    while ((line = strstr(line, "\r\n")) != NULL) {
        line += 2;
        if (strncasecmp(line, name, length) == 0 && line[length] == ':') {
            const char *value = line + length + 1, *end;
            while (*value == ' ' || *value == '\t') value++;
            end = strstr(value, "\r\n");
            if (!end || (size_t)(end - value) >= size) return NULL;
            memcpy(out, value, (size_t)(end - value));
            out[end - value] = 0;
            return out;
        }
    }
    return NULL;
}

static int contains_token(const char *value, const char *token)
{
    size_t length = strlen(token);
    if (!value) return 0;
    for (; *value; value++)
        if (strncasecmp(value, token, length) == 0) return 1;
    return 0;
}

static const char *content_type(const char *path)
{
    const char *dot = strrchr(path, '.');
    if (!dot) return "application/octet-stream";
    if (!strcmp(dot, ".html")) return "text/html; charset=utf-8";
    if (!strcmp(dot, ".js"))   return "text/javascript; charset=utf-8";
    if (!strcmp(dot, ".css"))  return "text/css; charset=utf-8";
    if (!strcmp(dot, ".svg"))  return "image/svg+xml";
    if (!strcmp(dot, ".png"))  return "image/png";
    if (!strcmp(dot, ".ico"))  return "image/x-icon";
    if (!strcmp(dot, ".json")) return "application/json";
    return "application/octet-stream";
}

/* Only plain names: letters, digits, dot, dash, underscore and slash, and no "..". */
static int safe_path(const char *path)
{
    const char *p;
    if (path[0] != '/' || strstr(path, "..")) return 0;
    for (p = path; *p; p++)
        if (!isalnum((unsigned char)*p) && *p != '.' && *p != '-' && *p != '_' && *p != '/') return 0;
    return 1;
}

static void serve_file(struct link *l, char *path)
{
    char full[1024];
    struct stat info;
    int n;
    char *query = strchr(path, '?');
    if (query) *query = 0;
    if (!safe_path(path)) { reply(l, "400 Bad Request", "text/plain", "bad path\n"); return; }
    if (!strcmp(path, "/")) path = "/index.html";
    if (snprintf(full, sizeof full, "%s%s", webroot, path) >= (int)sizeof full ||
        stat(full, &info) != 0 || !S_ISREG(info.st_mode) || (l->file = open(full, O_RDONLY)) < 0) {
        l->file = -1;
        reply(l, "404 Not Found", "text/plain", "not found\n");
        return;
    }
    n = snprintf((char *)l->to_browser, sizeof l->to_browser,
                 "HTTP/1.1 200 OK\r\nContent-Type: %s\r\nContent-Length: %lu\r\n"
                 "Cache-Control: no-cache\r\nConnection: close\r\n\r\n",
                 content_type(path), (unsigned long)info.st_size);
    l->to_browser_length = (size_t)n;
    l->state = SENDING_REPLY;
}

static int connect_backend(const char *port)
{
    struct addrinfo hints, *found, *a;
    int fd = -1;
    memset(&hints, 0, sizeof hints);
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    if (getaddrinfo(switch_host, port, &hints, &found) != 0) return -1;
    for (a = found; a; a = a->ai_next) {
        int one = 1;
        fd = socket(a->ai_family, a->ai_socktype, a->ai_protocol);
        if (fd < 0) continue;
        nonblocking(fd);
        setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof one);
        if (connect(fd, a->ai_addr, a->ai_addrlen) == 0 || errno == EINPROGRESS) break;
        close(fd);
        fd = -1;
    }
    freeaddrinfo(found);
    return fd;
}

static void handle_request(struct link *l)
{
    char *request = l->request, *path, *end, *key, *origin, *host;
    const char *port = NULL;
    unsigned char digest[20];
    char joined[128], value_a[256], value_b[256];

    if (strncmp(request, "GET ", 4) != 0) { reply(l, "405 Method Not Allowed", "text/plain", "GET only\n"); return; }
    path = request + 4;
    end = strchr(path, ' ');
    if (!end) { reply(l, "400 Bad Request", "text/plain", "bad request\n"); return; }

    /* Read the headers we need before the path is cut out of the request line. */
    {
        char *upgrade, *version;
        char saved = *end;
        *end = 0;
        if (!strcmp(path, "/session")) port = session_port;
        else if (!strcmp(path, "/video")) port = video_port;
        else if (!strcmp(path, "/manage")) port = management_port;
        *end = saved;
        if (port == management_port && !relay_management) {
            reply(l, "403 Forbidden", "text/plain", "management is not relayed to this machine itself\n");
            return;
        }
        if (!port) {
            *end = 0;
            serve_file(l, path);
            return;
        }
        upgrade = header(request, "Upgrade", value_a, sizeof value_a);
        if (!contains_token(upgrade, "websocket")) { reply(l, "426 Upgrade Required", "text/plain", "WebSocket only\n"); return; }
        version = header(request, "Sec-WebSocket-Version", value_b, sizeof value_b);
        if (!version || atoi(version) != 13) { reply(l, "426 Upgrade Required", "text/plain", "WebSocket version 13 only\n"); return; }
    }
    if (!any_origin) {
        /* A page from somewhere else must not be able to reach the switch through us. */
        const char *after;
        origin = header(request, "Origin", value_a, sizeof value_a);
        host = header(request, "Host", value_b, sizeof value_b);
        after = origin ? strstr(origin, "://") : NULL;
        if (!origin || !host || !after || strcasecmp(after + 3, host) != 0) {
            reply(l, "403 Forbidden", "text/plain", "origin not allowed\n");
            return;
        }
    }
    key = header(request, "Sec-WebSocket-Key", value_a, sizeof value_a);
    if (!key || strlen(key) > 64) { reply(l, "400 Bad Request", "text/plain", "no key\n"); return; }

    snprintf(joined, sizeof joined, "%s258EAFA5-E914-47DA-95CA-C5AB0DC85B11", key);
    sha1((unsigned char *)joined, strlen(joined), digest);
    base64(digest, 20, l->accept_key);

    l->backend = connect_backend(port);
    if (l->backend < 0) { reply(l, "502 Bad Gateway", "text/plain", "cannot reach the switch\n"); return; }
    l->state = CONNECTING;
}

static void backend_connected(struct link *l)
{
    int error = 0, n;
    char key[sizeof l->accept_key];
    socklen_t size = sizeof error;
    if (getsockopt(l->backend, SOL_SOCKET, SO_ERROR, &error, &size) != 0 || error != 0) {
        close(l->backend);
        l->backend = -1;
        reply(l, "502 Bad Gateway", "text/plain", "cannot reach the switch\n");
        return;
    }
    memcpy(key, l->accept_key, sizeof key);
    n = snprintf((char *)l->to_browser, sizeof l->to_browser,
                 "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                 "Sec-WebSocket-Accept: %s\r\n\r\n", key);
    l->to_browser_length = (size_t)n;
    l->state = RELAYING;
}

/* Queue a WebSocket frame for the browser. The caller has checked there is room. */
static void queue_frame(struct link *l, int opcode, const unsigned char *payload, size_t length)
{
    unsigned char *out = l->to_browser + l->to_browser_length;
    *out++ = (unsigned char)(0x80 | opcode);
    if (length < 126) *out++ = (unsigned char)length;
    else { *out++ = 126; *out++ = (unsigned char)(length >> 8); *out++ = (unsigned char)length; }
    memcpy(out, payload, length);
    l->to_browser_length = (size_t)(out - l->to_browser) + length;
}

static void close_websocket(struct link *l, unsigned code)
{
    unsigned char payload[2];
    payload[0] = (unsigned char)(code >> 8);
    payload[1] = (unsigned char)code;
    if (l->to_browser_length + 4 <= sizeof l->to_browser) queue_frame(l, 8, payload, 2);
    l->closing = 1;
}

/* Take bytes the browser sent and turn them into payload for the switch. Returns bytes consumed. */
static size_t parse_frames(struct link *l, const unsigned char *in, size_t length)
{
    size_t used = 0;
    while (used < length && !l->closing) {
        if (l->frame_remaining == 0 && l->frame_header_length < 14) {
            /* gather a header: 2 bytes, then an extended length, then the 4-byte mask */
            size_t need = 2;
            l->frame_header[l->frame_header_length++] = in[used++];
            if (l->frame_header_length >= 2) {
                int len7 = l->frame_header[1] & 0x7F;
                need = 2 + (len7 == 126 ? 2 : len7 == 127 ? 8 : 0) + 4;
                if (!(l->frame_header[1] & 0x80)) { close_websocket(l, 1002); break; }   /* must be masked */
                if (len7 == 127) { close_websocket(l, 1009); break; }                    /* no frame that big */
            }
            if (l->frame_header_length < need) continue;
            {
                int len7 = l->frame_header[1] & 0x7F;
                size_t at = 2;
                unsigned long payload = (unsigned long)len7;
                if (len7 == 126) { payload = ((unsigned long)l->frame_header[2] << 8) | l->frame_header[3]; at = 4; }
                memcpy(l->mask, l->frame_header + at, 4);
                l->mask_position = 0;
                l->opcode = l->frame_header[0] & 0x0F;
                l->frame_remaining = payload;
                l->control_length = 0;
                l->frame_header_length = 14;                    /* header complete */
                if (l->opcode >= 8 && payload > 125) { close_websocket(l, 1002); break; }
                if (l->opcode == 1) { close_websocket(l, 1003); break; }                 /* text is not accepted */
                if (payload == 0) goto frame_done;
            }
            continue;
        }
        if (l->opcode >= 8) {
            l->control[l->control_length++] = (unsigned char)(in[used++] ^ l->mask[l->mask_position++ & 3]);
            l->frame_remaining--;
        } else {
            size_t room = sizeof l->to_backend - l->to_backend_length, take = length - used;
            if (take > l->frame_remaining) take = (size_t)l->frame_remaining;
            if (take > room) take = room;
            if (take == 0) break;                                /* wait for the switch to take some */
            {
                size_t i;
                unsigned char *out = l->to_backend + l->to_backend_length;
                for (i = 0; i < take; i++) out[i] = (unsigned char)(in[used + i] ^ l->mask[(l->mask_position + i) & 3]);
            }
            l->mask_position += take;
            l->to_backend_length += take;
            l->frame_remaining -= take;
            used += take;
        }
        if (l->frame_remaining > 0) continue;
frame_done:
        l->frame_header_length = 0;
        if (l->opcode == 8) {
            close_websocket(l, 1000);
        } else if (l->opcode == 9) {                              /* ping: answer with the same payload */
            if (l->to_browser_length + l->control_length + 4 <= sizeof l->to_browser)
                queue_frame(l, 10, l->control, l->control_length);
        }
    }
    return used;
}

/* Does this name or address mean "this machine itself"? */
static int is_loopback(const char *host)
{
    struct addrinfo hints, *found, *a;
    int loopback = 0;
    memset(&hints, 0, sizeof hints);
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    if (getaddrinfo(host, NULL, &hints, &found) != 0) return 0;
    for (a = found; a; a = a->ai_next) {
        if (a->ai_family == AF_INET) {
            const unsigned char *b = (const unsigned char *)&((struct sockaddr_in *)a->ai_addr)->sin_addr;
            if (b[0] == 127) loopback = 1;
        } else if (a->ai_family == AF_INET6) {
            static const unsigned char one[16] = { 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1 };
            if (memcmp(&((struct sockaddr_in6 *)a->ai_addr)->sin6_addr, one, 16) == 0) loopback = 1;
        }
    }
    freeaddrinfo(found);
    return loopback;
}

static void usage(void)
{
    fprintf(stderr, "usage: bridge [-l port] [-w webroot] [-s port] [-v port] [-m port] [-a] [-M] <switch-address>\n");
    exit(2);
}

int main(int argc, char **argv)
{
    const char *listen_port = "8080";
    struct addrinfo hints, *found;
    int listener, option, one = 1, i, management_forced = 0;

    while ((option = getopt(argc, argv, "l:w:s:v:m:aM")) != -1) {
        switch (option) {
        case 'l': listen_port = optarg; break;
        case 'w': webroot = optarg; break;
        case 's': session_port = optarg; break;
        case 'v': video_port = optarg; break;
        case 'm': management_port = optarg; break;
        case 'a': any_origin = 1; break;
        case 'M': management_forced = 1; break;
        default: usage();
        }
    }
    if (optind != argc - 1) usage();
    switch_host = argv[optind];
    signal(SIGPIPE, SIG_IGN);
    relay_management = management_forced || !is_loopback(switch_host);

    memset(&hints, 0, sizeof hints);
    hints.ai_family = AF_INET;
    hints.ai_socktype = SOCK_STREAM;
    hints.ai_flags = AI_PASSIVE;
    if (getaddrinfo(NULL, listen_port, &hints, &found) != 0) { fprintf(stderr, "bridge: bad port %s\n", listen_port); return 1; }
    listener = socket(found->ai_family, found->ai_socktype, found->ai_protocol);
    setsockopt(listener, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
    if (listener < 0 || bind(listener, found->ai_addr, found->ai_addrlen) != 0 || listen(listener, 8) != 0) {
        perror("bridge: listen");
        return 1;
    }
    freeaddrinfo(found);
    nonblocking(listener);
    for (i = 0; i < MAX_LINKS; i++) { links[i].state = FREE; links[i].browser = links[i].backend = links[i].file = -1; }
    fprintf(stderr, "bridge: listening on port %s, relaying to %s (session %s, video %s, management %s), page from %s\n",
            listen_port, switch_host, session_port, video_port,
            relay_management ? management_port : "not relayed: the switch is this machine", webroot);

    for (;;) {
        fd_set readable, writable;
        int highest = listener;
        FD_ZERO(&readable);
        FD_ZERO(&writable);
        FD_SET(listener, &readable);

        for (i = 0; i < MAX_LINKS; i++) {
            struct link *l = &links[i];
            if (l->state == FREE) continue;
            if (l->to_browser_length > 0) FD_SET(l->browser, &writable);
            if (l->state == READING_REQUEST) FD_SET(l->browser, &readable);
            if (l->state == CONNECTING) FD_SET(l->backend, &writable);
            if (l->state == RELAYING && !l->closing) {
                if (l->to_backend_length < sizeof l->to_backend) FD_SET(l->browser, &readable);
                if (l->to_backend_length > 0) FD_SET(l->backend, &writable);
                if (l->to_browser_length + 4 + 4096 <= sizeof l->to_browser) FD_SET(l->backend, &readable);
            }
            if (l->browser > highest) highest = l->browser;
            if (l->backend > highest) highest = l->backend;
        }
        if (select(highest + 1, &readable, &writable, NULL, NULL) < 0) {
            if (errno == EINTR) continue;
            perror("bridge: select");
            return 1;
        }

        if (FD_ISSET(listener, &readable)) {
            int fd = accept(listener, NULL, NULL);
            if (fd >= 0) {
                struct link *l = NULL;
                for (i = 0; i < MAX_LINKS; i++) if (links[i].state == FREE) { l = &links[i]; break; }
                if (!l || fd >= FD_SETSIZE) close(fd);
                else {
                    nonblocking(fd);
                    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof one);
                    memset(l, 0, sizeof *l);
                    l->state = READING_REQUEST;
                    l->browser = fd;
                    l->backend = l->file = -1;
                }
            }
        }

        for (i = 0; i < MAX_LINKS; i++) {
            struct link *l = &links[i];
            ssize_t n;
            if (l->state == FREE) continue;

            if (l->state == READING_REQUEST && FD_ISSET(l->browser, &readable)) {
                n = read(l->browser, l->request + l->request_length, sizeof l->request - 1 - l->request_length);
                if (n <= 0) { if (n == 0 || (errno != EAGAIN && errno != EINTR)) { drop(l); continue; } }
                else {
                    l->request_length += (size_t)n;
                    l->request[l->request_length] = 0;
                    if (strstr(l->request, "\r\n\r\n")) handle_request(l);
                    else if (l->request_length >= sizeof l->request - 1) reply(l, "431 Request Header Fields Too Large", "text/plain", "too large\n");
                }
            }

            if (l->state == CONNECTING && FD_ISSET(l->backend, &writable)) backend_connected(l);

            if (l->state == RELAYING && !l->closing) {
                if (FD_ISSET(l->browser, &readable)) {
                    unsigned char in[4096];
                    size_t want = sizeof in, room = sizeof l->to_backend - l->to_backend_length;
                    if (want > room) want = room;
                    n = read(l->browser, in, want);
                    if (n == 0 || (n < 0 && errno != EAGAIN && errno != EINTR)) { drop(l); continue; }
                    /* `want` never exceeds the room left, so every byte read is consumed. */
                    if (n > 0) parse_frames(l, in, (size_t)n);
                }
                if (l->to_backend_length > 0 && FD_ISSET(l->backend, &writable)) {
                    n = write(l->backend, l->to_backend, l->to_backend_length);
                    if (n < 0 && errno != EAGAIN && errno != EINTR) { drop(l); continue; }
                    if (n > 0) {
                        memmove(l->to_backend, l->to_backend + n, l->to_backend_length - (size_t)n);
                        l->to_backend_length -= (size_t)n;
                    }
                }
                if (!l->closing && FD_ISSET(l->backend, &readable)) {
                    unsigned char in[4096];
                    n = read(l->backend, in, sizeof in);
                    if (n == 0 || (n < 0 && errno != EAGAIN && errno != EINTR)) close_websocket(l, 1001);   /* the switch hung up */
                    else if (n > 0) queue_frame(l, 2, in, (size_t)n);
                }
            }

            if (l->to_browser_length > 0 && FD_ISSET(l->browser, &writable)) {
                n = write(l->browser, l->to_browser, l->to_browser_length);
                if (n < 0 && errno != EAGAIN && errno != EINTR) { drop(l); continue; }
                if (n > 0) {
                    memmove(l->to_browser, l->to_browser + n, l->to_browser_length - (size_t)n);
                    l->to_browser_length -= (size_t)n;
                }
            }

            if (l->state == SENDING_REPLY && l->file >= 0 && l->to_browser_length == 0) {
                n = read(l->file, l->to_browser, BUFFER);
                if (n > 0) l->to_browser_length = (size_t)n;
                else l->closing = 1;
            }
            if (l->closing && l->to_browser_length == 0) drop(l);
        }
    }
}
