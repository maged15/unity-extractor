#!/usr/bin/env python3
"""Puts shipped FMOD Vorbis audio back into .ogg files without decoding or re-encoding it.

FMOD stores the Vorbis packets as they are but leaves out the three header packets, keeping only a
CRC32 of the setup header; raw_files.make_setups finds those headers again.
"""
import struct, zlib

ROOM = 40000         # bytes a second and channel, see rebuild()
RATES = {1: 8000, 2: 11000, 3: 11025, 4: 16000, 5: 22050, 6: 24000, 7: 32000, 8: 44100, 9: 48000}
MIRROR = bytes(int(f'{i:08b}'[::-1], 2) for i in range(256))


def ogg_crc(data):
    """Ogg's checksum: zlib's with every byte and the result read backwards, and nothing inverted."""
    return int(f'{zlib.crc32(data.translate(MIRROR), 0xffffffff) ^ 0xffffffff:032b}'[::-1], 2)


def ogg_packets(data, limit=None):
    """[(packet, granule of the page it ends on)] of an Ogg file with one stream."""
    out, at, part = [], 0, b''
    while at + 27 <= len(data) and data[at:at + 4] == b'OggS':
        granule, n = struct.unpack_from('<q', data, at + 6)[0], data[at + 26]
        lace, at = data[at + 27:at + 27 + n], at + 27 + n
        for l in lace:
            part += data[at:at + l]
            at += l
            if l < 255:
                out.append((part, granule))
                part = b''
                if limit and len(out) >= limit:
                    return out
    return out


def fsb(data):
    """One-sample FSB5 bank -> (channels, rate, samples, setup CRC, [packets])."""
    magic, version, count, headers, names, size, mode = struct.unpack_from('<4s6I', data)
    if magic != b'FSB5' or count != 1 or mode != 15:
        raise ValueError(f'not a single Vorbis sound (mode {mode}, {count} sounds)')
    at = 60 if version else 64
    raw, = struct.unpack_from('<Q', data, at)
    more, rate, channels, start, samples = raw & 1, RATES.get(raw >> 1 & 15), (raw >> 5 & 1) + 1, (raw >> 6 & 0xfffffff) * 16, raw >> 34 & 0x3fffffff
    p, crc = at + 8, None
    while more:
        v, = struct.unpack_from('<I', data, p)
        more, length, kind = v & 1, v >> 1 & 0xffffff, v >> 25
        body = data[p + 4:p + 4 + length]
        if kind == 1:
            channels = body[0]
        elif kind == 2:
            rate, = struct.unpack('<I', body[:4])
        elif kind == 11:
            crc, = struct.unpack('<I', body[:4])
        p += 4 + length
    q, end, packets = at + headers + names + start, at + headers + names + size, []
    while q + 2 <= end:
        n, = struct.unpack_from('<H', data, q)
        if n in (0, 0xffff):
            break
        packets.append(data[q + 2:q + 2 + n])
        q += 2 + n
    return channels, rate, samples, crc, packets


def granule(packets, blocks):
    """The sample at which each packet ends: mode 0 of a header is its short blocks, mode 1 its long ones."""
    short, long = 1 << (blocks & 15), 1 << (blocks >> 4)
    block, at, out = [long if p[0] >> 1 & 1 else short for p in packets], 0, []
    for i in range(len(packets)):
        if i:
            at += block[i - 1] // 4 + block[i] // 4
        out.append(at)
    return out


def fitting_blocks(data):
    """The block size byte with which the sound's packets add up to its length, for a header that does not come with one:
    a wrong size is off by whole blocks on every packet. None if none does."""
    _, _, samples, _, packets = fsb(data)
    for blocks in (0xb8, 0xa9, 0x99, 0x88):
        if packets and 0 <= granule(packets, blocks)[-1] - samples < 1 << (blocks >> 4):
            return blocks


def rebuild(data, setups, blocks=0xb8, room=ROOM):
    """`blocks`: the block size byte of the identification header the setup header belongs to (0xb8: 256 and 2048).

    `room`: Unity compresses sounds again and lowers the quality it is asked for when the source file is small, down to
    0.1 for music that shipped with 0.6. A comment in the header that brings the file to this many bytes a second and
    channel stops that; the sound itself stays bit for bit what the game holds."""
    channels, rate, samples, crc, packets = fsb(data)
    if crc not in setups:
        raise ValueError(f'setup header {crc:08x} not known')
    ident = b'\x01vorbis' + struct.pack('<IBIiiiBB', 0, channels, rate, 0, 0, 0, blocks, 1)
    fill = b'PADDING=' + b' ' * max(0, int(room * channels * samples / rate) + 8192 - len(data)) if room else b''
    note = b'\x03vorbis' + struct.pack('<I', 15) + b'unity-extractor' + (struct.pack('<II', 1, len(fill)) + fill if fill else struct.pack('<I', 0)) + b'\x01'
    out, seq = [], 0

    def page(items, granule, flags):
        raw(b''.join(b'\xff' * (len(x) // 255) + bytes([len(x) % 255]) for x in items), b''.join(items), granule, flags)

    def raw(lace, body, granule, flags):
        nonlocal seq
        whole = struct.pack('<4sBBqIIIB', b'OggS', 0, flags, granule, 0x47485043, seq, 0, len(lace)) + lace + body
        out.append(whole[:22] + struct.pack('<I', ogg_crc(whole)) + whole[26:])
        seq += 1
    page([ident], 0, 2)
    body = note + setups[crc]
    lace = b''.join(b'\xff' * (len(x) // 255) + bytes([len(x) % 255]) for x in (note, setups[crc]))
    at = 0
    for i in range(0, len(lace), 255):
        part = lace[i:i + 255]
        n = sum(part)
        raw(part, body[at:at + n], 0 if min(part) < 255 else -1, int(i > 0 and lace[i - 1] == 255))
        at += n
    end, items, lace = 0, [], 0
    for p, at in zip(packets, granule(packets, blocks)):
        need = len(p) // 255 + 1
        if items and (lace + need > 255 or sum(map(len, items)) > 4096):
            page(items, end, 0)
            items, lace = [], 0
        end = min(at, samples)
        items.append(p)
        lace += need
    page(items, samples, 4)
    return b''.join(out)
