#!/usr/bin/env python3
"""Editable forms of assets the player only has compiled: animation clips and animator controllers.

Anything not understood raises ValueError, so it lands on the to-do list and is never written wrong.
"""
import hashlib, re, zlib
from collections import defaultdict

from animation_clips import AXES, FIELD, curves
import animation_names
import muscles
import unity_text as ut

SETTINGS = {'m_StartTime': 'm_StartTime', 'm_StopTime': 'm_StopTime', 'm_OrientationOffsetY': 'm_OrientationOffsetY', 'm_Level': 'm_Level',
            'm_CycleOffset': 'm_CycleOffset', 'm_LoopTime': 'm_LoopTime', 'm_LoopBlend': 'm_LoopBlend', 'm_LoopBlendOrientation': 'm_LoopBlendOrientation',
            'm_LoopBlendPositionY': 'm_LoopBlendPositionY', 'm_LoopBlendPositionXZ': 'm_LoopBlendPositionXZ',
            'm_KeepOriginalOrientation': 'm_KeepOriginalOrientation', 'm_KeepOriginalPositionY': 'm_KeepOriginalPositionY',
            'm_KeepOriginalPositionXZ': 'm_KeepOriginalPositionXZ', 'm_HeightFromFeet': 'm_HeightFromFeet', 'm_Mirror': 'm_Mirror'}


def sprite_key(text, tree):
    """Sprite.m_RenderDataKey in the project's form: "<guid>: <file id>"."""
    k = tree['m_RenderDataKey']
    first, second = (k['first'], k['second']) if isinstance(k, dict) else k
    guid = ''.join(f'{w:08x}'[::-1] for w in (first.values() if isinstance(first, dict) else first))
    return re.sub(r'(?m)^  m_RenderDataKey:\n(?:    .*\n)+', f'  m_RenderDataKey:\n    {guid}: {second}\n', text, count=1)


class PathNames:
    """Transform paths behind the CRC32 values clips store, looked up in the hierarchies of the build."""
    def __init__(self):
        self.names, self.hierarchies = {0: ''}, []
        self.properties = {}                      # names of material properties and blend shapes, see animation_names

    def add(self, h):
        self.hierarchies.append(h)
        for o in h.sf.objects.values():
            if o.type.name == 'Avatar':
                for c, p in o.read_typetree()['m_TOS']:
                    self.names.setdefault(c, p)

    def invent(self, crc, stem='unknown_'):
        """A path with exactly this CRC32, for a path no hierarchy has: the build binds the same hash as shipped."""
        chars = b'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789'
        if not hasattr(self, 'tails'):
            self.tails = {}                       # effect of the last three characters on any CRC state
            zero = zlib.crc32(b'\0\0\0')
            for a in chars:
                for b in chars:
                    for c in chars:
                        self.tails[zlib.crc32(bytes((a, b, c))) ^ zero] = bytes((a, b, c))
        head = f'{stem}{crc:08x}_'.encode()
        for a in chars:
            for b in chars:
                for c in chars:
                    start = head + bytes((a, b, c))
                    tail = self.tails.get(zlib.crc32(start + b'\0\0\0') ^ crc)
                    if tail:
                        self.names[crc] = (start + tail).decode()
                        assert zlib.crc32(start + tail) == crc
                        return self.names[crc]
        return None

    def find(self, wanted):
        left = set(wanted) - self.names.keys()
        while left and self.hierarchies:
            h = self.hierarchies.pop(0)
            kids = defaultdict(list)
            for t, f in h.father.items():
                kids[f].append(t)
            stack = [(t, ()) for t in h.t_go if not h.father.get(t) or h.father[t] not in h.t_go]
            while stack:
                t, above = stack.pop()
                name = h.go[h.t_go[t]][0]
                here = tuple((zlib.crc32((('/' if p else '') + name).encode('utf-8', 'surrogateescape'), c), (p + '/' if p else '') + name) for c, p in above)
                for c, p in here:
                    if c in left:
                        self.names[c] = p
                        left.discard(c)
                stack += [(k, here + ((0, ''),)) for k in kids[t]]
        return left

    def find_below_animators(self, wanted, sf):
        """The same for a scene, which can be large: only what hangs below its animated objects is read."""
        left, trees = set(wanted) - self.names.keys(), {}

        def tree(pid):
            if pid not in trees:
                trees[pid] = sf.objects[pid].read_typetree() if pid in sf.objects else None
            return trees[pid]

        def body(go):
            for c in go['m_Component']:
                p = (c['component'] if 'component' in c else c)['m_PathID']
                if p in sf.objects and sf.objects[p].type.name in ('Transform', 'RectTransform'):
                    return p
        for o in [o for o in sf.objects.values() if o.type.name in ('Animator', 'Animation')]:
            if not left:
                break
            go = tree(o.read_typetree()['m_GameObject']['m_PathID'])
            stack = [(k['m_PathID'], '') for k in (tree(body(go)) or {'m_Children': []})['m_Children']] if go else []
            while stack and left:
                t, above = stack.pop()
                t = tree(t)
                go = t and tree(t['m_GameObject']['m_PathID'])
                if not go:
                    continue
                path = above + go['m_Name']
                c = zlib.crc32(path.encode('utf-8', 'surrogateescape'))
                if c in left:
                    self.names[c] = path
                    left.discard(c)
                stack += [(k['m_PathID'], path + '/') for k in t['m_Children']]
        return left


def learn_names(names, words, files, strings, scenes=()):
    """Fills `names` and `words` ({CRC32: animator parameter}) with what the clips of these files need. `scenes` are read one
    by one, and only while paths are missing. Returns (paths, those made up)."""
    import words as search
    paths, params, unnamed = set(), set(), set()
    for sf in files:
        for o in sf.objects.values():
            if o.type.name == 'AnimatorController':
                words.update((k, v) for k, v in o.read_typetree()['m_TOS'])
            elif o.type.name == 'AnimationClip':
                bound = o.read_typetree()['m_ClipBindingConstant']['genericBindings']
                unnamed |= animation_names.wanted(bound)
                for g in bound:
                    paths.add(g['path'])
                    if g['typeID'] == 95 and g['customType'] == 0:
                        params.add(g['attribute'])
    if params - words.keys():
        words.update(search.find(params - words.keys(), strings(), [w for w in words.values() if '.' not in w and ' ' not in w], 2))
    for kind in ('Shader', 'Material', 'Mesh') if unnamed else ():
        for sf in files:
            for o in sf.objects.values():
                if o.type.name == kind and any(w[0] == ('shape' if kind == 'Mesh' else 'material') for w in unnamed):
                    unnamed = animation_names.learn(o.read_typetree(), kind, names.properties, unnamed)
    lost = names.find(paths)
    for sf in scenes if lost else ():
        lost = names.find_below_animators(lost, sf)
        if not lost:
            break
    for c in lost:
        names.invent(c)
    return paths, lost


def scene_files(side):
    """The scenes of a build, one at a time."""
    for p in sorted(side.data.glob('level*')):
        if p.name[5:].isdigit():
            held = side.env.get_cab(p.name) is not None
            try:
                yield side.file(p.name)
            finally:
                if not held:
                    side.unload(p.name)


def script_fields(build, sf, v, cache):
    """{CRC32: name} of the fields the script behind reference `v` serializes."""
    t = build.target(sf, v)
    if t is None or t[1] is None:
        return {}
    s = t[1].objects[t[2]].read_typetree()
    k = (s['m_AssemblyName'], (s['m_Namespace'] + '.' if s['m_Namespace'] else '') + s['m_ClassName'])
    if k not in cache:
        out = cache[k] = {}

        def walk(n, path):
            for c in n.m_Children:
                if c.m_Name == 'Array':
                    for i in range(32):
                        out[zlib.crc32(f'{path}.Array.data[{i}]'.encode())] = f'{path}.Array.data[{i}]'
                    continue
                p = f'{path}.{c.m_Name}' if path else c.m_Name
                out[zlib.crc32(p.encode())] = p
                walk(c, p)
        try:
            walk(build.side.generator.get_nodes_up(*k), '')
        except Exception:  # noqa: BLE001 -- reported as unnamed curves
            pass
    return cache[k]


def key(time, value, a, b, wide):
    third = {x: 0.33333334 for x in wide} if wide else 0.33333334
    return {'time': time, 'value': value, 'inSlope': a, 'outSlope': b, 'tangentMode': 1, 'weightedMode': 0, 'inWeight': third, 'outWeight': third}


def curve(keys, wide=None, order=4):
    return {'m_Curve': [key(*k, wide) for k in keys], 'm_PreInfinity': 2, 'm_PostInfinity': 2, 'm_RotationOrder': order}


def attribute_of(b, fields, names=None):
    """Editor name of the animated property of a binding, or None."""
    a = b['attribute']
    if b['typeID'] == 95 and b['customType'] == 8:
        return muscles.NAMES[a] if a < len(muscles.NAMES) else None
    try:
        return animation_names.name_of(b, names.properties if names else {}, names.invent if names else None)
    except KeyError:
        pass
    known = animation_names.BUILT_IN.get(a)
    if b['typeID'] == 114:
        return (fields(b['script']) if fields else {}).get(a) or known
    if b['typeID'] == 95:
        known = (fields(None) if fields else {}).get(a) or known
        return known or (names.invent(a, 'parameter_') if names else None)      # another name with the same hash binds the same
    return known


def settings(m):
    return {'m_AdditiveReferencePoseClip': {'m_FileID': 0, 'm_PathID': 0}, 'm_AdditiveReferencePoseTime': 0.0, 'm_HasAdditiveReferencePose': bool(m.get('m_ValueArrayReferencePose')),
            **{a: m[b] for a, b in SETTINGS.items() if b in m}}


def reference_pose(tree):
    """The pose an additive clip is measured from, as a clip of its own that holds still; None for other clips."""
    m = tree['m_MuscleClip']
    pose = m.get('m_ValueArrayReferencePose')
    if not pose or tree.get('m_Legacy'):
        return None
    clip = dict(m['m_Clip']['data'])
    clip['m_StreamedClip'] = {**clip['m_StreamedClip'], 'data': [], 'curveCount': 0, 'discreteCurveCount': 0}
    clip['m_DenseClip'] = {**clip['m_DenseClip'], 'm_CurveCount': 0, 'm_FrameCount': 0, 'm_SampleArray': []}
    clip['m_ConstantClip'] = {'data': pose}
    keep = [b for b in tree['m_ClipBindingConstant']['genericBindings'] if not b['isPPtrCurve']]
    if len(keep) < len(tree['m_ClipBindingConstant']['genericBindings']):
        return None
    return {**tree, 'm_Name': tree['m_Name'] + ' reference pose', 'm_Events': [], 'm_MuscleClip': {**m, 'm_Clip': {'data': clip}, 'm_ValueArrayReferencePose': [], 'm_StartTime': 0.0, 'm_StopTime': 0.0}}


def clip_tree(tree, names, warn=None, fields=None):
    """The clip with its curves back in m_PositionCurves and so on, and its settings.

    `fields(script)`: {CRC32: field path} of a script's fields, or of animator parameters for None.
    With `warn`, a curve that cannot be named is reported and left out; without it the clip raises."""
    def fail(why):
        if warn is None:
            raise ValueError(why)
        warn(why)
    if tree.get('m_Legacy'):                             # these keep their curves, packed or not, the way the editor stores them
        return {**{k: v for k, v in tree.items() if k not in ('m_MuscleClip', 'm_MuscleClipSize')}, 'm_AnimationClipSettings': settings(tree['m_MuscleClip']), 'm_EditorCurves': [], 'm_EulerEditorCurves': []}
    got = curves(tree)
    lost = names.find({b['path'] for b, _, _ in got})
    lost = [c for c in lost if not (len(lost) < len(got) and names.invent(c))]
    if lost:
        fail(f'{len(lost)} animated paths not found in any hierarchy')
        got = [g for g in got if g[0]['path'] not in lost]
    mapping = tree['m_ClipBindingConstant']['pptrCurveMapping']
    out = {k: v for k, v in tree.items() if k not in ('m_MuscleClip', 'm_MuscleClipSize')}
    for f in (*FIELD.values(), 'm_FloatCurves', 'm_PPtrCurves'):
        out[f] = []
    group = defaultdict(dict)
    for b, k, keys in got:
        if b['typeID'] == 4:
            group[(b['attribute'], b['path'])][k] = (keys, b)
            continue
        attribute = attribute_of(b, fields, names)
        if not attribute:
            fail(f"animated property {b['typeID']}/{b['customType']}/{b['attribute']} not known")
            continue
        if b['isPPtrCurve']:
            picks = [{'time': t, 'value': mapping[int(v)]} for t, v, _, _ in keys]
            out['m_PPtrCurves'].append({'curve': picks, 'attribute': attribute, 'path': names.names[b['path']], 'classID': b['typeID'], 'script': b['script'], 'flags': 2})
            continue
        out['m_FloatCurves'].append({'curve': curve(keys), 'attribute': attribute, 'path': names.names[b['path']], 'classID': b['typeID'], 'script': b['script'], 'flags': 16 if b.get('isIntCurve') else 0})
    for (attribute, path), axes in group.items():
        wide = AXES[:len(axes)]
        times = sorted({k[0] for keys, _ in axes.values() for k in keys})
        table = [{k[0]: k for k in axes[i][0]} for i in range(len(axes))]
        if any(len(t) != len(times) for t in table):
            if warn is None:
                raise ValueError('axes with different key times')
            from animation_clips import fill
            table = [fill(axes[i][0], times) for i in range(len(axes))]        # the missing keys lie on the curve: adding them changes nothing
        keys = [(t, *({a: table[i][t][n] for i, a in enumerate(wide)} for n in (1, 2, 3))) for t in times]
        order = axes[0][1]['customType'] if attribute == 4 else 4
        out[FIELD[attribute]].append({'curve': curve(keys, wide, order), 'path': names.names[path]})
    out['m_AnimationClipSettings'] = settings(tree['m_MuscleClip'])
    out['m_EditorCurves'], out['m_EulerEditorCurves'] = [], []
    return out


def clip_docs(fid, node, tree, ref, names, warn=None, fields=None):
    """[(file id, text)] of a clip, followed by the pose it is added to when it has one."""
    pose = reference_pose(tree)
    out = [(fid, ut.document(74, fid, node, clip_tree(tree, names, warn, fields), ref))]
    if pose:
        other = fid + 1
        out[0] = (fid, out[0][1].replace('m_AdditiveReferencePoseClip: {fileID: 0}', 'm_AdditiveReferencePoseClip: {fileID: %d}' % other, 1))
        out.append((other, ut.document(74, other, node, clip_tree(pose, names, warn, fields), ref)))
    return out


def looping_placeholders(build, files):
    """{(file name, id)} of the clips a looping state plays. For a clip without keys, such as the ones an override controller
    fills in, a build writes default settings, and whether it loops is left in the state only."""
    out = set()
    for sf in files:
        for o in sf.objects.values():
            if o.type.name != 'AnimatorController':
                continue
            t = o.read_typetree()
            for m in t['m_Controller']['m_StateMachineArray']:
                for st in (x['data'] for x in m['data']['m_StateConstantArray']):
                    nodes = [n['data']['m_ClipID'] for b in st['m_BlendTreeConstantArray'][:1] for n in b['data']['m_NodeArray']]
                    if st.get('m_Loop') and len(nodes) == 1 and nodes[0] < len(t['m_AnimationClips']):
                        x = build.target(sf, t['m_AnimationClips'][nodes[0]])
                        if x and x[1] is not None:
                            out.add((x[1].name, x[2]))
    return out


def with_loop(tree, loops):
    if not loops or tree['m_ClipBindingConstant']['genericBindings'] or tree['m_ClipBindingConstant']['pptrCurveMapping']:
        return tree
    return {**tree, 'm_MuscleClip': {**tree['m_MuscleClip'], 'm_LoopTime': True}}


def controller_docs(tree, guid, ref, names=None, warn=None):
    """[(file id, text)] of a controller, its state machines, states and transitions."""
    import controllers

    def stop(why):
        raise ValueError(why)
    return controllers.docs(tree, guid, ref, names or PathNames(), warn or stop)
