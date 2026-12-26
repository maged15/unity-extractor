"""Static mesh separation for recovery: every static-batched object gets a mesh of its own again.

A build merges static objects into "Combined Mesh" assets in world space. For each such renderer the original mesh is
used when the game still ships it (same triangles, and baking it again gives the merged vertices); otherwise its part is
cut out, moved back into the object's own space and shared by every object whose geometry agrees. The objects are marked
as batching static, so that a new build merges them again."""
import collections, re

import binary_writer, broken
import project_files as pf
import static_meshes as sm
import unity_text as ut
from static_meshes import np

BATCHING_STATIC = 4


def combined(r, sf, pid):
    from merge_assets import inline
    return inline(r.b, sf, 'Mesh', sf.objects[pid].read_typetree())


def mesh_data(r, sf, tree):
    from merge_assets import inline
    return sm.MeshData(sf, inline(r.b, sf, 'Mesh', tree))


def scene(r, i, keep=False):
    """Every batched renderer of a scene, with its geometry in the world. `keep`: the scene stays loaded."""
    side = r.b.side
    sf = side.file(f'level{i}')
    todo, filters, unread = [], {}, []
    for pid, o in sf.objects.items():
        t = o.type.name
        if t == 'MeshFilter' and (v := broken.tree(o)):
            filters[v['m_GameObject']['m_PathID']] = (pid, v['m_Mesh'])
        elif t == 'MeshRenderer':
            if not (v := broken.tree(o)):
                unread.append(pid)
            elif v['m_StaticBatchInfo']['subMeshCount']:
                todo.append((pid, v['m_GameObject']['m_PathID'], v['m_StaticBatchInfo'], v['m_StaticBatchRoot']['m_PathID']))
    rows, stats, cache = [], collections.Counter(), {}
    sc = sm.Scene(sf) if todo else None
    for pid, go, info, root in todo:
        mf, ptr = filters.get(go, (0, {'m_FileID': 0, 'm_PathID': 0}))
        t = r.b.target(sf, ptr) if ptr['m_PathID'] else None
        key = (t[1].name, t[2]) if t and t[1] is not None and t[2] in t[1].objects else None
        if key and key not in cache:
            v = broken.tree(t[1].objects[t[2]])
            cache[key] = mesh_data(r, t[1], v) if v and v['m_Name'].startswith('Combined Mesh') else None
        cm = cache.get(key)
        subs = cm.subs[info['firstSubMesh']:info['firstSubMesh'] + info['subMeshCount']] if cm else ()
        m = sc.matrix(sc.of[go]) if go in sc.of else None
        if m is not None and root:
            m = np.linalg.inv(sc.matrix(root)) @ m
        why = 'no merged mesh' if cm is None else 'nothing to draw' if not any(len(x) for _, x in subs) else 'flattened to zero size' if m is None or abs(np.linalg.det(m[:3, :3])) < 1e-12 else None
        if why:
            rows.append((i, pid, mf, go, key, why))
            continue
        lo, hi = sm.span(subs)
        rows.append((i, pid, mf, go, key, None, (info['firstSubMesh'], info['subMeshCount'], lo, hi), (sm.shape_key(subs, lo), len(subs), hi - lo), sm.uv_hash(cm.attr, lo, hi),
                     cm.attr[sm.POSITION][lo:hi, :3].astype('f4'), m, sf.objects[go].read_typetree()['m_Name']))
    for pid in unread:                       # whether it was batched is not known: what its object draws from stays as it is
        try:
            go = sf.objects[pid].parse_monobehaviour_head().m_GameObject.m_PathID            # the head of any component says where it is
        except Exception:  # noqa: BLE001
            continue
        mf, ptr = filters.get(go, (0, {'m_FileID': 0, 'm_PathID': 0}))
        t = r.b.target(sf, ptr) if ptr['m_PathID'] else None
        if t and t[1] is not None:
            rows.append((i, pid, mf, go, (t[1].name, t[2]), 'not readable'))
    if not keep:
        side.unload(f'level{i}')
    return rows


def own_space(x):
    """(how far rounding can have moved them, the vertices in the object's own space) of a row of scene()."""
    pos, m = x[9].astype('f8'), x[10]
    inv = np.linalg.inv(m)
    return (np.abs(pos).max() + 1) * sm.EPS * float(np.abs(inv[:3, :3]).sum(axis=1).max()), ((pos - m[:3, 3]) @ inv[:3, :3].T).astype('f4')


def agree(a, b):
    """Whether two of them, with the same triangles, are the same mesh."""
    return float(np.abs(a[1] - b[1]).max()) <= sm.LIMIT * (a[0] + b[0])


def originals(r, item):
    """The ordinary meshes of a file that could be the source of a batched part."""
    name, wanted = item
    sf = r.b.side.env.get_cab(name) or r.b.side.file(name)
    out = []
    for pid, o in sf.objects.items():
        if o.type.name != 'Mesh' or (name, pid) in r.same or (tree := broken.tree(o)) is None or tree['m_Name'].startswith('Combined Mesh'):
            continue
        n = len(tree['m_SubMeshes'])
        if n not in wanted or tree['m_VertexData']['m_VertexCount'] < min(wanted[n]):
            continue
        try:
            raw = sm.triangles(tree)
            if not any(len(x) for _, x in raw):
                continue
            lo, hi = sm.span(raw)
            if hi - lo in wanted[n]:
                m = mesh_data(r, sf, tree)
                out.append(((sm.shape_key(m.subs, lo), n, hi - lo), name, pid, m.attr[sm.POSITION][lo:hi, :3].astype('f4')))
        except Exception:  # noqa: BLE001 -- a mesh without readable vertices is no candidate
            continue
    return out


def find(r, scenes):
    """Decide the mesh of every batched renderer. Sets r.batched {(level, object): change} and r.rebuilt [recipe]."""
    decide(r, [x for part in r.map(scene, scenes) for x in part])


def decide(r, rows):
    """The same for these rows of scene()."""
    r.batched, r.rebuilt, r.unmerged = {}, [], set()
    if not rows:
        return
    wanted = collections.defaultdict(set)
    for x in rows:
        if x[5] is None:
            wanted[x[7][1]].add(x[7][2])
    known = collections.defaultdict(list)
    for part in r.map(originals, [(sf.name, wanted) for sf in r.shared]):
        for key, name, pid, pos in part:
            known[key].append((name, pid, pos))
    groups, kept, stats = collections.defaultdict(list), set(), collections.Counter()
    for x in rows:
        level, pid, mf, go, key, why = x[:6]
        if why:
            stats[f'kept merged: {why}'] += 1
            kept.add(key)
            continue
        pos, m = x[9].astype('f8'), x[10]
        best = min(((sm.fit(pos, m, None, p)[1], name, q) for name, q, p in known.get(x[7], ())), default=None, key=lambda b: b[0])
        if best and best[0] <= sm.LIMIT:
            stats['original mesh'] += 1
            r.batched[(level, mf)] = ('mesh', best[1], best[2])
        else:
            noise, local = own_space(x)
            groups[(x[7], x[8])].append((noise, len(r.rebuilt), x, local))
            stats['cut out'] += 1
        r.batched[(level, pid)], r.batched[(level, go)] = ('renderer',), ('object',)
    for items in groups.values():
        reps = []
        for noise, _, x, local in sorted(items, key=lambda v: v[0]):
            for rep in reps:
                if agree((rep['noise'], rep['at']), (noise, local)):
                    break
            else:
                rep = {'at': local, 'noise': noise, 'mesh': x[4], 'part': x[6], 'matrix': x[10], 'name': sm.clean(x[11]), 'index': len(r.rebuilt)}
                reps.append(rep)
                r.rebuilt.append(rep)
            r.batched[(x[0], x[2])] = ('rebuilt', rep['index'])
    r.unmerged = {x[4] for x in rows if x[5] is None} - kept
    for k, n in stats.items():
        r.stats[f'static objects, {k}'] += n
    r.log(f"{len(rows)} static objects in merged meshes: {stats['original mesh']} use the original mesh, {stats['cut out']} share {len(r.rebuilt)} meshes cut out of the merged ones, {len(rows) - stats['original mesh'] - stats['cut out']} kept as they are")


def place(r, File):
    """Files for the meshes that were cut out, once all other files have their place."""
    r.rebuilt_at = []
    for rep in r.rebuilt:
        rep.pop('at')
        rel = r.free(f"Assets/Mesh/Separated/{pf.file_name(rep['name']) or 'Mesh'}.asset")
        f = File(rel, pf.guid_for(rel), 'mesh', 4300000, 'separated')
        f.recipe = rep
        r.files[f.guid] = f
        r.rebuilt_at.append((4300000, f.guid, 2))


def change(r, level, pid, tree):
    """A scene object with its own mesh back."""
    c = r.batched.get((level, pid))
    if c is None:
        return tree
    if c[0] == 'object':
        return {**tree, 'm_StaticEditorFlags': BATCHING_STATIC}
    if c[0] == 'renderer':
        return {**tree, 'm_StaticBatchInfo': {'firstSubMesh': 0, 'subMeshCount': 0}, 'm_StaticBatchRoot': {'m_FileID': 0, 'm_PathID': 0}}
    at = r.rebuilt_at[c[1]] if c[0] == 'rebuilt' else r.at[(c[1], c[2])]
    return {**tree, 'm_Mesh': {'raw': '{fileID: %d, guid: %s, type: %d}' % at}}


def local_mesh(tree, rep):
    """The mesh tree of one part of a merged mesh, in the object's own space."""
    data, (first, count, lo, hi), m = sm.MeshData(None, tree), rep['part'], rep['matrix']
    inv, mirrored = np.linalg.inv(m), np.linalg.det(m[:3, :3]) < 0
    n = hi - lo

    def unit(v):
        size = np.sqrt((v * v).sum(axis=1, keepdims=True))
        return np.where(size > 1e-20, v / np.where(size > 1e-20, size, 1), v)
    attr = {k: np.array(v[lo:hi]) for k, v in data.attr.items()}
    p = (attr[sm.POSITION][:, :3].astype('f8') - m[:3, 3]) @ inv[:3, :3].T
    attr[sm.POSITION][:, :3] = p
    chans = tree['m_VertexData']['m_Channels']
    for k, back in ((sm.NORMAL, m[:3, :3]), (sm.TANGENT, inv[:3, :3].T)):
        if k in attr and chans[k]['format'] in (0, 1):
            attr[k][:, :3] = unit(attr[k][:, :3].astype('f8') @ back)
    out, at = bytearray(), 0
    for s in sorted(data.stride):
        out += bytes((-len(out)) % 16)
        rows = np.zeros((n, data.stride[s]), 'u1')
        for k, v in attr.items():
            c = chans[k]
            if c['stream'] == s:
                b = np.ascontiguousarray(v).view('u1').reshape(n, -1)
                rows[:, c['offset']:c['offset'] + b.shape[1]] = b
        out += rows.tobytes()
    wide = n > 65535
    index, subs, box = bytearray(), [], lambda q: {'m_Center': dict(zip('xyz', map(float, (q.min(0) + q.max(0)) / 2))), 'm_Extent': dict(zip('xyz', map(float, (q.max(0) - q.min(0)) / 2)))}
    for old, (topo, idx) in zip(tree['m_SubMeshes'][first:first + count], data.subs[first:first + count]):
        i = idx - lo
        if mirrored and topo == 0:
            i = i.reshape(-1, 3)[:, [0, 2, 1]].reshape(-1)
        a, b = (int(i.min()), int(i.max()) + 1) if len(i) else (0, 0)
        subs.append({**old, 'firstByte': len(index), 'indexCount': len(i), 'topology': topo, 'baseVertex': 0, 'firstVertex': a, 'vertexCount': b - a, 'localAABB': box(p[a:b]) if b else old['localAABB']})
        index += i.astype('<u4' if wide else '<u2').tobytes()
    vd = {**tree['m_VertexData'], 'm_VertexCount': n, 'm_DataSize': bytes(out)}
    return {**tree, 'm_Name': rep['name'], 'm_SubMeshes': subs, 'm_IndexFormat': int(wide), 'm_IndexBuffer': bytes(index), 'm_VertexData': vd, 'm_LocalAABB': box(p),
            'm_StreamData': {'offset': 0, 'size': 0, 'path': ''}, 'm_BakedConvexCollisionMesh': b'', 'm_BakedTriangleCollisionMesh': b'', 'm_IsReadable': True, 'm_KeepVertices': True, 'm_KeepIndices': True}


def write(r, f):
    name, pid = f.recipe['mesh']
    sf = r.b.side.env.get_cab(name) or r.b.side.file(name)
    if getattr(r, 'open_mesh', (None,))[0] != (name, pid):
        r.open_mesh = ((name, pid), combined(r, sf, pid))
    f.recipe['name'] = pf.file_name(re.sub(r'\.asset$', '', f.rel.rsplit('/', 1)[-1]))
    tree = local_mesh(r.open_mesh[1], f.recipe)
    if len(tree['m_VertexData']['m_DataSize']) >= binary_writer.LIMIT and not r.a.text:
        out = binary_writer.asset(r.version, 43, 4300000, sf.objects[pid]._get_typetree_node(), tree)
    else:
        out = ut.HEADER + ut.document(43, 4300000, r.b.node(sf, pid), tree, r.refs(sf, f.guid))
    r.w.put(f.rel, out, pf.native(f.guid, 4300000))
    r.stats['separated meshes'] += 1
