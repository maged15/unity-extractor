"""OpenGL code has Direct3D's depth macros already folded away: clip z runs from -w to w and the far end of the depth buffer is 1.
The forms Unity's own code leaves behind are written back so that they also hold where the depth buffer is reversed."""
import re

import cross

REVERSED = '#if !defined(SHADER_API_GLCORE) && !defined(SHADER_API_GLES3) && !defined(SHADER_API_GLES) // a reversed depth buffer'
LAST = ('geometry', 'domain', 'vertex')                                     # the one of these a pass has last sets the position
REGISTER = r'[A-Za-z_]\w*'
NUMBER = r'-?\d+(?:\.\d+)?(?:e[-+]?\d+)?'


def both(lines, i, new):
    """Line `i` becomes `new` where depth is reversed."""
    lines[i] = '\n'.join([REVERSED, new, '#else', lines[i], '#endif'])


def writes(line, register, c):
    m = re.match(rf'\s*{register}(\.[xyzw]+)? = ', line)
    return bool(m) and (not m[1] or c in m[1])


def fogged(program, value):
    """Whether `program` multiplies `value` by a fog constant, as the fog factor does."""
    fog = r'unity_FogParams\.[xyz]\b'
    return any(re.search(rf'(?<![\w.]){re.escape(value)}(?![\w.\[]) \* {fog}|{fog} \* {re.escape(value)}(?![\w.\[])', x) for x in program.lines)


def shadow_bias(program, notes):
    """UnityApplyLinearShadowBias: both of its steps turn around with the depth buffer."""
    lines = program.lines
    if not any('unity_LightShadowBias.x' in x for x in lines):
        return
    found = False
    for i, line in enumerate(lines):
        m = re.match(rf'(\s*)({REGISTER}(?:\.\w)?) = (?:clamp\((.+), 0\.0, 1\.0\)|saturate\((.+)\));$', line)
        if m:
            of = m[3] or m[4]
            if 'unity_LightShadowBias.x /' in of or of == m[2] and i and re.match(rf'\s*{re.escape(of)} = unity_LightShadowBias\.x / ', lines[i - 1]):
                both(lines, i, f'{m[1]}{m[2]} = max(-1.0, min({of}, 0.0));')
                found = True
                continue
        m = re.match(rf'(\s*)({REGISTER}(?:\.\w)?) = max\(\(-({REGISTER})\.w\), ({REGISTER}(?:\.\w)?)\);$', line)
        if m:
            both(lines, i, f'{m[1]}{m[2]} = min({m[4]}, {m[3]}.w);')
            found = True
    if not found:
        notes.append('a shadow bias in an unknown form')


def clip_depth(program, after, notes):
    """UNITY_Z_0_FAR_FROM_CLIPSPACE is the plain clip z on OpenGL: where that goes into fog, the distance is computed again."""
    lines = program.lines
    start = next((i for i, x in enumerate(lines) if re.match(rf'\s*gl_Position = {REGISTER};$', x)), None)
    if start is None:
        return
    register = lines[start].split()[-1][:-1]
    read = rf'(?<![\w.]){register}\.z(?![\w])'
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if not re.search(read, line.split(' = ', 1)[-1]):
            if writes(line, register, 'z'):
                break
            continue
        indent = line[:len(line) - len(line.lstrip())]
        distance = f'max((1.0 - {register}.z / _ProjectionParams.y) * _ProjectionParams.z, 0.0)'
        stored = re.match(rf'\s*({REGISTER}(?:\.\w)?) = {register}\.z;$', line)
        if re.search(rf'{read} \* unity_FogParams\.[xyz]\b|unity_FogParams\.[xyz] \* {read}', line) or stored and after and fogged(after, stored[1]):
            both(lines, i, indent + re.sub(read, lambda _: distance, line.lstrip()))
            program.resources.setdefault('_ProjectionParams', cross.Resource('_ProjectionParams', 'uniform', 'float4 _ProjectionParams;'))
            program.used.add('_ProjectionParams')
        else:
            notes.append(f'clip space depth used by the {program.stage} program')
        if writes(line, register, 'z'):
            break


def depth_texture(program, notes):
    """A raw depth compared with a constant was written for a buffer that ends at 1. Linear01Depth and LinearEyeDepth are right as they are."""
    lines = program.lines
    for start, line in enumerate(lines):
        m = re.match(rf'\s*({REGISTER})(\.[xyzw])? = .*\b\w*DepthTexture\w*\.(?:Sample|Load|Gather)', line)
        if not m:
            continue
        value, register, c = m[1] + (m[2] or '.x'), m[1], (m[2] or '.x')[1]     # the depth is the first channel
        read = rf'(?<![\w.]){re.escape(value)}(?![\w.])'
        for i in range(start + 1, len(lines)):
            text = lines[i].split(' = ', 1)[-1]
            if re.search(read, text) and '_ZBufferParams' not in text:
                compared = rf'{read} (==|!=|<=?|>=?) ({NUMBER})(?![\w.])|(?<![\w.])({NUMBER}) (==|!=|<=?|>=?) {read}'
                new, n = re.subn(compared, lambda k: f'(1.0 - {value}) {k[1]} {k[2]}' if k[1] else f'{k[3]} {k[4]} (1.0 - {value})', lines[i])
                if n and len(re.findall(read, text)) == n:
                    both(lines, i, new)
                else:
                    notes.append('a raw depth value used in an unknown way')
            if writes(lines[i], register, c):
                break


def unfold(stages):
    """Rewrites {stage: program} translated from OpenGL code. Returns what it could not recognise."""
    notes = []
    last = next((s for s in LAST if s in stages), None)
    if last:
        shadow_bias(stages[last], notes)
        clip_depth(stages[last], stages.get('fragment'), notes)
    for program in stages.values():
        depth_texture(program, notes)
    return sorted(set(notes))
