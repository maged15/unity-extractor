#!/usr/bin/env python3
"""Work out the edits that turn one project scene from the old game version into the new one.
Usage: patch_scenes.py <old game> <new game> <reftypes> <ExportedProject> <out dir> <index:scene path>... (index: number, or old>new)
"""
import collections, pickle, sys, time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pairing import BUILTIN, IGNORED, OWN_MESH, PLACE, Build, Hierarchy, Learner, pair_objects, pt, refs_in, settle, ut  # noqa: E402


NO_PART = {'m_StaticBatchInfo': {'firstSubMesh': 0, 'subMeshCount': 0}, 'm_StaticBatchRoot': {'m_FileID': 0, 'm_PathID': 0}}


def own_meshes(old, osf, new, nsf, asset, pairs, project):
    """A build merges static objects into one mesh and numbers their parts. In a project that gave the objects meshes of their
    own again, as a recovery does, these numbers mean nothing: an object keeps its mesh there unless the developers changed it.
    One that is new or changed gets its own out of the new build, which merge_assets.py writes.

    (whether the project is one, None without merged meshes; {object of the old build: fields as the project has them}; {object of
    the new build: fields it gets}; the merged meshes that are still drawn from; what to cut out of the others)"""
    parts = lambda build, sf: [p for p, o in sf.objects.items() if o.type.name == 'MeshRenderer' and build.tree(sf, p)['m_StaticBatchInfo']['subMeshCount']]
    was, now = parts(old, osf), parts(new, nsf)
    if not was and not now:
        return None, {}, {}, set(), []
    here = {p: int(asset.tree(p)['m_StaticBatchInfo']['subMeshCount']) for p in was if p in asset.docs}
    if not (0 in here.values() if here else not any((project / 'Assets').rglob('Combined Mesh*'))):
        return False, {}, {}, set(), []
    try:
        import separate
    except (ImportError, KeyError):
        raise SystemExit("the objects of this project have meshes of their own instead of the game's merged ones: numpy is needed to compare them") from None
    rows = lambda build, sf: {x[1]: x for x in separate.scene(SimpleNamespace(b=build), int(sf.name[5:]), keep=True)}
    before, after, still, cut, known = {}, {}, set(), [], collections.defaultdict(list)
    for p, x in rows(old, osf).items():
        if here.get(p) == 0:
            before[p] = NO_PART
            mesh = asset.tree(x[2]).get('m_Mesh') if x[2] in asset.docs else None
            if mesh:
                text = '{' + ', '.join(f'{k}: {v}' for k, v in mesh.items()) + '}'
                before[x[2]] = {'m_Mesh': {'raw': text}}
                if x[5] is None:
                    known[x[7:9]].append((p, separate.own_space(x), text))
    for p, y in rows(new, nsf).items():
        o = pairs.get(p)
        if y[5] or here.get(o):                              # its part cannot be cut out, or the project draws it from the merged mesh too
            if o in before:
                after[p], after[y[2]] = NO_PART, before.get(pairs.get(y[2]), {})
            elif y[4]:
                still.add(y[4])
            continue
        own = separate.own_space(y)
        text = next((t for _, x, t in sorted(known[y[7:9]], key=lambda v: v[0] != o) if separate.agree(x, own)), None)
        if text is None:
            cut.append(y)
            text = PLACE.format(OWN_MESH.format(nsf.name), y[2])
        after[p], after[y[2]] = NO_PART, {'m_Mesh': {'raw': text}}
        if y[3] not in pairs:
            after[y[3]] = {'m_StaticEditorFlags': separate.BATCHING_STATIC}
    return True, before, after, still, cut


def run(old, new, project, index, scene, out, old_index=None):
    t0 = time.time()
    osf, nsf = old.side.file(f'level{index if old_index is None else old_index}'), new.side.file(f'level{index}')
    asset = pt.Asset(project / scene)
    a, b = Hierarchy(old, osf), Hierarchy(new, nsf)
    pairs = pair_objects(a, b)
    back = {o: n for n, o in pairs.items()}
    in_doc = set(asset.order)
    exported = lambda obj: obj.type.value not in kinds       # scene meshes/materials the project keeps as files
    kinds = set(asset.kind.values()) | {1, 4, 224, 114, 23, 33, 64, 65, 135, 136, 54, 82, 108, 198, 199, 137, 222, 223, 225}
    mine = in_doc - osf.objects.keys()                       # added in the project, or by the tool that made it
    fresh, nxt = {}, ut.next_id(*in_doc, *osf.objects)
    for pid, obj in nsf.objects.items():
        if pid not in pairs and obj.type.name not in IGNORED and not exported(obj):
            fresh[pid] = nxt
            nxt += 1
    learn = Learner(old, new)
    known = set()
    apart, before, after, still, cut = own_meshes(old, osf, new, nsf, asset, pairs, project)

    def local(pid):
        """Project text for a reference to an object of this scene in the new build."""
        o = pairs.get(pid)
        if o is not None and o in in_doc:
            return '{fileID: %d}' % o
        if pid in fresh:
            return '{fileID: %d}' % fresh[pid]
        return PLACE.format(nsf.name, pid)

    def ref_text(v, node=None):
        if 'raw' in v:
            return v['raw']
        t = new.target(nsf, v)
        if t is None:
            return '{fileID: 0}'
        if t[1] is None:
            return '{fileID: %d, guid: %s, type: 0}' % (t[2], BUILTIN[t[0]])
        return local(t[2]) if t[1] is nsf else PLACE.format(t[1].name, t[2])

    def old_key(v):
        t = old.target(osf, v)
        return None if t is None else ('builtin', t[0], t[2]) if t[1] is None else \
            ('scene', t[2]) if t[1] is osf else ('asset', old.ident(*t[1:]))

    def new_key(v):
        t = new.target(nsf, v)
        return None if t is None else ('builtin', t[0], t[2]) if t[1] is None else \
            ('scene', pairs.get(t[2], ('new', t[2]))) if t[1] is nsf else ('asset', new.ident(*t[1:]))

    edits, added, stats, meshes = {}, {}, collections.Counter(), []
    for pid, obj in nsf.objects.items():
        if obj.type.name in IGNORED or apart and obj.type.name == 'Mesh' and (nsf.name, pid) not in still and new.ident(nsf, pid)[1].startswith('Combined Mesh'):
            continue
        o = pairs.get(pid)
        if o is None or o not in in_doc and not exported(obj):
            if pid in fresh:
                tree = {**new.tree(nsf, pid), **after.get(pid, {})}
                added[fresh[pid]] = ut.document(obj.type.value, fresh[pid], new.node(nsf, pid), tree, ref_text)
                stats['added'] += 1
            else:
                meshes.append((pid, None))
            continue
        if o not in in_doc:
            if osf.objects[o].get_raw_data() != obj.get_raw_data():
                meshes.append((pid, o))
            continue
        ta, tb = {**old.tree(osf, o), **before.get(o, {})}, {**new.tree(nsf, pid), **after.get(pid, {})}
        learn.build_side(osf, ta, nsf, tb)
        targets = {(t[1].name, t[2]) for t in (old.target(osf, r) for r in refs_in(ta)) if t and t[1] is not None
                   and (t[1] is not osf or t[2] not in in_doc)}
        if not targets <= known:
            learn.project_side(osf, ta, asset.tree(o))
            known |= targets
        names = {c.name: c for c in new.node(nsf, pid).children}
        sets = {n: ut.field_text(c, tb[n], ref_text) for n, c in names.items()
                if n in tb and n != 'm_Script' and (n not in ta or settle(ta[n], old_key) != settle(tb[n], new_key))}
        for n in ('m_Component', 'm_Children') if mine else ():
            if n in sets:                                    # what hangs on this object only in the project stays there
                own = [i for i in (int(r.get('component', r)['fileID']) for r in asset.tree(o).get(n) or ()) if i in mine]
                rows = ''.join(f"  - {'component: ' if n == 'm_Component' else ''}{{fileID: {i}}}\n" for i in own)
                sets[n] = sets[n].replace(f'{n}: []', f'{n}:') + rows if rows else sets[n]
        dels = [n for n in ta if n not in tb and n not in ('m_Tag',)]
        if obj.type.name == 'MonoBehaviour' and dels or sets:
            edits[o] = {'set': sets, 'del': dels if obj.type.name == 'MonoBehaviour' else []}
            stats['edited'] += 1
        else:
            stats['same'] += 1
    removed = [f for f in asset.order if f not in back and f not in mine]
    for f in asset.order:
        if asset.kind[f] == 1660057539:                      # SceneRoots, which a build does not contain
            was = [int(r['fileID']) for r in asset.tree(f).get('m_Roots') or ()]
            now = [pairs.get(t, fresh.get(t)) for t in (b.transform.get(g) for g in b.roots)]
            now = [t for t in was if t in now or t in mine] + [t for t in now if t is not None and t not in was]
            if now != was:
                edits[f] = {'set': {'m_Roots': '  m_Roots:\n' + ''.join('  - {fileID: %d}\n' % t for t in now)}, 'del': []}
    stats['removed'] = len(removed)
    pickle.dump({'scene': scene, 'was': osf.name, 'edits': edits, 'added': added, 'removed': removed, 'embedded': meshes,
                 'fresh': fresh, 'next': nxt, 'pairs': pairs, 'apart': apart, 'still': still, 'cut': cut, 'project': {k: dict(v) for k, v in learn.project.items()},
                 'partner': {k: dict(v) for k, v in learn.partner.items()}}, open(out / f'level{index}.tmp', 'wb'))
    (out / f'level{index}.tmp').rename(out / f'level{index}.pkl')
    clash = sum(len(v) > 1 for v in learn.project.values()), sum(len(v) > 1 for v in learn.partner.values())
    print(f'level{index}: {dict(stats)} embedded assets changed {len(meshes)}; linked {len(learn.project)} assets, '
          f'conflicting links {clash}; {time.time() - t0:.0f}s', flush=True)
    old.side.unload(osf.name), new.side.unload(nsf.name)
    old.idents.clear(), new.idents.clear()


if __name__ == '__main__':
    old, new = Build(sys.argv[1], sys.argv[3]), Build(sys.argv[2], sys.argv[3])
    out = Path(sys.argv[5])
    out.mkdir(parents=True, exist_ok=True)
    for arg in sys.argv[6:]:
        i, scene = arg.split(':', 1)
        was, _, i = i.rpartition('>')          # "3>5": number 3 in the old build, 5 in the new one
        if (out / f'level{i}.pkl').exists():
            continue                         # finished in an earlier run; delete the file to redo it
        run(old, new, Path(sys.argv[4]), int(i), scene, out, int(was) if was else None)
