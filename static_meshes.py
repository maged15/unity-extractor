#!/usr/bin/env python3
"""Undo static batching: give every static-batched renderer its own mesh back.

At build time Unity bakes static objects into "Combined Mesh" assets in world space. For each
renderer this cuts its part out, moves it back into the object's own space and then
  1. uses the original mesh when the game still ships it (exact data, original name), else
  2. shares one rebuilt mesh between all renderers, in any scene, whose geometry agrees, taken from
     the instance nearest the world origin, where baking lost the least float precision.
Every result is checked by baking it again and comparing with the combined mesh.

Usage: static_meshes.py index <game> <out dir> <part>/<parts>
       static_meshes.py split <game> <out dir> <level>...
       static_meshes.py merge <out dir>
"""
import collections, hashlib, json, os, pickle, re, sys, time
from pathlib import Path

try:
    import numpy as np
except ImportError:          # tools/pyenv has none: GHPC_NUMPY names a site-packages folder of the same Python version
    sys.path.append(os.environ['GHPC_NUMPY'])
    import numpy as np

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'scripts'), str(Path(__file__).resolve().parent)]
import compare_player_data as cpd  # noqa: E402
from UnityPy.helpers.ResourceReader import get_resource_data  # noqa: E402

FORMATS = {0: ('f4', 4), 1: ('f2', 2), 2: ('u1', 1), 3: ('i1', 1), 4: ('u2', 2), 5: ('i2', 2), 6: ('u1', 1), 7: ('i1', 1),
           8: ('u2', 2), 9: ('i2', 2), 10: ('u4', 4), 11: ('i4', 4)}
POSITION, NORMAL, TANGENT = 0, 1, 2
EPS = 2.0 ** -23
DATA_DIR = None
LIMIT = 4            # match score; synthetic true matches stay below 0.5, a point moved 2 cm at 6 km scores 11


def stream(sf, sd):
    """Exactly the bytes a mesh points at; UnityPy would load the whole (multi-gigabyte) resource file."""
    if DATA_DIR and not sd['path'].startswith('archive:'):
        with open(DATA_DIR / Path(sd['path']).name, 'rb') as f:
            f.seek(sd['offset'])
            return f.read(sd['size'])
    return bytes(get_resource_data(sd['path'], sf, sd['offset'], sd['size']))


def triangles(tree):
    """[(topology, vertex numbers)] of every submesh."""
    width = 4 if tree['m_IndexFormat'] else 2
    raw = np.frombuffer(bytes(tree['m_IndexBuffer']), f'<u{width}').astype('i8')
    return [(s['topology'], raw[s['firstByte'] // width:s['firstByte'] // width + s['indexCount']] + s['baseVertex']) for s in tree['m_SubMeshes']]


class MeshData:
    """Vertex channels (attribute -> array) and per-submesh triangles of a shipped mesh."""

    def __init__(self, sf, tree):
        self.name = tree['m_Name']
        vd = tree['m_VertexData']
        self.count = vd['m_VertexCount']
        data = bytes(vd['m_DataSize'])
        sd = tree.get('m_StreamData') or {}
        if sd.get('path'):
            data = stream(sf, sd)
        chans = [c for c in enumerate(vd['m_Channels']) if c[1]['dimension'] & 0xF]
        stride = collections.Counter()
        for _, c in chans:
            stride[c['stream']] = max(stride[c['stream']], c['offset'] + FORMATS[c['format']][1] * (c['dimension'] & 0xF))
        self.stride, start, at = {}, {}, 0
        for s in sorted(stride):
            self.stride[s] = (stride[s] + 3) & ~3
            start[s] = at
            at += self.stride[s] * self.count
            at = (at + 15) & ~15
        self.attr = {}
        buf = np.frombuffer(data, 'u1')
        for i, c in chans:
            f, size = FORMATS[c['format']]
            dim, s = c['dimension'] & 0xF, c['stream']
            rows = buf[start[s]:start[s] + self.stride[s] * self.count].reshape(self.count, self.stride[s])
            self.attr[i] = np.ascontiguousarray(rows[:, c['offset']:c['offset'] + size * dim]).view('<' + f).reshape(self.count, dim)
        self.subs = triangles(tree)

    @property
    def usable(self):
        return self.count and POSITION in self.attr and any(len(i) for _, i in self.subs)


def shape_key(subs, lo):
    """Hash of the triangle list that ignores winding (baking flips it for mirrored objects)."""
    h = hashlib.blake2b(digest_size=12)
    for topo, idx in subs:
        i = idx - lo
        if topo == 0 and len(i) % 3 == 0:
            i = np.sort(i.reshape(-1, 3), axis=1)
        h.update(bytes([topo & 255]) + np.ascontiguousarray(i, '<i4').tobytes() + b'|')
    return h.digest()


def span(subs):
    used = [i for _, i in subs if len(i)]
    return min(int(i.min()) for i in used), max(int(i.max()) for i in used) + 1


def quat(q):
    x, y, z, w = q['x'], q['y'], q['z'], q['w']
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


class Scene:
    def __init__(self, sf):
        self.sf, self.local, self.world = sf, {}, {}
        self.comps, self.names = {}, {}
        for pid, o in sf.objects.items():
            t = o.type.name
            if t in ('Transform', 'RectTransform'):
                v = o.read_typetree()
                m = np.eye(4)
                m[:3, :3] = quat(v['m_LocalRotation']) * [v['m_LocalScale'][k] for k in 'xyz']
                m[:3, 3] = [v['m_LocalPosition'][k] for k in 'xyz']
                self.local[pid] = (m, v['m_Father']['m_PathID'], v['m_GameObject']['m_PathID'])
        self.of = {g: t for t, (_, _, g) in self.local.items()}

    def matrix(self, t):
        chain = []
        while t and t not in self.world:
            chain.append(t)
            t = self.local[t][1]
        m = self.world[t] if t else np.eye(4)
        for x in reversed(chain):
            m = m @ self.local[x][0]
            self.world[x] = m
        return m


def resolve(side, sf, p):
    if not p['m_PathID']:
        return None, 0
    return side.external(sf, p['m_FileID'])[1], p['m_PathID']


def uv_hash(attr, a, b):
    h = hashlib.blake2b(digest_size=8)
    for k in sorted(attr):
        if k > TANGENT:
            h.update(bytes([k]) + np.ascontiguousarray(attr[k][a:b]).astype('<f4').tobytes())
    return h.digest()


def index(game, out, part, parts):
    """Shape keys of every ordinary mesh in the game."""
    side, found, bad = cpd.Side(game), [], 0
    files = sorted(p.name for p in cpd.data_dir(game).iterdir()
                   if re.fullmatch(r'(sharedassets\d+|resources|level\d+)(\.assets)?', p.name))
    files.sort(key=lambda n: -(cpd.data_dir(game) / n).stat().st_size)
    for f in files[part::parts]:
        sf = side.file(f)
        for pid, o in sf.objects.items():
            if o.type.name != 'Mesh' or (o.peek_name() or '').startswith('Combined Mesh'):
                continue
            try:
                m = MeshData(sf, o.read_typetree())
                if m.usable:
                    lo, hi = span(m.subs)
                    found.append((shape_key(m.subs, lo), len(m.subs), f, pid, m.name, lo, hi, m.attr[POSITION][lo:hi, :3].astype('f4'), m.count))
            except Exception as e:
                bad += 1
                print('unreadable mesh', f, pid, repr(e)[:120], flush=True)
        side.unload(f)
    pickle.dump(found, open(out / f'index-{part}.pkl', 'wb'))
    print(f'index {part}/{parts}: {len(found)} meshes, {bad} unreadable', flush=True)


def fit(world_pos, m, inv, local):
    """Largest distance, in units of what float baking can lose there, between baked and shipped."""
    baked = local.astype('f8') @ m[:3, :3].T + m[:3, 3]
    err = float(np.abs(baked - world_pos).max())
    scale = float(np.abs(world_pos).max()) + float(np.abs(m[:3, 3]).max()) + 1.0
    return err, err / (scale * EPS)


def split(game, out, levels):
    originals = collections.defaultdict(list)
    for p in sorted(out.glob('index-*.pkl')):
        for rec in pickle.load(open(p, 'rb')):
            originals[(rec[0], rec[1])].append(rec[2:])
    side = cpd.Side(game)
    for lv in levels:
        t0 = time.time()
        sf = side.file(f'level{lv}')
        sc, cache, rows, stats, worst = Scene(sf), {}, [], collections.Counter(), 0.0
        mf = {}
        for o in sf.objects.values():
            if o.type.name == 'MeshFilter':
                v = o.read_typetree()
                mf[v['m_GameObject']['m_PathID']] = v['m_Mesh']
        for pid, o in sf.objects.items():
            if o.type.name != 'MeshRenderer':
                continue
            v = o.read_typetree()
            info = v['m_StaticBatchInfo']
            if not info['subMeshCount']:
                continue
            stats['batched'] += 1
            go = v['m_GameObject']['m_PathID']
            tsf, tpid = resolve(side, sf, mf.get(go, {'m_PathID': 0}))
            if tsf is None or tpid not in tsf.objects:
                stats['no mesh'] += 1
                continue
            key = (tsf.name, tpid)
            if key not in cache:
                tree = tsf.objects[tpid].read_typetree()
                cache[key] = MeshData(tsf, tree) if tree['m_Name'].startswith('Combined Mesh') else None
            cm = cache[key]
            if cm is None:
                stats['mesh is not merged'] += 1
                continue
            subs = cm.subs[info['firstSubMesh']:info['firstSubMesh'] + info['subMeshCount']]
            if not subs or not any(len(i) for _, i in subs):
                stats['empty'] += 1
                continue
            lo, hi = span(subs)
            root = v['m_StaticBatchRoot']['m_PathID']
            m = sc.matrix(sc.of[go])
            if root:
                m = np.linalg.inv(sc.matrix(root)) @ m
            if abs(np.linalg.det(m[:3, :3])) < 1e-12:
                stats['flattened to zero size'] += 1
                continue
            inv = np.linalg.inv(m)
            pos = cm.attr[POSITION][lo:hi, :3].astype('f8')
            name = sf.objects[go].read_typetree()['m_Name']
            sk = shape_key(subs, lo)
            best = None
            for f, opid, oname, a, b, opos, cnt in originals.get((sk, len(subs)), ()):
                if len(opos) == len(pos):
                    err, rel = fit(pos, m, inv, opos)
                    if best is None or rel < best[1]:
                        best = (err, rel, f, opid, oname)
            if best and best[1] <= LIMIT:
                stats['original mesh found'] += 1
                worst = max(worst, best[0])
                rows.append((pid, go, name, 'original', best[2], best[3], best[4], best[0]))
                continue
            stats['rebuilt'] += 1
            local = (pos - m[:3, 3]) @ inv[:3, :3].T
            noise = (np.abs(pos).max() + 1) * EPS * float(np.abs(inv[:3, :3]).sum(axis=1).max())
            rows.append((pid, go, name, 'rebuilt', key, (info['firstSubMesh'], info['subMeshCount'], lo, hi),
                         (sk, len(subs), uv_hash(cm.attr, lo, hi)), local.astype('f4'), noise, m, best and best[1]))
        pickle.dump(rows, open(out / f'level{lv}.pkl', 'wb'))
        print(json.dumps({'level': lv, **stats, 'worst original error m': round(worst, 6), 's': round(time.time() - t0)}), flush=True)
        side.unload(f'level{lv}')


def clean(name):
    """GameObject name without the copy suffixes Unity and level designers add."""
    n = re.sub(r'(\s*\(\d+\)|\s*\(Clone\)|[ _]?(col|collider))+$', '', name, flags=re.I).strip()
    return re.sub(r'[\\/:*?"<>|]', '_', n) or 'Mesh'


def merge(out):
    """One rebuilt mesh per distinct geometry over all scenes."""
    groups, total, orig = collections.defaultdict(list), 0, 0
    for p in sorted(out.glob('level*.pkl')):
        for r in pickle.load(open(p, 'rb')):
            total += 1
            if r[3] == 'original':
                orig += 1
            else:
                groups[r[6]].append((r[8], p.stem, r))
    final, worst, shared = [], 0.0, 0
    for key, items in groups.items():
        items.sort(key=lambda x: x[0])
        reps = []
        for noise, lv, r in items:
            for rep in reps:
                d = float(np.abs(rep['pos'] - r[7]).max())
                if d <= LIMIT * (noise + rep['noise']):
                    rep['users'].append((lv, r[0]))
                    break
            else:
                reps.append({'pos': r[7], 'noise': noise, 'from': (lv, r[4], r[5], r[9]), 'name': r[2], 'users': [(lv, r[0])]})
        final += reps
    names = collections.Counter()
    for f in final:
        n = clean(f['name'])
        names[n] += 1
        f['asset'] = n if names[n] == 1 else f'{n}_{names[n] - 1}'
        worst = max(worst, f['noise'])
        shared += len(f['users']) > 1
    pickle.dump(final, open(out / 'rebuilt.pkl', 'wb'))
    print(f'{total} static renderers: {orig} use the original shipped mesh, {total - orig} use {len(final)} rebuilt meshes '
          f'({shared} shared by several renderers); largest rounding left by baking {worst * 1000:.3f} mm')


if __name__ == '__main__':
    mode = sys.argv[1]
    DATA_DIR = cpd.data_dir(Path(sys.argv[2])) if mode != 'merge' else None
    if mode == 'merge':
        merge(Path(sys.argv[2]))
    else:
        out = Path(sys.argv[3])
        out.mkdir(parents=True, exist_ok=True)
        if mode == 'index':
            a, b = map(int, sys.argv[4].split('/'))
            index(Path(sys.argv[2]), out, a, b)
        else:
            split(Path(sys.argv[2]), out, sys.argv[4:])
