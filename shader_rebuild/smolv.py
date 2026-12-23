"""Decoder for SMOL-V, the packed form of SPIR-V Unity stores Vulkan programs in.

The format and its tables are Aras Pranckevicius' (https://github.com/aras-p/smol-v, public domain).
"""
import struct

MAGIC = 0x534D4F4C
SWAPS = {71: 0, 61: 1, 62: 2, 65: 3, 79: 4, 72: 7, 248: 8, 59: 9, 133: 10, 129: 11, 32: 14, 127: 15}
SWAPS.update({b: a for a, b in list(SWAPS.items())})
LONGER = {79: 4, 13: 4, 71: 2, 61: 3, 65: 3}                       # shortest length of common instructions
SHUFFLE, COMPACT, DECORATE, MEMBER = 79, 13, 71, 72
# The first version of the packing (Unity 2019) writes differences unsigned, except those of these operations, which can point ahead.
SIGNED_AT_FIRST = {224, 225, 246, 247, 249, 250, 329}


def _ops():
    """opcode: (has a result, has a type, how many ids are relative to the result, the rest is packed)"""
    t = {}

    def put(value, *ranges):
        for r in ranges:
            for op in (range(r[0], r[1] + 1) if isinstance(r, tuple) else (r,)):
                t[op] = value
    put((1, 1, 0, 0), (0, 400))
    put((0, 0, 0, 0), 0, 2, 4, 5, 6, 7, 10, 56, 63, 64, 74, 75, (218, 221), 228, (251, 257), 260, 280, 281, 287, 288, 297, 298, 301, 302, 317, 319)
    put((0, 0, 0, 1), 3, 8, 14, 15, 16, 17, 39, 71, 72, 331, 332)
    put((1, 0, 0, 0), 11, 73, 248)
    put((1, 0, 0, 1), (19, 38))
    put((1, 1, 0, 1), 12, 45, 54, 59, 65, 328)
    put((1, 1, 9, 0), 44, 51, 57, 80)
    put((1, 1, 1, 1), 61, 77, 81, 123, (333, 366))
    put((0, 0, 2, 1), 62, 246, 329)
    put((1, 1, 2, 1), 13, 78, 79, 82, 87, 88, 91, 92, 95, 98, 305, 306, 309, 310, 313)
    put((1, 1, 3, 1), 89, 90, 93, 94, 96, 97, 307, 308, 311, 312, 314, 315)
    put((0, 0, 3, 1), 99, 250)
    put((1, 1, 1, 0), 83, 100, 101, 102, 104, 106, 107, (109, 122), 124, 126, 127, (154, 160), 168, 200, 204, 205, 316)
    put((1, 1, 2, 0), 103, 105, (128, 152), (161, 167), (170, 191), (194, 199))
    put((1, 1, 3, 0), 169, 202, 203)
    put((1, 1, 4, 0), 201)
    put((0, 0, 3, 0), 224)
    put((0, 0, 2, 0), 225)
    put((0, 0, 1, 1), 247)
    put((0, 0, 1, 0), 249)
    return t


OPS = _ops()


def decode(data, at=0):
    """The SPIR-V words of the SMOL-V program at `at`."""
    magic, version, generator, bound, schema, size = struct.unpack_from('<6I', data, at)
    if magic != MAGIC:
        raise ValueError('not SMOL-V')
    at += 24
    first = not version >> 24
    out = [0x07230203, version & 0xffffff, generator, bound, schema]
    want, last, decorated = size // 4, 0, 0

    def var():
        nonlocal at
        v = shift = 0
        while True:
            b = data[at]
            at += 1
            v |= (b & 127) << shift
            shift += 7
            if b < 128:
                return v & 0xffffffff
    zig = lambda v: -((v + 1) >> 1) if v & 1 else v >> 1
    while len(out) < want:
        v = var()
        op = ((v >> 4) & 0xfff0) | (v & 15)
        op = SWAPS.get(op, op)
        n = (((v >> 20) << 4) | ((v >> 4) & 15)) + 1 + LONGER.get(op, 0)
        compact = op == COMPACT
        op = SHUFFLE if compact else op
        out.append(n << 16 | op)
        has, typed, near, rest = OPS.get(op, (1, 1, 0, 0))
        done = 1
        if typed:
            out.append(var())
            done += 1
        if has:
            last = (last + zig(var())) & 0xffffffff
            out.append(last)
            done += 1
        if op in (DECORATE, MEMBER):
            decorated = (decorated + (var() if first else zig(var()))) & 0xffffffff
            out.append(decorated)
            done += 1
        if op == MEMBER and not first:                  # since the second version the members of one struct share a record
            count = data[at]
            at += 1
            index = offset = 0
            for m in range(count):
                index += var()
                what = var()
                extra = 0 if what == 0 or 2 <= what <= 5 else 1 if 29 <= what <= 37 else var()
                if m:
                    out += [(4 + extra) << 16 | op, decorated]
                out += [index, what]
                if what == 35:
                    offset += var()
                    out.append(offset)
                else:
                    out += [var() for _ in range(extra)]
            continue
        for _ in range(min(near, n - done)):
            out.append((last - (var() if first and op not in SIGNED_AT_FIRST else zig(var()))) & 0xffffffff)
            done += 1
        if compact and n <= 9:
            s = data[at]
            at += 1
            out += [(s >> k) & 3 for k in (6, 4, 2, 0)][:n - 5]
        elif rest:
            out += [var() for _ in range(n - done)]
        else:
            out += struct.unpack_from(f'<{n - done}I', data, at)
            at += 4 * (n - done)
    if len(out) != want:
        raise ValueError('SMOL-V program of another length')
    return out


def programs(entry):
    """Every SPIR-V program inside a Vulkan program entry, packed or not."""
    out, at = [], 0
    for mark, unpack in ((struct.pack('<I', MAGIC), decode), (struct.pack('<I', 0x07230203), None)):
        at = entry.find(mark)
        while at >= 0:
            if unpack:
                out.append(unpack(entry, at))
            else:
                n = (len(entry) - at) // 4
                out.append(list(struct.unpack_from(f'<{n}I', entry, at)))
            at = entry.find(mark, at + 4)
    return out
