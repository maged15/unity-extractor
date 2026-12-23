#!/usr/bin/env python3
"""Work out the edits that turn one project scene from the old game version into the new one.
Usage: patch_scenes.py <old game> <new game> <reftypes> <ExportedProject> <out dir> <index:scene path>... (index: number, or old>new)
"""
import collections, pickle, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pairing import *  # noqa: E402,F403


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

    def local(pid):
        """Project text for a reference to an object of this scene in the new build."""
        o = pairs.get(pid)
        if o is not None and o in in_doc:
            return '{fileID: %d}' % o
        if pid in fresh:
            return '{fileID: %d}' % fresh[pid]
        return PLACE.format(nsf.name, pid)

    def ref_text(v, node=None):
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
        if obj.type.name in IGNORED:
            continue
        o = pairs.get(pid)
        if o is None or o not in in_doc and not exported(obj):
            if pid in fresh:
                tree = new.tree(nsf, pid)
                added[fresh[pid]] = ut.document(obj.type.value, fresh[pid], new.node(nsf, pid), tree, ref_text)
                stats['added'] += 1
            else:
                meshes.append((pid, None))
            continue
        if o not in in_doc:
            if osf.objects[o].get_raw_data() != obj.get_raw_data():
                meshes.append((pid, o))
            continue
        ta, tb = old.tree(osf, o), new.tree(nsf, pid)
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
                 'fresh': fresh, 'next': nxt, 'pairs': pairs, 'project': {k: dict(v) for k, v in learn.project.items()},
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
