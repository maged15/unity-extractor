#!/usr/bin/env python3
"""Editable forms of assets the player only has compiled: animation clips and animator controllers.

Anything not understood raises ValueError, so it lands on the to-do list and is never written wrong.
"""
import hashlib, re, zlib
from collections import defaultdict

from animation_clips import AXES, FIELD, curves
import unity_text as ut

PROPERTIES = {zlib.crc32(n.encode()): n for n in ('m_IsActive', 'm_Enabled', 'm_Intensity', 'm_Range', 'm_SpotAngle', 'field of view', 'm_Volume',
                                                  'm_Color.r', 'm_Color.g', 'm_Color.b', 'm_Color.a', 'm_Alpha', 'm_Mass', 'm_IsKinematic')}
CLASS = {1: 'GameObject', 4: 'Transform', 20: 'Camera', 23: 'MeshRenderer', 54: 'Rigidbody', 82: 'AudioSource', 95: 'Animator', 108: 'Light', 111: 'Animation', 225: 'CanvasGroup'}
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


def clip_tree(tree, names):
    """The clip with its curves back in m_PositionCurves and so on, and its settings."""
    got = curves(tree)
    lost = names.find({b['path'] for b, _, _ in got})
    lost = [c for c in lost if not (len(lost) < len(got) and names.invent(c))]
    if lost:
        raise ValueError(f'{len(lost)} animated paths not found in any hierarchy')
    if tree['m_ClipBindingConstant']['pptrCurveMapping']:
        raise ValueError('object reference curves')
    out = {k: v for k, v in tree.items() if k not in ('m_MuscleClip', 'm_MuscleClipSize')}
    for f in (*FIELD.values(), 'm_FloatCurves'):
        out[f] = []
    group = defaultdict(dict)
    for b, k, keys in got:
        if b['typeID'] == 4:
            group[(b['attribute'], b['path'])][k] = (keys, b)
            continue
        attribute, cls = PROPERTIES.get(b['attribute']), CLASS.get(b['typeID'])
        if not attribute or not cls or b['script']['m_PathID']:
            raise ValueError(f"animated property {b['typeID']}/{b['attribute']} not known")
        out['m_FloatCurves'].append({'curve': curve(keys), 'attribute': attribute, 'path': names.names[b['path']], 'classID': b['typeID'], 'script': b['script'], 'flags': 0})
    for (attribute, path), axes in group.items():
        wide = AXES[:len(axes)]
        times = sorted({k[0] for keys, _ in axes.values() for k in keys})
        table = [{k[0]: k for k in axes[i][0]} for i in range(len(axes))]
        if any(len(t) != len(times) for t in table):
            raise ValueError('axes with different key times')
        keys = [(t, *({a: table[i][t][n] for i, a in enumerate(wide)} for n in (1, 2, 3))) for t in times]
        order = axes[0][1]['customType'] if attribute == 4 else 4
        out[FIELD[attribute]].append({'curve': curve(keys, wide, order), 'path': names.names[path]})
    m = tree['m_MuscleClip']
    out['m_AnimationClipSettings'] = {'m_AdditiveReferencePoseClip': {'m_FileID': 0, 'm_PathID': 0}, 'm_AdditiveReferencePoseTime': 0.0, 'm_HasAdditiveReferencePose': False,
                                      **{a: m[b] for a, b in SETTINGS.items() if b in m}}
    out['m_EditorCurves'], out['m_EulerEditorCurves'] = [], []
    return out


BASE = '  m_ObjectHideFlags: %d\n  m_CorrespondingSourceObject: {fileID: 0}\n  m_PrefabInstance: {fileID: 0}\n  m_PrefabAsset: {fileID: 0}\n'
FULL_BODY = (0xffffffff, 0xffffffff, 0x7ffff)


def controller_docs(tree, guid, ref):
    """[(file id, text)] of a controller, its state machines, states and transitions."""
    c, tos = tree['m_Controller'], dict(tree['m_TOS'])
    fid = lambda kind, *at: int.from_bytes(hashlib.md5(f'{guid}/{kind}/{at}'.encode()).digest()[:8], 'little') >> 2 | 1 << 40
    num, q = lambda v: ut.number('float', v), ut.text
    name = lambda i: q(tos[i]) if i else ''
    line = lambda key, v: f'{key}: {v}'.rstrip() + '\n'
    if tree.get('m_StateMachineBehaviours'):
        raise ValueError('state machine behaviours')
    d = c['m_DefaultValues']['data']
    head = line('  m_Name', q(tree['m_Name']))
    params = ''
    for v in c['m_Values']['data']['m_ValueArray']:
        t, i = v['m_Type'], v['m_Index']
        params += line('  - m_Name', name(v['m_ID'])) + f"    m_Type: {t}\n    m_DefaultFloat: {num(d['m_FloatValues'][i]) if t == 1 else 0}\n    m_DefaultInt: {d['m_IntValues'][i] if t == 3 else 0}\n" \
            f"    m_DefaultBool: {int(d['m_BoolValues'][i]) if t in (4, 9) else 0}\n    m_Controller: {{fileID: 9100000}}\n"
    layers, rest = '', []
    for n, l in enumerate(x['data'] for x in c['m_LayerArray']):
        body = tuple(l['m_BodyMask'][w] for w in ('word0', 'word1', 'word2'))
        if body != FULL_BODY or l['m_SkeletonMask']['data']['m_Data']:
            raise ValueError('layer with an avatar mask')
        if l['m_StateMachineSynchronizedLayerIndex']:
            raise ValueError('synchronised layer')
        machine = l['m_StateMachineIndex']
        layers += '  - serializedVersion: 5\n' + line('    m_Name', name(l['m_Binding'])) + f"    m_StateMachine: {{fileID: {fid('machine', machine)}}}\n    m_Mask: {{fileID: 0}}\n    m_Motions: []\n    m_Behaviours: []\n" \
            f"    m_BlendingMode: {l['(int&)m_LayerBlendingMode']}\n    m_SyncedLayerIndex: -1\n    m_DefaultWeight: {num(l['m_DefaultWeight'])}\n    m_IKPass: {int(l['m_IKPass'])}\n" \
            f"    m_SyncedLayerAffectsTiming: {int(l['m_SyncedLayerAffectsTiming'])}\n    m_Controller: {{fileID: 9100000}}\n"
        rest += state_machine(tree, c['m_StateMachineArray'][machine]['data'], machine, name(l['m_Binding']), fid, num, name, line, ref)
    top = f'--- !u!91 &9100000\nAnimatorController:\n  serializedVersion: 5\n' + BASE % 0 + head + ('  m_AnimatorParameters:\n' + params if params else '  m_AnimatorParameters: []\n') + '  m_AnimatorLayers:\n' + layers
    return [(9100000, top)] + rest


def state_machine(tree, s, n, title, fid, num, name, line, ref):
    states = [x['data'] for x in s['m_StateConstantArray']]
    out = []

    def transition(t, at):
        dst = t['m_DestinationState']
        if dst >= 30000:
            raise ValueError('transition to a sub state machine or exit')
        cond = ''.join(f"  - m_ConditionMode: {k['data']['m_ConditionMode']}\n" + line('    m_ConditionEvent', name(k['data']['m_EventID'])) + f"    m_EventTreshold: {num(k['data']['m_EventThreshold'])}\n"
                       for k in t['m_ConditionConstantArray'])
        me = fid('transition', n, *at)
        out.append((me, f'--- !u!1101 &{me}\nAnimatorStateTransition:\n  serializedVersion: 3\n' + BASE % 1 + line('  m_Name', name(t['m_UserID'])) + ('  m_Conditions:\n' + cond if cond else '  m_Conditions: []\n') +
                    f"  m_DstStateMachine: {{fileID: 0}}\n  m_DstState: {{fileID: {fid('state', n, dst)}}}\n  m_Solo: 0\n  m_Mute: 0\n  m_IsExit: 0\n  m_TransitionDuration: {num(t['m_TransitionDuration'])}\n"
                    f"  m_TransitionOffset: {num(t['m_TransitionOffset'])}\n  m_ExitTime: {num(t['m_ExitTime'])}\n  m_HasExitTime: {int(t['m_HasExitTime'])}\n  m_HasFixedDuration: {int(t['m_HasFixedDuration'])}\n"
                    f"  m_InterruptionSource: {t['m_InterruptionSource']}\n  m_OrderedInterruption: {int(t['m_OrderedInterruption'])}\n  m_CanTransitionToSelf: {int(t['m_CanTransitionToSelf'])}\n"))
        return me
    listing = lambda key, ids: f'  {key}:\n' + ''.join(f'  - {{fileID: {i}}}\n' for i in ids) if ids else f'  {key}: []\n'
    for x in s.get('m_SelectorStateConstantArray', ()):
        if x['data']['m_IsEntry'] and len(x['data']['m_TransitionConstantArray']) > 1:
            raise ValueError('conditional entry transitions')
    any_ids = [transition(t['data'], ('any', i)) for i, t in enumerate(s['m_AnyStateTransitionConstantArray'])]
    kids = ''
    for i, st in enumerate(states):
        trees = st['m_BlendTreeConstantArray']
        index = st['m_BlendTreeConstantIndexArray']
        motion = '{fileID: 0}'
        if index and index[0] != -1 and trees:
            nodes = trees[index[0]]['data']['m_NodeArray']
            if len(nodes) != 1:
                raise ValueError('blend tree')
            clip = nodes[0]['data']['m_ClipID']
            if clip != 0xffffffff:
                motion = ref(tree['m_AnimationClips'][clip])
        moves = [transition(t['data'], (i, k)) for k, t in enumerate(st['m_TransitionConstantArray'])]
        me, x, y = fid('state', n, i), 250 * (i % 4), 100 * (i // 4)
        at = f'{{x: {x}, y: {y}, z: 0}}'
        kids += f'  - m_State: {{fileID: {me}}}\n    m_Position: {at}\n'
        out.append((me, f'--- !u!1102 &{me}\nAnimatorState:\n  serializedVersion: 6\n' + BASE % 1 + line('  m_Name', name(st['m_NameID'])) + f"  m_Speed: {num(st['m_Speed'])}\n  m_CycleOffset: {num(st['m_CycleOffset'])}\n" +
                    listing('m_Transitions', moves) + f"  m_StateMachineBehaviours: []\n  m_Position: {at}\n  m_IKOnFeet: {int(st['m_IKOnFeet'])}\n  m_WriteDefaultValues: {int(st['m_WriteDefaultValues'])}\n  m_Mirror: {int(st['m_Mirror'])}\n"
                    f"  m_SpeedParameterActive: {int(st['m_SpeedParamID'] != 0)}\n  m_MirrorParameterActive: {int(st['m_MirrorParamID'] != 0)}\n  m_CycleOffsetParameterActive: {int(st['m_CycleOffsetParamID'] != 0)}\n"
                    f"  m_TimeParameterActive: {int(st['m_TimeParamID'] != 0)}\n  m_Motion: {motion}\n" + line('  m_Tag', name(st['m_TagID'])) + line('  m_SpeedParameter', name(st['m_SpeedParamID'])) +
                    line('  m_MirrorParameter', name(st['m_MirrorParamID'])) + line('  m_CycleOffsetParameter', name(st['m_CycleOffsetParamID'])) + line('  m_TimeParameter', name(st['m_TimeParamID']))))
    me, pos = fid('machine', n), '{x: %d, y: %d, z: 0}'
    start = '{fileID: %d}' % fid('state', n, s['m_DefaultState']) if states else '{fileID: 0}'
    out.insert(0, (me, f'--- !u!1107 &{me}\nAnimatorStateMachine:\n  serializedVersion: 6\n' + BASE % 1 + line('  m_Name', title) + ('  m_ChildStates:\n' + kids if kids else '  m_ChildStates: []\n') + '  m_ChildStateMachines: []\n' +
                       listing('m_AnyStateTransitions', any_ids) + '  m_EntryTransitions: []\n  m_StateMachineTransitions: {}\n  m_StateMachineBehaviours: []\n' +
                       f"  m_AnyStatePosition: {pos % (0, -100)}\n  m_EntryPosition: {pos % (250, -100)}\n  m_ExitPosition: {pos % (500, -100)}\n  m_ParentStateMachinePosition: {pos % (0, -200)}\n  m_DefaultState: {start}\n"))
    return out
