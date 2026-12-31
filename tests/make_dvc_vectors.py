#!/usr/bin/env python3
"""Writes tests/data/dvc-vectors.json: video streams made up here, with the
picture each must decode to. The Python and the JavaScript decoder are both
tested against this file, so they cannot drift apart.

The expected pictures come from the list of commands, before it is turned
into bytes, so they do not depend on either decoder's parsing.

    python3 tests/make_dvc_vectors.py
"""

import json
import os
import random
import struct

NC, CL, CA = 0, 1, 2


def run_bytes(op, count):
    out = [(op << 5) | (count & 0x1F)]
    count >>= 5
    while count:
        out.append((op << 5) | (count & 0x1F))
        count >>= 5
    return out


def make_stream(rng, width, height, frames):
    size = width * height
    picture = [0] * size
    packets, snapshots = [], []
    for _ in range(frames):
        data, cursor, last_op = [], 0, None
        while cursor < size:
            choice = rng.random()
            left = size - cursor
            if choice < 0.45 or last_op is not None and choice < 0.6:
                value = rng.randrange(0x8000)
                data += [0x80 | (value >> 8), value & 0xFF]
                picture[cursor] = value
                cursor += 1
                last_op = None
                continue
            op = rng.choice([o for o in (NC, CL, CA) if o != last_op])
            count = min(left, rng.choice([1, 2, 3, 7, 31, 32, 33, width, width + 5, 3 * width + 1, 1100]))
            data += run_bytes(op, count)
            for i in range(cursor, cursor + count):
                if op == CL:
                    picture[i] = picture[i - 1] if i > 0 else 0
                elif op == CA:
                    picture[i] = picture[i - width] if i >= width else 0
            cursor += count
            last_op = op
        # Cut the frame's bytes into packets at arbitrary places.
        cuts = sorted(rng.sample(range(1, len(data)), min(len(data) - 1, rng.randrange(0, 6))))
        pieces = [data[a:b] for a, b in zip([0] + cuts, cuts + [len(data)])]
        for index, piece in enumerate(pieces):
            flags = (1 if index == 0 else 0) | (2 if index == len(pieces) - 1 else 0)
            body = b"\xde\xad\xbe\xef" + struct.pack(">HHB", height, width, flags) + bytes(3) + bytes(piece)
            packets.append(body.hex())
        snapshots.append({"after_packets": len(packets), "pixels": list(picture)})
    return {"width": width, "height": height, "packets": packets, "frames": snapshots}


def main():
    rng = random.Random(20261230)
    streams = [make_stream(rng, w, h, f) for w, h, f in ((7, 3, 3), (37, 11, 4), (64, 20, 3), (1, 9, 2), (130, 4, 3))]
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "dvc-vectors.json")
    with open(path, "w") as f:
        json.dump({"about": "Made by tests/make_dvc_vectors.py. Pixels are 15-bit values, row by row.",
                   "streams": streams}, f, separators=(",", ":"))
        f.write("\n")
    print(path, os.path.getsize(path), "bytes")


if __name__ == "__main__":
    main()
