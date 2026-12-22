#!/usr/bin/env python3
"""Check the writer: regenerate objects the project already has from the shipped data and compare.

Scene objects keep their shipped path id as file id, so each one can be checked against its twin.
References are compared by local id inside the scene and only for presence outside it.
Usage: prove.py <game dir> <reftypes.json> <ExportedProject> <level index:scene path>...
"""
import collections, json, math, re, sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'scripts'), str(Path(__file__).resolve().parent)]
import compare_player_data as cpd, layouts, unity_text as ut, project_text as pt  # noqa: E401,E402

layouts.install(cpd)
EXPECTED = {'m_ObjectHideFlags', 'm_CorrespondingSourceObject', 'm_PrefabInstance', 'm_PrefabAsset', 'm_EditorHideFlags',
            'm_EditorClassIdentifier'}


# Some exports write the top digit of negative numbers in hex lists as ( ) * + , - . / instead of 8-f.
# Unity reads both alike (checked in a built player), so it is not a difference.
ODD, NIBBLE = re.compile(r'(?:[0-9a-f]{6}[()*+,\-./0-9a-f][0-9a-f])+'), str.maketrans('()*+,-./', '89abcdef')


def same(a, b):
    if a == b:
        return True
    if isinstance(a, str) and isinstance(b, str):
        try:
            x, y = float(a), float(b)
            return x == y or math.isnan(x) and math.isnan(y) or abs(x - y) <= 2e-7 * max(abs(x), abs(y))
        except ValueError:
            return a.strip() == b.strip() or ODD.fullmatch(b.strip()) is not None and b.strip().translate(NIBBLE) == a.strip()
    return False


def walk(mine, theirs, path, out):
    if isinstance(theirs, dict) and isinstance(mine, list) and all(isinstance(m, dict) and len(m) == 1 for m in mine):
        mine = {k: v for m in mine for k, v in m.items()}      # material properties written as a map or as a list of pairs
    if isinstance(mine, dict) and isinstance(theirs, dict):
        if 'fileID' in mine or 'fileID' in theirs:
            m, t = mine.get('fileID'), theirs.get('fileID')
            if (m == 'EXT') != ('guid' in theirs) and not (m == 'EXT' and t == '0') or m != 'EXT' and m != t:
                out.append((path + ' ref', m, str(theirs)))
            elif m == 'EXT' and t == '0':
                out.append((path + ' lost ref', m, t))
            return
        for k in mine:
            if k not in theirs:
                out.append((f'{path}.{k} only ours', mine[k], None))
            else:
                walk(mine[k], theirs[k], f'{path}.{k}', out)
        for k in theirs:
            if k not in mine:
                out.append((f'{path}.{k} only project', None, theirs[k]))
    elif isinstance(mine, list) and isinstance(theirs, list):
        if len(mine) != len(theirs):
            out.append((path + ' length', len(mine), len(theirs)))
        for x, y in zip(mine, theirs):
            walk(x, y, path + '[]', out)
    elif not same(mine, theirs) and not (mine in ('', []) and theirs in ('', [])):
        out.append((path, mine, theirs))


def main():
    game, ref, project = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    layouts.use_reference_types(ref)
    side = cpd.Side(game)
    tags = ut.read_tags(side.file('globalgamemanagers').objects.values())
    editor_only = collections.Counter()
    limit = 9000
    issues, n, clean = collections.defaultdict(list), collections.Counter(), collections.Counter()
    for arg in sys.argv[4:]:
        level, scene = arg.split(':', 1)
        sf, asset = side.file('level' + level), pt.Asset(project / scene)
        refs = lambda v, node: '{fileID: 0}' if not v['m_PathID'] else (
            '{fileID: %d}' % v['m_PathID'] if v['m_FileID'] == 0 else '{fileID: EXT, guid: 0}')
        step = max(1, len(asset.order) // limit)
        for fid in asset.order[::step]:
            obj = sf.objects[fid]
            t = obj.type.name
            n[t] += 1
            tree = ut.to_editor(t, side.read(obj), tags)
            node = ut.editor_layout(obj.type.value)
            if t == 'MonoBehaviour':
                s = ut.script_layout(obj.generate_monobehaviour_node())
                have = {c.name for c in node.children}
                node = ut.Node(node.type, node.name, node.version, node.children + [c for c in s.children if c.name not in have])
            mine = next(iter(pt.parse(ut.document(obj.type.value, fid, node, tree, refs).split('\n', 1)[1]).values()))
            out = []
            walk(mine, asset.tree(fid), '', out)
            out = [o for o in out if o[0].split(' ')[0].strip('.').split('.')[0] not in EXPECTED]
            for o in [o for o in out if o[0].endswith('only project')]:
                editor_only[t] += 1
            out = [o for o in out if not o[0].endswith('only project')]
            clean[t] += not out
            for p, a, b in out:
                issues[(t, p)].append((side.script_of(sf, obj) if t == 'MonoBehaviour' else '', fid, str(a)[:60], str(b)[:60]))
    print(sys.argv[4][:60], 'objects', sum(n.values()), 'all shipped values match', sum(clean.values()), '| editor-only fields left to Unity', sum(editor_only.values()))
    print('  not matching:', {t: c - clean[t] for t, c in n.most_common() if clean[t] != c})
    for (t, p), v in sorted(issues.items(), key=lambda x: -len(x[1]))[:9]:
        print('   ', len(v), t, p, v[0])


if __name__ == '__main__':
    main()
