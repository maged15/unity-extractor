#!/usr/bin/env python3
"""Editable forms of assets the player only has compiled: animation clips and animator controllers.

Anything not understood raises ValueError, so it lands on the to-do list and is never written wrong.
"""
import hashlib, re, zlib
from collections import defaultdict

from animation_clips import AXES, FIELD, curves
import muscles
import unity_text as ut

PROPERTIES = {zlib.crc32(n.encode()): n for n in ('m_IsActive', 'm_Enabled', 'm_Intensity', 'm_Range', 'm_SpotAngle', 'field of view', 'm_Volume',
                                                  'm_Color.r', 'm_Color.g', 'm_Color.b', 'm_Color.a', 'm_Alpha', 'm_Mass', 'm_IsKinematic', 'near clip plane', 'far clip plane', 'orthographic size',
                                                  'm_Pitch', 'm_Sprite', 'm_FlipX', 'm_FlipY', 'm_Size.x', 'm_Size.y', 'm_Interactable', 'm_BlocksRaycasts',
                                                  *(f'{v}.{a}' for v in ('m_AnchoredPosition', 'm_SizeDelta', 'm_AnchorMin', 'm_AnchorMax', 'm_Pivot') for a in 'xy'),
                                                  *(f'{v}.{a}' for v in ('m_LocalPosition', 'm_LocalScale', 'localEulerAnglesRaw') for a in 'xyz'))}
CLASS = {1: 'GameObject', 4: 'Transform', 20: 'Camera', 23: 'MeshRenderer', 54: 'Rigidbody', 82: 'AudioSource', 95: 'Animator', 108: 'Light', 111: 'Animation', 114: 'MonoBehaviour', 137: 'SkinnedMeshRenderer', 212: 'SpriteRenderer', 224: 'RectTransform', 225: 'CanvasGroup'}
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


def key(time, value, a, b, wide):
    third = {x: 0.33333334 for x in wide} if wide else 0.33333334
    return {'time': time, 'value': value, 'inSlope': a, 'outSlope': b, 'tangentMode': 1, 'weightedMode': 0, 'inWeight': third, 'outWeight': third}


def curve(keys, wide=None, order=4):
    return {'m_Curve': [key(*k, wide) for k in keys], 'm_PreInfinity': 2, 'm_PostInfinity': 2, 'm_RotationOrder': order}


CONSTRAINTS = {1773428102: 'ParentConstraint'}


def attribute_of(b, fields, names=None):
    """Editor name of the animated property of a binding, or None."""
    if b['typeID'] == 95 and b['customType'] == 8:
        return muscles.NAMES[b['attribute']] if b['attribute'] < len(muscles.NAMES) else None
    if b['typeID'] == 114:
        return fields(b['script']).get(b['attribute']) if fields else None
    if b['typeID'] == 95:
        known = (fields(None) if fields else {}).get(b['attribute'])
        return known or (names.invent(b['attribute'], 'parameter_') if names else None)      # another name with the same hash binds the same
    if b['typeID'] in CONSTRAINTS and b['attribute'] & 15 == 15:
        return f"m_Sources.Array.data[{b['attribute'] >> 4}].weight"
    return PROPERTIES.get(b['attribute']) if b['typeID'] in CLASS else None


def clip_tree(tree, names, warn=None, fields=None):
    """The clip with its curves back in m_PositionCurves and so on, and its settings.

    `fields(script)`: {CRC32: field path} of a script's fields, or of animator parameters for None.
    With `warn`, a curve that cannot be named is reported and left out; without it the clip raises."""
    def fail(why):
        if warn is None:
            raise ValueError(why)
        warn(why)
    got = curves(tree, strict=warn is None)
    lost = names.find({b['path'] for b, _, _ in got})
    lost = [c for c in lost if not (len(lost) < len(got) and names.invent(c))]
    if lost:
        fail(f'{len(lost)} animated paths not found in any hierarchy')
        got = [g for g in got if g[0]['path'] not in lost]
    mapping = tree['m_ClipBindingConstant']['pptrCurveMapping']
    if mapping and warn is None:
        raise ValueError('object reference curves')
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
    m = tree['m_MuscleClip']
    out['m_AnimationClipSettings'] = {'m_AdditiveReferencePoseClip': {'m_FileID': 0, 'm_PathID': 0}, 'm_AdditiveReferencePoseTime': 0.0, 'm_HasAdditiveReferencePose': False,
                                      **{a: m[b] for a, b in SETTINGS.items() if b in m}}
    out['m_EditorCurves'], out['m_EulerEditorCurves'] = [], []
    return out


def controller_docs(tree, guid, ref, names=None, warn=None):
    """[(file id, text)] of a controller, its state machines, states and transitions."""
    import controllers

    def stop(why):
        raise ValueError(why)
    return controllers.docs(tree, guid, ref, names or PathNames(), warn or stop)
