#!/usr/bin/env python3
"""Put shipped FMOD Vorbis audio back into .ogg files without decoding or re-encoding it.

FMOD stores the Vorbis packets as they are but leaves out the three header packets, keeping only a
CRC32 of the setup header. The setup headers are collected from .ogg files the project already has.
"""
import struct, zlib
from pathlib import Path

RATES = {1: 8000, 2: 11000, 3: 11025, 4: 16000, 5: 22050, 6: 24000, 7: 32000, 8: 44100, 9: 48000}
OGG = []
for _i in range(256):
    _r = _i << 24
    for _ in range(8):
        _r = (_r << 1 ^ 0x04c11db7) & 0xffffffff if _r & 0x80000000 else _r << 1 & 0xffffffff
    OGG.append(_r)


def ogg_crc(data):
    r = 0
    for b in data:
        r = (r << 8 & 0xffffffff) ^ OGG[r >> 24 ^ b]
    return r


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


def rebuild(data, setups, blocks=0xb8):
    """`blocks`: the block size byte of the identification header the setup header belongs to (0xb8: 256 and 2048)."""
    channels, rate, samples, crc, packets = fsb(data)
    if crc not in setups:
        raise ValueError(f'setup header {crc:08x} not known')
    ident = b'\x01vorbis' + struct.pack('<IBIiiiBB', 0, channels, rate, 0, 0, 0, blocks, 1)
    note = b'\x03vorbis' + struct.pack('<I', 14) + b'ghpc-extractor' + struct.pack('<I', 0) + b'\x01'
    out, seq = [], 0

    def page(items, granule, flags):
        nonlocal seq
        lace = b''.join(b'\xff' * (len(x) // 255) + bytes([len(x) % 255]) for x in items)
        head = struct.pack('<4sBBqIIIB', b'OggS', 0, flags, granule, 0x47485043, seq, 0, len(lace)) + lace
        whole = head + b''.join(items)
        out.append(whole[:22] + struct.pack('<I', ogg_crc(whole)) + whole[26:])
        seq += 1
    page([ident], 0, 2)
    head = [note, setups[crc]]
    if sum(len(x) // 255 + 1 for x in head) > 255:
        raise ValueError('setup header too long for one page')
    page(head, 0, 0)
    short, long = 1 << (blocks & 15), 1 << (blocks >> 4)
    block = [long if p[0] >> 1 & 1 else short for p in packets]         # mode 0 short, mode 1 long blocks
    at, granule, items, lace = 0, 0, [], 0
    for i, p in enumerate(packets):
        need = len(p) // 255 + 1
        if items and (lace + need > 255 or sum(map(len, items)) > 4096):
            page(items, granule, 0)
            items, lace = [], 0
        if i:
            at += block[i - 1] // 4 + block[i] // 4
        granule = min(at, samples)
        items.append(p)
        lace += need
    page(items, samples, 4)
    return b''.join(out)


def setups_from(paths):
    out = {}
    for p in paths:
        with open(p, 'rb') as f:
            head = ogg_packets(f.read(65536), 3)
        if len(head) == 3 and head[2][0][:7] == b'\x05vorbis':
            out[zlib.crc32(head[2][0])] = head[2][0]
    return out


def main():
    """Stage the sounds only the new build has, and quality fixes for the project's existing ones.

    Usage: audio_clips.py <new game> <ExportedProject> <run dir> <staged dir> <fixes dir>
    Unity compresses sounds again when it builds. Quality 1 keeps that second pass inaudible.
    """
    import pickle, re, sys
    import UnityPy
    game, project, run, staged, fixes = (Path(p) for p in sys.argv[1:6])
    d = pickle.load(open(run / 'merge.pkl', 'rb'))
    oggs = sorted((project / 'Assets').rglob('*.ogg'))
    setups, done = setups_from(oggs), 0
    template = Path(f'{oggs[0]}.meta').read_text()
    for name, pid, title in d['todo'].get('AudioClip', ()):
        t = UnityPy.load(str(game / 'GHPC_Data' / name)).objects
        t = next(o for o in t if o.path_id == pid).read_typetree()
        r = t['m_Resource']
        with open(game / 'GHPC_Data' / Path(r['m_Source']).name, 'rb') as f:
            f.seek(r['m_Offset'])
            data = f.read(r['m_Size'])
        guid = d['made'][(name, pid)][1]
        path = staged / d['planned'][guid]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(rebuild(data, setups))
        meta = re.sub(r'(?m)^guid: \w+', f'guid: {guid}', template)
        meta = re.sub(r'(defaultSettings:\n(?:    .*\n)*?    loadType: )\d+', rf'\g<1>{t["m_LoadType"]}', meta, count=1)
        meta = re.sub(r'(defaultSettings:\n(?:    .*\n)*?    quality: )[\d.]+', r'\g<1>1', meta, count=1)
        meta = re.sub(r'(defaultSettings:\n(?:    .*\n)*?    preloadAudioData: )\d+', rf'\g<1>{int(t["m_PreloadAudioData"])}', meta, count=1)
        Path(f'{path}.meta').write_text(meta, newline='\n')
        done += 1
    changed = 0
    for p in oggs:
        old = Path(f'{p}.meta').read_text()
        new = re.sub(r'(defaultSettings:\n(?:    .*\n)*?    quality: )0\n', r'\g<1>1\n', old, count=1)
        if new != old:
            to = fixes / f'{p.relative_to(project)}.meta'
            to.parent.mkdir(parents=True, exist_ok=True)
            to.write_text(new, newline='\n')
            changed += 1
    print(f'{done} new sounds staged, {changed} of {len(oggs)} existing sounds set to full quality')


if __name__ == '__main__':
    main()
