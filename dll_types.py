"""The names of the types in a managed DLL, read straight from its metadata (ECMA-335, II.24)."""
import struct


def types(data, only=0):
    """[(namespace, name, is public, is nested)] of every type the DLL defines; [] for a file that is not a managed DLL.
    `only`: just the types with one of these flags, as 0x20 for interfaces."""
    pos = 0
    while (root := data.find(b'BSJB', pos)) >= 0:
        pos = root + 1
        try:
            at = root + 16 + struct.unpack_from('<I', data, root + 12)[0]
            count, at, heaps = struct.unpack_from('<H', data, at + 2)[0], at + 4, {}
            for _ in range(count):
                start, size = struct.unpack_from('<II', data, at)
                end = data.index(b'\0', at + 8)
                heaps[data[at + 8:end]] = root + start
                at += 8 + (end - at - 8) // 4 * 4 + 4
            at, strings = heaps.get(b'#~', heaps.get(b'#-')), heaps[b'#Strings']
            wide, there = data[at + 6], struct.unpack_from('<Q', data, at + 8)[0]
            rows, at = {}, at + 24
            for t in range(64):
                if there >> t & 1:
                    rows[t], at = struct.unpack_from('<I', data, at)[0], at + 4
            if wide & 0x40:                                                       # four more bytes, in files made by some tools
                at += 4
            many = lambda bits, *tables: 4 if max(rows.get(t, 0) for t in tables) >= 1 << 16 - bits else 2
            text = 4 if wide & 1 else 2
            at += rows.get(0, 0) * (2 + text + 3 * (4 if wide & 2 else 2))         # Module
            at += rows.get(1, 0) * (many(2, 0, 0x1a, 0x23, 1) + 2 * text)          # TypeRef
            step, out = 4 + 2 * text + many(2, 2, 1, 0x1b) + many(0, 4) + many(0, 6), []
            n = rows.get(2, 0)
            if at + n * step > len(data):
                continue
            for i in range(n):
                flags = struct.unpack_from('<I', data, at + i * step)[0]
                name, space = struct.unpack_from('<2I' if wide & 1 else '<2H', data, at + i * step + 4)
                word = lambda n: data[strings + n:data.index(b'\0', strings + n)].decode('utf-8', 'replace')
                if flags & only or not only:
                    out.append((word(space), word(name), flags & 7 in (1, 2), flags & 7 > 1))
            return out
        except (KeyError, TypeError, ValueError, struct.error, IndexError):       # cut short or protected
            continue
    return []
