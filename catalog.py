"""Decode a shipped Addressables catalog, the JSON form or the binary one of newer versions: every bundled asset with its
address, group, labels and the developers' GUID. And the paths that a game records for its assets, there and elsewhere.
Usage: catalog.py <catalog.json | catalog.bin | catalog.bundle>   (prints a tab-separated list)"""
import base64, json, re, struct, sys
from pathlib import Path

BINARY = bytes.fromhex('4289e30d')          # how the binary form starts
NONE = 0xffffffff


def decode(path):
    path = Path(path)
    if path.suffix != '.bundle':
        return parse(path.read_bytes())
    import UnityPy                          # "Compress Local Catalog": the catalog is the text asset of a bundle
    texts = [o.read_typetree()['m_Script'] for o in UnityPy.load(str(path)).objects if o.type.name == 'TextAsset']
    if not texts:
        raise ValueError('it holds no text asset')
    return [row for t in texts for row in parse(t.encode('utf-8', 'surrogateescape') if isinstance(t, str) else bytes(t))]


def parse(data):
    out = []
    for internal, provider, address, bundle, keys in binary(data) if data[:4] == BINARY else from_json(json.loads(data)):
        if not provider.endswith('BundledAssetProvider'):
            continue
        bundle = bundle.replace('\\', '/').rsplit('/', 1)[-1]
        guid = next((k for k in keys if re.fullmatch('[0-9a-f]{32}', k)), '')
        out.append({'internal': internal, 'address': address, 'bundle': bundle, 'group': re.sub(r'(_assets_all)?(_[0-9a-f]{32})?\.bundle$', '', bundle), 'guid': guid,
                    'labels': [k for k in keys if k not in (guid, address)]})
    return out


def shipped(game):
    """(the rows of every catalog in a game's data folder, [(name, why)] of those that cannot be read)"""
    out, read, unread = [], set(), []
    for f in [f for name in ('catalog*.json', 'catalog*.bin', 'catalog.bundle') for f in sorted((Path(game) / 'StreamingAssets').rglob(name))]:
        if f.with_suffix('') in read:                                          # one catalog in two forms
            continue
        try:
            out += decode(f)
            read.add(f.with_suffix(''))
        except Exception as e:  # noqa: BLE001
            unread.append((f.name, f'{type(e).__name__} {e}'))
    return out, unread


def recorded(build, rows):
    """({object: path that the game records for it}, those of them whose path has no extension, {object: its catalog row with a GUID});
    an object is (file, path id)."""
    import broken
    given, bare, row = {}, set(), {}
    ggm = build.side.file('globalgamemanagers')
    for o in ggm.objects.values():
        if o.type.name == 'ResourceManager':
            for path, p in (broken.tree(o) or {'m_Container': ()})['m_Container']:
                t = build.target(ggm, p)
                if t and t[1] is not None and (t[1].name, t[2]) not in given:
                    given[(t[1].name, t[2])] = f'Assets/Resources/{path}'
                    bare.add((t[1].name, t[2]))
    entry = {r['internal'].lower(): r for r in rows}
    for sf in build.side.bundle_files:
        for o in sf.objects.values():
            if o.type.name == 'AssetBundle':
                for path, info in (broken.tree(o) or {'m_Container': ()})['m_Container']:
                    p = info['asset']
                    if p['m_FileID'] or not p['m_PathID']:
                        continue
                    r = entry.get(path.lower())
                    k = (sf.name, p['m_PathID'])
                    rel = r['internal'] if r else path
                    if not rel.lower().startswith('assets/'):
                        rel = 'Assets/' + (rel if '.' in rel.rsplit('/', 1)[-1] else f'AssetBundles/{rel}')
                    given.setdefault(k, 'Assets/' + rel[7:])
                    if r and r['guid']:
                        row.setdefault(k, r)
    return given, bare, row


def from_json(d):
    """(internal id, provider, address, the bundle's internal id, the keys that are text) of each entry"""
    keys, buckets, entries = (base64.b64decode(d[k]) for k in ('m_KeyDataString', 'm_BucketDataString', 'm_EntryDataString'))
    ids, prefixes = d['m_InternalIds'], d.get('m_InternalIdPrefixes') or []
    full = lambda s: prefixes[int(s.split('#', 1)[0])] + s.split('#', 1)[1] if prefixes and re.match(r'\d+#', s) else s

    def key(at):
        kind = keys[at]
        if kind in (0, 1):
            n = struct.unpack_from('<i', keys, at + 1)[0]
            return keys[at + 5:at + 5 + n].decode('ascii' if kind == 0 else 'utf-16-le')
        return struct.unpack_from({2: '<H', 3: '<I', 4: '<i'}[kind], keys, at + 1)[0] if kind in (2, 3, 4) else None
    names, members, at = [], [], 4
    for _ in range(struct.unpack_from('<i', buckets, 0)[0]):
        off, n = struct.unpack_from('<ii', buckets, at)
        names.append(key(off)); members.append(struct.unpack_from(f'<{n}i', buckets, at + 8)); at += 8 + 4 * n
    rows = [struct.unpack_from('<7i', entries, 4 + 28 * i) for i in range(struct.unpack_from('<i', entries, 0)[0])]
    of = {}
    for name, m in zip(names, members):
        for e in m:
            of.setdefault(e, []).append(name)
    return [(full(ids[internal]), d['m_ProviderIds'][provider], names[primary], full(ids[rows[members[dep][0]][0]]) if dep >= 0 else '', [k for k in of.get(i, []) if isinstance(k, str)])
            for i, (internal, provider, dep, _, _, primary, _) in enumerate(rows)]


def binary(data):
    """The same from the binary form: a header with the places of its parts, then values that are each kept once and named by their place.
    A list and a text have their length before their place. A text can also be cut at its separators, for parts that others share."""
    version, table = struct.unpack_from('<iI', data, 4)
    if version not in (1, 2, 3):
        raise ValueError(f'version {version} of the binary form, which this tool does not know')
    known = {}

    def sized(at):
        n = struct.unpack_from('<I', data, at - 4)[0] if at >= 4 else NONE
        if n > len(data) - at:
            raise ValueError(f'nothing readable at {at} of {len(data)} bytes')
        return data[at:at + n]

    def places(at):
        return [x for x, in struct.iter_unpack('<I', sized(at))] if at != NONE else []

    def text(at, between=''):
        if at == NONE:
            return ''
        if (at, between) not in known:
            place, parts = at & 0x3fffffff, []
            if between and at >> 30 & 1:                        # a chain: the place of a part, and that of the next link
                while place != NONE:
                    if len(parts) > len(data) // 8:
                        raise ValueError('a text whose parts have no end')
                    part, place = struct.unpack_from('<II', data, place)
                    parts.append(text(part))
                known[at, between] = between.join(parts if version == 1 else parts[::-1])
            else:
                known[at, between] = sized(place).decode('utf-16-le' if at >> 31 else 'utf-8')
        return known[at, between]

    def key(at):
        """A key that is text; numbers, which only name lists of bundles, are None."""
        kind, value = struct.unpack_from('<II', data, at) if at != NONE else (NONE, NONE)
        if value == NONE or text(struct.unpack_from('<I', data, kind + 4)[0], '.') != 'System.String':
            return None
        return text(struct.unpack_from('<I', data, value)[0], chr(data[value + 4]).strip('\0'))
    of, table = {}, places(table)
    for name, entries in zip(table[::2], table[1::2], strict=True):
        name = key(name)
        for at in places(entries):
            of.setdefault(data[at:at + 28], []).append(name)    # an entry is its 28 bytes, wherever they are
    out = []
    for entry, names in of.items():
        address, internal, provider, needs, _, _, _ = struct.unpack('<7I', entry)
        needs = places(needs)
        bundle = text(struct.unpack_from('<I', data, needs[0] + 4)[0], '/') if needs else ''
        out.append((text(internal, '/'), text(provider, '.'), text(address, '/'), bundle, [k for k in names if k is not None]))
    return out


if __name__ == '__main__':
    for r in decode(sys.argv[1]):
        print(*(r['internal'], r['address'], r['group'], '|'.join(r['labels']), r['guid']), sep='\t')
