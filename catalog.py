"""Decode a shipped Addressables catalog (1.x JSON form): every bundled asset with its address, group,
labels and the developers' GUID.
Usage: catalog.py <catalog.json>   (prints a tab-separated list)"""
import base64, json, re, struct, sys


def decode(path):
    with open(path, encoding='utf-8') as f:
        d = json.load(f)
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
    out = []
    for i, (internal, provider, dep, _, _, primary, _) in enumerate(rows):
        if not d['m_ProviderIds'][provider].endswith('BundledAssetProvider'):
            continue
        bundle = full(ids[rows[members[dep][0]][0]]).replace('\\', '/').rsplit('/', 1)[-1] if dep >= 0 else ''
        text = [k for k in of.get(i, []) if isinstance(k, str)]
        guid = next((k for k in text if re.fullmatch('[0-9a-f]{32}', k)), '')
        out.append({'internal': full(ids[internal]), 'address': names[primary], 'bundle': bundle,
                    'group': re.sub(r'(_assets_all)?(_[0-9a-f]{32})?\.bundle$', '', bundle), 'guid': guid,
                    'labels': [k for k in text if k not in (guid, names[primary])]})
    return out


if __name__ == '__main__':
    for r in decode(sys.argv[1]):
        print(*(r['internal'], r['address'], r['group'], '|'.join(r['labels']), r['guid']), sep='\t')
