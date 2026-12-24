"""OpenGL code has Direct3D's depth macros already folded away: clip z runs from -w to w and the far end of the depth buffer is 1.
The forms Unity's own code leaves behind are written back so that they also hold where the depth buffer is reversed. Every other
value that depends on the direction of depth is found by following it, and the programs that hold one do not compile there."""
import re

import cross

GL = '!defined(SHADER_API_GLCORE) && !defined(SHADER_API_GLES3) && !defined(SHADER_API_GLES)'
REVERSED = f'#if {GL} // a reversed depth buffer'
LAST = ('geometry', 'domain', 'vertex')                                     # the one of these a pass has last sets the position
REGISTER = r'[A-Za-z_]\w*'
NUMBER = r'-?\d+(?:\.\d+)?(?:e[-+]?\d+)?'
INDEX = r'(?:\[[^\[\]]*(?:\[[^\[\]]*\])?[^\[\]]*\])*'
ASSIGNED = re.compile(rf'(\t*)({REGISTER}){INDEX}(\.[xyzw]+)? = (.*);$')
COLUMN = re.compile(r'_m\d\d_m\d\d')                                        # a column of a matrix: Unity makes its matrices per API


def both(lines, i, new):
    """Line `i` becomes `new` where depth is reversed."""
    lines[i] = '\n'.join([REVERSED, new, '#else', lines[i], '#endif'])


def original(line):
    """A line as it was before it was written for both directions."""
    return line.split('\n')[3 if line.startswith(REVERSED) else 0]


def level(line):
    """How many blocks a line is in."""
    line = original(line)
    return len(line) - len(line.lstrip('\t'))


def loop_around(lines, at):
    """The line that starts the outermost loop holding line `at`, or None."""
    found, inside = None, level(lines[at])
    for j in range(at - 1, -1, -1):
        text = original(lines[j]).lstrip()
        if text != '{' and 0 < level(lines[j]) < inside:
            inside = level(lines[j])
            if re.match(r'(for|while)\b|do$', text):
                found = j
    return found


def writes(line, register, c):
    m = ASSIGNED.match(original(line))
    return bool(m) and m[2] == register and (not m[3] or c in m[3])


def fogged(program, value):
    """Whether `program` multiplies `value` by a fog constant, as the fog factor does."""
    fog = r'unity_FogParams\.[xyz]\b'
    return any(re.search(rf'(?<![\w.]){re.escape(value)}(?![\w.\[]) \* {fog}|{fog} \* {re.escape(value)}(?![\w.\[])', x) for x in program.lines)


def shadow_bias(program, accepted, notes):
    """UnityApplyLinearShadowBias: both of its steps turn around with the depth buffer. The blend between the two that may
    follow them, z + unity_LightShadowBias.y * (clamped - z), then holds as it is."""
    lines = program.lines
    clamped = {m[1] for x in lines if (m := re.match(rf'\s*({REGISTER}(?:\.\w)?) = max\(\(-{REGISTER}\.w\), {REGISTER}(?:\.\w)?\);$', x))}
    for i, line in enumerate(lines):
        m = re.match(rf'\s*gl_Position\.z = \(unity_LightShadowBias\.y \* ({REGISTER}(?:\.\w)?)\) \+ ({REGISTER}(?:\.\w)?);$', line)
        if m and i > 1:
            step = re.match(rf'\s*{re.escape(m[1])} = \(-{re.escape(m[2])}\) \+ ({REGISTER}(?:\.\w)?);$', lines[i - 1])
            if step and step[1] in clamped:
                accepted.update((i - 1, i))
    if not any('unity_LightShadowBias.x' in x for x in lines) and not accepted:
        return
    found = False
    for i, line in enumerate(lines):
        m = re.match(rf'(\s*)({REGISTER}(?:\.\w)?) = (?:clamp\((.+), 0\.0, 1\.0\)|saturate\((.+)\));$', line)
        if m:
            of = m[3] or m[4]
            if 'unity_LightShadowBias.x /' in of or of == m[2] and i and re.match(rf'\s*{re.escape(of)} = unity_LightShadowBias\.x / ', lines[i - 1]):
                both(lines, i, f'{m[1]}{m[2]} = max(-1.0, min({of}, 0.0));')
                accepted.add(i)
                found = True
                continue
        m = re.match(rf'(\s*)({REGISTER}(?:\.\w)?) = max\(\(-({REGISTER})\.w\), ({REGISTER}(?:\.\w)?)\);$', line)
        if m:
            both(lines, i, f'{m[1]}{m[2]} = min({m[4]}, {m[3]}.w);')
            accepted.add(i)
            found = True
            name, _, c = m[4].partition('.')                                # the line that adds the bias to z
            j = next((j for j in range(i - 1, -1, -1) if writes(lines[j], name, c or 'x')), None)
            if j is not None and re.search(rf'\b{m[3]}\.z\b', lines[j]):
                accepted.add(j)
    if not found and any('unity_LightShadowBias.x' in x for x in lines):
        notes.append('a shadow bias in an unknown form')


def clip_depth(program, after, accepted):
    """UNITY_Z_0_FAR_FROM_CLIPSPACE is the plain clip z on OpenGL: where that goes into fog, the distance is computed again."""
    lines = program.lines
    start = next((i for i, x in enumerate(lines) if re.match(rf'\s*gl_Position = {REGISTER};$', x)), None)
    if start is None:
        return
    register = lines[start].split()[-1][:-1]
    read = rf'(?<![\w.]){register}\.z(?![\w])'
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if re.search(read, line.split(' = ', 1)[-1]):
            indent = line[:len(line) - len(line.lstrip())]
            distance = f'max((1.0 - {register}.z / _ProjectionParams.y) * _ProjectionParams.z, 0.0)'
            stored = re.match(rf'\s*({REGISTER}(?:\.\w)?) = {register}\.z;$', line)
            if re.search(rf'{read} \* unity_FogParams\.[xyz]\b|unity_FogParams\.[xyz] \* {read}', line) or stored and after and fogged(after, stored[1]):
                both(lines, i, indent + re.sub(read, lambda _: distance, line.lstrip()))
                accepted.add(i)
                program.resources.setdefault('_ProjectionParams', cross.Resource('_ProjectionParams', 'uniform', 'float4 _ProjectionParams;'))
                program.used.add('_ProjectionParams')
        if writes(line, register, 'z'):
            break


def cube_shadow(program, accepted, notes):
    """The distance that a point light's shadow is compared with (UnitySampleShadowmap) is turned over where depth is reversed."""
    lines = program.lines
    for i, line in enumerate(lines):
        if '_LightProjectionParams.x' not in line:
            continue
        m = re.match(rf'(\t*)({REGISTER}(?:\.\w)?) = (?:({REGISTER}(?:\.\w)?) \+ \(-_LightProjectionParams\.x\)|\(-_LightProjectionParams\.x\) \+ ({REGISTER}(?:\.\w)?));$', line)
        if m and i and re.match(rf'\s*{re.escape(m[3] or m[4])} = _LightProjectionParams\.y / ', lines[i - 1]):
            lines[i] = '\n'.join([line, REVERSED, f'{m[1]}{m[2]} = 1.0 - {m[2]};', '#endif'])
            accepted.add(i)
        else:
            notes.append('a cube shadow distance in an unknown form')


def outer(text):
    """The terms of a sum, the brackets around it taken off."""
    while text.startswith('(') and closing(text, 0) == len(text) - 1:
        text = text[1:-1]
    terms, depth, at = [], 0, 0
    for i, ch in enumerate(text):
        depth += (ch in '([') - (ch in ')]')
        if not depth and text.startswith(' + ', i):
            terms.append(text[at:i])
            at = i + 3
    return terms + [text[at:]]


def closing(text, at):
    depth = 0
    for i in range(at, len(text)):
        depth += (text[i] == '(') - (text[i] == ')')
        if not depth:
            return i
    return -1


class Pass:
    """The programs of one pass and the lines of them that are already written for both directions."""

    def __init__(self, stages):
        self.stages = stages
        self.order = [s for s in cross.ORDER if s in stages]
        self.accepted = {s: set() for s in stages}
        self.seen = set()

    def written(self, stage, before, name, c, test):
        """Whether `test(line, right side, component of it)` holds for every write of name.c that can reach line `before`."""
        lines = self.stages[stage].lines
        inside = level(lines[before])                   # the outermost block seen on the way back: a write in it always happened
        for j in range(before - 1, -1, -1):
            inside = min(inside, level(lines[j]) or inside)
            if not writes(lines[j], name, c):
                continue
            m = ASSIGNED.match(original(lines[j]))
            if j not in self.accepted[stage]:
                k = m[3][1:].index(c) if m[3] else 'xyzw'.index(c)
                if (stage, j, k, test) not in self.seen:
                    self.seen.add((stage, j, k, test))
                    if not test(stage, j, m[4], k):
                        return False
            if level(lines[j]) <= inside:
                return True
        return False

    def copied(self, rhs, k):
        """(name, component) that component k of `rhs` is, when it is only a register or a part of one."""
        m = re.fullmatch(rf'\(?({REGISTER}){INDEX}(?:\.([xyzw]+))?\)?', rhs)
        if not m:
            return None
        swz = m[2] or 'xyzw'
        return (m[1], swz[0]) if len(swz) == 1 else (m[1], swz[k]) if k < len(swz) else None

    def plain_z(self, stage, i, rhs, k):
        """Whether component k of `rhs` is a depth that is right in either direction: from a matrix, the mesh or a literal 0."""
        for term in outer(rhs):
            if COLUMN.search(term):
                continue
            made = re.fullmatch(r'float[234]\((.*)\)', term)
            if made:
                parts, n = made[1].split(', '), k
                for part in parts:
                    swz = re.search(r'\.([xyzw]+)$', part)
                    width = len(swz[1]) if swz and not re.fullmatch(NUMBER, part) else 1
                    if n < width:
                        break
                    n -= width
                else:
                    return False
                if not self.plain_z(stage, i, part, n):
                    return False
                continue
            if re.fullmatch(NUMBER, term):
                if float(term):
                    return False
                continue
            source = self.copied(term, k)
            if not source:
                return False
            if source[0].startswith('in_') or source[0] == 'gl_in_Position':
                continue
            if not self.written(stage, i, *source, self.plain_z):
                return False
        return True

    def raw_depth(self, stage, i, rhs, k):
        """Whether `rhs`, written to SV_Depth, is right in either direction: made with _ZBufferParams, or a depth passed on as it is."""
        if '_ZBufferParams' in rhs:
            return True
        source = self.copied(rhs, k)
        if not source:
            return bool(re.fullmatch(rf'\w*DepthTexture\w*\.\w+\(.*\)(\.[xyzw]+)?', rhs))
        return source in (('hlslcc_FragCoord', 'z'), ('gl_FragCoord', 'z')) or self.written(stage, i, *source, self.raw_depth)

    def follow(self, stage, start, name, c, clip):
        """Whether every read of name.c from line `start` on holds in either direction. `clip`: it is a clip space z, not a value
        of the depth buffer (which _ZBufferParams, made per API, and a comparison that is rewritten also handle)."""
        if (stage, start, name, c, clip) in self.seen:
            return True
        self.seen.add((stage, start, name, c, clip))
        lines = self.stages[stage].lines
        replaced = 0                                    # the block in which name.c has been written over
        for i in range(start, len(lines)):
            if replaced:
                if level(lines[i]) >= replaced:
                    continue
                replaced = 0
            if not self.holds(stage, i, name, c, clip):
                return False
            if writes(lines[i], name, c):
                if level(lines[i]) <= 1:
                    break
                replaced = level(lines[i])
        head = loop_around(lines, start - 1) if start else None
        replaced = 0
        if head is not None:                            # a loop brings the value round to the lines above the one that made it
            for i in range(head, start - 1):
                if replaced:
                    if level(lines[i]) >= replaced:
                        continue
                    replaced = 0
                if not self.holds(stage, i, name, c, clip):
                    return False
                if writes(lines[i], name, c):
                    if level(lines[i]) == level(lines[head]) + 1:
                        break
                    replaced = level(lines[i])          # an inner block has its own value from here to its end
        return True

    def holds(self, stage, i, name, c, clip):
        """Whether line `i` does not read name.c, or what it does with it holds in either direction."""
        line = original(self.stages[stage].lines[i])
        if i in self.accepted[stage] or line.lstrip().startswith(('float4 hlslcc_FragCoord', 'static ')):
            return True
        m = ASSIGNED.match(line)
        read = rf'(?<![\w.]){name}(?![\w]){INDEX}(\.[xyzw]+)?(?![\w\[])'
        if not any(not x[1] or c in x[1] for x in re.finditer(read, m[4] if m else line)):
            return True
        return not clip and ('_ZBufferParams' in line or self.compared(stage, i, name, c)) or self.moved(stage, i, m, name, c, clip)

    def compared(self, stage, i, name, c):
        """A raw depth compared with a constant was written for a buffer that ends at 1: the comparison is turned over."""
        lines = self.stages[stage].lines
        value = rf'(?<![\w.]){name}(?:\.{c})?(?![\w.\[])'
        right = lines[i].split(' = ', 1)[-1]
        found = []

        def turn(k):
            found.append(k)
            return f'(1.0 - {k[1]}) {k[2]} {k[3]}' if k[1] else f'{k[4]} {k[5]} (1.0 - {k[6]})'
        new = re.sub(rf'({value}) (==|!=|<=?|>=?) ({NUMBER})(?![\w.])|(?<![\w.])({NUMBER}) (==|!=|<=?|>=?) ({value})', turn, lines[i])
        if not found or len(re.findall(value, right)) != len(found):
            return False
        both(lines, i, new)
        self.accepted[stage].add(i)
        return True

    def moved(self, stage, i, m, name, c, clip):
        """Line `i` only copies name.c somewhere, and it holds wherever that goes."""
        if not m:
            return False
        source = re.fullmatch(rf'\(?({REGISTER}){INDEX}(?:\.([xyzw]+))?\)?', m[4])
        if not source or source[1] != name:
            return False
        lanes = source[2] or 'xyzw'
        target = m[2]
        ok = True
        for k, lane in enumerate(lanes):
            if lane != c:
                continue
            to = m[3][1:][k] if m[3] else 'xyzw'[k]
            if target == 'gl_Position':
                continue
            if target.startswith('SV_Target') or target in ('gl_FragData', 'gl_FragDepth'):
                ok &= not clip
                continue
            outputs = {p.name for p in self.stages[stage].outputs}
            if target in outputs:
                at = self.order.index(stage)
                if at + 1 == len(self.order):
                    return False
                ok &= self.follow(self.order[at + 1], 0, target, to, clip)
            ok &= self.follow(stage, i + 1, target, to, clip)
        return ok

    def positions(self, stage, notes):
        lines = self.stages[stage].lines
        for i, line in enumerate(lines):
            m = ASSIGNED.match(original(line))
            if not m or m[2] != 'gl_Position' or m[3] and 'z' not in m[3] or i in self.accepted[stage]:
                continue
            k = m[3][1:].index('z') if m[3] else 2
            self.seen.clear()
            if not self.plain_z(stage, i, m[4], k):
                notes.append(f'a clip space depth set by the {stage} program in an unknown way')
            source = self.copied(m[4], k)
            used = True
            self.seen.clear()
            if source and not source[0].startswith('in_') and source[0] != 'gl_in_Position':
                start = next((j + 1 for j in range(i - 1, -1, -1) if writes(lines[j], *source)), 0)
                used = self.follow(stage, start, *source, True)
            if not (used and self.follow(stage, i + 1, 'gl_Position', 'z', True)):
                notes.append(f'clip space depth used by the {stage} program')

    def depths(self, stage, notes):
        """The values of a depth buffer a program reads, and what it writes as depth."""
        lines = self.stages[stage].lines
        for i, line in enumerate(lines):
            if stage == 'fragment':
                for name in ('hlslcc_FragCoord', 'gl_FragCoord'):
                    if re.search(rf'(?<![\w.]){name}(\.[xyw]*z[xyzw]*)(?!\w)', line) and not line.lstrip().startswith('float4 hlslcc_FragCoord'):
                        self.seen.clear()
                        if not self.follow(stage, i, name, 'z', False):
                            notes.append('a raw depth value used in an unknown way')
            m = ASSIGNED.match(original(line))
            if m and m[2] == 'gl_FragDepth':
                self.seen.clear()
                if not self.raw_depth(stage, i, m[4], 0):
                    notes.append('SV_Depth written in an unknown way')
            sampled = re.search(r'\b\w*DepthTexture\w*\.(Sample|Load|Gather)\w*\(', line)
            if not sampled:
                continue
            if not m or not m[4].startswith(sampled[0]) or closing(m[4], len(sampled[0]) - 1) < 0 or not re.fullmatch(r'(\.[xyzw]+)?', m[4][closing(m[4], len(sampled[0]) - 1) + 1:]):
                if '_ZBufferParams' not in line:
                    notes.append('a raw depth value used in an unknown way')
                continue
            took = m[3][1:] if m[3] else 'xyzw'
            for c in took if sampled[1] == 'Gather' else took[0]:          # the depth is the first channel
                self.seen.clear()
                if not self.follow(stage, i + 1, m[2], c, False):
                    notes.append('a raw depth value used in an unknown way')


def unfold(stages):
    """Rewrites {stage: program} translated from OpenGL code. Returns what it could not recognise; the programs where that
    is do not compile for a reversed depth buffer, so that nothing is drawn wrong there."""
    made = Pass(stages)
    found = {s: [] for s in stages}
    last = next((s for s in LAST if s in stages), None)
    if last:
        shadow_bias(stages[last], made.accepted[last], found[last])
        clip_depth(stages[last], stages.get('fragment'), made.accepted[last])
    for s, program in stages.items():
        cube_shadow(program, made.accepted[s], found[s])
    for s in made.order:
        made.depths(s, found[s])
        if s in LAST:
            made.positions(s, found[s])
    for s, notes in found.items():
        if notes:
            stages[s].lines.insert(0, f'#if {GL}\n#error Only OpenGL draws this program as the original, its code has a depth use that was not recognised: {"; ".join(sorted(set(notes)))}\n#endif')
    return sorted({n for notes in found.values() for n in notes})


# What the code of a reversed depth buffer does that comes out differently where depth is not reversed. It is not rewritten, only named.
ONE_WAY = {'fog': r'\bunity_FogParams\.', 'a point light shadow': r'\b_LightProjectionParams\.', 'a shadow bias': r'\bunity_LightShadowBias\.',
           'SV_Depth': r':\s*SV_Depth', 'a depth texture': r'\w*DepthTexture\w*\.(Sample|Load|Gather)', 'the near or far plane': r'\b_ProjectionParams\.\w*[yz]',
           'the fragment depth': r'\b(gl|hlslcc)_FragCoord\.\w*z'}


def one_way(text):
    """The depth uses in the HLSL of one program that was made for a reversed depth buffer."""
    found = {name for name, pattern in ONE_WAY.items() if re.search(pattern, text)}
    taken = re.search(r'\bfloat4 _i(\d+)\w* : SV_POSITION', text)
    if taken and re.search(r'^void frag\(', text, re.M) and re.search(rf'\bv{taken[1]}\.\w*z', text):
        found.add('the fragment depth')
    made = re.search(r'\bfloat4 _o(\d+)\w* : SV_POSITION', text)
    if re.search(rf'\bgl_Position\.z\w* = ' + (rf'|(?<![\w.])(_vertex\.)?o{made[1]}\.z\w* = ' if made else ''), text):
        found.add('a position depth of its own')
    return found


def numbers(part):
    """The components that one argument of float2(..) gives, None for what is no literal: float2(0.5, r1.x) is no constant."""
    if re.fullmatch(r'-?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?', part):
        return [float(part)]
    swizzle = re.search(r'\.([xyzw]{1,4})$', part)
    return [None] * (len(swizzle[1]) if swizzle else 1)


def fixed_direction(text, opengl):
    """Where one program's HLSL has the direction of a texture built in: UNITY_UV_STARTS_AT_TOP, which the compiler folded.
    A program may also mean such a number as written, so this is only named, never rewritten. `opengl`: what it was made for."""
    found, sign = set(), 1 if opengl else -1
    made = re.search(r'\bfloat4 _o(\d+)\w* : SV_POSITION', text)
    positions = {'gl_Position', *([f'o{made[1]}'] if made else [])}
    constant = r'(?:float[234]\(([^()]*)\)|(-?\d*\.\d+))'
    for name in set(re.findall(rf'(?<![\w.])(?:{"|".join(positions)}) = (\w+);', text)) | positions:
        # the register holds the position until something else is put into its y, as ComputeScreenPos does with _ProjectionParams.x
        later = re.search(rf'(?<![\w.])(?:{"|".join(positions)}) = {name};', text)
        changed = re.compile(rf'^\s*{name}(\.[xzw]*y[zw]*)? = ', re.M).search(text, later.end() if later else 0)
        body = text[:changed.start() if changed and later else len(text)]
        held = rf'(?<![\w.]){name}\.([xyzw]{{1,4}})'
        for a, b, c in [m.groups() for m in re.finditer(rf'{held}(?: \*|,) {constant}', body)] + [(m[3], m[1], m[2]) for m in re.finditer(rf'{constant} \* {held}', body)]:
            values = [v for x in (b or c).split(',') for v in numbers(x.strip())]
            # A grab position: its y alone, with w beside it, or x and y as a pair where the compiler shares w * 0.5 with ComputeScreenPos
            if 'y' in a and values[min(a.index('y'), len(values) - 1)] == 0.5 * sign and (len(a) == 1 or 'w' in a or a == 'xy' and values[0] == 0.5):
                found.add('a screen position turned by a fixed number (ComputeGrabScreenPos)')
    # a mesh position says that the triangle is not made from the number
    if 'SV_VertexID' in text and re.search(r': TEXCOORD\d', text) and not re.search(r':\s*POSITION\d*\b', text) and not re.search(r'StructuredBuffer|ByteAddressBuffer|unity_MatrixVP|unity_ObjectToWorld', text):
        found.add('a texture coordinate made from the vertex number alone (GetFullScreenTriangleTexCoord)')
    return found
