"""Copies of one asset. A build puts an asset into every bundle and level file that uses it; the project gets it once.

Two copies are the same asset when type, name, content and everything they point at agree. Assets point at each other in
circles (ammunition -> its prefab -> the ammunition), so all copies of a name start as equal and are told apart until
nothing changes any more. At the end every reference of every joined copy is checked against the asset it became.

What a build leaves out does not count as a difference: a shader has only the variants that a bundle needs, a mesh only
the vertex data that its materials use. The fullest mesh is kept, and a shader is rebuilt from the variants of all copies."""
import collections, hashlib

import broken, raw_files
from merge_assets import inline
from pairing import settle

TYPES = ('Texture2D', 'Cubemap', 'Texture2DArray', 'Texture3D', 'Mesh', 'PhysicMaterial', 'AudioClip', 'Font', 'TextAsset', 'Shader', 'ComputeShader', 'Avatar', 'AnimationClip', 'Sprite',
         'Material', 'TerrainLayer', 'MonoBehaviour', 'AnimatorController', 'AnimatorOverrideController', 'AvatarMask',
         'RenderTexture', 'CustomRenderTexture', 'Flare', 'VideoClip', 'SpriteAtlas', 'TerrainData', 'ShaderVariantCollection', 'LightingSettings', 'BillboardAsset')
ANY_SIZE = {'Mesh', 'Texture2D', 'Texture2DArray', 'Texture3D', 'Cubemap', 'CubemapArray', 'AudioClip', 'VideoClip', 'Shader'}     # their size counts the name of a data file, or variants
PER_BUILD = {'platforms', 'offsets', 'compressedLengths', 'decompressedLengths', 'compressedBlob', 'stageCounts', 'm_KeywordNames', 'm_KeywordFlags', 'm_EditorDataHash', 'm_Platforms',
             'm_NameIndices', 'm_ProgramMask', 'm_LocalKeywordMask', 'm_GlobalKeywordMask', 'm_SerializedKeywordStateMask', 'm_HasInstancingVariant', 'm_HasProceduralInstancingVariant',
             'progVertex', 'progFragment', 'progGeometry', 'progHull', 'progDomain', 'progRayTracing', 'gpuProgramID'}
digest = lambda v: hashlib.blake2b(v, digest_size=16).digest()


def frame(v):
    """A shader without what depends on the variants of a build."""
    if isinstance(v, dict):
        return {k: frame(x) for k, x in v.items() if k not in PER_BUILD and not (k == 'm_Dependencies' and x and 'from' not in x[0])}
    return [frame(x) for x in v] if isinstance(v, (list, tuple)) else v


def facts(r, k):
    """(hash of the content, what it points at in order, vertex channels of a mesh)"""
    sf = r.b.side.file(k[0])
    obj = sf.objects[k[1]]
    t, shape = obj.type.name, None
    if t in ('Shader', 'ComputeShader'):
        tree = frame(obj.read_typetree()) if t == 'Shader' else {}
        if 'm_ParsedForm' not in tree:
            return digest(bytes(obj.get_raw_data())), [], None
    else:
        tree = r.b.tree(sf, k[1])
        if t == 'Mesh':
            try:
                from static_meshes import MeshData
                m = MeshData(sf, tree)
                shape = {i: (c['format'], c['dimension'], digest(m.attr[i].tobytes())) for i, c in enumerate(tree['m_VertexData']['m_Channels']) if i in m.attr}
                tree = {**tree, 'm_VertexData': tree['m_VertexData']['m_VertexCount'], 'm_StreamData': None, 'm_BakedConvexCollisionMesh': None, 'm_BakedTriangleCollisionMesh': None}
            except Exception:  # noqa: BLE001 -- no numpy, or a vertex format without a reader: only complete copies are joined
                shape = None
        if shape is None:
            tree = inline(r.b, sf, t, tree)
        if t == 'Font' and raw_files.font_ext(r.b, sf, k[1]) != '.fontsettings':       # Unity makes the rest anew from the font file
            tree = {n: tree.get(n) for n in ('m_Name', 'm_FontData', 'm_FontSize', 'm_FontNames', 'm_FontRenderingMode', 'm_ConvertCase', 'm_FallbackFonts')}
        if tree.get('m_TOS'):                                                    # names by hash, in no particular order
            tree = {**tree, 'm_TOS': sorted(tree['m_TOS'], key=repr)}
        if t in ('AudioClip', 'VideoClip'):
            tree = {**tree, 'm_Resource': None, 'data': digest(raw_files.resource(r.b, sf, tree))}
    points = []

    def key(v):
        x = r.b.target(sf, v)
        if x is None:
            return None
        if x[1] is None:
            return x[0], x[2]
        o = x[1].objects.get(x[2])
        if o is not None and o.type.name == 'MonoScript':                       # every bundle has its own records of the scripts
            s = o.read_typetree()
            return 'script', s['m_AssemblyName'].removesuffix('.dll'), s['m_Namespace'], s['m_ClassName']
        points.append((x[1].name, x[2]))
        return '->'
    return digest(repr(settle(tree, key)).encode('utf-8', 'surrogateescape')), points, shape


def some(r, keys):
    out = []
    for k in keys:
        try:
            out.append((k, facts(r, k)))
        except Exception:  # noqa: BLE001 -- not readable: keeps a file of its own and is reported when written
            pass
    return out


def candidates(r):
    """Assets and prefabs whose name is there more than once: ({type and name: [asset]}, {name and size: [objects of a prefab]})"""
    groups, trees = collections.defaultdict(list), collections.defaultdict(list)
    for sf in r.shared:
        h = r.h[sf.name]
        for p in h.rest:
            o = sf.objects[p]
            if o.type.name in TYPES:
                i = r.b.ident(sf, p)
                if o.type.name == 'AnimatorController':                          # its state machine behaviours are parts of it, without a name of their own
                    own = [v['m_PathID'] for v in broken.tree(o, {}).get('m_StateMachineBehaviours', ()) if not v['m_FileID'] and v['m_PathID'] in sf.objects]
                    trees[(i[1], -1 - len(own))].append([(sf.name, q) for q in [p] + own])
                elif i[1]:
                    groups[(i, 0 if o.type.name in ANY_SIZE and not i[1].startswith('Combined Mesh (') else o.byte_size)].append((sf.name, p))
        for g in h.roots:
            parts = h.walk(g)
            trees[(h.go[g][0], len(parts))].append([(sf.name, p) for p in parts])
    return {k: v for k, v in groups.items() if len(v) > 1}, {k: v for k, v in trees.items() if len(v) > 1}


def join(r):
    groups, trees = candidates(r)
    todo = [k for v in groups.values() for k in v] + [k for v in trees.values() for t in v for k in t]
    size = 200
    known = {k: f for part in r.map(some, [todo[i:i + size] for i in range(0, len(todo), size)]) for k, f in part}
    kind = {k: n for n, (i, v) in enumerate(groups.items()) for k in v}
    kind |= {k: -1 - n for n, (i, v) in enumerate(trees.items()) for t in v for k in t}
    cls, before = {k: digest(repr((kind[k], f[0])).encode()) for k, f in known.items()}, 0
    while len(set(cls.values())) != before:
        before = len(set(cls.values()))
        cls = {k: digest(cls[k] + repr([cls.get(p, p) for p in f[1]]).encode()) for k, f in known.items()}

    rank = lambda k: (k not in r.catalog_file, k not in r.given)
    apart = lambda a, b: a in r.given and b in r.given and r.stem(a).lower() != r.stem(b).lower()         # two files of the project, whatever they hold
    joined = {}                                                                                           # first object of a copy -> [(object, object of the asset)]
    for copies in groups.values():
        mains = collections.defaultdict(list)
        for k in sorted((k for k in copies if k in cls), key=lambda k: (-len(known[k][2] or ()), rank(k))):
            for m in mains[cls[k]]:
                if not apart(k, m) and (known[k][2] or {}).items() <= (known[m][2] or {}).items():
                    joined[k] = [(k, m)]
                    break
            else:
                mains[cls[k]].append(k)
    for copies in trees.values():
        mains = collections.defaultdict(list)
        for t in sorted((t for t in copies if all(k in cls for k in t)), key=lambda t: rank(t[0])):
            for m in mains[tuple(cls[k] for k in t)]:
                if not apart(t[0], m[0]):
                    joined[t[0]] = list(zip(t, m))
                    break
            else:
                mains[tuple(cls[k] for k in t)].append(t)
    while True:                                                                                           # exact now: both must point at the same assets
        same = {k: m for pairs in joined.values() for k, m in pairs}
        wrong = [first for first, pairs in joined.items()
                 if any([same.get(p, p) for p in known[k][1]] != [same.get(p, p) for p in known[m][1]] for k, m in pairs)]
        if not wrong:
            break
        for first in wrong:
            del joined[first]
    r.same = same
    for k, pairs in joined.items():
        m, t = pairs[0][1], r.b.side.file(k[0]).objects[k[1]].type.name
        r.stats[f'copies joined: {"prefab" if t == "GameObject" else t}'] += 1
        if t == 'Shader':
            r.variants[m].append(k)
        if k in r.given and m not in r.given:
            r.given[m] = r.given[k]
            if k in r.bare:
                r.bare.add(m)
        if k in r.catalog_file:
            r.catalog_file.setdefault(m, r.catalog_file[k])
    paths = collections.defaultdict(set)
    for k in r.given:
        o = r.b.side.file(k[0]).objects.get(k[1])
        if o is not None and k not in same:
            paths[(r.stem(k).lower(), o.type.name)].add(k[0])
    for (p, t), files in paths.items():
        if len(files) > 1:
            r.notes['one path, different assets in the game'].append(f'{p} ({t})')
    r.log(f'{len(joined)} copies of assets joined')
