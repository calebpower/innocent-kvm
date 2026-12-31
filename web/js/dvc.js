// Decoder for the switch's "DVC" video encoding, 15-bit variant.
//
// This layer depends only on the switch's video hardware: the encoding comes
// out of its FPGA. See notes/viewer-protocol.md for the format, and
// tools/dvc.py for the same decoder in Python.
//
// Pixels are kept as 32-bit values in the byte order a canvas wants (red,
// green, blue, alpha), so a frame can be drawn without converting it.

export const START_OF_FRAME = 0x01;
export const END_OF_FRAME = 0x02;

const NO_CHANGE = 0, COPY_LEFT = 1, COPY_ABOVE = 2, MAKE_SERIES = 3;
const GEOMETRY = 4;     // in the packet body: u16 height, u16 width, u8 flags
const COMMANDS = 12;    // first command byte

const LITTLE_ENDIAN = new Uint8Array(new Uint32Array([1]).buffer)[0] === 1;

// 15-bit color (0rrrrrgggggbbbbb) to a canvas pixel.
const COLOR = new Uint32Array(32768);
for (let v = 0; v < 32768; v++) {
  const r = Math.floor(((v >> 10) & 31) * 255 / 31);
  const g = Math.floor(((v >> 5) & 31) * 255 / 31);
  const b = Math.floor((v & 31) * 255 / 31);
  COLOR[v] = LITTLE_ENDIAN ? ((0xFF << 24) | (b << 16) | (g << 8) | r) >>> 0
                           : ((r << 24) | (g << 16) | (b << 8) | 0xFF) >>> 0;
}

export function colorOf(value15) {
  return COLOR[value15 & 0x7FFF];
}

export class DvcError extends Error {}

export class Dvc15 {
  constructor() {
    this.width = 0;
    this.height = 0;
    this.pixels = new Uint32Array(0);
    this.cursor = 0;
    this.frames = 0;
    // Rows touched since the caller last cleared them (for partial redraws).
    this.dirtyTop = Infinity;
    this.dirtyBottom = -1;
    this.resized = false;
    this._resetParser();
  }

  _resetParser() {
    this._runOp = -1;        // a run command whose length may still grow
    this._runValue = 0;
    this._runBytes = 0;
    this._halfPixel = -1;    // first byte of a pixel split across packets
  }

  clearDirty() {
    this.dirtyTop = Infinity;
    this.dirtyBottom = -1;
    this.resized = false;
  }

  // Apply one video packet: `body` is a Uint8Array of the bytes after the
  // 8-byte packet header. Returns true when the packet completed a frame.
  packet(body) {
    if (body.length < COMMANDS) throw new DvcError(`video packet too short: ${body.length} bytes`);
    const height = (body[GEOMETRY] << 8) | body[GEOMETRY + 1];
    const width = (body[GEOMETRY + 2] << 8) | body[GEOMETRY + 3];
    const flags = body[GEOMETRY + 4];

    if (flags & START_OF_FRAME) {
      if (width !== this.width || height !== this.height) {
        if (!(width > 0 && width <= 4096 && height > 0 && height <= 4096)) {
          throw new DvcError(`implausible frame size ${width}x${height}`);
        }
        this.width = width;
        this.height = height;
        this.pixels = new Uint32Array(width * height).fill(COLOR[0]);
        this.resized = true;
      }
      this.cursor = 0;
      this._resetParser();
    } else if (this.pixels.length === 0) {
      return false;            // joined mid-frame: wait for the next start of frame
    }

    const pixels = this.pixels, total = pixels.length, n = body.length;
    let i = COMMANDS;
    while (i < n) {
      const byte = body[i];
      if (this._halfPixel >= 0) {
        this._pixel((this._halfPixel << 8) | byte);
        this._halfPixel = -1;
        i += 1;
      } else if (byte & 0x80) {                       // make pixel: 1rrrrrgg gggbbbbb
        if (this._runOp >= 0) this._finishRun();
        if (i + 1 < n) {
          if (this.cursor < total) {
            pixels[this.cursor] = COLOR[((byte & 0x7F) << 8) | body[i + 1]];
            this._touch(this.cursor, this.cursor + 1);
          }
          this.cursor += 1;
          i += 2;
        } else {
          this._halfPixel = byte & 0x7F;
          i += 1;
        }
      } else {                                        // run command: ooovvvvv
        const op = byte >> 5;
        if (this._runOp >= 0 && (op !== this._runOp || this._runBytes === 5)) this._finishRun();
        this._runOp = op;
        this._runValue += (byte & 0x1F) * 2 ** (5 * this._runBytes);
        this._runBytes += 1;
        i += 1;
      }
    }

    if (flags & END_OF_FRAME) {
      if (this._runOp >= 0) this._finishRun();
      this.frames += 1;
      return true;
    }
    return false;
  }

  _touch(start, end) {
    const top = Math.floor(start / this.width), bottom = Math.floor((end - 1) / this.width);
    if (top < this.dirtyTop) this.dirtyTop = top;
    if (bottom > this.dirtyBottom) this.dirtyBottom = bottom;
  }

  _pixel(value15) {
    if (this.cursor < this.pixels.length) {
      this.pixels[this.cursor] = COLOR[value15];
      this._touch(this.cursor, this.cursor + 1);
    }
    this.cursor += 1;
  }

  _finishRun() {
    const op = this._runOp, count = this._runValue;
    this._runOp = -1;
    this._runValue = 0;
    this._runBytes = 0;
    const pixels = this.pixels, start = this.cursor;
    const end = Math.min(start + count, pixels.length);
    if (op === MAKE_SERIES) throw new DvcError('make-series command in a 15-bit stream');
    if (end > start) {
      if (op === COPY_LEFT) {
        pixels.fill(start > 0 ? pixels[start - 1] : COLOR[0], start, end);
        this._touch(start, end);
      } else if (op === COPY_ABOVE) {
        const width = this.width;
        let at = start;
        if (at < width) {                             // nothing above the first row
          const stop = Math.min(end, width);
          pixels.fill(COLOR[0], at, stop);
          at = stop;
        }
        // A row at a time, so that a run longer than a row repeats what it has just written.
        while (at < end) {
          const stop = Math.min(end, at + width);
          pixels.copyWithin(at, at - width, stop - width);
          at = stop;
        }
        this._touch(start, end);
      }
    }
    this.cursor = start + count;                      // NO_CHANGE only moves the cursor
  }
}
