"""Audio mixers in the editor's form: groups, effects, snapshots and exposed parameters from the compiled mixer."""
import project_files as pf
import unity_text as ut
import words

NONE = 0xffffffff
PARTS = ('AudioMixerGroupController', 'AudioMixerSnapshotController')
EFFECTS = {
    3: ('Lowpass', 'Cutoff freq', 'Resonance'), 5: ('Highpass', 'Cutoff freq', 'Resonance'), 6: ('Echo', 'Delay', 'Decay', 'Max channels', 'Drymix', 'Wetmix'),
    7: ('Flange', 'Drymix', 'Wetmix', 'Depth', 'Rate'), 8: ('Distortion', 'Level'), 9: ('Normalize', 'Fade in time', 'Lowest volume', 'Maximum amp'),
    10: ('ParamEQ', 'Center freq', 'Octave range', 'Frequency gain'), 11: ('Pitch Shifter', 'Pitch', 'FFT size', 'Overlap', 'Max channels'),
    12: ('Chorus', 'Dry mix', 'Wet mix tap 1', 'Wet mix tap 2', 'Wet mix tap 3', 'Delay', 'Rate', 'Depth', 'Feedback'), 16: ('Compressor', 'Threshold', 'Attack', 'Release', 'Make up gain'),
    17: ('SFX Reverb', 'Dry Level', 'Room', 'Room HF', 'Decay Time', 'Decay HF Ratio', 'Reflections', 'Reflect Delay', 'Reverb', 'Reverb Delay', 'Diffusion', 'Density', 'HF Reference', 'Room LF', 'LF Reference'),
    18: ('Lowpass Simple', 'Cutoff freq'), 22: ('Highpass Simple', 'Cutoff freq')}
DUCK = ('Duck Volume', 'Threshold', 'Ratio', 'Attack Time', 'Release Time', 'Make-up Gain', 'Knee', 'Sidechain Mix')


def names_in(buffer):
    return [b.decode('utf-8', 'replace') for b in bytes(buffer).split(b'\0')]


def effect_kind(e, plugins, warn):
    """(name, parameter names) of a compiled effect."""
    t, n = e['type'], len(e['parameterIndices'])
    if t in EFFECTS and len(EFFECTS[t]) - 1 == n:
        return EFFECTS[t][0], EFFECTS[t][1:]
    if t == -2:
        return 'Attenuation', ()
    if t < 0:                                                    # Unity's own, told apart by what they hold
        return ('Send', ()) if e['sendTargetEffectIndex'] != NONE else (DUCK[0], DUCK[1:]) if n == 7 else ('Receive', ())
    name = plugins[t - 1000] if 0 <= t - 1000 < len(plugins) and plugins[t - 1000] else f'Effect {t}'
    warn(f'the parameter names of effect "{name}" are not known')
    return name, tuple(f'Parameter {i}' for i in range(n))


def docs(kind, fid, tree, mixer, guid, ref, strings, warn):
    """[(file id, text)] of a mixer, or of one of its groups or snapshots. `strings()` gives the strings of the game's code."""
    c = mixer['m_MixerConstant']
    value = lambda i: pf.guid_for(f'{guid}/mixer value {i}')
    effect = lambda i: 24400000 + 2 * i
    count = len(c['effects'])
    out, tree = [], dict(tree)
    if kind == 'AudioMixerController':
        plugins, bare = names_in(c['pluginEffectNameBuffer']), set(range(len(c['groups'])))
        node = ut.editor_layout(244)

        def add(i, eid, name, params, mix, e=None):
            target = e['sendTargetEffectIndex'] if e else NONE
            t = {'m_ObjectHideFlags': 3, 'm_CorrespondingSourceObject': None, 'm_PrefabInstance': None, 'm_PrefabAsset': None, 'm_Name': '', 'm_EffectID': eid, 'm_EffectName': name, 'm_MixLevel': mix,
                 'm_Parameters': [{'m_ParameterName': n, 'm_GUID': g} for n, g in params], 'm_SendTarget': None if target == NONE else effect(target),
                 'm_EnableWetMix': bool(e) and e['wetMixLevelIndex'] != NONE and name != 'Send', 'm_Bypass': bool(e) and e['bypass']}
            out.append((effect(i), ut.document(244, effect(i), node, t, lambda v, n: f'{{fileID: {v or 0}}}')))
        for i, e in enumerate(c['effects']):
            name, params = effect_kind(e, plugins, warn)
            if name == 'Attenuation':
                bare.discard(e['groupConstantIndex'])
            mix = value(e['wetMixLevelIndex']) if e['wetMixLevelIndex'] != NONE else pf.guid_for(f'{guid}/mix level {i}')
            add(i, c['effectGUIDs'][i], name, zip(params, map(value, e['parameterIndices'])), mix, e)
        for g in sorted(bare):                                   # the player drops an attenuation nothing refers to; the editor needs one per group
            add(count + g, pf.guid_for(f'{guid}/attenuation {g}'), 'Attenuation', (), pf.guid_for(f'{guid}/mix level {count + g}'))
        related = [n for e in c['effects'] for n in (effect_kind(e, plugins, lambda why: None)[0], *effect_kind(e, plugins, lambda why: None)[1])] + names_in(c['groupNameBuffer'])
        known = words.find(c['exposedParameterNames'], strings(), related) if c['exposedParameterNames'] else {}
        for h in c['exposedParameterNames']:
            if h not in known:
                warn(f'the name of exposed parameter {h:08x} was not found')
        tree['m_ExposedParameters'] = [{'guid': value(i), 'name': known.get(h, f'parameter_{h:08x}')} for h, i in zip(c['exposedParameterNames'], c['exposedParameterIndices'])]
        tree['m_AudioMixerGroupViews'] = [{'guids': c['groupGUIDs'], 'name': 'View'}]
        tree['m_CurrentViewIndex'], tree['m_TargetSnapshot'] = 0, tree['m_StartSnapshot']
    elif kind == 'AudioMixerGroupController':
        g = c['groupGUIDs'].index(tree['m_GroupID'])
        k = c['groups'][g]
        mine = [i for i, e in enumerate(c['effects']) if e['groupConstantIndex'] == g]
        if not any(c['effects'][i]['type'] == -2 for i in mine):
            mine.append(count + g)
        send = k.get('sendIndex', NONE)
        tree.update(m_Volume=value(k['volumeIndex']), m_Pitch=value(k['pitchIndex']), m_Send='0' * 32 if send == NONE else value(send), m_Effects=mine, m_UserColorIndex=0, m_Mute=k['mute'], m_Solo=k['solo'],
                    m_BypassEffects=k['bypassEffects'])
    else:
        s = c['snapshots'][c['snapshotGUIDs'].index(tree['m_SnapshotID'])]
        tree['m_FloatValues'] = [(value(i), v) for i, v in enumerate(s['values'])]
        tree['m_TransitionOverrides'] = [(value(i), t) for i, t in zip(s['transitionIndices'], s['transitionTypes'])]
    cls = {'AudioMixerController': 241, 'AudioMixerGroupController': 243, 'AudioMixerSnapshotController': 245}[kind]
    return [(fid, ut.document(cls, fid, ut.editor_layout(cls), tree, lambda v, n: f'{{fileID: {effect(v)}}}' if isinstance(v, int) else ref(v, n)))] + out
