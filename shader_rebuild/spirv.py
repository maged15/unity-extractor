"""Vulkan programs of a build, back to HLSL.

A SPIR-V module lists typed values. Each one becomes an expression; it is written out as a statement
only where it has to be, namely when it is used twice or when something it reads is about to change.
Unity strips the names from the module, so those come from the parameter record beside the program.
"""
from __future__ import annotations

import re
import struct
from dataclasses import replace

import cross
import smolv
from naming import _sampler_name
from cross import AXES, COORDS, E, T, Resource, Unsupported, Writer, lowered, num, plain_loops

SEMANTICS = ['POSITION0', 'NORMAL0', 'TANGENT0', 'COLOR0', *(f'TEXCOORD{i}' for i in range(8)), 'BLENDWEIGHT0', 'BLENDINDICES0']       # UnityEngine.Rendering.VertexAttribute
VOID = T('void', 1, (), 'void')
BINARY = {128: '+', 129: '+', 130: '-', 131: '-', 132: '*', 133: '*', 134: '/', 135: '/', 136: '/', 137: '%', 138: '%', 142: '*', 164: '==', 165: '!=', 166: '||', 167: '&&', 170: '==', 171: '!=', 172: '>', 173: '>', 174: '>=', 175: '>=', 176: '<', 177: '<', 178: '<=', 179: '<=',
          180: '==', 182: '!=', 183: '!=', 184: '<', 186: '>', 188: '<=', 190: '>=', 194: '>>', 195: '>>', 196: '<<', 197: '|', 198: '^', 199: '&'}
UNORDERED = {185: '>=', 187: '<=', 189: '>', 191: '<'}          # true for what is not a number, which HLSL says by turning the opposite over
UNSIGNED = {134, 137, 172, 174, 176, 178, 194}                      # these read their operands as unsigned,
SIGNED = {135, 138, 173, 175, 177, 179, 195}                        # and these as signed, whatever their type says
ONE = {126: '-', 127: '-', 168: '!', 200: '~'}
CALLS = {154: 'any', 155: 'all', 156: 'isnan', 157: 'isinf', 148: 'dot', 141: 'fmod', 140: 'fmod', 204: 'reversebits', 205: 'countbits', 207: 'ddx', 208: 'ddy', 209: 'fwidth', 210: 'ddx_fine', 211: 'ddy_fine', 213: 'ddx_coarse', 214: 'ddy_coarse', 215: 'fwidth'}
GLSL = {1: 'round', 2: 'round', 3: 'trunc', 4: 'abs', 5: 'abs', 6: 'sign', 7: 'sign', 8: 'floor', 9: 'ceil', 10: 'frac', 11: 'radians', 12: 'degrees', 13: 'sin', 14: 'cos', 15: 'tan', 16: 'asin', 17: 'acos', 18: 'atan', 19: 'sinh', 20: 'cosh', 21: 'tanh', 25: 'atan2', 26: 'pow', 27: 'exp',
        28: 'log', 29: 'exp2', 30: 'log2', 31: 'sqrt', 32: 'rsqrt', 37: 'min', 38: 'min', 39: 'min', 40: 'max', 41: 'max', 42: 'max', 43: 'clamp', 44: 'clamp', 45: 'clamp', 46: 'lerp', 48: 'step', 49: 'smoothstep', 50: 'mad', 66: 'length', 67: 'distance', 68: 'cross', 69: 'normalize', 71: 'reflect',
        73: 'firstbitlow', 74: 'firstbithigh', 75: 'firstbithigh', 79: 'min', 80: 'max', 81: 'clamp'}
ATOMICS = {229: 'Exchange', 230: 'CompareExchange', 234: 'Add', 235: 'Add', 236: 'Min', 237: 'Min', 238: 'Max', 239: 'Max', 240: 'And', 241: 'Or', 242: 'Xor', 232: 'Add', 233: 'Add'}
BUILT = {0: 'gl_Position', 1: 'gl_PointSize', 3: 'gl_ClipDistance', 7: 'gl_PrimitiveID', 8: 'gl_InvocationID', 11: 'gl_TessLevelOuter', 12: 'gl_TessLevelInner', 13: 'gl_TessCoord', 9: 'gl_Layer', 15: 'gl_FragCoord', 17: 'gl_FrontFacing', 18: 'gl_SampleID', 22: 'gl_FragDepth', 26: 'gl_WorkGroupID', 27: 'gl_LocalInvocationID', 28: 'gl_GlobalInvocationID', 29: 'gl_LocalInvocationIndex', 42: 'gl_VertexIndex', 43: 'gl_InstanceIndex'}
STAGE = {0: 'vertex', 1: 'hull', 2: 'domain', 3: 'geometry', 4: 'fragment', 5: 'compute'}
SHAPES_IN = {19: 'points', 20: 'lines', 21: 'lines_adjacency', 22: 'triangles', 23: 'triangles_adjacency'}       # execution modes
# Vulkan's picture is upside down, so its winding is the reverse of what the same OpenGL program says, which `tess` speaks.
TESSELLATION = {1: ('spacing', 'equal_spacing'), 2: ('spacing', 'fractional_even_spacing'), 3: ('spacing', 'fractional_odd_spacing'), 4: ('winding', 'ccw'),
                5: ('winding', 'cw'), 10: ('point_mode', True), 22: ('shape', 'triangles'), 24: ('shape', 'quads'), 25: ('shape', 'isolines')}
SHAPES_OUT = {27: 'points', 28: 'line_strip', 29: 'triangle_strip'}
IMAGE_ITEM = {1: 'float4', 2: 'float4', 3: 'float', 4: 'float4', 6: 'float2', 7: 'float2', 9: 'float', 13: 'float2', 15: 'float', 24: 'int', 25: 'int2', 33: 'uint', 35: 'uint2'}


def slot(index):
    """(descriptor set, binding) of a parameter record's index: stages << 24, typed buffer << 23, set << 16, binding."""
    index &= 0xffffffff
    return index >> 16 & 0x7f, index & 0xffff


class Names:
    """What the parameter record says about each binding."""

    def __init__(self, params, attributes=None):
        self.textures, self.samplers, self.blocks, self.buffers = {}, {}, {}, {}
        self.attributes = attributes or {}
        for name, t in params.textures.items():
            self.textures[slot(t['index'])] = name
            if t['sampler'] is not None and t['sampler'] >= 0:
                self.samplers.setdefault(slot(t['sampler']), name)
        for index, bits in params.samplers.items():
            self.samplers[slot(index)] = _sampler_name(bits).removeprefix('sampler')
        for name, index in params.bindings.items():
            self.blocks[slot(index)] = (name, params.buffers.get(name))
        for name, index in [*params.buffers_srv.items(), *params.uavs.items()]:
            self.buffers[slot(index)] = name


class Vulkan(Writer):
    plain_samples = False               # a lookup outside a fragment program takes the first mip level
    turned = True                       # Unity's Vulkan programs draw upside down
    killed = ('discard;',)              # how a program ends that throws its pixel away

    def __init__(self, words, names, flips=True, located=False):
        super().__init__('', '')
        self.located = located              # whether varyings are named by their location alone
        self.flips = flips                  # whether this vertex or geometry program turns its positions upside down
        self.private, self.shown = {}, set()
        self.names = names
        self.code = []
        at = 5
        while at < len(words):
            n = words[at] >> 16
            if not n:
                break
            self.code.append((words[at] & 0xffff, words[at + 1:at + n]))
            at += n
        self.types, self.val, self.uses = {}, {}, {}
        self.decor, self.fields, self.label = {}, {}, {}
        self.reads, self.left = {}, {}
        self.narrow, self.operands = set(), []          # values HLSL computes at reduced precision; those the one at hand takes
        self.blocks, self.local, self.constant = {}, [], set()
        self.count_names = 0
        self.kept = {}                                  # value -> its variable
        self.tables = {}                                # variable of a function that is a constant table -> its text
        self.undefined = {a[1] for op, a in self.code if op == 1}
        self.empty = {a[1] for op, a in self.code if op in (1, 46)}
        self.changed = self.changed_in_part()
        self.module()

    def changed_in_part(self):
        """The variables that are written other than as a whole: an element of theirs, or by a function they are handed to."""
        inside, out = {}, set()
        for op, a in self.code:
            if op in (65, 66, 83):
                inside[a[1]] = inside.get(a[2], a[2])
            elif op in (62, 63, 228) and a[0] in inside:
                out.add(inside[a[0]])
            elif op in ATOMICS and op != 227:
                out.add(inside.get(a[2], a[2]))
            elif op == 57:
                out |= {inside.get(x, x) for x in a[3:]}
        return out

    # ---- the module's head
    def text_of(self, words):
        raw = b''.join(struct.pack('<I', w) for w in words)
        return raw[:raw.index(b'\0')].decode('latin1')

    def module(self):
        entry, functions, now = None, [], None
        named = {}
        for op, a in self.code:
            if op == 54:
                now = [(op, a)]
                functions.append(now)
            elif now is not None:
                now.append((op, a))
            elif op == 15:
                self.stage = STAGE.get(a[0])
                if self.stage is None:
                    raise Unsupported('programs of an unknown stage')
                entry = a[1]
            elif op == 16 and self.stage == 'geometry':
                self.input_shape = SHAPES_IN.get(a[1], self.input_shape)
                self.output_shape = SHAPES_OUT.get(a[1], self.output_shape)
                if a[1] == 0:
                    self.instances = a[2]
                elif a[1] == 26:
                    self.max_vertices = a[2]
            elif op == 16 and self.stage == 'hull' and a[1] == 26:
                self.points = a[2]
            elif op == 16 and self.stage in ('hull', 'domain') and a[1] in TESSELLATION:
                self.tess.update([TESSELLATION[a[1]]])
            elif op == 16 and a[1] == 9:
                self.early = True
            elif op == 16 and a[1] == 17:
                self.group = tuple(a[2:5])
            elif op == 5:
                named[a[0]] = self.text_of(a[1:])
            elif op == 71:
                self.decor.setdefault(a[0], {})[a[1]] = a[2:]
            elif op == 72:
                self.fields.setdefault(a[0], {}).setdefault(a[1], {})[a[2]] = a[3:]
        self.named = named
        for f in functions:
            for op, a in f:
                self.count(op, a)
        self.low_textures = self.sampled_low()
        late = []
        for op, a in self.code:
            if op == 54:
                break
            if 19 <= op <= 33:
                self.types[a[0]] = (op, a[1:])
            elif 41 <= op <= 51:
                self.val[a[1]] = self.const(op, self.typed(a[0]), a[2:])
                self.constant.add(a[1])
            elif op == 1:
                self.val[a[1]] = self.zero(self.typed(a[0]))
                self.constant.add(a[1])
            elif op == 59:
                late.append(a)
        for a in late:
            self.outside(a)
        for f in sorted(functions, key=lambda f: f[0][1][1] == entry):
            self.function(f, f[0][1][1] == entry)

    def sampled_low(self):
        """The texture variables that are read only at reduced precision. The mark on the results says so: a `sampler2D`
        carries one on the variable and none on what it returns, and declared `min16float` it would sample at 16 bits."""
        origin, results = {}, {}
        for op, a in self.code:
            if op in (61, 65, 66, 83, 86, 100):
                origin[a[1]] = origin.get(a[2], a[2])
            elif 87 <= op <= 97:
                results.setdefault(origin.get(a[2]), []).append(0 in self.decor.get(a[1], {}))
        if None in results:                 # an image that cannot be traced to its variable
            return set()
        return {v for v, marks in results.items() if all(marks)}

    OPERANDS = {12: 4, 61: 2, 65: 2, 66: 2, 79: 2, 80: 2, 81: 2, 82: 2}

    def count(self, op, a):
        """How often each value is used."""
        u = self.uses
        if op in (54, 55, 56, 59, 246, 247, 248, 249, 253, 252, 255):
            return
        if op == 62:
            ids = a[:2]
        elif op == 250:
            ids = a[:1]
        elif op == 251:
            ids = a[:1]
        elif op == 254:
            ids = a
        elif op == 12:
            ids = a[4:]
        elif op == 79:
            ids = a[2:4]
        elif op == 81:
            ids = a[2:3]
        elif op == 82:
            ids = a[2:4]
        elif op == 245:
            ids = a[2::2]
        elif op == 61:
            ids = a[2:3]
        elif 87 <= op <= 98:
            k = 5 if op in (89, 90, 93, 94, 96, 97) else 4
            ids = a[2:k] + a[k + 1:]
        elif op == 99:
            ids = a[:3]
        elif op in (224, 225):
            return
        else:
            ids = a[2:]
        for i in ids:
            u[i] = u.get(i, 0) + 1

    def typed(self, i):
        op, a = self.types[i]
        if op == 19:
            return VOID
        if op == 20:
            return num('bool')
        if op == 21:
            if a[0] != 32:
                raise Unsupported(f'{a[0]}-bit integers')
            return num('int' if a[1] else 'uint')
        if op == 22:
            if a[0] != 32:
                raise Unsupported(f'{a[0]}-bit floats')
            return num('float')
        if op == 23:
            return num(self.typed(a[0]).base, a[1])
        if op == 25:
            dim = {0: '1D', 1: '2D', 2: '3D', 3: 'Cube', 5: 'Buffer'}.get(a[1])
            if dim is None:
                raise Unsupported('image shape')
            return T('image', 1, (), 'tex', dict(dim=dim, array=bool(a[3]), ms=bool(a[4]), shadow=a[2] == 1, image=a[5] == 2, base=self.typed(a[0]).base, item=IMAGE_ITEM.get(a[6]) if a[5] == 2 else None))
        if op == 26:
            return T('SamplerState', 1, (), 'sampler')
        if op == 27:
            t = self.typed(a[0])
            t.info['joined'] = True
            return t
        if op in (28, 29):
            t = self.typed(a[0])
            n = int(re.sub('[uU]$', '', self.val[a[1]].text), 0) if op == 28 else 0
            return T(t.base, t.n, (n, *t.dims), t.kind, t.info)
        if op == 30:
            return T(f'Struct{i}', 1, (), 'struct', {'id': i})
        if op == 32:
            t = self.typed(a[1])
            return T(t.base, t.n, t.dims, t.kind, {**t.info, 'place': a[0], 'to': a[1]})
        raise Unsupported(f'type {op}')

    def const(self, op, t, a):
        if op in (41, 48):
            return E('true', t)
        if op in (42, 49):
            return E('false', t)
        if op == 46:
            return self.zero(t)
        if op in (43, 50):
            v = a[0]
            if t.base == 'float':
                return self.real(v)
            if t.base == 'int':
                v -= (v & 1 << 31) * 2
                return E('int(0x80000000)' if v == -1 << 31 else str(v), t, v >= 0)
            return E(f'{v}u', t)
        if op in (44, 51):
            parts = [self.val[x] for x in a]
            if t.dims or t.kind == 'struct':
                return E('{' + ', '.join(p.text for p in parts) + '}', t, True, ('list', parts))
            if len({p.text for p in parts}) == 1:
                return E(f'({t.text}){parts[0].p}', t, False)
            return E(f'{t.text}({", ".join(p.text for p in parts)})', t)
        raise Unsupported('constant')

    def real(self, bits):
        v, = struct.unpack('<f', struct.pack('<I', bits))
        if v != v or v in (float('inf'), float('-inf')) or bits and not bits & 0x7f800000:       # a denormal would be flushed
            return E(f'asfloat(0x{bits:08x}u)', num('float'))
        for d in range(6, 18):
            s = f'{v:.{d}g}'
            if struct.pack('<f', float(s)) == struct.pack('<f', v):
                break
        return E(s if re.search('[.e]', s) else s + '.0', num('float'), not s.startswith('-'))

    def sided(self, base, signed):
        """The signed or unsigned integer type as wide as `base`."""
        return 'int' if signed else 'uint'

    def zero(self, t):
        if t.dims and t.dims[0]:
            part = self.zero(replace(t, dims=t.dims[1:]))
            return E('{' + ', '.join([part.text] * t.dims[0]) + '}', t, True, ('list', [part] * t.dims[0]))
        if t.dims or t.kind == 'struct':
            raise Unsupported('empty value')
        z = {'float': '0.0', 'bool': 'false', 'uint': '0u'}.get(t.base, '0')
        return E(z if t.n == 1 else f'({t.text}){z}', t, t.n == 1)

    def constants_of(self, i):
        return re.sub('[uU]$', '', self.val[i].text)

    # ---- variables outside functions
    def struct_fields(self, i, params, base=0):
        """Members of a constant buffer's struct, named by their offsets. `params`: (its values, the structs in it)."""
        known, inner = params
        out = {}
        self.order = getattr(self, 'order', {})
        order = self.order[i] = []
        for k, m in enumerate(self.types[i][1]):
            off = self.fields[i][k][35][0]
            t = self.relaxed(self.typed(m), i, k)
            p = known.get(off + base)
            name = p['name'] if p else inner[off]['name'] if off in inner else f'_unused_{off}'
            if t.kind == 'struct':
                part = inner.get(off)
                s = f'{name}_Type'
                self.structs[s] = self.struct_fields(t.info['id'], ({p['index']: p for p in part['params']} if part else {}, {}))
                self.shown.add(s)
                t = T(s, 1, t.dims, 'struct', t.info)
            elif p and p['is_matrix'] and t.dims and t.n > 1:
                if t.dims[0] % p['cols']:
                    raise Unsupported(f'matrix {name}')
                name = f'hlslcc_mtx{p["rows"]}x{p["cols"]}{name}'
            order.append(name)
            out[name] = t
        return out

    def outside(self, a):
        i, place = a[1], a[2]
        t = self.typed(a[0])
        d = self.decor.get(i, {})
        where = (d.get(34, [0])[0], d.get(33, [0])[0])
        if t.kind == 'tex':
            name = self.names.textures.get(where) or self.names.buffers.get(where)
            if not name:
                raise Unsupported(f'unnamed texture {where}')
            t.info['plain'] = name
            if i in self.low_textures:
                t = lowered(t, ('mediump',))
            self.texture(name, t)
            self.val[i] = E(name, t)
        elif t.kind == 'sampler':
            name = self.names.samplers.get(where)
            if not name:
                raise Unsupported(f'unnamed sampler {where}')
            self.val[i] = E(name, t)
        elif place in (2, 12) and t.kind == 'struct':
            i_type = t.info['id']
            if place == 12 or 3 in self.decor.get(i_type, {}):
                self.storage(i, i_type, where)
                return
            name, params = self.names.blocks.get(where, (None, None))
            if name is None:
                raise Unsupported(f'unnamed constant buffer {where}')
            s = f'{name}_Block'
            known = {p.offset: dict(name=p.name, rows=p.rows, cols=p.cols, is_matrix=p.matrix) for p in params.params.values()} if params else {}
            self.structs[s] = self.struct_fields(i_type, (known, {x['index']: x for x in params.structs} if params else {}))
            rows = [self.field(n, f) for n, f in self.structs[s].items()]
            if re.fullmatch(r'[VPGHD]?Globals\d*|\$Globals', name):
                for (text, short), n in zip(rows, self.structs[s]):
                    self.resources[n] = Resource(n, 'uniform', f'{text};')
                    self.used.add(n)
            else:
                self.resources[name] = Resource(name, 'block', '\n'.join([f'cbuffer {name}', '{', *(f'\t{r[0]};' for r in rows), '}']))
            self.val[i] = E('', T(s, 1, (), 'struct', {'id': i_type}))
        elif place in (1, 3):
            self.val[i] = self.boundary(i, t, d, place == 3)
        elif place == 4:
            name = f'shared{i}'
            if t.kind == 'struct':
                self.plain_struct(f'{name}_Item', t.info['id'])
                t = T(f'{name}_Item', 1, t.dims, 'struct', t.info)
            self.resources[name] = Resource(name, 'shared', f'groupshared {t.text} {name}{"".join(f"[{x}]" for x in t.dims)};')
            self.val[i] = E(name, t)
        elif place == 6:
            t = self.relaxed(t, i)
            name = self.fresh(t)
            first = self.val[a[3]] if len(a) > 3 and a[3] not in self.empty else None
            if first is not None:
                written = i in self.changed or any(op == 62 and x[0] == i for op, x in self.code)
                self.lines.append(f'static {"" if written else "const "}{t.text} {name}{"".join(f"[{x}]" for x in t.dims)} = {first.text};')
            else:
                self.private[name] = t                               # `static`: 0 at first
            self.val[i] = E(name, t)
        else:
            raise Unsupported(f'variable in storage {place}')

    def relaxed(self, t, i, member=None):
        """`t` at the reduced precision that RelaxedPrecision (decoration 0) asks of `i` or of its member."""
        marks = self.decor.get(i, {}) if member is None else self.fields.get(i, {}).get(member, {})
        return lowered(t, ('mediump',)) if 0 in marks else t

    def fresh(self, t):
        self.count_names += 1
        return f'{ {"float": "r", "int": "i", "uint": "u", "bool": "b"}.get(t.base, "s")}{self.count_names}'

    def plain_struct(self, s, i):
        """A structure whose members have no names of their own."""
        self.structs[s] = {}
        self.order = getattr(self, 'order', {})
        order = self.order[i] = []
        for k, m in enumerate(self.types[i][1]):
            n = 'value' if not k else f'value{k}'
            self.widened |= 0 in self.fields.get(i, {}).get(k, {})
            self.structs[s][n] = self.typed(m)
            order.append(n)
        self.shown.add(s)

    def storage(self, i, i_type, where):
        name = self.names.buffers.get(where)
        if not name:
            raise Unsupported(f'unnamed buffer {where}')
        member = self.types[i_type][1][0]
        t = self.typed(member)
        counted = re.fullmatch(r'(.+)_origX\d+X_counterBuf', name)
        if counted and not t.dims:                                   # the hidden counter of an append or consume buffer
            self.val[i] = E(name, T('uint', 1, (), 'num', {'buffer': True, 'whole': True}), True, ('counter', counted[1]))
            return
        rw = 24 not in self.fields.get(i_type, {}).get(0, {})
        if t.kind == 'struct':
            s = f'{name}_Item'
            self.plain_struct(s, t.info['id'])
            self.resources[name] = Resource(name, 'buffer', f'{"RW" if rw else ""}StructuredBuffer<{s}> {name};', rw)
            self.val[i] = E(name, T(s, 1, (0,), 'struct', {'id': t.info['id'], 'buffer': True, 'whole': True}))
        elif t.base == 'uint' and t.n == 1:
            self.resources[name] = Resource(name, 'raw', f'{"RW" if rw else ""}ByteAddressBuffer {name};', rw)
            self.val[i] = E(name, T('uint', 1, (0,), 'num', {'buffer': True, 'whole': True}), True, ('raw',))
        else:
            raise Unsupported(f'buffer {name}')

    def boundary(self, i, t, d, out):
        """An input or output of the stage."""
        if t.kind == 'struct' and t.dims:                            # gl_in
            self.corners('gl_in_Position', 'SV_Position', num('float', 4), '')
            return E('gl_in_Position', T('gl_PerVertex', 1, t.dims, 'struct', {'id': t.info['id'], 'vertex': True, 'corner': True}))
        if t.kind == 'struct':                                       # gl_PerVertex
            self.system('gl_Position')
            return E('', T('gl_PerVertex', 1, (), 'struct', {'id': t.info['id'], 'vertex': True}))
        if 11 in d:
            name = BUILT.get(d[11][0])
            if name is None or name in ('gl_PointSize', 'gl_ClipDistance'):
                raise Unsupported(f'built-in {d[11][0]}')
            if name.startswith('gl_TessLevel') or name == 'gl_TessCoord':
                self.system(name)
                return E(name, self.private[name])
            if name == 'gl_PrimitiveID' and self.stage == 'geometry' and not out:
                name = 'gl_PrimitiveIDIn'
            self.system(name)
            return E(name, T(self.private[name].base, self.private[name].n))
        if d.get(31, [0])[0]:
            raise Unsupported('packed varyings')
        at = d[30][0]
        t = self.relaxed(t, i)
        if self.stage == 'fragment' and out:
            sem = f'SV_Target{at}'
        elif self.stage == 'vertex' and not out:
            sem = self.names.attributes.get(at)
            if sem is None:
                raise Unsupported(f'vertex input {at} has no channel')
        else:
            m = None if self.located else re.fullmatch(r'[a-z]+_([A-Z]+\d+)', self.named.get(i, ''))
            sem = m[1] if m else f'TEXCOORD{at + 10}'
        name = f'{"out" if out else "in"}_{sem}'
        if self.stage in ('hull', 'domain'):
            if not out and t.dims and 15 not in d:
                self.reach = max([self.reach, *(int(self.constants_of(a[3])) for op, a in self.code if op in (65, 66) and a[2] == i and a[3] in self.constant)])
            self.control(name, t, '', out, at, 15 in d, sem)
            return E(name, self.private.get(name, t))
        if self.stage == 'geometry' and not out:
            self.corners(name, sem, t, 'nointerpolation' if 14 in d else '', at)
            return E(name, self.private[name])
        self.port(name, sem, t, 'nointerpolation' if 14 in d else 'noperspective' if 13 in d else 'centroid' if 16 in d else '', out, at)
        return E(name, t)

    # ---- functions
    def function(self, code, main):
        self.scope_names, self.local, self.pending = set(), [], {}
        ret = self.typed(code[0][1][0])
        args = []
        self.blocks, now = {}, None
        for op, a in code[1:]:
            if op == 55:
                t = self.typed(a[0])
                name = self.fresh(t)
                self.widened |= 0 in self.decor.get(a[1], {})
                self.val[a[1]] = E(name, t)
                self.reads[a[1]] = {name}
                args.append(f'{"inout " if t.info.get("place") == 7 else ""}{t.text} {name}{"".join(f"[{d}]" for d in t.dims)}')
            elif op == 248:
                now = self.blocks[a[0]] = []
                first = a[0] if len(self.blocks) == 1 else first
            elif op != 56:
                now.append((op, a))
        for body in self.blocks.values():
            for op, a in body:
                if op == 245:
                    t = self.relaxed(self.typed(a[0]), a[1])
                    name = self.fresh(t)
                    self.local.append((name, t))
                    self.val[a[1]] = E(name, t)
        stores = {}
        for body in self.blocks.values():
            for op, a in body:
                if op in (62, 65, 57):
                    for x in a[:1] if op == 62 else a[2:3] if op == 65 else a[3:]:
                        stores.setdefault(x, []).append((op, a))
        self.stores = stores
        head = len(self.lines)
        name = 'gl_main' if main else f'fn{code[0][1][1]}'
        self.functions[code[0][1][1]] = (name, ret)
        self.depth = 1
        self.flow(first, [])
        self.depth = 0
        lines = plain_loops('\n'.join(self.lines[head:])).split('\n')
        if main and self.stage == 'geometry' and self.turned:
            lines = self.unflipped(lines)
        if main and self.stage in ('vertex', 'domain') and self.flips:
            if lines[-1].strip() == 'return;':
                lines.pop()
            if lines[-1].strip() != 'gl_Position.y = -gl_Position.y;':
                raise Unsupported('vertex program without the Vulkan flip')
            lines.pop()                                              # Direct3D does not need it
            if any(x.strip() == 'return;' for x in lines):
                raise Unsupported('vertex program with an early return')
        elif lines and lines[-1].strip() == 'return;':
            lines.pop()
        declared = [f'\t{"static const " if n in self.tables else ""}{t.text} {n}{"".join(f"[{d}]" for d in t.dims)}{" = " + self.tables[n] if n in self.tables else ""};' for n, t in self.local]
        self.lines[head:] = [f'{ret.text} {name}({", ".join(args)})', '{', *declared, *lines, '}']

    def unflipped(self, lines):
        """A geometry program turns every vertex over before it appends it and back afterwards, which Direct3D does not need."""
        flip, out, turned = 'gl_Position.y = -gl_Position.y;', [], False
        for line in lines:
            if turned and line.strip() == flip:
                turned = False
                continue
            turned = line.strip() == 'gs_stream.Append(gl_vertex());'
            if turned:
                if not out or out[-1].strip() != flip:
                    raise Unsupported('geometry program without the Vulkan flip')
                out.pop()
            out.append(line)
        return out

    def flow(self, at, around):
        """Statements from block `at` on. `around`: ('loop', where it ends), ('next', its last part), ('again', its first block),
        ('case', where the switch ends, ..), ('end', where the two ways of an `if` meet), innermost last."""
        while True:
            for k in range(len(around) - 1, -1, -1):
                what, target, *flag = around[k]
                if target != at:
                    continue
                if what in ('end', 'case'):
                    if what == 'case':
                        self.out('break;')
                    return
                if what in ('loop', 'again'):
                    inner = next((x for x in reversed(around[k:]) if x[0] == 'case'), None)
                    if inner:                                        # HLSL's `break` and `continue` in a switch are the switch's own
                        inner[2][what] = True
                        self.out(f'{inner[3]}{what} = true;')
                        self.out('break;')
                    else:
                        self.out('break;' if what == 'loop' else 'continue;')
                    return
                if what == 'next':
                    around = around[:k] + around[k + 1:]
                    break
            block = self.blocks[at]
            merge = loop = None
            if any(op == 246 for op, _ in block):
                loop = next(a[:2] for op, a in block if op == 246)
                self.out('[loop]')
                self.out('while (true)')
                self.out('{')
                self.depth += 1
                around = [*around, ('loop', loop[0]), ('again', at), *([('next', loop[1])] if loop[1] != at else [])]
            for op, a in block[:-1]:
                if op == 247:
                    merge = a[0]
                elif op == 245:
                    self.reads[a[1]] = {self.val[a[1]].text}
                    self.arrived(a[1])
                elif op != 246:
                    self.instruction(op, a)
            op, a = block[-1]
            cond = self.use(a[0]) if op in (250, 251, 254) else None
            self.settle()
            follow = None
            if op == 249:
                self.edge(at, a[0])
                follow = a[0]
            elif op == 250:
                self.two_ways(at, cond, a, around if merge is None else [*around, ('end', merge)])
                follow = merge
            elif op == 251:
                self.many_ways(at, cond, a, merge, around)
                follow = merge
            elif op in (252, 4416):
                for line in self.killed:
                    self.out(line)
            elif op == 253:
                self.out('return;')
            elif op == 254:
                self.out(f'return {cond.text};')
            elif op != 255:
                raise Unsupported(f'block ending {op}')
            if loop:
                if follow is not None:
                    self.flow(follow, around)
                self.depth -= 1
                self.out('}')
                around = around[:next(k for k, x in enumerate(around) if x == ('loop', loop[0]))]
                follow = loop[0]
            if follow is None or not self.reached(follow):
                return
            at = follow

    def arrived(self, i):
        """The value `i`, which depends on the way taken, has its value of this turn."""

    def reached(self, at):
        """Whether a block is more than the mark for a place no way leads to."""
        return [op for op, _ in self.blocks[at]] != [255]

    def edge(self, source, target):
        """Hands over the values that depend on the way taken."""
        moves = []
        for op, a in self.blocks[target]:
            if op == 245:
                v = next((v for v, f in zip(a[2::2], a[3::2]) if f == source), None)
                if v is None:
                    raise Unsupported('a way without its value')
                if v in self.undefined:
                    continue                                         # undefined on this way
                name = self.val[a[1]].text
                text = self.fit(self.use(v), dict(self.local)[name])
                if text != name:
                    moves.append((name, text))
        for k, (name, text) in enumerate(moves):
            if any(re.search(rf'\b{name}\b', later) for _, later in moves[k + 1:]):          # they change places
                t = dict(self.local)[name]
                held = []
                for n, x in moves:
                    tmp = self.fresh(t)
                    self.local.append((tmp, dict(self.local)[n]))
                    self.out(f'{tmp} = {x};')
                    held.append((n, tmp))
                moves = held
                break
        for name, text in moves:
            self.out(f'{name} = {text};')

    def arm(self, source, target, around):
        keep, self.lines = self.lines, []
        self.depth += 1
        self.edge(source, target)
        self.flow(target, around)
        self.depth -= 1
        made, self.lines = self.lines, keep
        return made

    def two_ways(self, at, cond, a, around):
        if cond.text in ('true', 'false') or a[1] == a[2]:
            taken = a[1 if cond.text != 'false' else 2]
            self.edge(at, taken)
            return self.flow(taken, around)
        yes, no = self.arm(at, a[1], around), self.arm(at, a[2], around)
        test = f'if ({cond.text})'
        if not yes:
            yes, no, test = no, yes, f'if (!{cond.p})'
        if yes:
            self.out(test)
            self.out('{')
            self.lines += yes
            self.out('}')
        if no:
            self.out('else')
            self.out('{')
            self.lines += no
            self.out('}')
        return None

    def many_ways(self, at, cond, a, merge, around):
        self.count_names += 1
        left = {}
        case = ('case', merge, left, f'b{self.count_names}_')
        begun = len(self.lines)
        self.out(f'switch ({cond.text})')
        self.out('{')
        cases = {}
        for v, target in [*zip(a[2::2], a[3::2]), (None, a[1])]:
            cases.setdefault(target, []).append(v)
        for target, values in cases.items():
            made = self.arm(at, target, [*around, case])
            if values == [None] and [x.strip() for x in made] == ['break;']:
                continue                                             # a `default` that does nothing
            for v in values:
                self.out('default:' if v is None else f'case {v - (v >> 31 << 32) if cond.t.base == "int" else v}:')
            self.out('{')
            self.lines += made
            if not re.match(r'(break|return)\b', made[-1].strip() if made else ''):
                self.depth += 1
                self.out('break;')
                self.depth -= 1
            self.out('}')
        self.out('}')
        for what in ('loop', 'again'):
            if left.get(what):
                name = f'{case[3]}{what}'
                self.local.append((name, num('bool')))
                self.lines.insert(begun, '\t' * self.depth + f'{name} = false;')
                outer = next(x for x in reversed(around) if x[0] in ('case', what))
                self.out(f'if ({name})')
                self.out('{')
                self.depth += 1
                if outer[0] == 'case':
                    outer[2][what] = True
                    self.out(f'{outer[3]}{what} = true;')
                    self.out('break;')
                else:
                    self.out('break;' if what == 'loop' else 'continue;')
                self.depth -= 1
                self.out('}')

    # ---- values
    def use(self, i):
        e = self.val.get(i)
        if e is None:
            raise Unsupported(f'value {i}')
        if i in self.pending:
            self.left[i] -= 1
            if self.left[i] <= 0:
                self.pending.pop(i)
        self.operands.append(i)
        self.seen |= self.reads.get(i, set())
        return e

    seen = frozenset()

    def give(self, i, e, simple=False):
        """The value of `i`; written out now when it is used more than once and is more than a name."""
        self.val[i] = e
        self.reads[i] = set(self.seen)
        n = self.uses.get(i, 0)
        if not n:
            return
        self.left[i] = n
        self.pending[i] = True
        if n > 1 and not simple and e.t.kind == 'num':
            self.keep(i)

    def keep(self, i):
        """One variable for each value: a block written twice sets the same one, which is what comes after both reads."""
        e = self.val[i]
        if e.t.kind != 'num' or e.t.info.get('place') is not None:
            return
        if i not in self.kept:
            t = self.relaxed(T(e.t.base, e.t.n, e.t.dims), i)
            self.kept[i] = self.fresh(t), t
            self.local.append(self.kept[i])
        name, t = self.kept[i]
        text = self.fit(e, t)
        self.out(f'{name} = {text if not t.low or e.t.low else f"({t.text})" + E(text, t, e.atom).p};')
        self.val[i] = E(name, T(e.t.base, e.t.n, e.t.dims, low=t.low))
        self.reads[i] = set()
        self.pending.pop(i, None)
        if not t.low:
            self.narrow.discard(i)

    def fit(self, e, to):
        """`e` as what is assigned to a `to`. A reduced value says that it widens: where `to` is one of the registers that
        hold integer bits, `asuint` is put around it, and that takes no 16 bit floats."""
        if e.t.low and e.t.base == 'float' and not to.low:
            return f'({num("float", e.t.n).text}){e.p}'
        return e.text

    def changing(self, name):
        """`name` is about to change: write out what still waits to read it."""
        for i in list(self.pending):
            if name in self.reads[i]:
                self.keep(i)

    def constant_read(self, e):
        """Whether the text of a value reads the same wherever it stands."""
        return False

    def settle(self):
        """The end of a block: whatever later blocks need gets a name now."""
        for i in list(self.pending):
            e = self.val[i]
            if self.reads[i] or not (re.fullmatch(r'[\w.]+', e.text) or self.constant_read(e)):
                self.keep(i)

    def root(self, e):
        return re.match(r'\w*', e.text)[0]

    def swizzle(self, e, idx):
        s = ''.join(AXES[k] for k in idx)
        if e.t.n == 1:
            return e if len(s) == 1 else E(f'{e.p}.{"x" * len(s)}', replace(num(e.t.base, len(s)), low=e.t.low))
        if s == AXES[:e.t.n]:
            return e
        m = re.fullmatch(r'(.*\w)\.([xyzw]{2,4})', e.text) if e.atom else None
        if m and len(m[2]) == e.t.n:
            return E(f'{m[1]}.{"".join(m[2][AXES.index(c)] for c in s)}', replace(num(e.t.base, len(s)), low=e.t.low))
        return E(f'{e.p}.{s}', replace(num(e.t.base, len(s)), low=e.t.low))

    def cast(self, e, base):
        if e.t.base == base:
            return e
        if re.fullmatch(r'\d+u?', e.text) and base in ('int', 'uint') and e.t.base in ('int', 'uint'):
            return E(e.text.rstrip('u') + ('u' if base == 'uint' else ''), num(base))
        if e.t.low and e.t.base != 'float':             # `asint` takes no 16 bit integers: widen, which keeps the value
            wide = num('uint' if e.t.base == 'uint' else 'int', e.t.n)
            e = E(f'({wide.text}){e.p}', wide, False)
            return self.cast(e, base)
        if e.t.low and e.t.base == 'float':             # nor 16 bit floats
            return E(f'as{base}(({num("float", e.t.n).text}){e.p})', num(base, e.t.n))
        return E(f'as{base}({e.text})', num(base, e.t.n))

    def pointer(self, i, a):
        base = self.val[a[0]]
        self.seen = set(self.reads.get(a[0], ()))
        e = base
        for k in a[2:] if base.t.info.get('whole') else a[1:]:           # a buffer's block has one member, the array
            if e.t.kind == 'struct' and not e.t.dims:
                n = int(self.val[k].text.rstrip('u'))
                if e.t.info.get('vertex'):
                    what = self.fields[e.t.info['id']][n][11][0]
                    if what != 0:
                        raise Unsupported(f'built-in {BUILT.get(what, what)}')
                    e = E(e.text if e.t.info.get('corner') else 'gl_Position', num('float', 4))
                    continue
                e = self.member(e, self.order[e.t.info['id']][n])
                continue
            c = self.val[k]
            fixed = re.fullmatch(r'\d+u?', c.text)
            if e.t.kind == 'num' and not e.t.dims and not e.special and fixed:
                e = self.swizzle(e, [int(c.text.rstrip('u'))])
                continue
            c = self.use(k)
            e2 = self.index(e, E(c.text.rstrip('u') if fixed else c.text, c.t))
            e2.t.info = {k: v for k, v in {**e.t.info, **e2.t.info}.items() if k != 'whole'}
            e = e2
        e = E(e.text, replace(e.t, info={**e.t.info, 'place': 1}), e.atom, e.special)
        self.val[i] = e
        self.reads[i] = self.seen | {self.root(e)}
        if self.uses.get(i, 0) and any(x not in (self.root(e),) for x in self.seen):
            self.left[i] = self.uses[i]

    def precision(self, i, op):
        """Notes a result that RelaxedPrecision marks and HLSL computes at full: it follows what goes into an operation."""
        e = self.val[i]
        follows = not 86 <= op <= 107 and self.operands and all(x in self.narrow or x in self.constant or self.val[x].t.low for x in self.operands)
        if e.t.low or follows:
            self.narrow.add(i)
            if i in self.pending and not e.t.low and e.t.kind == 'num' and op not in (109, 110, 111, 112, 124):
                self.val[i] = replace(e, t=lowered(e.t, ('mediump',)))              # still an expression, which has the type of its parts
        elif 0 in self.decor.get(i, {}) and e.t.kind == 'num' and e.t.base != 'bool':
            self.widened = True

    def apart(self, x, y):
        """Two numbers that differ, neither of them NaN."""
        if x.t.n != 1:
            raise Unsupported('ordered comparison of vectors')
        return E(f'({x.p} < {y.p} || {x.p} > {y.p})', num('bool'))

    def instruction(self, op, a):
        self.seen, self.operands = set(), []
        if op in (8, 317, 0):
            return
        if op == 224 and self.stage == 'hull':
            return self.out('barrier();')
        if op in (218, 219):
            return self.out('gs_stream.Append(gl_vertex());' if op == 218 else 'gs_stream.RestartStrip();')
        if op == 59:
            t = self.relaxed(self.typed(a[0]), a[1])
            st = self.stores.get(a[1], [])
            name = self.fresh(t)
            only = [x for x in st if x[0] == 62]
            if t.dims and len(only) == 1 and self.val.get(only[0][1][1], E('', t)).special[:1] == ('list',) and only[0][1][1] in self.constant and a[1] not in self.changed:
                self.tables[name] = self.val[only[0][1][1]].text
                self.fixed = getattr(self, 'fixed', set()) | {a[1]}
            self.local.append((name, t))
            self.val[a[1]] = E(name, t)
            self.reads[a[1]] = set()
            if len(a) > 3:                                           # its first value
                first = self.val[a[3]]
                self.fill(name, first) if first.special[:1] == ('list',) else self.out(f'{name} = {self.fit(first, t)};')
            return
        if op in (65, 66):
            return self.pointer(a[1], a[2:])
        if op == 68:                                                 # the length of a buffer's array
            self.val[a[1]] = E(self.count_helper(self.val[a[2]].text), self.typed(a[0]))
            self.reads[a[1]] = set()
            return
        if op == 62:
            return self.store(a)
        if op == 61:
            e = self.val[a[2]]
            if e.t.kind in ('tex', 'sampler'):
                self.val[a[1]] = e
                return
            self.seen = set(self.reads.get(a[2], ())) | {self.root(e)}
            t = self.typed(a[0])
            if t.kind == 'struct' or t.dims:
                raise Unsupported('whole struct or array read')
            if e.t.info.get('buffer'):
                self.seen.add('memory')
            self.give(a[1], E(e.text, replace(num(t.base, t.n), low=e.t.low), e.atom), simple=bool(re.fullmatch(r'[\w.]+(\[\d+\])?(\.[\w.]+)?', e.text)))
            return self.precision(a[1], op)
        if op == 57:
            name, t = self.functions[a[2]]
            args = []
            for x in a[3:]:
                args.append(self.val[x].text)
                self.changing(self.root(self.val[x]))
            call = f'{name}({", ".join(args)})'
            if t.kind == 'void':
                return self.out(call + ';')
            self.give(a[1], E(call, t))
            if a[1] in self.pending:
                self.keep(a[1])
            return None
        if op in (224, 225):                                         # what was read before a barrier stays before it
            self.settle()
        if op == 224:
            return self.out('GroupMemoryBarrierWithGroupSync();')
        if op == 225:
            return self.out({'256': 'GroupMemoryBarrier();'}.get(self.val[a[1]].text.rstrip('u'), 'AllMemoryBarrier();'))
        if op == 99:
            tex, c, v = self.use(a[0]), self.use(a[1]), self.use(a[2])
            item = self.item(tex.t.info)
            n = int(item[-1]) if item[-1].isdigit() else 1
            self.changing('memory')
            return self.out(f'{tex.text}[({num("uint", c.t.n).text}){c.p}] = {self.swizzle(v, range(n)).text};')
        if op in ATOMICS:
            return self.atomic_op(op, a)
        if op == 228:
            p, v = self.val[a[0]], self.use(a[3])
            self.changing('memory')
            return self.store_text(p, v)
        t = self.typed(a[0])
        simple = False
        r = a[2:]
        if op == 181:
            e = self.apart(self.use(r[0]), self.use(r[1]))
            e = E('!' + e.text, e.t, False)
        elif op in UNORDERED:
            x, y = self.use(r[0]), self.use(r[1])
            e = E(f'!({x.p} {UNORDERED[op]} {y.p})', t, False)
        elif op in BINARY:
            x, y = self.use(r[0]), self.use(r[1])
            if op in UNSIGNED or op in SIGNED:
                want = self.sided(x.t.base, op in SIGNED)
                x, y = self.cast(x, want), y if op >= 194 else self.cast(y, want)
            elif op not in (164, 165, 166, 167) and 'int' in x.t.base and op < 180:
                y = y if op >= 194 else self.cast(y, x.t.base)
            elif op in (197, 198, 199):
                y = self.cast(y, x.t.base)
            text = f'{x.p} {BINARY[op]} {y.p}'
            base = 'bool' if 164 <= op <= 191 else x.t.base
            e = E(text, num(base, max(x.t.n, y.t.n)), False)
            e = e if base == t.base else self.cast(e, t.base)
        elif op in ONE:
            x = self.use(r[0])
            e = E(f'{ONE[op]}{x.p}', num(x.t.base, x.t.n), False)
            e = e if x.t.base == t.base else self.cast(e, t.base)
        elif op == 141:
            x, y = self.use(r[0]), self.use(r[1])
            self.helpers.add('gl_mod')
            e = E(f'gl_mod({x.text}, {y.text})', t)
        elif op == 212:
            e = E(f'(abs(ddx_fine({self.val[r[0]].text})) + abs(ddy_fine({self.use(r[0]).text})))', t)
        elif op in CALLS:
            args = [self.use(x) for x in r]
            e = E(f'{CALLS[op]}({", ".join(x.text for x in args)})', num('float' if t.base == 'float' else 'bool' if t.base == 'bool' else args[0].t.base if op == 204 else 'uint', t.n))
            e = e if e.t.base == t.base else self.cast(e, t.base)
        elif op == 12:
            e = self.extended(t, r[1], [self.use(x) for x in r[2:]])
        elif op == 124:
            x = self.use(r[0])
            e = self.cast(x, t.base)
            simple = e is x
        elif op in (109, 110, 111, 112):
            x = self.use(r[0])
            x = self.cast(x, self.sided(x.t.base, op == 111)) if op in (111, 112) else x
            to = num(t.base if op in (111, 112) else self.sided(t.base, op == 110), t.n)
            e = E(f'({to.text}){x.p}', to, False)
            e = e if e.t.base == t.base else self.cast(e, t.base)
        elif op == 169:
            c, x, y = (self.use(k) for k in r)
            e = cross.chosen(c, x, y)
            e.t = replace(e.t, base=t.base, n=t.n)
        elif op == 79:
            e, simple = self.shuffle(t, r)
        elif op == 80:
            if t.kind == 'struct':
                raise Unsupported('built struct')
            if t.dims:                                               # taken apart where it is stored: what it reads may change until then
                for x in r:
                    if x in self.pending and self.reads[x]:
                        self.keep(x)
                self.val[a[1]], self.reads[a[1]] = E('{}', t, True, ('list', [self.use(x) for x in r])), set()
                return None
            parts = [self.use(x) for x in r]
            e = E(f'{parts[0].p}.{"x" * t.n}', t) if len({p.text for p in parts}) == 1 and parts[0].t.n == 1 and not re.fullmatch(r'-?[\d.e+-]+u?', parts[0].text) else E(f'{t.text}({", ".join(p.text for p in parts)})', t)
        elif op == 81:
            x = self.use(r[0])
            if x.t.kind != 'num' or x.t.dims or len(r) != 2:
                raise Unsupported('part of a struct')
            e = self.swizzle(x, [r[1]])
            simple = bool(re.fullmatch(r'[\w.]+', e.text))
        elif op == 82:
            v, x = self.use(r[0]), self.use(r[1])
            e = E(f'{t.text}({", ".join(v.text if k == r[2] else self.swizzle(x, [k]).text for k in range(t.n))})', t)
        elif op == 77:
            x, k = self.use(r[0]), self.use(r[1])
            e = E(f'{x.p}[{k.text}]', t)
        elif op == 83:
            e = self.use(r[0])
        elif op == 1:
            e = self.zero(t)
        elif op in (201, 202, 203):
            args = [self.use(x) for x in r]
            if t.n != 1:
                raise Unsupported('bit fields of vectors')
            h = 'gl_insert' if op == 201 else 'gl_extract'
            self.helpers.add(h)
            if op != 201:
                args[0] = self.cast(args[0], 'int' if op == 202 else 'uint')
            else:
                args[1] = self.cast(args[1], args[0].t.base)
            e = E(f'{h}({", ".join([cross.said(args[0]), *(x.text for x in args[1:])])})', num(args[0].t.base))
            e = e if e.t.base == t.base else self.cast(e, t.base)
        elif op == 86:
            im, s = self.val[r[0]], self.val[r[1]]
            self.val[a[1]] = E(im.text, T(im.t.base, 1, (), 'tex', {**im.t.info, 'sampler': s.text}))
            return None
        elif op == 100:
            self.val[a[1]] = self.val[r[0]]
            return None
        elif 87 <= op <= 107:
            e = self.sampled_op(op, t, r)
        elif op == 60:
            tex, c = self.val[r[0]], self.use(r[1])
            self.val[a[1]] = E(f'{tex.text}[({num("uint", c.t.n).text}){c.p}]', T(t.base, 1, (), 'num', {'place': 1, 'buffer': True}))
            self.reads[a[1]] = {'memory'}
            return None
        elif op == 227:
            p = self.val[r[0]]
            self.seen = {'memory'}
            e = E(p.text, num(t.base))
        else:
            raise Unsupported(f'instruction {op}')
        self.give(a[1], e, simple)
        if a[1] in self.val:
            self.precision(a[1], op)

    def extended(self, t, what, a):
        if what in (58, 62):
            h = 'gl_pack_half' if what == 58 else 'gl_unpack_half'
            self.helpers.add(h)
            return E(f'{h}({a[0].text})', t)
        name = GLSL.get(what)
        if name is None:
            raise Unsupported(f'GLSL function {what}')
        want = {5: 'int', 7: 'int', 39: 'int', 42: 'int', 45: 'int', 38: 'uint', 41: 'uint', 44: 'uint', 74: 'int', 75: 'uint'}.get(what)
        if want:
            a = [self.cast(x, self.sided(x.t.base, want == 'int')) for x in a]
        if name == 'clamp' and [x.text for x in a[1:]] in (['0.0', '1.0'], ['(float2)0.0', '(float2)1.0'], ['(float3)0.0', '(float3)1.0'], ['(float4)0.0', '(float4)1.0']):
            return E(f'saturate({a[0].text})', t)
        if name == 'sign' and t.base == 'float':
            return cross.signs(a[0])
        e = E(f'{name}({", ".join(x.text for x in a)})', num('uint' if name.startswith('firstbit') else a[0].t.base if what not in (66, 67) else 'float', t.n))
        return e if e.t.base == t.base else self.cast(e, t.base)

    def shuffle(self, t, r):
        same = r[0] == r[1]
        x = self.use(r[0])
        y = self.use(r[1])
        n = x.t.n
        idx = [0 if k == 0xffffffff else k for k in r[2:]]
        if same or all(k < n for k in idx):
            e = self.swizzle(x, [k % n for k in idx])
            return e, bool(re.fullmatch(r'[\w.]+(\[\d+\])?(\.[\w.]+)?', e.text))
        if all(k >= n for k in idx):
            e = self.swizzle(y, [k - n for k in idx])
            return e, bool(re.fullmatch(r'[\w.]+', e.text))
        runs = []
        for k in idx:
            who = k >= n
            if runs and runs[-1][0] == who:
                runs[-1][1].append(k - n * who)
            else:
                runs.append((who, [k - n * who]))
        e = E(f'{t.text}({", ".join(self.swizzle(y if w else x, ks).text for w, ks in runs)})', t)
        e.special = ('mix', x.text, y, idx, n)
        return e, False

    def store(self, a):
        p = self.val[a[0]]
        if a[0] in getattr(self, 'fixed', ()):
            return
        mix = self.val[a[1]].special if a[1] in self.pending and self.left[a[1]] == 1 else ()
        v = self.use(a[1])
        for x in self.reads.get(a[0], set()) - {self.root(p)}:
            self.seen.add(x)
        if v.special[:1] == ('list',):
            self.changing(self.root(p))
            return self.fill(p.text, v)
        self.changing('memory' if p.t.info.get('buffer') else self.root(p))
        if mix[:1] == ('mix',) and mix[1] == p.text and all(k == i or k >= mix[4] for i, k in enumerate(mix[3])):
            on = [i for i, k in enumerate(mix[3]) if k >= mix[4]]
            self.out(f'{self.swizzle(p, on).text} = {self.swizzle(mix[2], [mix[3][i] - mix[4] for i in on]).text};')
            return
        self.store_text(p, v)

    def fill(self, place, v):
        """An array takes its values one by one."""
        for k, x in enumerate(v.special[1]):
            if x.special[:1] == ('list',):
                self.fill(f'{place}[{k}]', x)
            else:
                self.out(f'{place}[{k}] = {x.text};')

    def store_text(self, p, v):
        if p.special[:1] == ('rawitem',):
            self.out(f'{p.special[1]}.Store({p.special[2]}, {self.cast(v, "uint").text});')
        elif p.text != v.text:
            self.out(f'{p.text} = {self.fit(v, p.t)};')

    def atomic_op(self, op, a):
        p = self.val[a[2]]
        t = self.typed(a[0])
        self.seen = set(self.reads.get(a[2], ()))
        if op in (232, 233):
            args = ['1' if op == 232 else '-1']
        elif op == 230:                                              # value, then comparator
            v, c = self.use(a[6]), self.use(a[7])
            args = [c.text, v.text]
        else:
            if op in (236, 238) and p.t.base == 'uint':              # Unity's compiler for Vulkan never makes one: it loses the sign itself
                raise Unsupported('a signed minimum or maximum')
            args = [('-' if op == 235 else '') + self.use(a[5]).p]
        self.changing('memory')
        old = self.fresh(t)
        self.local.append((old, t))
        if p.special[:1] == ('counter',):
            step = {'1u': 'IncrementCounter()', '4294967295u': 'DecrementCounter() + 1'}.get(args[0].strip('()'))
            if op != 234 or step is None:
                raise Unsupported('buffer counter')
            self.out(f'{old} = {p.special[1]}.{step};')
            self.val[a[1]] = E(old, t)
            self.reads[a[1]] = set()
            return
        if p.special[:1] == ('rawitem',):
            self.out(f'{p.special[1]}.Interlocked{ATOMICS[op]}({p.special[2]}, {", ".join(args)}, {old});')
        else:
            self.out(f'Interlocked{ATOMICS[op]}({p.text}, {", ".join(args)}, {old});')
        self.val[a[1]] = E(old, t)
        self.reads[a[1]] = set()

    def sampled_op(self, op, t, r):
        e = self.val[r[0]]
        i = e.t.info
        n = COORDS[i['dim']] + i['array']
        if op == 103 or op == 104:
            lod = self.use(r[1]).text if op == 103 else '0'
            return self.cast(self.size_helper(e, lod), t.base)
        if op == 106:
            self.size_helper(e, '0')
            return self.cast(E(f'gl_levels({e.text})', num('int')), t.base)
        tex = i.get('sampler') or i['plain']
        if op == 105:
            s, uv = self.sampler_for(tex), self.use(r[1])
            return E(f'float2({e.text}.CalculateLevelOfDetail({s}, {uv.text}), {e.text}.CalculateLevelOfDetailUnclamped({s}, {uv.text}))', num('float', 2))
        uv = self.use(r[1])
        third = self.use(r[2]) if op in (89, 90, 96, 97) else None
        rest = r[3:] if third is not None else r[2:]
        extra = {}
        if rest:
            mask, k = rest[0], 1
            for bit, count in ((1, 1), (2, 1), (4, 2), (8, 1), (16, 1), (32, 1), (64, 1), (128, 1)):
                if mask & bit:
                    extra[bit] = [self.use(x) for x in rest[k:k + count]]
                    k += count
        offset = extra.get(8) or extra.get(16) or []
        if 32 in extra or 128 in extra:
            raise Unsupported('image operands')
        if i['image']:
            self.seen.add('memory')
            item = self.item(i)
            m = int(item[-1]) if item[-1].isdigit() else 1
            text = f'{e.text}[({num("uint", uv.t.n).text}){uv.p}]'
            return E(text if m == 4 else f'{t.text}({text}, {({1: "0, 0, 1", 2: "0, 1", 3: "1"})[m]})', t)
        if op == 95:
            if i['dim'] == 'Buffer':
                return self.tex_call('Load', e, '', uv)
            if i['ms']:
                return self.tex_call('Load', e, '', uv, [*extra[64], *offset])
            return self.tex_call('Load', e, '', E(f'int{n + 1}({uv.text}, {extra[2][0].text if 2 in extra else "0"})', num('int', n + 1)), offset)
        if op in (91, 92, 93, 94):
            raise Unsupported('projected lookup')
        if op in (89, 90, 97):
            if not all(cross.nothing(x) for bit in (1, 2, 4) for x in extra.get(bit, ())):
                raise Unsupported('shadow lookup in a chosen mip level')
            how = 'GatherCmp' if op == 97 else 'SampleCmp' if op == 89 and (self.stage == 'fragment' or self.plain_samples) else 'SampleCmpLevelZero'
            return self.compared(e, tex, how, self.cut(uv, 0, n), third.text, offset, 4 if op == 97 else 1)
        s = self.sampler_for(tex)
        uv = self.cut(uv, 0, n)
        if op == 96:
            return self.tex_call('Gather' + ('Red', 'Green', 'Blue', 'Alpha')[int(third.text.rstrip('u'))], e, s, uv, offset)
        if op == 88 and 2 in extra:
            return self.tex_call('SampleLevel', e, s, uv, [*extra[2], *offset])
        if op == 88:
            return self.tex_call('SampleGrad', e, s, uv, [*extra[4], *offset])
        if self.stage != 'fragment' and not self.plain_samples:
            return self.tex_call('SampleLevel', e, s, uv, [E('0.0', num('float')), *offset])
        return self.tex_call('SampleBias', e, s, uv, [*extra[1], *offset]) if 1 in extra else self.tex_call('Sample', e, s, uv, offset)


def entries(words):
    """Where a module's entry points are declared."""
    at = 5
    while at < len(words) and words[at] >> 16:
        if words[at] & 0xffff == 15:
            yield at
        at += words[at] >> 16


def vulkan(code, params, channels):
    """{stage: program} of a Vulkan program entry. `channels`: (vertex channel, input) pairs; inputs count from 13."""
    names = Names(params, {target - 13: SEMANTICS[source] for source, target in channels if source < len(SEMANTICS)})
    out = {}
    modules = smolv.programs(code)
    stages = {w[k + 1] for w in modules for k in entries(w)}
    if stages - set(STAGE):
        raise Unsupported('programs of an unknown stage')
    stage_of = lambda w: STAGE[w[next(entries(w)) + 1]]
    for words in modules:
        last = 'geometry' if 3 in stages else 'domain' if 2 in stages else 'vertex'        # the one that turns positions over
        # Vulkan links varyings by location, and a module may keep the name of one side only. Tessellation needs both sides to
        # agree (see cross.copies_points), so there the locations name them.
        p = Vulkan(words, names, stage_of(words) == last, 1 in stages)
        out[p.stage] = p
    return out
