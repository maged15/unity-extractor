"""Names behind the numbers animation curves are bound with.

Most properties are stored as the CRC32 of their name. Materials, blend shapes, renderer slots and
constraints have numberings of their own, listed here as Unity's own builds use them.
"""
import zlib
from pathlib import Path

MATERIAL, SHAPE, SLOT, SPRITE = 22, 20, 21, 23
PARTS = ('.x', '.y', '.z', '.w', '.r', '.g', '.b', '.a', '')                       # top four bits of a material property
SOURCE = 'm_Sources.Array.data[#].'


def _slots(first, *names):
    return dict(zip(range(first, 0), names))


CONSTRAINT = {      # custom type: {slot: name}; '#' is the source, counted in steps of 16
    31: {**_slots(-13, 'm_Weight', *(f'm_TranslationOffset.{a}' for a in 'xyz'), *(f'm_AffectTranslation{a}' for a in 'XYZ'), 'm_Active'), 11: SOURCE + 'sourceTransform', 12: SOURCE + 'weight'},
    32: {**_slots(-13, 'm_Weight', *(f'm_RotationOffset.{a}' for a in 'xyz'), *(f'm_AffectRotation{a}' for a in 'XYZ'), 'm_Active'), 11: SOURCE + 'sourceTransform', 12: SOURCE + 'weight'},
    33: {**_slots(-16, *(f'm_ScaleAtRest.{a}' for a in 'xyz'), 'm_Weight'), **_slots(-9, *(f'm_AffectScaling{a}' for a in 'XYZ'), 'm_Active'), 11: SOURCE + 'sourceTransform', 12: SOURCE + 'weight'},
    34: {**_slots(-16, 'm_Weight', *(f'm_AffectRotation{a}' for a in 'XYZ'), 'm_Active', 'm_WorldUpObject'), 6: SOURCE + 'sourceTransform', 7: SOURCE + 'weight'},
    35: {**_slots(-16, 'm_Weight', *(f'm_AffectTranslation{a}' for a in 'XYZ'), *(f'm_AffectRotation{a}' for a in 'XYZ'), 'm_Active'),
         **{8 + i: f'm_TranslationOffsets.Array.data[#].{a}' for i, a in enumerate('xyz')}, **{11 + i: f'm_RotationOffsets.Array.data[#].{a}' for i, a in enumerate('xyz')},
         14: SOURCE + 'sourceTransform', 15: SOURCE + 'weight'},
    36: {-16: 'm_Weight', -15: 'm_Active', -14: 'm_WorldUpObject', -11: 'm_Roll', 3: SOURCE + 'sourceTransform', 4: SOURCE + 'weight'},
}
_LISTED = [n for n in Path(__file__).with_name('animation_names.txt').read_text(encoding='utf-8').split('\n') if n]
BUILT_IN = {zlib.crc32(n.encode()): n for n in _LISTED if not n.startswith('material.')}


def _with_parts(n):
    return (n, n + '_ST', n + '_TexelSize', n + '_HDR')


COMMON = {zlib.crc32(p.encode()) & 0x0fffffff: p for n in _LISTED if n.startswith('material.') for p in _with_parts(n[9:])}      # of Unity's own shaders


def by_number(strings):
    """{CRC32: the name}, or a sorted tuple of all the names where several give the same number: none of them can be chosen."""
    out = {}
    for s in strings:
        c = zlib.crc32(s.encode('utf-8', 'surrogateescape'))
        had = out.setdefault(c, s)
        if had != s:
            had = had if isinstance(had, tuple) else (had,)
            out[c] = had if s in had else tuple(sorted((*had, s)))
    return out


def wanted(bindings):
    """{('shape', CRC32)} and {('material', low 28 bits)} the bindings of a clip need names for."""
    out = set()
    for b in bindings:
        if b['customType'] == MATERIAL:
            out.add(('material', b['attribute'] & 0x0fffffff))
        elif b['customType'] == SHAPE:
            out.add(('shape', b['attribute']))
    return out


def learn(tree, kind, names, want):
    """Takes the names `want` asks for from a shader, a material or a mesh; returns what is still wanted."""
    if kind == 'Mesh':
        for c in (tree.get('m_Shapes') or {}).get('channels') or ():
            names.setdefault(('shape', zlib.crc32(c['name'].encode('utf-8', 'surrogateescape'))), c['name'])
        return want - names.keys()
    if kind == 'Shader':
        known = [p['m_Name'] for p in tree['m_ParsedForm']['m_PropInfo']['m_Props']]
    else:
        known = [k for v in tree['m_SavedProperties'].values() if isinstance(v, list) for k in (x['first'] if isinstance(x, dict) else x[0] for x in v)]
    for n in known:
        for p in _with_parts(n):
            names.setdefault(('material', zlib.crc32(p.encode()) & 0x0fffffff), p)
    return want - names.keys()


def name_of(b, names, invent=None):
    """Editor name of a binding with a numbering of its own; None when no name is known, KeyError when it is an ordinary one.

    `invent(CRC32, start)` makes up a name with that hash: Unity stores the same number for it, so the build plays the same."""
    kind, a = b['customType'], b['attribute']
    if kind == MATERIAL:
        stem = names.get(('material', a & 0x0fffffff)) or COMMON.get(a & 0x0fffffff) or (invent(a & 0x0fffffff, '_unknown_') if invent else None)
        return f'material.{stem}{PARTS[a >> 28]}' if stem and a >> 28 < len(PARTS) else None
    if kind == SHAPE:
        stem = names.get(('shape', a)) or (invent(a, 'unknown_') if invent else None)
        return stem if stem is None else f'blendShape.{stem}'
    if kind == SLOT:
        return f'm_Materials.Array.data[{a}]'
    if kind == SPRITE:
        return 'm_Sprite'
    if kind in CONSTRAINT and (a < 1 << 20 or a >= (1 << 32) - 16):
        slot = a - (1 << 32) if a >> 31 else a & 15
        name = CONSTRAINT[kind].get(slot)
        return name and name.replace('#', str(a >> 4))
    raise KeyError(kind)
