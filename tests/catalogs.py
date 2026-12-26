"""Writes Addressables catalogs for the tests, in the JSON form and the binary one, from the same made-up entries:
{key: [entry, ...]}, with entry = (internal id, provider, address, the key whose entries it needs or None)."""
import base64, json, struct

NONE = 0xffffffff
PROVIDERS = 'UnityEngine.ResourceManagement.ResourceProviders.'
ASSET, BUNDLE = PROVIDERS + 'BundledAssetProvider', PROVIDERS + 'AssetBundleProvider'


def as_json(keys, prefixes=()):
    entries = list(dict.fromkeys(e for es in keys.values() for e in es))
    names = list(dict.fromkeys([*keys, *(e[2] for e in entries)]))
    ids, providers = (list(dict.fromkeys(e[i] for e in entries)) for i in (0, 1))
    data, buckets = struct.pack('<i', len(names)), struct.pack('<i', len(names))
    for k in names:
        mine = [entries.index(e) for e in keys.get(k, ())]
        buckets += struct.pack(f'<ii{len(mine)}i', len(data), len(mine), *mine)
        if isinstance(k, int):
            data += b'\4' + struct.pack('<i', k)
        else:
            text = k.encode('ascii') if k.isascii() else k.encode('utf-16-le')
            data += (b'\0' if k.isascii() else b'\1') + struct.pack('<i', len(text)) + text
    rows = struct.pack('<i', len(entries)) + b''.join(struct.pack('<7i', ids.index(i), providers.index(p), -1 if needs is None else names.index(needs), 0, -1, names.index(address), 0) for i, p, address, needs in entries)
    short = lambda s: next((f'{n}#{s[len(p):]}' for n, p in enumerate(prefixes) if s.startswith(p)), s)
    return json.dumps({'m_InternalIds': [short(i) for i in ids], 'm_InternalIdPrefixes': list(prefixes), 'm_ProviderIds': providers,
                       **{k: base64.b64encode(v).decode() for k, v in (('m_KeyDataString', data), ('m_BucketDataString', buckets), ('m_EntryDataString', rows))}}).encode()


def as_binary(keys, version=2):
    out, there = bytearray(bytes(36 if version > 1 else 32)), {}

    def put(data, front=b''):
        """Every value is kept once; `front` stands before its place."""
        if (front, data) not in there:
            out.extend(front)
            there[front, data] = len(out)
            out.extend(data)
        return there[front, data]
    places = lambda some: put(struct.pack(f'<{len(some)}I', *some), struct.pack('<I', 4 * len(some)))

    def text(s, between=''):
        if between and s.count(between) > 1:                    # cut into parts of 8 letters or more
            parts = []
            for piece in reversed(s.split(between)):
                if parts and len(parts[-1]) < 8:
                    parts[-1] = piece + between + parts[-1]
                else:
                    parts.append(piece)
            link = NONE
            for part in parts if version == 1 else reversed(parts):
                link = put(struct.pack('<II', text(part), link))
            return link | 1 << 30 | (0 if s.isascii() else 1 << 31)
        data = s.encode('ascii') if s.isascii() else s.encode('utf-16-le')
        return put(data, struct.pack('<I', len(data))) | (0 if s.isascii() else 1 << 31)

    def kind(name):
        return put(struct.pack('<II', NONE if version == 3 else text('mscorlib, Version=4.0.0.0, Culture=neutral, PublicKeyToken=b77a5c561934e089', '.'), text(name, '.')))

    def key(k):
        if isinstance(k, int):
            return put(struct.pack('<II', kind('System.Int32'), put(struct.pack('<i', k)) if k else NONE))
        between = max('/\\.-_,', key=k.count)
        return put(struct.pack('<II', kind('System.String'), put(struct.pack('<IHH', text(k, between if between in k else ''), ord(between) if between in k else 0, 0))))

    def entry(e):
        internal, provider, address, needs = e
        of = [entry(n) for n in keys[needs]] if needs is not None else None
        return put(struct.pack('<7I', text(address, '/'), text(internal, '/'), text(provider, '.'), NONE if of is None else places(of), 0, NONE, kind('UnityEngine.Object')))
    first = len(out) + 4                                        # the table comes first, its contents last
    out.extend(struct.pack('<I', 8 * len(keys)) + bytes(8 * len(keys)))
    table = [x for k, es in keys.items() for x in (key(k), places([entry(e) for e in es]))]
    struct.pack_into(f'<{len(table)}I', out, first, *table)
    struct.pack_into('<IiI', out, 0, 0x0de38942, version, first)
    struct.pack_into('<5I', out, 12, *[NONE] * 5)
    return bytes(out)
