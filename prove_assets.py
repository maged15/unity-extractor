#!/usr/bin/env python3
"""Regenerate shared assets the project already has from the shipped data and compare every value.

Differences are either mistakes of our writer or values the project (exported by AssetRipper, then
repaired) does not hold as shipped; both are listed so each can be judged.
Usage: prove_assets.py <old game> <reftypes> <ExportedProject> <run dir> [objects per type]
"""
import collections, pickle, random, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pairing import *  # noqa: E402,F403
from prove import EXPECTED, walk  # noqa: E402
from merge_assets import inline  # noqa: E402
from link_assets import YAML, load  # noqa: E402
from binary_asset import BinaryAsset  # noqa: E402


def texts(v):
    """Binary values in the text form the YAML parser returns."""
    if isinstance(v, dict):
        return {k: texts(x) for k, x in v.items()}
    if isinstance(v, (bytes, bytearray)):
        return bytes(v).hex()
    if isinstance(v, (list, tuple)):
        return [texts(x) for x in v]
    return str(int(v)) if isinstance(v, bool) else str(v)


def main():
    game, reftypes, project, run = sys.argv[1], sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])
    per_type = int(sys.argv[5]) if len(sys.argv) > 5 else 400
    links = pickle.load(open(run / 'links.pkl', 'rb'))['links']
    index = pickle.load(open(run / 'project-index.pkl', 'rb'))
    old = Build(game, reftypes, bundles=True)
    get = lambda n: old.side.env.get_cab(n) or old.side.file(n)
    by_type = collections.defaultdict(list)
    for (f, pid), (fid, guid, kind) in links.items():
        rel = index.get(guid, '')
        if Path(rel).suffix in YAML:
            sf = get(f)
            if pid in sf.objects:
                by_type[sf.objects[pid].type.name].append((rel, fid, f, pid))
    random.seed(7)
    picked = []
    for t, items in by_type.items():                     # whole files, so each is parsed once
        files = collections.defaultdict(list)
        for i in items:
            files[i[0]].append(i)
        names, n = sorted(files), 0
        random.shuffle(names)
        for name in names:
            picked += files[name][:60]
            n += len(files[name][:60])
            if n >= per_type:
                break
    picked.sort()
    asset, n, clean, issues, only = None, collections.Counter(), collections.Counter(), collections.defaultdict(list), collections.Counter()
    t0 = time.time()
    for rel, fid, f, pid in picked:
        if asset is None or asset.rel != rel:
            asset = load(project / rel)
            asset.rel = rel
        sf = get(f)
        obj, t = sf.objects[pid], sf.objects[pid].type.name

        def ref(v, node):
            k = old.target(sf, v)
            if k is None:
                return '{fileID: 0}'
            if k[1] is None:
                return '{fileID: EXT, guid: 0}'
            to = links.get((k[1].name, k[2]))
            if to is None:
                return '{fileID: UNLINKED, guid: 0}'
            return '{fileID: %d}' % to[0] if index.get(to[1]) == rel else '{fileID: EXT, guid: 0}'
        n[t] += 1
        try:
            tree = inline(old, sf, t, old.tree(sf, pid))
        except ValueError as e:
            issues[(t, '', 'not readable')].append((rel[-44:], str(e)[:46], ''))
            continue
        if isinstance(asset, BinaryAsset):
            mine, theirs = texts(settle(tree, lambda v: 'ref')), texts(settle(asset.objects[fid].read_typetree(), lambda v: 'ref'))
        else:
            mine, theirs = None, asset.tree(fid)
        mine = mine or next(iter(pt.parse(ut.document(obj.type.value, fid, old.node(sf, pid), tree, ref).split('\n', 1)[1]).values()))
        out = []
        walk(mine, theirs, '', out)
        out = [o for o in out if o[0].split(' ')[0].strip('.').split('.')[0] not in EXPECTED and 'UNLINKED' not in str(o[1])]
        for o in out:
            if o[0].endswith('only project'):
                only[(t, o[0])] += 1
        out = [o for o in out if not o[0].endswith('only project')]
        clean[t] += not out
        for p, a, b in out:
            issues[(t, old.cls(sf, obj) if t == 'MonoBehaviour' else '', p)].append((rel[-44:], str(a)[:46], str(b)[:46]))
    print(f'objects {sum(n.values())}, every shipped value matches {sum(clean.values())}, {time.time() - t0:.0f}s')
    print({t: f'{clean[t]}/{c}' for t, c in n.most_common()})
    for k, v in sorted(issues.items(), key=lambda x: -len(x[1]))[:60]:
        print(len(v), *k, v[0])
    pickle.dump(dict(issues), open(run / 'prove-assets.pkl', 'wb'))


if __name__ == '__main__':
    main()
