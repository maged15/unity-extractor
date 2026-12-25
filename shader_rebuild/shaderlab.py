"""Emit ShaderLab source for a shipped shader from its parsed form and recovered programs.

Structure (properties, subshaders, pass tags and render state, fallback, dependencies) comes
straight from the shipped `m_ParsedForm`, the same data the player renders with; values bound to
material properties keep their `[_Property]` form. Each pass's HLSLPROGRAM declares the keywords the
shipped variants use and selects, per stage and per keyword combination, the recovered program for
that exact shipped variant from an include file holding its named, proven-equivalent HLSL.
"""
from __future__ import annotations

import math
import struct

NONINIT = '<noninit>'
BLEND = ['Zero', 'One', 'DstColor', 'SrcColor', 'OneMinusDstColor', 'SrcAlpha', 'OneMinusSrcColor',
         'DstAlpha', 'OneMinusDstAlpha', 'SrcAlphaSaturate', 'OneMinusSrcAlpha']
BLEND_OP = ['Add', 'Sub', 'RevSub', 'Min', 'Max', 'LogicalClear', 'LogicalSet', 'LogicalCopy',
            'LogicalCopyInverted', 'LogicalNoop', 'LogicalInvert', 'LogicalAnd', 'LogicalNand', 'LogicalOr',
            'LogicalNor', 'LogicalXor', 'LogicalEquiv', 'LogicalAndReverse', 'LogicalAndInverted',
            'LogicalOrReverse', 'LogicalOrInverted', 'Multiply', 'Screen', 'Overlay', 'Darken', 'Lighten',
            'ColorDodge', 'ColorBurn', 'HardLight', 'SoftLight', 'Difference', 'Exclusion', 'HSLHue',
            'HSLSaturation', 'HSLColor', 'HSLLuminosity']
COMPARE = ['Disabled', 'Never', 'Less', 'Equal', 'LEqual', 'Greater', 'NotEqual', 'GEqual', 'Always']
CULL = ['Off', 'Front', 'Back']
STENCIL_OP = ['Keep', 'Zero', 'Replace', 'IncrSat', 'DecrSat', 'Invert', 'IncrWrap', 'DecrWrap']
TEX_DIM = {1: 'Any', 2: '2D', 3: '3D', 4: 'Cube', 5: '2DArray', 6: 'CubeArray'}
PROP_FLAGS = [(1, 'HideInInspector'), (2, 'PerRendererData'), (4, 'NoScaleOffset'), (8, 'Normal'),
              (16, 'HDR'), (32, 'Gamma'), (64, 'NonModifiableTextureData'), (128, 'MainTexture'),
              (256, 'MainColor')]
ENTRY = {'progVertex': 'vert', 'progFragment': 'frag', 'progGeometry': 'geom', 'progHull': 'hull',
         'progDomain': 'domain'}
PRAGMA = {'progVertex': 'vertex', 'progFragment': 'fragment', 'progGeometry': 'geometry',
          'progHull': 'hull', 'progDomain': 'domain'}
STAGE_MACRO = {'progVertex': 'SHADER_STAGE_VERTEX', 'progFragment': 'SHADER_STAGE_FRAGMENT',
               'progGeometry': 'SHADER_STAGE_GEOMETRY', 'progHull': 'SHADER_STAGE_HULL',
               'progDomain': 'SHADER_STAGE_DOMAIN'}


def num(value: float) -> str:
    """A float32 as the shortest decimal that reads back to the same bits."""
    if math.isnan(value) or math.isinf(value):
        raise ValueError('non-finite ShaderLab value')
    f32 = struct.unpack('<f', struct.pack('<f', value))[0]
    for digits in range(1, 10):
        text = f'{f32:.{digits}g}'
        try:
            if struct.unpack('<f', struct.pack('<f', float(text)))[0] == f32:
                break
        except OverflowError:                                    # rounded up, it is no float32 any more
            continue
    if 'e' in text:
        text = repr(f32)
    return text


def quote(text: str) -> str:
    return '"' + text.replace('"', "'") + '"'


def prop_line(p: dict) -> str:
    attrs = list(p['m_Attributes'])
    for bit, name in PROP_FLAGS:
        if p['m_Flags'] & bit and name not in attrs:
            attrs.append(name)
    head = ''.join(f'[{a}] ' for a in attrs)
    v = [p[f'm_DefValue[{i}]'] for i in range(4)]
    kind = p['m_Type']
    desc = quote(p['m_Description'])
    if kind == 0:
        body = f'({desc}, Color) = ({", ".join(num(x) for x in v)})'
    elif kind == 1:
        body = f'({desc}, Vector) = ({", ".join(num(x) for x in v)})'
    elif kind == 2:
        body = f'({desc}, Float) = {num(v[0])}'
    elif kind == 3:
        body = f'({desc}, Range({num(v[1])}, {num(v[2])})) = {num(v[0])}'
    elif kind == 4:
        dim = TEX_DIM.get(p['m_DefTexture']['m_TexDim'], '2D')
        body = f'({desc}, {dim}) = {quote(p["m_DefTexture"]["m_DefaultName"])} {{}}'
    elif kind == 5:
        body = f'({desc}, Integer) = {num(v[0])}'
    else:
        raise ValueError(f'unknown property type {kind}')
    return f'{head}{p["m_Name"]} {body}'


def tags_line(tags) -> str | None:
    items = tags['tags'] if isinstance(tags, dict) else tags
    if not items:
        return None
    return 'Tags { ' + ' '.join(f'{quote(k)} = {quote(v)}' for k, v in items) + ' }'


def value(v: dict, table=None, fmt=num) -> str:
    if v['name'] != NONINIT:
        return f'[{v["name"]}]'
    x = v['val']
    if table is not None:
        return table[int(x)]
    return fmt(x)


def _is(v: dict, x: float) -> bool:
    return v['name'] == NONINIT and v['val'] == x


def color_mask(v: dict) -> str:
    if v['name'] != NONINIT:
        return f'[{v["name"]}]'
    bits = int(v['val'])
    if bits == 0:
        return '0'
    return ''.join(c for c, b in (('R', 8), ('G', 4), ('B', 2), ('A', 1)) if bits & b)


def blend_lines(rt: dict, target: str) -> list[str]:
    out = []
    t = f'{target} ' if target else ''
    src, dst, srca, dsta = rt['srcBlend'], rt['destBlend'], rt['srcBlendAlpha'], rt['destBlendAlpha']
    if not (_is(src, 1) and _is(dst, 0) and _is(srca, 1) and _is(dsta, 0)):
        text = f'Blend {t}{value(src, BLEND)} {value(dst, BLEND)}'
        if (srca, dsta) != (src, dst):
            text += f', {value(srca, BLEND)} {value(dsta, BLEND)}'
        out.append(text)
    op, opa = rt['blendOp'], rt['blendOpAlpha']
    if not (_is(op, 0) and _is(opa, 0)):
        text = f'BlendOp {t}{value(op, BLEND_OP)}'
        if opa != op:
            text += f', {value(opa, BLEND_OP)}'
        out.append(text)
    if not _is(rt['colMask'], 15):
        out.append(f'ColorMask {color_mask(rt["colMask"])}' + (f' {target}' if target else ''))
    return out


def stencil_lines(state: dict) -> list[str]:
    op, front, back = state['stencilOp'], state['stencilOpFront'], state['stencilOpBack']
    ref, read, write = state['stencilRef'], state['stencilReadMask'], state['stencilWriteMask']

    def default_op(o):
        return _is(o['pass'], 0) and _is(o['fail'], 0) and _is(o['zFail'], 0) and _is(o['comp'], 8)

    if default_op(op) and default_op(front) and default_op(back) and _is(ref, 0) and _is(read, 255) \
            and _is(write, 255):
        return []
    body = [f'Ref {value(ref)}', f'ReadMask {value(read)}', f'WriteMask {value(write)}']
    for suffix, o in (('', op), ('Front', front), ('Back', back)):
        if suffix and o == op:
            continue
        body += [f'Comp{suffix} {value(o["comp"], COMPARE)}', f'Pass{suffix} {value(o["pass"], STENCIL_OP)}',
                 f'Fail{suffix} {value(o["fail"], STENCIL_OP)}', f'ZFail{suffix} {value(o["zFail"], STENCIL_OP)}']
    return ['Stencil {'] + ['\t' + b for b in body] + ['}']


def state_lines(state: dict) -> list[str]:
    out = []
    if state['rtSeparateBlend']:
        for i in range(8):
            out += blend_lines(state[f'rtBlend{i}'], str(i))
    else:
        out += blend_lines(state['rtBlend0'], '')
    if not _is(state['zClip'], 1):
        out.append(f'ZClip {"True" if state["zClip"]["val"] else "False"}' if state['zClip']['name'] == NONINIT
                   else f'ZClip [{state["zClip"]["name"]}]')
    if not _is(state['zTest'], 4):
        out.append(f'ZTest {value(state["zTest"], ["Off", *COMPARE[1:]])}')      # ShaderLab does not know `ZTest Disabled`
    if not _is(state['zWrite'], 1):
        out.append(f'ZWrite {value(state["zWrite"], ["Off", "On"])}')
    if not _is(state['culling'], 2):
        out.append(f'Cull {value(state["culling"], CULL)}')
    if 'conservative' in state and not _is(state['conservative'], 0):        # since Unity 2020
        out.append(f'Conservative {value(state["conservative"], ["False", "True"])}')
    if not (_is(state['offsetFactor'], 0) and _is(state['offsetUnits'], 0)):
        out.append(f'Offset {value(state["offsetFactor"])}, {value(state["offsetUnits"])}')
    if not _is(state['alphaToMask'], 0):
        out.append(f'AlphaToMask {value(state["alphaToMask"], ["Off", "On"])}')
    out += stencil_lines(state)
    if state['lighting']:
        out.append('Lighting On')
    if state['fogMode'] not in (-1,):
        out.append('Fog { Mode ' + ['Off', 'Linear', 'Exp', 'Exp2'][state['fogMode']] + ' }')
    return out
