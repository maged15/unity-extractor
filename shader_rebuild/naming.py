"""Put Unity's names back on d3dasm's register-level HLSL, keeping the shipped layout exactly.

d3dasm renders a stripped program with anonymous bindings -- `float4 cb0[15]` read as `cb0[5].xy`,
`t3`, `s2` -- which compiles to the same code but binds nothing in Unity: Unity sets constants,
textures and samplers by *name* from the compiled program's reflection, and uploads a constant in
the representation of its *declared type* (an int property lands as integer bits in an `int` field
and as a converted float in a `float` field). So every field is declared with the name, type and
byte offset Unity recorded for the shipped variant, and every register read is rewritten to the
field(s) it lands on, reinterpreted to the float bits the decompiled code expects.

Layout: named constant buffers use `packoffset` to the component. `$Globals` cannot be named in
HLSL; its fields are declared as ordered globals with `_pad*` scalars that force the packer onto the
shipped offsets (unused padding is not in Unity's parameter list, so it is never set).
Matrices are column-major, so register `base + k` is column k: component j of it is `M._m{j}{k}`.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass

LANES = 'xyzw'


class NamingError(Exception):
    pass


@dataclass
class Slot:
    """Where one 4-byte lane of one register lands."""
    param: object     # unity_shader.Param or None for an unnamed lane
    element: int      # array element (0 for non-arrays)
    column: int       # matrix column (0 for vectors)
    lane: int         # component within the field (vector) or row (matrix)


def _hlsl_scalar(kind: str) -> str:
    # A bool uniform is one 32-bit dword Unity writes as 0 or 1; declared `uint` it keeps those
    # bits opaque. Declared `bool`, fxc knows the value is 0/1, folds asfloat(1u) -- a denormal
    # -- to zero, and deletes every test of it (seen on _FLIR_Polarity in the FLIR blits).
    if kind.startswith('min'):          # `min16float` and kin, set by `_minimum_precision`
        return kind
    return {'float': 'float', 'half': 'float', 'int': 'int', 'short': 'int', 'uint': 'uint',
            'bool': 'uint'}[kind]


def _field_type(p) -> str:
    base = _hlsl_scalar(p.kind)
    if p.matrix:
        return f'{base}{p.rows}x{p.cols}'
    return base if p.cols == 1 else f'{base}{p.cols}'


def _field_decl(p) -> str:
    return f'{_field_type(p)} {p.name}' + (f'[{p.array}]' if p.array else '')


@dataclass
class StructArray:
    """An instancing-style array of structs (`unity_Builtins0Array[2]`) in a constant buffer."""
    name: str
    base: int          # first register
    stride: int        # registers per element
    count: int
    members: list      # unity_shader.Param, offsets relative to the element


def _struct_arrays(buffer) -> list[StructArray]:
    import unity_shader as us
    arrays = []
    for s in buffer.structs:
        members = []
        for m in s['params']:
            members.append(us.Param(name=m['name'], offset=m['index'], kind=us.PARAM_TYPES.get(m['param_type'], 'float'),
                                    rows=m['rows'] if m['is_matrix'] else 1, cols=m['cols'],
                                    array=m['array_size'], matrix=bool(m['is_matrix'])))
        arrays.append(StructArray(s['name'], s['index'] // 16, s['size'] // 16, max(s['array_size'], 1),
                                  sorted(members, key=lambda q: q.offset)))
    return arrays


class _Member:
    """A struct member addressed through one element, standing in for a Param in static reads."""

    def __init__(self, array: StructArray, element: str, member):
        self.__dict__.update(vars(member))
        self.name = f'{array.name}[{element}].{member.name}'


class BufferMap:
    """Register/lane -> field map of one constant buffer."""

    def __init__(self, buffer):
        self.buffer = buffer
        self.lanes: dict[tuple[int, int], Slot] = {}
        self.structs = _struct_arrays(buffer)
        for s in self.structs:
            for element in range(s.count):
                for m in s.members:
                    self._add(_Member(s, str(element), m), s.base + element * s.stride)
        for p in buffer.params.values():
            self._add(p, 0)

    def _add(self, p, base_register):
        if True:
            base, first = divmod(p.offset, 16)
            base += base_register
            first //= 4
            if p.matrix:
                columns = p.cols
                for element in range(max(p.array, 1)):
                    for column in range(columns):
                        register = base + element * columns + column
                        for row in range(p.rows):
                            self._put(register, row, Slot(p, element, column, row))
            elif p.array:
                for element in range(p.array):
                    for lane in range(p.cols):
                        self._put(base + element, lane, Slot(p, element, 0, lane))
            else:
                for lane in range(p.cols):
                    self._put(base, first + lane, Slot(p, 0, 0, lane))

    def _put(self, register, lane, slot):
        if lane > 3:
            raise NamingError(f'{self.buffer.name}: {slot.param.name} crosses a register boundary')
        if (register, lane) in self.lanes:
            other = self.lanes[(register, lane)].param.name
            raise NamingError(f'{self.buffer.name}: {slot.param.name} overlaps {other} at c{register}.{LANES[lane]}')
        self.lanes[(register, lane)] = slot

    by_register = False                 # whether some read goes through `_register_function`

    def indexable(self):
        """[(first register, registers, registers of an element, field)] of what a program can index, in order."""
        out = [(s.base, s.stride * s.count, s.stride, s) for s in self.structs]
        out += [(p.offset // 16, p.registers, p.cols if p.matrix else 1, p) for p in self.buffer.params.values() if p.array or p.matrix]
        return sorted(out, key=lambda f: f[0])

    def array_at(self, register):
        """The array (or matrix) field covering `register`, for dynamic indexing."""
        for p in self.buffer.params.values():
            base = p.offset // 16
            if (p.array or p.matrix) and base <= register < base + p.registers:
                return p
        return None


def _view(expr: str, p) -> str:
    """`expr`, a field access, reinterpreted as the float bits d3dasm's code reads."""
    scalar = 'float' if p is None else _hlsl_scalar(p.kind)
    if scalar.endswith('float'):
        return expr
    if scalar.startswith('min'):        # `asfloat` takes no 16 bit integers
        return f'asfloat(({scalar[5:]}){expr})'
    return f'asfloat({expr})'


def _lane_access(slot: Slot) -> str:
    p = slot.param
    index = f'[{slot.element}]' if p.array else ''
    if p.matrix:
        return f'{p.name}{index}._m{slot.lane}{slot.column}'
    if p.cols == 1:
        return f'{p.name}{index}'
    return f'{p.name}{index}.{LANES[slot.lane]}'


def _static_read(bmap: BufferMap, register: int, swizzle: str, unnamed: set) -> str:
    slots = []
    for letter in swizzle:
        lane = LANES.index(letter)
        slot = bmap.lanes.get((register, lane))
        if slot is None:
            unnamed.add((register, lane))
            slot = Slot(None, 0, 0, lane)
        slots.append(slot)
    params = {id(s.param) for s in slots}
    if len(params) == 1 and slots[0].param is not None:
        p = slots[0].param
        if p.matrix:
            index = f'[{slots[0].element}]' if p.array else ''
            if len({s.element for s in slots}) == 1:
                text = f'{p.name}{index}.' + ''.join(f'_m{s.lane}{s.column}' for s in slots)
                return _view(text, p)
        else:
            elements = {s.element for s in slots}
            if len(elements) == 1:
                index = f'[{slots[0].element}]' if p.array else ''
                if p.cols == 1 and not p.array:
                    text = p.name if len(slots) == 1 else f'{p.name}.' + 'x' * len(slots)
                elif p.cols == 1:
                    text = f'{p.name}{index}' if len(slots) == 1 else f'{p.name}{index}.' + 'x' * len(slots)
                else:
                    text = f'{p.name}{index}.' + ''.join(LANES[s.lane] for s in slots)
                return _view(text, p)
    parts = []
    for s in slots:
        if s.param is None:
            parts.append(_unnamed_name(bmap.buffer.name, register, s.lane))
        else:
            parts.append(_view(_lane_access(s), s.param))
    return parts[0] if len(parts) == 1 else f'float{len(parts)}({", ".join(parts)})'


def _unnamed_name(buffer_name, register, lane):
    return f'_unnamed_{_ident(buffer_name)}_c{register}{LANES[lane]}'


def _ident(name):
    return re.sub(r'\W', '', name) or 'Globals'


def _struct_read(bmap: BufferMap, s: StructArray, element: str, register: int, swizzle: str) -> str:
    """Register `register` (relative to the element) of `s[element]`, as float bits."""
    slots = []
    for letter in swizzle:
        lane = LANES.index(letter)
        hit = None
        for m in s.members:
            base, first = divmod(m.offset, 16)
            first //= 4
            if m.matrix:
                if base <= register < base + m.cols * max(m.array, 1) and lane < m.rows:
                    hit = Slot(_Member(s, element, m), (register - base) // m.cols, (register - base) % m.cols, lane)
            elif m.array:
                if base <= register < base + m.array and lane < m.cols:
                    hit = Slot(_Member(s, element, m), register - base, 0, lane)
            elif register == base and first <= lane < first + m.cols:
                hit = Slot(_Member(s, element, m), 0, 0, lane - first)
        if hit is None:
            raise NamingError(f'{s.name}: nothing at element register {register} lane {letter}')
        slots.append(hit)
    parts = [_view(_lane_access(x), x.param) for x in slots]
    if len({id(x.param) for x in slots}) == 1:
        p = slots[0].param
        index = f'[{slots[0].element}]' if p.array else ''
        if p.matrix:
            return _view(f'{p.name}{index}.' + ''.join(f'_m{x.lane}{x.column}' for x in slots), p)
        if p.cols > 1:
            return _view(f'{p.name}{index}.' + ''.join(LANES[x.lane] for x in slots), p)
    return parts[0] if len(parts) == 1 else f'float{len(parts)}({", ".join(parts)})'


_SCALED = re.compile(r'(.+) (<<|\*) (\d+)')
_SCALED_LEFT = re.compile(r'(\d+) \* (\w*\(.+\)|\w+(?:\.[xyzw])?)')
_VECTOR_SCALED = re.compile(r'(.+)\.([xyzw]{2,4}) \* int\d\(([\d, ]+)\)')


def _scale(op: str, amount: str) -> int:
    return 1 << int(amount) if op == '<<' else int(amount)


def _one_term(expr: str) -> bool:
    """Whether it is one name, call or bracket, so that `* 2` behind it means all of it: `a + b * 2` is not twice `a + b`."""
    depth = 0
    for c in expr:
        depth += (c in '([') - (c in ')]')
        if depth < 0 or c == ' ' and not depth:
            return False
    return not depth


def _whole(expr: str) -> str:
    if not _one_term(expr):
        raise NamingError(f'{expr!r} is scaled only in part')
    return expr


def _element_index(text: str, index: str, stride: int) -> str:
    """The element expression E behind a struct-array register index scaled by `stride`.

    Unity's instancing code indexes `Array[i]` as register `i * stride + member`, which the
    decompiler shows as `cbN[idx + member]` with `idx` spelled one of: `E << s` / `E * n` (inline or
    through a variable), a lane of `E.xx * int2(a, b)` when two arrays of different strides share
    the index, or `E` itself for single-register structs.
    """
    inline = re.fullmatch(r'\((.+) (<<|\*) (\d+)\)', index)
    if inline:
        if _scale(inline.group(2), inline.group(3)) != stride:
            raise NamingError(f'inline index {index} does not scale by the stride {stride}')
        return _whole(inline.group(1))
    var = re.fullmatch(r'(\w+)(?:\.([xyzw]))?', index)
    if not var:
        if stride == 1:
            return index
        raise NamingError(f'struct index {index!r} is neither a variable nor a scaled expression')
    defs = re.findall(r'^\s*' + re.escape(var.group(1)) + r' = (.+);$', text, re.M)
    if len(defs) != 1 or len(re.findall(rf'(?<![\w.]){var.group(1)}(?:\.[xyzw]+)?(?: (?:[-+*/%|&^]|<<|>>)?= |\+\+|--)', text)) != 1:
        if stride == 1:
            return index
        raise NamingError(f'index {var.group(1)} is not set in one place')
    rhs = defs[0].strip()
    if var.group(2):
        vec = _VECTOR_SCALED.fullmatch(rhs)
        if vec:
            lane = 'xyzw'.index(var.group(2))
            strides = [int(x) for x in vec.group(3).split(',')]
            if strides[lane] != stride:
                raise NamingError(f'{index} scales by {strides[lane]}, struct stride is {stride}')
            return _whole(f'{vec.group(1)}.{vec.group(2)[lane]}')
        if stride == 1:
            return index
        raise NamingError(f'index {index} = {rhs} is not a scaled element index')
    left = _SCALED_LEFT.fullmatch(rhs)
    if left and int(left.group(1)) == stride and _one_term(left.group(2)):
        return left.group(2)
    m = _SCALED.fullmatch(rhs)
    if m and _scale(m.group(2), m.group(3)) == stride:
        return _whole(m.group(1))
    if stride == 1:
        return index
    raise NamingError(f'index {index} = {rhs} is not a scaled element index')


TURNED = '(0u - '                   # how an index is written that is taken away from a constant


def _dynamic_read(bmap: BufferMap, index_expr: str, register: int, swizzle: str, text: str = '') -> str:
    """A read at a computed register. The constant beside the index does not prove the field: the compiler writes `B[i - 1]` as
    `cb[i + (start of B) - 1]`, a register of the field before B. Where that is possible the read goes by register."""
    try:
        return _field_read(bmap, index_expr, register, swizzle, text)
    except NamingError:
        bmap.by_register = True
        return f'{_at(bmap)}({index_expr}{f" + {register}" if register else ""}).{swizzle}'


def _at(bmap: BufferMap) -> str:
    return f'_{_ident(bmap.buffer.name)}_at'


def _field_read(bmap: BufferMap, index_expr: str, register: int, swizzle: str, text: str) -> str:
    fields = bmap.indexable()
    here = next((f for f in fields if f[0] <= register < f[0] + f[1]), None)
    turned = index_expr.startswith(TURNED)
    if here is None or here[1] < 2 or turned and fields[0] is not here or not turned and register - here[0] >= here[2] and fields[-1] is not here:
        raise NamingError(f'{bmap.buffer.name}: the field of a computed register is not certain')
    base, _, stride, p = here
    delta = register - base
    if isinstance(p, StructArray):
        element = _element_index(text, index_expr, stride)
        return _struct_read(bmap, p, f'{element} + {delta // stride}' if delta >= stride else element, delta % stride, swizzle)
    if p.matrix:
        if not p.array or any(LANES.index(c) >= p.rows for c in swizzle):
            raise NamingError(f'a computed column of {p.name}')
        element = _element_index(text, index_expr, p.cols)
        return _view(f'{p.name}[{element}{f" + {delta // p.cols}" if delta >= p.cols else ""}].' + ''.join(f'_m{LANES.index(c)}{delta % p.cols}' for c in swizzle), p)
    index = index_expr if delta == 0 else f'{index_expr} + {delta}'
    letters = swizzle if p.cols > 1 else 'x' * len(swizzle)
    if any(LANES.index(c) >= p.cols for c in swizzle):
        raise NamingError(f'{bmap.buffer.name}: dynamic read .{swizzle} beyond {p.name}')
    text = f'{p.name}[{index}]'
    if not (p.cols == 1 and len(swizzle) == 1):
        text += f'.{letters}'
    return _view(text, p)


def _register_function(bmap: BufferMap, unnamed: set) -> list[str]:
    """The whole buffer by register, for reads whose field only the running program knows. Beyond the end is 0, as on Direct3D."""
    out = [f'float4 {_at(bmap)}(uint i)', '{']
    size = (bmap.buffer.size + 15) // 16
    blocks = {base: (count, stride, p) for base, count, stride, p in bmap.indexable()}
    register = 0
    while register < size:
        count, stride, p = blocks.get(register, (1, 1, None))
        near = f'i - {register}u' if register else 'i'
        if p is None:
            out.append(f'\tif (i == {register}u) return {_static_read(bmap, register, "xyzw", unnamed)};')
        else:
            last = register + count - 1                              # what follows an array may share its last register
            if any((last, n) not in bmap.lanes or bmap.lanes[last, n].param is not bmap.lanes[last, 0].param for n in range(4) if (last, 0) in bmap.lanes):
                out.append(f'\tif (i == {last}u) return {_static_read(bmap, last, "xyzw", unnamed)};')
            columns = []
            for k in range(stride):
                lanes = [bmap.lanes.get((register + k, n)) for n in range(4)]
                texts = ['0.0' if s is None else _view(_lane_access(s), s.param) for s in lanes]
                if isinstance(p, StructArray):
                    texts = [t.replace(f'{p.name}[0]', f'{p.name}[e]', 1) for t in texts]
                elif p.array:
                    texts = [t.replace(f'{p.name}[0]', f'{p.name}[e]', 1) for t in texts]
                columns.append(f'float4({", ".join(texts)})')
            out += [f'\tif ({near} < {count}u)', '\t{', f'\t\tuint e = ({near}) / {stride}u;' if stride > 1 else f'\t\tuint e = {near};']
            out += [f'\t\tif (({near}) % {stride}u == {k}u) return {c};' for k, c in enumerate(columns[:-1])]
            out += [f'\t\treturn {columns[-1]};', '\t}']
        register += count
    return [*out, '\treturn 0.0;', '}']


def _below_four(text: str) -> bool:
    """True for `a & 3u` and `a % 4u` where `a` is one name or bracket, so that nothing binds otherwise than it looks."""
    def whole(t):                                                                 # one pair of brackets around everything
        depth = 0
        return t[0] == '(' and all((depth := depth + (c == '(') - (c == ')')) > 0 for c in t[:-1]) and t[-1] == ')' and depth == 1
    while whole(text):
        text = text[1:-1]
    m = re.fullmatch(r'(.+) (?:& [1-3]u?|% [1-4]u)', text)
    return bool(m and (re.fullmatch(r'[\w.]+', m[1]) or whole(m[1])))


def _dynamic_lane(bmap: BufferMap, index: str, at: int) -> str:
    """One value at a computed place, counted in single values from `at`: a row and a column of a matrix, or a component of a vector.
    The place may be in a later register than `at`, where one number stands for both the register and the component."""
    register, lane = divmod(at, 4)
    p = bmap.array_at(register)
    if lane == 0 and p is not None and (p.matrix or p.array and p.cols > 1):
        small = _below_four(index)                                                # it stays in the register
        first = register - p.offset // 16
        row, step = (index, '') if small else (f'({index}) & 3u', f'(({index}) >> 2u)')
        n = f'{step} + {first}u' if step and first else step or f'{first}'
        if not p.matrix:
            return _view(f'{p.name}[{n}][{row}]', p)
        if not p.array:
            return _view(f'{p.name}[{row}][{n}]', p)
        element, column = (f'({n}) / {p.cols}u', f'({n}) % {p.cols}u') if step else divmod(first, p.cols)
        return _view(f'{p.name}[{element}][{row}][{column}]', p)
    slots = [bmap.lanes.get((register, n)) for n in range(lane, 4)]
    p = slots[0] and slots[0].param
    if p is None or p.matrix or p.cols < 2 or slots[0].lane:
        raise NamingError(f'{bmap.buffer.name}: computed component at c{register}.{LANES[lane]} of no matrix or vector')
    return _view(f'{p.name}{f"[{slots[0].element}]" if p.array else ""}[{index}]', p)


def _undeclared_arrays(maps: dict, hlsl: str) -> None:
    """Declare the registers that a program reads at a computed place although Unity records no field there, such as
    a `float3x3` or a `row_major` matrix."""
    import unity_shader as us
    for slot, register in {(int(m[1]), int(m[2])) for m in re.finditer(r'(?<![\w.])cb(\d+)\[[^\[\]]*[A-Za-z_][^\[\]]*\+ (\d+)\]', hlsl)}:
        bmap = maps.get(slot)
        if bmap is None or bmap.array_at(register) or any(s.base <= register < s.base + s.stride for s in bmap.structs):
            continue
        used = {r for r, _ in bmap.lanes}
        first = last = register
        while first and first - 1 not in used:
            first -= 1
        while last + 1 not in used and (last + 2) * 16 <= bmap.buffer.size:
            last += 1
        if register in used:
            continue
        buffer = copy.copy(bmap.buffer)
        name = f'_unnamed_{_ident(buffer.name)}_c{first}'
        buffer.params = {**buffer.params, name: us.Param(name=name, offset=first * 16, kind='float', rows=1, cols=4, array=last - first + 1, matrix=False)}
        maps[slot] = BufferMap(buffer)


def _match_bracket(text, start):
    depth = 0
    for i in range(start, len(text)):
        if text[i] == '[':
            depth += 1
        elif text[i] == ']':
            depth -= 1
            if depth == 0:
                return i
    raise NamingError('unbalanced brackets')


_CB_REF = re.compile(r'(?<![\w.])cb(\d+)\[')
_SWIZZLE = re.compile(r'\.([xyzw]{1,4})(?![\w])')


def rewrite_reads(body: str, maps: dict[int, BufferMap], unnamed: dict) -> str:
    static = _rewrite(body, maps, unnamed, dynamic=False, context='')
    return _rewrite(static, maps, unnamed, dynamic=True, context=static)


def _rewrite(body: str, maps: dict[int, BufferMap], unnamed: dict, dynamic: bool, context: str) -> str:
    out = []
    pos = 0
    while True:
        m = _CB_REF.search(body, pos)
        if not m:
            out.append(body[pos:])
            return ''.join(out)
        slot = int(m.group(1))
        close = _match_bracket(body, m.end() - 1)
        index_text = body[m.end():close].strip()
        # the index expression may itself read constant buffers
        index_text = _rewrite(index_text, maps, unnamed, dynamic, context)
        sw = _SWIZZLE.match(body, close + 1)
        swizzle = sw.group(1) if sw else 'xyzw'
        end = sw.end() if sw else close + 1
        bmap = maps.get(slot)
        if bmap is None:
            raise NamingError(f'cb{slot} has no Unity binding')
        if re.fullmatch(r'\d+', index_text):
            if dynamic:
                raise NamingError('static read survived the static pass')
            text = _static_read(bmap, int(index_text), swizzle, unnamed.setdefault(slot, set()))
        elif not dynamic:
            out.append(body[pos:m.end()] + index_text + body[close:end])
            pos = end
            continue
        else:
            single = re.fullmatch(r'(?:\((.+) \+ (\d+)u\)|(.+)) >> 2u', index_text)
            if single and body[end:end + 1] == '[':              # the register and the component from one number
                text = _dynamic_lane(bmap, single[1] or single[3], int(single[2] or 0))
                end = _match_bracket(body, end) + 1
            else:
                tail = re.fullmatch(r'(.*\S)\s*\+\s*(\d+)', index_text)
                expr, register = (tail.group(1), int(tail.group(2))) if tail else (index_text, 0)
                text = _dynamic_read(bmap, expr, register, swizzle, context)
        out.append(body[pos:m.start()])
        out.append(f'({text})' if (' ' in text and not text.startswith(('float', 'asfloat'))) else text)
        pos = end


def _sampler_name(bits: int) -> str:
    """An inline sampler name Unity decodes back to `bits`: filter (bits 0-1), wrap per axis (2-7),
    compare (8), anisotropy as log2 of the level (9-11: aniso2 = 1 ... aniso16 = 4)."""
    filt = ('point', 'linear', 'trilinear')[bits & 3] if (bits & 3) < 3 else 'linear'
    wraps = [(bits >> s) & 3 for s in (2, 4, 6)]
    names = ('repeat', 'clamp', 'mirror', 'mirroronce')
    if len(set(wraps)) == 1:
        wrap = names[wraps[0]]
    else:
        wrap = '_'.join(f'{names[w]}{axis}' for w, axis in zip(wraps, 'uvw'))
    compare = '_compare' if bits & 0x100 else ''
    aniso_log2 = (bits >> 9) & 7
    aniso = f'_aniso{1 << aniso_log2}' if aniso_log2 else ''
    return f'sampler_{filt}_{wrap}{compare}{aniso}'


_PRECISION = re.compile(r'^// minimum precision: cb(\d+)\[(\d+)\]\.([xyzw]) (min\w+)\n', re.M)


def _minimum_precision(maps: dict, hlsl: str) -> str:
    """Declare the fields a program reads at a minimum precision with that type, so that it compiles to the same
    reads. Unity records such a field as a plain float; only the program's operands tell. Returns `hlsl` without
    d3dasm's notes."""
    import unity_shader as us
    notes = {}
    for slot, register, lane, keyword in _PRECISION.findall(hlsl):
        notes.setdefault(int(slot), {})[int(register), LANES.index(lane)] = keyword
    for slot in notes.keys() & maps.keys():
        buffer = copy.copy(maps[slot].buffer)
        buffer.params = dict(buffer.params)
        for name, p in buffer.params.items():
            first, offset = divmod(p.offset, 16)
            read = {keyword for (register, lane), keyword in notes[slot].items()
                    if first <= register < first + p.registers and (p.matrix or p.array or offset // 4 <= lane < offset // 4 + p.cols)}
            read = {k for k in read if k.endswith('float') == (_hlsl_scalar(p.kind) == 'float')}
            if read:
                buffer.params[name] = copy.copy(p)
                buffer.params[name].kind = min(read)          # `min10float` where both widths are read
        covered = BufferMap(buffer).lanes
        for (register, lane), keyword in sorted(notes[slot].items()):
            if (register, lane) not in covered:               # a field Unity does not record, such as a `min16int`
                name = _unnamed_name(buffer.name, register, lane)
                buffer.params[name] = us.Param(name=name, offset=register * 16 + lane * 4, kind=keyword, rows=1, cols=1, array=0, matrix=False)
        maps[slot] = BufferMap(buffer)
    return _PRECISION.sub('', hlsl)


def buffer_declarations(buffer, slot: int, unnamed: set) -> list[str]:
    params = sorted(buffer.params.values(), key=lambda p: p.offset)
    extra = [(r * 16 + lane * 4, _unnamed_name(buffer.name, r, lane)) for r, lane in sorted(unnamed)]
    if buffer.name == '$Globals':
        return _globals(params, extra)
    lines = [f'cbuffer {buffer.name} : register(b{slot})', '{']
    for s in _struct_arrays(buffer):
        members = ' '.join(f'{_field_decl(m)};' for m in s.members)
        at = f' : packoffset(c{s.base})'
        lines.append(f'    struct {{ {members} }} {s.name}[{s.count}]{at};')
    for p in params:
        r, byte = divmod(p.offset, 16)
        if (p.array or p.matrix) and byte:
            raise NamingError(f'{buffer.name}: {p.name} is an array/matrix off a register boundary')
        component = '' if (p.array or p.matrix) else f'.{LANES[byte // 4]}'
        lines.append(f'    {_field_decl(p)} : packoffset(c{r}{component});')
    for offset, name in extra:
        r, byte = divmod(offset, 16)
        lines.append(f'    float {name} : packoffset(c{r}.{LANES[byte // 4]});')
    lines.append('};')
    return lines


def _size(p) -> int:
    """Bytes a field spans; an array's or matrix's last register is not padded."""
    if p.matrix:
        return (max(p.array, 1) * p.cols - 1) * 16 + p.rows * 4
    if p.array:
        return (p.array - 1) * 16 + p.cols * 4
    return p.cols * 4


def _globals(params, extra) -> list[str]:
    """`$Globals` fields as ordered globals, padded so the packer lands on the shipped offsets.

    HLSL packs globals in declaration order: scalars and vectors into the current register when
    they fit, arrays and matrices from the next register boundary. Padding with scalars (and whole
    registers ahead of an aligned field) reproduces any legal layout exactly.
    """
    fields = [(p.offset, _field_decl(p) + ';', _size(p), bool(p.array or p.matrix)) for p in params]
    fields += [(offset, f'float {name};', 4, False) for offset, name in extra]
    # fxc does not put full and minimum precision into one register: the padding there is narrow as well
    narrow = {p.offset // 16 for p in params if p.kind.startswith('min')}
    def pad(at):
        return f'{"min16float" if at // 16 in narrow else "float"} _pad{at};'
    fields.sort()
    lines, pos = [], 0
    for offset, decl, size, aligned in fields:
        if offset < pos:
            raise NamingError(f'$Globals: field at {offset} overlaps the previous one (ends at {pos})')
        if aligned:
            if offset % 16:
                raise NamingError('$Globals: array or matrix off a register boundary')
            while pos % 16 and pos < offset:
                lines.append(pad(pos))
                pos += 4
            while pos < offset:
                lines.append(f'float4 _pad{pos}x4;')           # another name than the scalar: the programs of a pass share their globals
                pos += 16
        else:
            while pos < offset:
                lines.append(pad(pos))
                pos += 4
        lines.append(decl)
        pos = offset + size
    return lines


_DECL_CB = re.compile(r'cbuffer cb(\d+)_buffer : register\(b\d+\)\s*\{\s*float4 cb\d+\[(\d+)\];\s*\};\n?')
_DECL_SAMPLER = re.compile(r'^(SamplerState|SamplerComparisonState) s(\d+) : register\(s\d+\);$', re.M)
_DECL_TEXTURE = re.compile(r'^(\w+(?:<[^>]*>)?) t(\d+) : register\(t\d+\);$', re.M)


def name_program(hlsl: str, params) -> tuple[str, dict]:
    """Rewrite one d3dasm program with Unity's parameter names. Returns (hlsl, report)."""
    slot_names = {slot: name for name, slot in params.bindings.items()}
    maps = {}
    for m in _DECL_CB.finditer(hlsl):
        slot = int(m.group(1))
        name = slot_names.get(slot)
        if name is None or name not in params.buffers:
            raise NamingError(f'cb{slot} has no Unity constant buffer')
        maps[slot] = BufferMap(params.buffers[name])

    # Buffer blocks become one placeholder at the first block's position; reads are rewritten
    # first because they decide which unnamed lanes the declarations must still cover.
    placeholder = '\x00BUFFERS\x00'
    first = True

    def hold(m):
        nonlocal first
        keep = placeholder if first else ''
        first = False
        return keep

    hlsl = _minimum_precision(maps, hlsl)
    _undeclared_arrays(maps, hlsl)
    text = _DECL_CB.sub(hold, hlsl)
    unnamed: dict[int, set] = {}
    text = rewrite_reads(text, maps, unnamed)

    textures = {t['index']: name for name, t in params.textures.items()}
    buffers_srv = {slot: name for name, slot in params.buffers_srv.items()}
    samplers = {}
    for name, t in params.textures.items():
        if t['sampler'] is not None and t['sampler'] >= 0:
            samplers.setdefault(t['sampler'], 'sampler' + name)
    for slot, bits in sorted(params.samplers.items()):
        name = _sampler_name(bits)
        # two slots can hold the same inline state (the shipped source named them apart);
        # Unity reads only the filter/wrap tokens, so a slot suffix keeps both
        if name in samplers.values():
            name = f'{name}_s{slot}'
        samplers.setdefault(slot, name)
    uavs = {slot: name for name, slot in params.uavs.items()}

    def texture(m):
        slot = int(m.group(2))
        name = textures.get(slot) or buffers_srv.get(slot)
        if name is None:
            raise NamingError(f't{slot} has no Unity texture or buffer')
        return f'{m.group(1)} {name} : register(t{slot});'

    def sampler(m):
        slot = int(m.group(2))
        if slot not in samplers:
            raise NamingError(f's{slot} has no Unity sampler')
        return f'{m.group(1)} {samplers[slot]} : register(s{slot});'

    text = _DECL_TEXTURE.sub(texture, text)
    text = _DECL_SAMPLER.sub(sampler, text)
    renames = {f't{slot}': name for slot, name in textures.items()}
    renames.update({f't{slot}': name for slot, name in buffers_srv.items()})
    renames.update({f's{slot}': name for slot, name in samplers.items()})
    renames.update({f'u{slot}': name for slot, name in uavs.items()})
    text = re.sub(r'(?<![\w.])(?<!register\()([tsu]\d+)(?!\w)', lambda m: renames.get(m.group(1), m.group(1)), text)

    decls = []
    for slot in sorted(maps):
        function = _register_function(maps[slot], unnamed.setdefault(slot, set())) if maps[slot].by_register else []
        decls.extend(buffer_declarations(maps[slot].buffer, slot, unnamed.get(slot, set())) + function)
    text = text.replace(placeholder, '\n'.join(decls) + '\n') if maps else text
    report = {'unnamed_lanes': {f'cb{s}': sorted(f'c{r}{LANES[l]}' for r, l in v) for s, v in unnamed.items() if v}}
    return text, report
