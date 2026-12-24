"""Animator controllers in the editor's form, from the compiled state machines the player keeps.

Layers with their masks, sub state machines, entry, exit and any-state transitions, blend trees, synchronised layers
and state machine behaviours. What has no editor form is reported through `warn`, never dropped silently.
"""
import hashlib, zlib

import avatar_masks
import unity_text as ut

BASE = '  m_ObjectHideFlags: %d\n  m_CorrespondingSourceObject: {fileID: 0}\n  m_PrefabInstance: {fileID: 0}\n  m_PrefabAsset: {fileID: 0}\n'
FULL_BODY = (0xffffffff, 0xffffffff, 0x7ffff)
SELECTOR = 30000            # destinations from here on are entries and exits of state machines, not states


def line(key, v):
    return f'{key}: {v}'.rstrip() + '\n'


def listing(key, ids, pad='  '):
    return f'{pad}{key}:\n' + ''.join(f'{pad}- {{fileID: {i}}}\n' for i in ids) if ids else f'{pad}{key}: []\n'


class Controller:
    def __init__(self, tree, guid, ref, names, warn):
        self.tree, self.guid, self.ref, self.names, self.warn = tree, guid, ref, names, warn
        self.tos = dict(tree['m_TOS'])
        self.out = []
        self.num = lambda v: ut.number('float', v)

    def fid(self, kind, *at):
        return int.from_bytes(hashlib.md5(f'{self.guid}/{kind}/{at}'.encode()).digest()[:8], 'little') >> 2 | 1 << 40

    def raw(self, i):
        return self.tos.get(i, '') if i else ''

    def name(self, i):
        return ut.text(self.raw(i))

    # ---- behaviours -------------------------------------------------------------------------------
    def behaviours(self, layer, path_id):
        d = self.tree.get('m_StateMachineBehaviourVectorDescription') or {}
        for k, r in d.get('m_StateMachineBehaviourRanges', ()):
            if k['m_LayerIndex'] == layer and k['m_StateID'] == path_id:
                idx = d['m_StateMachineBehaviourIndices'][r['m_StartIndex']:r['m_StartIndex'] + r['m_Count']]
                self.used.update(idx)
                return [self.ref(self.tree['m_StateMachineBehaviours'][i]) for i in idx]
        return []

    @staticmethod
    def refs(key, items, pad='  '):
        return f'{pad}{key}:\n' + ''.join(f'{pad}- {i}\n' for i in items) if items else f'{pad}{key}: []\n'

    # ---- transitions ------------------------------------------------------------------------------
    def conditions(self, t):
        c = ''.join(f"  - m_ConditionMode: {k['data']['m_ConditionMode']}\n" + line('    m_ConditionEvent', self.name(k['data']['m_EventID'])) + f"    m_EventTreshold: {self.num(k['data']['m_EventThreshold'])}\n"
                    for k in t['m_ConditionConstantArray'])
        return '  m_Conditions:\n' + c if c else '  m_Conditions: []\n'

    def target(self, m, dst, frm):
        """(state machine id, state id, is exit) of a destination, seen from machine index `frm` of layer machine m."""
        if dst < SELECTOR:
            return 0, self.fid('state', m['n'], dst), 0
        s = m['selectors'][dst - SELECTOR]
        at = m['by_path'][s['m_FullPathID']]
        if s['m_IsEntry']:
            return self.fid('machine', m['n'], at), 0, 0
        if frm is not None and at == frm:
            return 0, 0, 1
        # leaving a machine further up: the same as following that machine's own default exit
        up = [x['data'] for x in s['m_TransitionConstantArray']]
        if up and up[-1]['m_Destination'] != dst:
            return self.target(m, up[-1]['m_Destination'], None)
        self.warn(f'a transition leaves {self.raw(s["m_FullPathID"])} from outside it')
        return 0, 0, 1

    def state_transition(self, m, t, at, frm):
        machine, state, leave = self.target(m, t['m_DestinationState'], frm)
        me = self.fid('transition', m['n'], *at)
        self.out.append((me, f'--- !u!1101 &{me}\nAnimatorStateTransition:\n  serializedVersion: 3\n' + BASE % 1 + line('  m_Name', self.name(t['m_UserID'])) + self.conditions(t) +
                         f"  m_DstStateMachine: {{fileID: {machine}}}\n  m_DstState: {{fileID: {state}}}\n  m_Solo: 0\n  m_Mute: 0\n  m_IsExit: {leave}\n  serializedVersion: 3\n".replace('  serializedVersion: 3\n', '') +
                         f"  m_TransitionDuration: {self.num(t['m_TransitionDuration'])}\n  m_TransitionOffset: {self.num(t['m_TransitionOffset'])}\n  m_ExitTime: {self.num(t['m_ExitTime'])}\n"
                         f"  m_HasExitTime: {int(t['m_HasExitTime'])}\n  m_HasFixedDuration: {int(t['m_HasFixedDuration'])}\n  m_InterruptionSource: {t['m_InterruptionSource']}\n"
                         f"  m_OrderedInterruption: {int(t['m_OrderedInterruption'])}\n  m_CanTransitionToSelf: {int(t['m_CanTransitionToSelf'])}\n"))
        return me

    def plain_transition(self, m, t, at, frm):
        machine, state, leave = self.target(m, t['m_Destination'], frm)
        me = self.fid('entry', m['n'], *at)
        self.out.append((me, f'--- !u!1109 &{me}\nAnimatorTransition:\n' + BASE % 1 + '  m_Name: \n' + self.conditions(t) +
                         f'  m_DstStateMachine: {{fileID: {machine}}}\n  m_DstState: {{fileID: {state}}}\n  m_Solo: 0\n  m_Mute: 0\n  m_IsExit: {leave}\n  serializedVersion: 1\n'))
        return me

    # ---- motions ------------------------------------------------------------------------------------
    def motion(self, st, sync, at):
        index = st['m_BlendTreeConstantIndexArray']
        if sync >= len(index) or index[sync] in (-1, 0xffffffff) or not st['m_BlendTreeConstantArray']:
            return '{fileID: 0}'
        nodes = [x['data'] for x in st['m_BlendTreeConstantArray'][index[sync]]['data']['m_NodeArray']]
        return self.blend(nodes, 0, (*at, sync), self.name(st['m_NameID']))

    def blend(self, nodes, i, at, title):
        n = nodes[i]
        if not n['m_ChildIndices']:
            clip = n['m_ClipID']
            if clip not in (-1, 0xffffffff):
                return self.ref(self.tree['m_AnimationClips'][clip])
            if n['m_BlendEventID'] in (0, -1, 0xffffffff):                    # no clip and no parameter: no motion. With a parameter it is a tree without motions
                return '{fileID: 0}'
        kind = n['m_BlendType']
        data = lambda k: (n[k]['data'] if n.get(k) else {})
        edges, spots, direct = data('m_Blend1dData').get('m_ChildThresholdArray', []), data('m_Blend2dData').get('m_ChildPositionArray', []), data('m_BlendDirectData')
        rows = ''
        for k, c in enumerate(n['m_ChildIndices']):
            child = nodes[c]
            mo = self.blend(nodes, c, (*at, k), 'Blend Tree')
            leaf = not child['m_ChildIndices']
            p = spots[k] if k < len(spots) else {'x': 0.0, 'y': 0.0}
            events = direct.get('m_ChildBlendEventIDArray', [])
            rows += f"  - serializedVersion: 2\n    m_Motion: {mo}\n    m_Threshold: {self.num(edges[k]) if k < len(edges) else 0}\n    m_Position: {{x: {self.num(p['x'])}, y: {self.num(p['y'])}}}\n" \
                    f"    m_TimeScale: {self.num(1 / child['m_Duration']) if leaf and child['m_Duration'] else 1}\n    m_CycleOffset: {self.num(child['m_CycleOffset'])}\n" + \
                    line('    m_DirectBlendParameter', self.name(events[k]) if k < len(events) else '') + f"    m_Mirror: {int(child['m_Mirror'])}\n"
        me = self.fid('blend', *at)
        none = lambda e: '' if e in (0xffffffff, -1) else self.name(e)
        self.out.append((me, f'--- !u!206 &{me}\nBlendTree:\n' + BASE % 1 + line('  m_Name', title) + ('  m_Childs:\n' + rows if rows else '  m_Childs: []\n') + line('  m_BlendParameter', none(n['m_BlendEventID'])) +
                         line('  m_BlendParameterY', none(n['m_BlendEventYID'])) + f"  m_MinThreshold: {self.num(min(edges, default=0.0))}\n  m_MaxThreshold: {self.num(max(edges, default=1.0))}\n"
                         f"  m_UseAutomaticThresholds: 0\n  m_NormalizedBlendValues: {int(direct.get('m_NormalizedBlendValues', 0))}\n  m_BlendType: {kind}\n"))
        return '{fileID: %d}' % me

    # ---- state machines -------------------------------------------------------------------------------
    def machine(self, n, s, layer, title):
        states = [x['data'] for x in s['m_StateConstantArray']]
        selectors = [x['data'] for x in s.get('m_SelectorStateConstantArray', ())]
        order = list(dict.fromkeys(x['m_FullPathID'] for x in selectors)) or [None]
        for st in states:                                            # the build does not keep the paths of nested machines, but their states' paths begin with them
            full = self.raw(st['m_FullPathID'])
            for i, c in enumerate(full):
                if c == '.':
                    self.tos.setdefault(zlib.crc32(full[:i].encode('utf-8', 'surrogateescape')), full[:i])
        for x in order:
            if x is not None and x not in self.tos:                  # a machine without any state
                self.tos[x] = f'{title}.empty machine {x:08x}'
        order.sort(key=lambda p: (self.raw(p).count('.'), len(self.raw(p)))) if order != [None] else None
        path = {i: self.raw(p) if p else title for i, p in enumerate(order)}
        m = {'n': n, 'selectors': selectors, 'by_path': {p: i for i, p in enumerate(order)}}
        inside = lambda full, skip=None: max((i for i, p in path.items() if i != skip and full.startswith(p + '.')), key=lambda i: len(path[i]), default=0)
        parent = {i: inside(p, i) for i, p in path.items() if i}
        home = [inside(self.raw(st['m_FullPathID'])) for st in states]
        door = {(m['by_path'][x['m_FullPathID']], bool(x['m_IsEntry'])): [t['data'] for t in x['m_TransitionConstantArray']] for x in selectors}
        any_ids = [self.state_transition(m, t['data'], ('any', i), None) for i, t in enumerate(s['m_AnyStateTransitionConstantArray'])]
        kids = {i: [] for i in path}
        for i, st in enumerate(states):
            moves = [self.state_transition(m, t['data'], (i, k), home[i]) for k, t in enumerate(st['m_TransitionConstantArray'])]
            me = self.fid('state', n, i)
            at = f'{{x: {250 * (len(kids[home[i]]) % 4)}, y: {100 * (len(kids[home[i]]) // 4)}, z: 0}}'
            kids[home[i]].append((me, at))
            on = lambda k: int(bool(st[k]))
            self.out.append((me, f'--- !u!1102 &{me}\nAnimatorState:\n  serializedVersion: 6\n' + BASE % 1 + line('  m_Name', self.name(st['m_NameID'])) + f"  m_Speed: {self.num(st['m_Speed'])}\n  m_CycleOffset: {self.num(st['m_CycleOffset'])}\n" +
                             listing('m_Transitions', moves) + self.refs('m_StateMachineBehaviours', self.behaviours(layer, st['m_FullPathID'])) +
                             f"  m_Position: {at}\n  m_IKOnFeet: {int(st['m_IKOnFeet'])}\n  m_WriteDefaultValues: {int(st['m_WriteDefaultValues'])}\n  m_Mirror: {int(st['m_Mirror'])}\n"
                             f"  m_SpeedParameterActive: {on('m_SpeedParamID')}\n  m_MirrorParameterActive: {on('m_MirrorParamID')}\n  m_CycleOffsetParameterActive: {on('m_CycleOffsetParamID')}\n"
                             f"  m_TimeParameterActive: {on('m_TimeParamID')}\n  m_Motion: {self.motion(st, 0, ('state', n, i))}\n" + line('  m_Tag', self.name(st['m_TagID'])) +
                             line('  m_SpeedParameter', self.name(st['m_SpeedParamID'])) + line('  m_MirrorParameter', self.name(st['m_MirrorParamID'])) +
                             line('  m_CycleOffsetParameter', self.name(st['m_CycleOffsetParamID'])) + line('  m_TimeParameter', self.name(st['m_TimeParamID']))))
        for i in sorted(path, reverse=True):
            subs = [c for c, p in parent.items() if p == i]
            ways = door.get((i, True), [])
            entry = [self.plain_transition(m, t, ('entry', i, k), i) for k, t in enumerate(ways[:-1])]
            default = s['m_DefaultState'] if i == 0 else ways[-1]['m_Destination'] if ways else -1
            outs = ''
            for c in subs:
                gone = door.get((c, False), [])
                keep = gone[:-1]
                if gone and gone[-1]['m_ConditionConstantArray']:
                    keep = gone
                ids = [self.plain_transition(m, t, ('leave', c, k), i) for k, t in enumerate(keep)]
                if ids:
                    outs += f"  - first: {{fileID: {self.fid('machine', n, c)}}}\n    second:\n" + ''.join(f'    - {{fileID: {x}}}\n' for x in ids)
            start = 0
            if default >= SELECTOR:                                  # the default of this machine is another machine: follow it to its state
                hop, seen = default, set()
                while hop >= SELECTOR and hop not in seen:
                    seen.add(hop)
                    nxt = [t['data'] for t in selectors[hop - SELECTOR]['m_TransitionConstantArray']]
                    hop = nxt[-1]['m_Destination'] if nxt else -1
                start = self.fid('state', n, hop) if 0 <= hop < SELECTOR else 0
            elif 0 <= default < len(states):
                start = self.fid('state', n, default)
            me, spot = self.fid('machine', n, i), '{x: %d, y: %d, z: 0}'
            label = ut.text(path[i][len(path[parent[i]]) + 1:]) if i else title
            grid = lambda k: spot % (250 * (k % 4), 350 + 100 * (k // 4))
            full = order[i] if order != [None] else None
            self.out.append((me, f'--- !u!1107 &{me}\nAnimatorStateMachine:\n  serializedVersion: 6\n' + BASE % 1 + line('  m_Name', label) +
                             ('  m_ChildStates:\n' + ''.join(f'  - serializedVersion: 1\n    m_State: {{fileID: {x}}}\n    m_Position: {at}\n' for x, at in kids[i]) if kids[i] else '  m_ChildStates: []\n') +
                             ('  m_ChildStateMachines:\n' + ''.join(f"  - serializedVersion: 1\n    m_StateMachine: {{fileID: {self.fid('machine', n, c)}}}\n    m_Position: {grid(k)}\n" for k, c in enumerate(subs)) if subs else '  m_ChildStateMachines: []\n') +
                             listing('m_AnyStateTransitions', any_ids if i == 0 else []) + listing('m_EntryTransitions', entry) +
                             ('  m_StateMachineTransitions:\n' + outs if outs else '  m_StateMachineTransitions: {}\n') + self.refs('m_StateMachineBehaviours', self.behaviours(layer, full) if full else []) +
                             f"  m_AnyStatePosition: {spot % (0, -100)}\n  m_EntryPosition: {spot % (250, -100)}\n  m_ExitPosition: {spot % (500, -100)}\n  m_ParentStateMachinePosition: {spot % (0, -200)}\n  m_DefaultState: {{fileID: {start}}}\n"))
        return self.fid('machine', n, 0)

    # ---- layers -------------------------------------------------------------------------------------------
    def mask(self, n, l, title):
        body = tuple(l['m_BodyMask'][w] for w in ('word0', 'word1', 'word2'))
        bones = [(e['m_PathHash'], e['m_Weight']) for e in l['m_SkeletonMask']['data']['m_Data']]
        if body == FULL_BODY and not bones:
            return 0
        self.names.names.update({k: v for k, v in self.tos.items() if k not in self.names.names})
        for h in self.names.find({h for h, _ in bones}):
            self.names.invent(h)
        me = 31900000 + 2 * n
        text = avatar_masks.mask_text(f'{title} Mask', avatar_masks.body_parts(body), sorted((self.names.names[h], w) for h, w in bones))
        self.out.append((me, text[text.index('--- !u!319'):].replace('&31900000', f'&{me}').replace('m_ObjectHideFlags: 0', 'm_ObjectHideFlags: 1')))
        return me

    def docs(self):
        tree, c = self.tree, self.tree['m_Controller']
        self.used = set()
        d = c['m_DefaultValues']['data']
        params = ''
        for v in c['m_Values']['data']['m_ValueArray']:
            t, i = v['m_Type'], v['m_Index']
            params += line('  - m_Name', self.name(v['m_ID'])) + f"    m_Type: {t}\n    m_DefaultFloat: {self.num(d['m_FloatValues'][i]) if t == 1 else 0}\n    m_DefaultInt: {d['m_IntValues'][i] if t == 3 else 0}\n" \
                f"    m_DefaultBool: {int(d['m_BoolValues'][i]) if t in (4, 9) else 0}\n    m_Controller: {{fileID: 9100000}}\n"
        layers, made, owner = '', {}, {}
        data = [x['data'] for x in c['m_LayerArray']]
        for n, l in enumerate(data):
            if not l['m_StateMachineSynchronizedLayerIndex']:
                owner[l['m_StateMachineIndex']] = n
        for n, l in enumerate(data):
            k, sync, title = l['m_StateMachineIndex'], l['m_StateMachineSynchronizedLayerIndex'], self.name(l['m_Binding'])
            motions, extra = '    m_Motions: []\n', '    m_Behaviours: []\n'
            if k in (-1, 0xffffffff):
                machine = 0
            elif sync:
                states = [x['data'] for x in c['m_StateMachineArray'][k]['data']['m_StateConstantArray']]
                machine = 0
                rows = ''.join(f"    - serializedVersion: 1\n      m_State: {{fileID: {self.fid('state', k, i)}}}\n      m_Motion: {self.motion(st, sync, ('state', k, i))}\n" for i, st in enumerate(states))
                motions = '    m_Motions:\n' + rows if rows else motions
            else:
                if k not in made:
                    made[k] = self.machine(k, c['m_StateMachineArray'][k]['data'], n, title)
                machine = made[k]
            mask = self.mask(n, l, self.raw(l['m_Binding']))
            layers += '  - serializedVersion: 5\n' + line('    m_Name', title) + f'    m_StateMachine: {{fileID: {machine}}}\n    m_Mask: {{fileID: {mask}}}\n' + motions + extra + \
                f"    m_BlendingMode: {l['(int&)m_LayerBlendingMode']}\n    m_SyncedLayerIndex: {owner.get(k, -1) if sync else -1}\n    m_DefaultWeight: {self.num(l['m_DefaultWeight'])}\n    m_IKPass: {int(l['m_IKPass'])}\n" \
                f"    m_SyncedLayerAffectsTiming: {int(l['m_SyncedLayerAffectsTiming'])}\n    m_Controller: {{fileID: 9100000}}\n"
        lost = len(tree.get('m_StateMachineBehaviours', ())) - len(self.used)
        if lost:
            self.warn(f'{lost} state machine behaviours belong to no state')
        top = '--- !u!91 &9100000\nAnimatorController:\n' + BASE % 0 + line('  m_Name', ut.text(tree['m_Name'])) + '  serializedVersion: 5\n' + \
              ('  m_AnimatorParameters:\n' + params if params else '  m_AnimatorParameters: []\n') + ('  m_AnimatorLayers:\n' + layers if layers else '  m_AnimatorLayers: []\n')
        return [(9100000, top)] + self.out


def docs(tree, guid, ref, names, warn):
    """[(file id, text)] of a controller and everything it is made of."""
    return Controller(tree, guid, ref, names, warn).docs()
