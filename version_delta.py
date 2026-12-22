#!/usr/bin/env python3
"""Every serialized difference between two shipped versions of the game, object by object.

Step 1 of the extractor: decides what has to change in the project. Objects are matched by what
they are (scene hierarchy path, or asset type + name + script class), never by path id, and compared
value by value with references turned into those same names. Two passes keep memory flat: the first
keeps a digest per object, the second re-reads only the objects whose digests found no partner.

One JSON line per difference:
  {"file", "type", "key", "kind": "changed"|"added"|"removed", "old": [file, pid], "new": [file, pid],
   "diff": [[path, old, new], ...]}
Usage: version_delta.py <old game dir> <new game dir> <out.jsonl> --only assets|bundles|level1,level2,...
"""
import argparse, collections, hashlib, json, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_player_data as cpd  # noqa: E402
import layouts  # noqa: E402

layouts.install(cpd)

# classes that moved namespace between the versions: compare them as the same class
MOVED = {
    'GHPC.Weapons.AmmoStoredVisual': 'GHPC.Weaponry.AmmoStoredVisual',
    'GHPC.Weapons.AmmoVisualPlaceholder': 'GHPC.Weaponry.AmmoVisualPlaceholder',
    'GHPC.Weapons.LoadoutSnapshot': 'GHPC.Weaponry.LoadoutSnapshot',
    'ShotTraceVisual': 'GHPC.Effects.ShotTraceVisual',
}
MISSING = '<absent>'


def patch(side):
    inner = side.script_class
    side.script_class = lambda sf, p: MOVED.get(inner(sf, p), inner(sf, p))


def tree_of(side, sf, obj):
    if obj.type.name == 'Shader':
        raw = obj.get_raw_data()
        return {'size': len(raw), 'sha1': hashlib.sha1(raw).hexdigest()[:16]}
    try:
        tree = side.read(obj)
    except Exception:
        try:
            tree = {'partial': obj.read_typetree(check_read=False), 'size': obj.byte_size}
        except Exception as e:
            return {'unreadable': type(e).__name__, 'size': obj.byte_size}
    if obj.type.name == 'MonoBehaviour' and 'm_Script' in tree:
        tree['m_Script'] = side.script_of(sf, obj)
    return cpd.canon(side, sf, tree)


def ident(side, sf, pid, obj):
    if obj.type.name == 'Shader':
        try:
            return ('asset', 'Shader', obj.read_typetree()['m_ParsedForm']['m_Name'], '')
        except Exception:
            return ('asset', 'Shader', '?', '')
    return side.name(sf, pid)


def index(side, files):
    groups = collections.defaultdict(list)
    for name in files:
        sf = side.file(name) if isinstance(name, str) else name
        side.build_index(sf)
        for pid, obj in sf.objects.items():
            if obj.type.name in ('PreloadData', 'AssetBundle'):
                continue   # build bookkeeping, no project counterpart
            groups[(obj.type.name, ident(side, sf, pid, obj))].append((cpd.digest(tree_of(side, sf, obj)), sf, pid))
    return groups


def left_over(items, common):
    used, out = collections.Counter(), []
    for d, sf, pid in items:
        if used[d] < common[d]:
            used[d] += 1
        else:
            out.append((sf, pid))
    return out


def delta(a, b, path='', out=None):
    out = [] if out is None else out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in list(a) + [k for k in b if k not in a]:
            if k in a and k in b:
                delta(a[k], b[k], f'{path}.{k}', out)
            else:
                out.append((f'{path}.{k}', a.get(k, MISSING), b.get(k, MISSING)))
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            delta(x, y, f'{path}[{i}]', out)
    elif a != b:
        out.append((path, a, b))
    return out


def compare(label, old, new, a, b, fh):
    count = collections.Counter()
    for key in sorted(set(a) | set(b), key=repr):
        x, y = a.get(key, []), b.get(key, [])
        common = collections.Counter(i[0] for i in x) & collections.Counter(i[0] for i in y)
        count['equal'] += sum(common.values())
        left, right = left_over(x, common), left_over(y, common)
        rec = {'file': label, 'type': key[0], 'key': list(key[1])}
        trees = [(r, tree_of(new, r[0], r[0].objects[r[1]])) for r in right] if left else []
        for sf, pid in left:
            if not trees:
                fh.write(json.dumps({**rec, 'kind': 'removed', 'old': [sf.name, pid]}, default=str) + '\n')
                count['removed'] += 1
                continue
            t = tree_of(old, sf, sf.objects[pid])
            best = min(range(len(trees)), key=lambda i: len(delta(t, trees[i][1]))) \
                if 1 < len(trees) and len(left) * len(trees) <= 2500 else 0
            (nsf, npid), nt = trees.pop(best)
            fh.write(json.dumps({**rec, 'kind': 'changed', 'old': [sf.name, pid], 'new': [nsf.name, npid],
                                 'diff': delta(t, nt)}, default=str) + '\n')
            count['changed'] += 1
        for sf, pid in ([r for r, _ in trees] if left else right):
            fh.write(json.dumps({**rec, 'kind': 'added', 'new': [sf.name, pid]}, default=str) + '\n')
            count['added'] += 1
    return count


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('old', type=Path); ap.add_argument('new', type=Path); ap.add_argument('out', type=Path)
    ap.add_argument('--only', required=True)
    ap.add_argument('--reftypes', type=Path, required=True, help='layouts.dump_reference_types output')
    args = ap.parse_args()
    layouts.use_reference_types(args.reftypes)
    bundles = args.only == 'bundles'
    old, new = cpd.Side(args.old, bundles), cpd.Side(args.new, bundles)
    patch(old), patch(new)
    pool = lambda s: sorted(p.name for p in s.data.iterdir() if p.suffix == '.assets' or p.name == 'globalgamemanagers')
    with open(args.out, 'w') as fh:
        for part in args.only.split(','):
            t = time.time()
            if part == 'bundles':
                a, b = index(old, old.bundle_files), index(new, new.bundle_files)
            elif part == 'assets':
                a, b = index(old, pool(old)), index(new, pool(new))
            else:
                a, b = index(old, [part]), index(new, [part])
            c = compare(part, old, new, a, b, fh)
            fh.flush()
            print(f'{part}: {dict(c)} in {time.time() - t:.0f}s', flush=True)
            if part.startswith('level'):
                old.unload(part), new.unload(part)


main()
