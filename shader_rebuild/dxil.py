"""Direct3D 12 programs of a build (DXIL, shader model 6), back to HLSL.

DXIL is LLVM bitcode. The library dxil-spirv turns it into a SPIR-V module, which spirv.py reads already. What
differs from Unity's own SPIR-V is handled here: buffers are plain registers and get Unity's names from naming.py as
Direct3D 11 programs do, structured buffers are arrays of words, values pass between blocks as phis, and there are
shader model 6 instructions.
"""
from __future__ import annotations

import ctypes as ct
import os
import re
import struct
from dataclasses import dataclass, replace
from pathlib import Path

import cross
import naming
from cross import AXES, E, T, Resource, Unsupported, lowered, num
from spirv import BUILT, Vulkan

HERE = Path(__file__).resolve().parent
NAMES = ('dxil-spirv-c-shared.dll', 'libdxil-spirv-c-shared.dll', 'libdxil-spirv-c-shared.so', 'libdxil-spirv-c-shared.dylib')
CBV, SRV, UAV, SAMPLER, COUNTER = range(5)          # what a binding is; its descriptor set here
RAW, STRUCTURED = 11, 12                            # dxil_spv_resource_kind


def library_path() -> Path | None:
    given = os.environ.get('DXIL_SPIRV')
    for p in [Path(given)] if given else [folder / n for folder in (HERE, HERE.parent / 'bundled/dxil-spirv') for n in NAMES]:
        if p.is_file():
            return p
    return None


# ---- the library
class D3D(ct.Structure):
    _fields_ = [(n, ct.c_uint) for n in ('stage', 'kind', 'resource_index', 'space', 'register', 'count', 'stride')]


class UavD3D(ct.Structure):
    _fields_ = [('d3d', D3D), ('counter', ct.c_ubyte)]


class Heap(ct.Structure):
    _fields_ = [('offset', ct.c_uint), ('use', ct.c_ubyte)]


class Binding(ct.Structure):
    _fields_ = [('set', ct.c_uint), ('binding', ct.c_uint), ('root', ct.c_uint), ('heap', Heap), ('type', ct.c_uint)]


class CbvVulkan(ct.Structure):
    _fields_ = [('uniform', Binding), ('push', ct.c_ubyte)]


class SrvVulkan(ct.Structure):
    _fields_ = [('buffer', Binding), ('offset', Binding)]


class UavVulkan(ct.Structure):
    _fields_ = [('buffer', Binding), ('counter', Binding), ('offset', Binding)]


class Option(ct.Structure):
    _fields_ = [('type', ct.c_uint), ('on', ct.c_ubyte * 8)]


class Compiled(ct.Structure):
    _fields_ = [('data', ct.c_void_p), ('size', ct.c_size_t)]


REMAP = {k: ct.CFUNCTYPE(ct.c_ubyte, ct.c_void_p, ct.POINTER(d), ct.POINTER(v)) for k, d, v in
         ((CBV, D3D, CbvVulkan), (SRV, D3D, SrvVulkan), (UAV, UavD3D, UavVulkan), (SAMPLER, D3D, Binding))}
LOG = ct.CFUNCTYPE(None, ct.c_void_p, ct.c_int, ct.c_char_p)
# demote on discard, buffers of any alignment, typed reads without a format, keep the marks of reduced precision, byte addresses wrap as they are
OPTIONS = {1: (1,), 9: (1,), 10: (1,), 23: (1,), 52: (1, 1), 45: (0,), 54: (0,), 40: (1, 1), 51: (1,), 27: (0,)}
_library = None


def library():
    global _library
    if _library is None:
        path = library_path()
        if path is None:
            raise Unsupported('Direct3D 12 programs (DXIL) need the library dxil-spirv (set DXIL_SPIRV)')
        lib = ct.CDLL(str(path))
        lib.dxil_spv_parse_dxil_blob.argtypes = [ct.c_char_p, ct.c_size_t, ct.POINTER(ct.c_void_p)]
        lib.dxil_spv_parsed_blob_get_disassembled_ir.argtypes = [ct.c_void_p, ct.POINTER(ct.c_char_p)]
        lib.dxil_spv_create_converter.argtypes = [ct.c_void_p, ct.POINTER(ct.c_void_p)]
        for name in ('dxil_spv_parsed_blob_free', 'dxil_spv_converter_free', 'dxil_spv_converter_run'):
            getattr(lib, name).argtypes = [ct.c_void_p]
        for name in ('parsed_blob_free', 'converter_free', 'begin_thread_allocator_context', 'end_thread_allocator_context', 'set_thread_log_callback'):
            getattr(lib, 'dxil_spv_' + name).restype = None
        lib.dxil_spv_set_thread_log_callback.argtypes = [LOG, ct.c_void_p]
        lib.dxil_spv_converter_add_option.argtypes = [ct.c_void_p, ct.c_void_p]
        lib.dxil_spv_converter_get_compiled_spirv.argtypes = [ct.c_void_p, ct.POINTER(Compiled)]
        for kind, name in ((CBV, 'cbv'), (SRV, 'srv'), (UAV, 'uav'), (SAMPLER, 'sampler')):
            f = getattr(lib, f'dxil_spv_converter_set_{name}_remapper')
            f.argtypes, f.restype = [ct.c_void_p, REMAP[kind], ct.c_void_p], None
        _library = lib
    return _library


@dataclass
class Bound:
    """What the program says about one of its resources."""
    kind: int
    size: int = 0                       # bytes of an element of a structured buffer, or of a constant buffer
    width: int = 4                      # components of a typed resource
    coherent: bool = False
    ordered: bool = False


NODE = re.compile(r'^!(\d+) = !\{(.*)\}$', re.M)
RECORD = re.compile(r'i32 \d+, (.*)\* undef, "[^"]*", i32 (-?\d+), i32 (-?\d+), i32 (-?\d+), i32 (\d+)(.*)')


def resources(ir: str) -> dict:
    """{(kind of binding, register): Bound} from the module's metadata."""
    nodes = {n: text for n, text in NODE.findall(ir)}
    top = re.search(r'^!dx\.resources = !\{!(\d+)\}$', ir, re.M)
    out = {}
    for which, listed in enumerate(re.findall(r'!\d+|null', nodes[top[1]]) if top else ()):
        for n in re.findall(r'!(\d+)', nodes.get(listed[1:], '')):
            m = RECORD.fullmatch(nodes[n])
            if not m:
                raise Unsupported('a resource record of an unknown form')
            space, register, count, number = (int(x) for x in m.groups()[1:5])
            if space or count != 1:
                raise Unsupported('register space' if space else 'array of resources')
            kind = (SRV, UAV, CBV, SAMPLER)[which]
            if (kind, register) in out:
                raise Unsupported('two resources on one register')
            b = out[kind, register] = Bound({CBV: 13, SAMPLER: 14}.get(kind, number))
            if kind == CBV:
                b.size = number
            elif kind != SAMPLER:
                stride = re.fullmatch(r'i32 1, i32 (\d+)', nodes.get(re.search(r'!(\d+)$', m[6])[1], '')) if re.search(r'!\d+$', m[6]) else None
                b.size = int(stride[1]) if stride else 0
                lanes = re.fullmatch(r'\{ (?:\w+?x)?(\w+) \}', m[1])
                b.width = int(re.search(r'x(\d)\b', m[1])[1]) if lanes and re.search(r'x(\d)\b', m[1]) else 1
                if kind == UAV:
                    flags = re.findall(r'i1 (0|1|true|false|-1)', m[6])
                    b.coherent, b.ordered = (x in ('1', 'true', '-1') for x in (flags[0], flags[2]))
    return out


def hull_settings(ir: str) -> dict:
    """What the library leaves out of a hull program: factors rounded to powers of two, and the largest factor."""
    m = re.search(r'^!\d+ = !\{@[^\n]*, i32 \d+, i32 \d+, i32 [0-3], i32 ([0-4]), i32 [0-4], ([\d.e+-]+)\}$', ir, re.M)
    if not m:
        raise Unsupported('a hull program without its settings')
    most = float(m[2])
    return ({'spacing': 'pow2'} if m[1] == '2' else {}) | ({'most': repr(most)} if 0 < most < 64 else {})


def convert(container: bytes) -> tuple[list, dict, str]:
    """(the words of the SPIR-V module, {(kind of binding, register): Bound}, the program's records as text)."""
    lib = library()
    said = []

    def place(kind, d, b):
        b.set, b.binding, b.type = kind, d.register, 1 if d.kind in (RAW, STRUCTURED) else 0

    def cbv(_, d, v):
        place(CBV, d[0], v[0].uniform)
        v[0].push = 0
        return 1

    def srv(_, d, v):
        place(SRV, d[0], v[0].buffer)
        return 1

    def uav(_, d, v):
        place(UAV, d[0].d3d, v[0].buffer)
        if d[0].counter:
            v[0].counter.set, v[0].counter.binding, v[0].counter.type = COUNTER, d[0].d3d.register, 1
        return 1

    def sampler(_, d, v):
        place(SAMPLER, d[0], v[0])
        return 1
    calls = [REMAP[k](f) for k, f in ((CBV, cbv), (SRV, srv), (UAV, uav), (SAMPLER, sampler))]
    log = LOG(lambda _, level, text: said.append((text or b'').decode('utf-8', 'replace').strip()))
    blob, converter, out = ct.c_void_p(), ct.c_void_p(), Compiled()
    lib.dxil_spv_begin_thread_allocator_context()
    try:
        lib.dxil_spv_set_thread_log_callback(log, None)
        if lib.dxil_spv_parse_dxil_blob(container, len(container), ct.byref(blob)):
            raise Unsupported('DXIL that cannot be read: ' + '; '.join(said)[:200])
        ir = ct.c_char_p()
        if lib.dxil_spv_parsed_blob_get_disassembled_ir(blob, ct.byref(ir)):
            raise Unsupported('DXIL without readable records')
        records = ir.value.decode('latin1')
        found = resources(records)
        if lib.dxil_spv_create_converter(blob, ct.byref(converter)):
            raise Unsupported('DXIL that cannot be converted: ' + '; '.join(said)[:200])
        for kind, name, f in zip((CBV, SRV, UAV, SAMPLER), ('cbv', 'srv', 'uav', 'sampler'), calls):
            getattr(lib, f'dxil_spv_converter_set_{name}_remapper')(converter, f, None)
        for number, values in OPTIONS.items():
            o = Option(number)
            o.on[:len(values)] = values
            if lib.dxil_spv_converter_add_option(converter, ct.byref(o)):
                raise Unsupported(f'this dxil-spirv library lacks option {number}')
        bad = lib.dxil_spv_converter_run(converter) or lib.dxil_spv_converter_get_compiled_spirv(converter, ct.byref(out))
        if bad:
            raise Unsupported('DXIL that cannot be converted: ' + '; '.join(said)[:200])
        code = ct.string_at(out.data, out.size)
    finally:
        if converter:
            lib.dxil_spv_converter_free(converter)
        if blob:
            lib.dxil_spv_parsed_blob_free(blob)
        lib.dxil_spv_set_thread_log_callback(LOG(), None)
        lib.dxil_spv_end_thread_allocator_context()
    return list(struct.unpack(f'<{len(code) // 4}I', code)), found, records


# ---- the container
def chunks(container: bytes) -> dict:
    count, = struct.unpack_from('<I', container, 28)
    out = {}
    for at in struct.unpack_from(f'<{count}I', container, 32):
        size, = struct.unpack_from('<I', container, at + 4)
        out[container[at:at + 4]] = container[at + 8:at + 8 + size]
    return out


def is_dxil(container: bytes) -> bool:
    return container[:4] == b'DXBC' and b'DXIL' in chunks(container)


def signature(chunk: bytes) -> list[tuple]:
    """[(semantic with its index, register, mask)] of an ISG1, OSG1 or PSG1 chunk."""
    if not chunk:
        return []
    count, at = struct.unpack_from('<2I', chunk, 0)
    out = []
    for i in range(count):
        _, name, index, _, _, register, mask, *_ = struct.unpack_from('<6I2BHI', chunk, at + 32 * i)
        out.append((chunk[name:chunk.index(b'\0', name)].decode('latin1') + str(index), register, mask))
    return out


SCALARS = {1: 'float', 2: 'float2', 3: 'float3', 4: 'float4'}
CLIP = {3: 'SV_ClipDistance', 4: 'SV_CullDistance'}
WAVE = {349: 'Sum', 350: 'Sum', 351: 'Product', 352: 'Product', 353: 'Min', 354: 'Min', 355: 'Min', 356: 'Max', 357: 'Max', 358: 'Max', 359: 'BitAnd', 360: 'BitOr', 361: 'BitXor'}
WIDE = ('double', 'int64_t', 'uint64_t', 'float16_t', 'int16_t', 'uint16_t')
UNORDERED = {181: ('<', '||', '>'), 185: '>=', 187: '<=', 189: '>', 191: '<'}         # true for what is not a number, which HLSL says by turning the opposite over
NEEDS = {'wavebasic': r'WaveIsFirstLane|WaveGetLane|IsHelperLane', 'wavevote': 'WaveActiveAll|WaveActiveAny', 'waveballot': 'WaveActiveBallot|WaveReadLaneFirst', 'waveshuffle': 'WaveReadLaneAt',
         'wavemath': r'WaveActive(?:Sum|Product|Min|Max|Bit|Count)|WavePrefix(?:Sum|Product|Count)', 'quadshuffle': r'Quad(?:Read|Any|All)',
         'int64': 'u?int64_t', 'native16bit': r'(?:float|int|uint)16_t'}


def sign(v, n):
    return v - (v >> n - 1 << n)


class Dxil(Vulkan):
    """`params`: Unity's record of the program, whose names replace the registers."""

    turned = False                      # Direct3D: nothing is upside down
    plain_samples = True                # only programs with gradients hold a lookup that wants them

    def __init__(self, container, params):
        words, self.found, records = convert(container)
        parts = chunks(container)
        self.container, self.params = container, params
        self.ins, self.outs, self.constants = (signature(parts.get(k, b'')) for k in (b'ISG1', b'OSG1', b'PSG1'))
        self.sampler_kind = {}
        self.native = bool(int.from_bytes(parts.get(b'SFI0', b'')[:8], 'little') & 0x40000)          # 16-bit numbers as such, not min16
        super().__init__(words, None, flips=False)
        if self.stage == 'hull':
            self.tess.update(hull_settings(records))

    # ---- resources
    def outside(self, a):
        i, place = a[1], a[2]
        d = self.decor.get(i, {})
        if 34 not in d or place not in (0, 2, 12):
            return super().outside(a)
        kind, register = d[34][0], d[33][0]
        t = self.typed(a[0])
        about = self.found.get((UAV if kind == COUNTER else kind, register))
        if about is None:
            raise Unsupported('a resource without a record')
        if t.kind == 'sampler':
            self.val[i] = E(f's{register}', t)
        elif t.kind == 'tex':
            name = f'{"u" if kind == UAV else "t"}{register}'
            t.info['plain'] = name
            if t.info['image']:
                t.info['item'] = t.info['base'] + ('' if about.width == 1 else str(about.width))
            self.texture(name, t)
            r = self.resources[name]
            r.text = ('globallycoherent ' if about.coherent else '') + (r.text.replace('RW', 'RasterizerOrdered', 1) if about.ordered else r.text)[:-1] + f' : register({name});'
            self.val[i] = E(name, t)
        elif kind == CBV:
            name = f'cb{register}'
            size = (about.size + 15) // 16
            self.resources[name] = Resource(name, 'block', f'cbuffer {name}_buffer : register(b{register})\n{{\n    float4 {name}[{size}];\n}};')
            lanes = self.typed(self.types[t.info['id']][1][0])       # the library may also see it as an array of single numbers
            if lanes.base not in ('float', 'uint') or lanes.n not in (1, 4):
                raise Unsupported(f'constants of {lanes.text}')
            self.val[i] = E(name, T('float', 4, (size,), 'num', {'whole': True, 'cb': name, 'lanes': lanes.n}))
        elif kind == COUNTER:
            self.val[i] = E(f'u{register}', T('uint', 1, (), 'num', {'buffer': True, 'whole': True}), True, ('counter', f'u{register}'))
        else:
            self.words(i, kind, register, self.typed(self.types[t.info['id']][1][0]), about)

    def words(self, i, kind, register, t, about):
        """A raw or structured buffer. One buffer is several variables when it is read in vectors of several sizes."""
        name = f'{"u" if kind == UAV else "t"}{register}'
        what, stride = about.kind, about.size
        rw = '' if kind != UAV else 'RasterizerOrdered' if about.ordered else 'globallycoherent RW' if about.coherent else 'RW'
        if t.base not in ('uint', 'float') or t.kind != 'num':
            raise Unsupported(f'buffer of {t.base}')
        if what == RAW:
            text = f'{rw}ByteAddressBuffer {name} : register({name});'
        else:
            if stride % 4 or not stride:
                raise Unsupported('structured buffer whose elements are not whole words')
            self.structs[f'{name}_item'] = {'word': T('uint', 1, (stride // 4,))}
            self.shown.add(f'{name}_item')
            text = f'{rw}StructuredBuffer<{name}_item> {name} : register({name});'
        self.resources[name] = Resource(name, 'raw' if what == RAW else 'buffer', text, bool(rw))
        self.val[i] = E(name, T(t.base, t.n, (0,), 'num', {'buffer': True, 'whole': True, 'words': 0 if what == RAW else stride // 4}))

    def sampler_for(self, tex, compare=False):
        n = int(tex[1:])
        if self.sampler_kind.setdefault(n, compare) != compare:
            raise Unsupported('a sampler that both compares and does not')
        self.resources[tex] = Resource(tex, 'sampler', f'{"SamplerComparisonState" if compare else "SamplerState"} {tex} : register({tex});')
        return tex

    # ---- what the stage takes and hands on
    def boundary(self, i, t, d, out):
        builtin = d[11][0] if 11 in d else None
        if builtin in (4424, 4425):                                  # Direct3D counts vertices and instances from 0
            return E('0u', num('uint'))
        if builtin in (36, 41):
            return E({36: 'WaveGetLaneCount()', 41: 'WaveGetLaneIndex()'}[builtin], num('uint'))
        if builtin in CLIP:
            return self.clip(CLIP[builtin], t, out)
        if builtin in (20, 5292):
            name, sem = f'gl_{"Out" if out else ""}Coverage{"" if builtin == 20 else "Inner"}', 'SV_Coverage' if builtin == 20 else 'SV_InnerCoverage'
            self.port(name, sem, num('uint'), '', out)
            return E(name, num('uint'), True, ('each', [E(name, num('uint'))])) if builtin == 20 else E(f'({name} != 0u)', num('bool'))
        if builtin is not None:
            return self.system_port(i, BUILT.get(builtin), t, out)
        name = self.named.get(i, '')
        m = re.fullmatch(r'(.+?)_(\d+)', name)
        sems = {s.upper(): s for s, *_ in (self.constants if 15 in d else self.outs if out else self.ins)}
        sem = next((sems[x.upper()] for x in ((m[1] + m[2]) if m else '', name + '0') if x.upper() in sems), None)
        if sem is None:
            raise Unsupported(f'{"output" if out else "input"} {name!r} that is not in the signature')
        t = self.relaxed(t, i)
        var = f'{"out" if out else "in"}_{sem}'
        how = ' '.join(w for bit, w in ((14, 'nointerpolation'), (13, 'noperspective'), (16, 'centroid'), (17, 'sample')) if bit in d) if self.stage != 'vertex' or out else ''
        order = d.get(30, [0])[0]
        if self.stage in ('hull', 'domain'):
            self.control(var, t, how, out, order, 15 in d, sem)
            return E(var, self.private.get(var, t))
        if self.stage == 'geometry' and not out:
            self.corners(var, sem, t, how, order)
            return E(var, self.private[var])
        self.port(var, sem, t, how, out, order)
        return E(var, t)

    def clip(self, sem, t, out):
        """The array SPIR-V has holds the components of all elements of that name in a row."""
        at = []
        for name, _, mask in (self.outs if out else self.ins):
            if name.upper().startswith(sem.upper()):
                n = bin(mask & 15).count('1')
                var = f'{"out" if out else "in"}_{sem}{name[len(sem):]}'
                index = sem + name[len(sem):]
                if self.stage == 'geometry' and not out:
                    self.corners(var, index, T('float', n, t.dims[:1]), '')
                elif self.stage in ('hull', 'domain') and not (self.stage == 'domain' and out):
                    self.control(var, T('float', n, t.dims[:1]), '', out, -1, False, index)
                else:
                    self.port(var, index, num('float', n), '', out)
                if len(t.dims) > 1:
                    at += [(var, '' if n == 1 else f'.{AXES[k]}') for k in range(n)]
                    continue
                at += [E(var if n == 1 else f'{var}.{AXES[k]}', num('float')) for k in range(n)]
        return E(sem, T('float', 1, (len(at),), 'num'), True, ('each', at))

    def system_port(self, i, name, t, out):
        if name is None or name == 'gl_PointSize':
            raise Unsupported(f'built-in value {self.decor[i][11][0]}')
        if name.startswith('gl_TessLevel') or name == 'gl_TessCoord':
            self.system(name)
            return E(name, self.private[name])
        if self.stage == 'geometry' and not out:
            if name == 'gl_Position':
                self.corners('gl_in_Position', 'SV_Position', num('float', 4), '')
                return E('gl_in_Position', self.private['gl_in_Position'])
            if name in ('gl_PrimitiveID', 'gl_InvocationID'):
                name = 'gl_PrimitiveIDIn' if name == 'gl_PrimitiveID' else name
                self.system(name)
                return E(name, self.private[name])
        if self.stage in ('hull', 'domain'):
            if name == 'gl_Position':
                var = f'gl_{"out" if out else "in"}_Position'
                self.control(var, T('float', 4, t.dims), '', out, -1, False, 'SV_Position')
                return E(var, self.private[var])
            self.system(name)
            return E(name, self.private[name])
        if name in cross.SYSTEM or name == 'gl_FragCoord':
            sem = 'SV_Position' if name == 'gl_FragCoord' else cross.SYSTEM[name]
            self.port(name, 'SV_IsFrontFace' if name == 'gl_FrontFacing' else sem, T(t.base, t.n), 'nointerpolation' if out and t.base != 'float' else '', out)
        else:
            self.system(name)
        return E(name, T(self.private[name].base, self.private[name].n))

    # ---- functions
    LETTER = {'float': 'r', 'int': 'i', 'uint': 'n', 'bool': 'b'}               # `u1` would be a buffer

    def fresh(self, t):
        self.count_names += 1
        return f'{self.LETTER.get(t.base, "v")}{self.count_names}'

    def module(self):
        self.made = {a[1]: (op, a[2:]) for op, a in self.code if op in (1, 124, 128, 130, 132, 194, 196, 197, 199, 245)}
        self.bases, self.copies, self.kept = set(), {}, {}
        entry, inside = next(a[1] for op, a in self.code if op == 15), False
        self.halves = []
        for op, a in self.code:
            inside = a[1] == entry if op == 54 else inside
            if inside and op == 57:
                self.halves.append(a[2])
        self.bound = {a[1] for op, a in self.code if op == 59}
        self.steady = {f'in_{s}' for s, *_ in self.ins} | {'gl_FragCoord', 'gl_VertexIndex', 'gl_InstanceIndex', 'gl_FrontFacing', 'gl_GlobalInvocationID', 'gl_LocalInvocationID', 'gl_WorkGroupID', 'gl_LocalInvocationIndex'}
        super().module()

    def function(self, code, main):
        name = code[0][1][1]
        if self.stage == 'hull' and main:                            # it only calls the part for each control point and the one for the patch
            return None
        if self.stage == 'hull' and name in self.halves:
            patch = self.halves.index(name)
            head = len(self.lines)
            self.addresses(code)
            super().function(code, not patch)
            if patch:
                self.lines[head:] = [re.sub(rf'^void fn{name}\(', 'void gl_patch(', x) for x in self.lines[head:]]
            return None
        self.addresses(code)
        return super().function(code, main)

    def addresses(self, code):
        for op, a in code:
            if op in (65, 66) and len(a) > 4 and self.val.get(a[2]) and self.val[a[2]].t.info.keys() & {'cb', 'words'}:
                leaf = self.linear(a[4])[0]
                if leaf is not None:
                    self.bases.add(leaf)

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
            self.fresh_block = {a[1] for op, a in block if op not in (62, 99, 246, 247, 249, 250, 251, 252, 253, 254, 255) and len(a) > 1}
            merge = loop = None
            if any(op == 246 for op, _ in block):
                loop = next(a[:2] for op, a in block if op == 246)
                self.out('[loop]')
                self.out('while (true)')
                self.out('{')
                self.depth += 1
                around = [*around, ('loop', loop[0]), ('again', at), ('next', loop[1])]
            for op, a in block[:-1]:
                if op == 247:
                    merge = a[0]
                elif op == 245:
                    self.reads[a[1]] = {self.val[a[1]].text}
                    if a[1] in self.bases:
                        self.copy(a[1])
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
                self.out('discard;')
                self.out('return;')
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
                if v in self.made and self.made[v][0] == 1:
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
            for v in values:
                self.out('default:' if v is None else f'case {v - (v >> 31 << 32) if cond.t.base == "int" else v}:')
            self.out('{')
            self.lines += self.arm(at, target, [*around, case])
            if self.lines[-1].strip() not in ('break;', 'return;'):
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
    def constant_read(self, e):
        return 'cb' in e.t.info and '[' in e.text

    def settle(self):
        for i in list(self.pending):
            e = self.val[i]
            if self.reads[i] or not (re.fullmatch(r'[\w.]+', e.text) or self.constant_read(e)):
                self.keep(i)

    def keep(self, i):
        """One variable for each value: a block written twice sets the same one, which is what comes after both reads."""
        e = self.val[i]
        if e.t.kind != 'num' or e.t.info.get('place') is not None:
            return
        if e.t.dims:
            raise Unsupported('a whole array as a value')
        if i not in self.kept:
            t = self.relaxed(T(e.t.base, e.t.n), i)
            self.kept[i] = self.fresh(t), t
            self.local.append(self.kept[i])
        name, t = self.kept[i]
        text = self.fit(e, t)
        self.out(f'{name} = {text if not t.low or e.t.low else f"({t.text})" + E(text, t, e.atom).p};')
        self.val[i] = E(name, replace(num(e.t.base, e.t.n), low=t.low))
        self.reads[i] = set()
        self.pending.pop(i, None)
        if not t.low:
            self.narrow.discard(i)

    def give(self, i, e, simple=False):
        self.seen = set(self.seen) - self.steady
        super().give(i, e, simple or self.constant_read(e))
        if i in self.bases and i in self.pending and not re.fullmatch(r'\w+', e.text):
            self.keep(i)

    def copy(self, i):
        """A counter of a loop that addresses a buffer: its value of this turn, which stays when it counts on."""
        e = self.val[i]
        if i not in self.copies:
            self.copies[i] = self.fresh(e.t)
            self.local.append((self.copies[i], T(e.t.base, 1)))
        self.out(f'{self.copies[i]} = {e.text};')

    def cast(self, e, base):
        if e.t.base == base:
            return e
        if e.t.base in WIDE or base in WIDE:
            t = num(base, e.t.n)
            if 'float16_t' in (e.t.base, base):
                return E(f'as{base.removesuffix("_t")}({e.text})', t)
            if 'int' in e.t.base and 'int' in base:                   # of one width: only the sign is seen differently
                return E(f'({t.text}){e.p}', t, False)
            if e.t.n > 1:
                raise Unsupported('bits of doubles in a vector')
            self.helpers.add('gl_wide')
            return E(f'gl_{"double" if base == "double" else "long"}({e.text})' if base != 'int64_t' else f'(int64_t)gl_long({e.text})', t, base != 'int64_t')
        if e.special[:1] == ('bits',):                               # only the last of several matters
            return self.cast(e.special[1], base)
        if e.special[:1] == ('items',) and base != 'uint':
            return E(super().cast(E(e.text, num('uint', e.t.n)), base).text, num(base, e.t.n), True, ('bits', e, base))
        got = super().cast(e, base)
        if got.text.startswith(f'as{base}(') and not e.t.low:
            got.special = ('bits', e, base)
        got.t.info = {**got.t.info, **({'cb': e.t.info['cb']} if 'cb' in e.t.info else {})}
        return got

    def swizzle(self, e, idx):
        if e.special[:1] == ('bits',):
            return self.cast(self.swizzle(e.special[1], idx), e.special[2])
        if e.special[:1] == ('items',):
            items = [e.special[1][k] for k in idx]
            return E(items[0], num('uint')) if len(items) == 1 else E(f'uint{len(items)}({", ".join(items)})', num('uint', len(items)), True, ('items', items))
        got = super().swizzle(e, idx)
        if 'cb' in e.t.info:
            got.t.info = {**got.t.info, 'cb': e.t.info['cb']}
        return got

    # ---- numbers of other widths
    def typed(self, i):
        op, a = self.types[i]
        if a and a[0] == 16 and op in (21, 22) and not self.native:              # reduced precision, which the library holds in 16 bits here
            return lowered(num('float' if op == 22 else 'int' if a[1] else 'uint'), ('mediump',))
        if op == 21 and a[0] in (16, 64):
            return num(f'{"" if a[1] else "u"}int{a[0]}_t')
        if op == 22 and a[0] in (16, 64):
            return num('double' if a[0] == 64 else 'float16_t')
        return super().typed(i)

    def sided(self, base, signed):
        width = {'double': '64_t', 'float16_t': '16_t'}.get(base) or re.sub('^u?int', '', base) if base not in ('float', 'bool') else ''
        return ('int' if signed else 'uint') + width

    def const(self, op, t, a):
        if op in (43, 50) and t.base in WIDE:
            raw = a[0] | (a[1] << 32 if len(a) > 1 else 0)
            if t.base == 'double':
                v, = struct.unpack('<d', struct.pack('<Q', raw))
                if v != v or v in (float('inf'), float('-inf')):
                    return E(f'asdouble({raw & 0xffffffff}u, {raw >> 32}u)', t)
                return E(f'{v!r}L' if '.' in repr(v) or 'e' in repr(v) else f'{v!r}.0L', t, v >= 0)
            if t.base == 'float16_t':
                return E(f'asfloat16((uint16_t){raw & 0xffff}u)', t)
            if t.base.endswith('16_t'):
                return E(f'({t.base}){sign(raw, 16) if t.base[0] == "i" else raw & 0xffff}', t, False)
            return E(f'{raw}ull' if t.base[0] == 'u' else f'{sign(raw, 64)}ll' if raw != 1 << 63 else '(int64_t)9223372036854775808ull', t, t.base[0] == 'u' or raw >> 63 == 0)
        return super().const(op, t, a)

    # ---- addresses
    def number(self, i):
        e = self.val.get(i)
        m = re.fullmatch(r'(-?\d+)u?', e.text) if e is not None and i in self.constant else None
        return int(m[1]) & 0xffffffff if m else None

    def zeros(self, i):
        """The bits of a value that are always 0."""
        n = self.number(i)
        if n is not None:
            return ~n & 0xffffffff
        op, a = self.made.get(i, (0, ()))
        if op == 196 and self.number(a[1]) is not None:
            s = self.number(a[1]) & 31
            return (self.zeros(a[0]) << s | (1 << s) - 1) & 0xffffffff
        if op == 199:
            return self.zeros(a[0]) | self.zeros(a[1])
        if op == 132 and self.number(a[1]):
            n = self.number(a[1])
            return (n & -n) - 1
        if op == 124:
            return self.zeros(a[0])
        return 0

    def linear(self, i):
        """(value or None, divisor, factor, mask or None, offset) with `i` = ((value & mask) / divisor) * factor + offset."""
        n = self.number(i)
        if n is not None:
            return None, 1, 1, None, n
        op, a = self.made.get(i, (0, ()))
        if op == 124:
            return self.linear(a[0])
        c = self.number(a[1]) if len(a) == 2 else None
        if c is not None:
            if op == 128 or op == 197 and self.zeros(a[0]) & c == c:
                v, d, f, m, o = self.linear(a[0])
                return v, d, f, m, o + c & 0xffffffff
            if op == 132 and c:
                return a[0], 1, c, None, 0
            if op == 196:
                return a[0], 1, 1 << (c & 31), None, 0
            if op == 194:
                return a[0], 1 << (c & 31), 1, None, 0
            if op == 199:
                v, d, f, m, o = self.linear(a[0])
                if m is None and not o and d == 1 and f & (f - 1) == 0 and f > 1:
                    return v, 1, f, c // f, 0
        return i, 1, 1, None, 0

    def taken_away(self, i):
        """(x, c) when `i` = c - x. The library's LLVM folds the start of an array into such a constant."""
        op, a = self.made.get(i, (0, ()))
        return self.taken_away(a[0]) if op == 124 else (a[1], self.number(a[0])) if op == 130 and self.number(a[0]) is not None and self.number(a[1]) is None else (None, 0)

    def leaf(self, i, mask):
        e = self.val[i]
        if i in self.copies:
            e = E(self.copies[i], e.t)
        else:
            self.seen |= self.reads.get(i, set())
        return E(f'({e.p} & {mask}u)', num('uint')) if mask is not None else e

    def pointer(self, i, a):
        base = self.val[a[0]]
        info = base.t.info
        if base.special[:1] == ('each',):
            k = self.number(a[-1])
            if k is None:
                raise Unsupported('computed clip distance')
            e = base.special[1][k]
            if isinstance(e, tuple):                                 # of a control point or a corner
                e = E(f'{e[0]}[{self.use(a[1]).text}]{e[1]}', num('float'))
            self.val[i], self.reads[i] = E(e.text, replace(e.t, info={'place': 1})), {self.root(e), *self.reads.get(a[1], ())}
            return None
        if base.special[:1] == ('counter',) or not ('cb' in info or 'words' in info) or not info.get('whole'):
            return super().pointer(i, a)
        self.seen = set()
        self.use(a[2])
        v, d, f, m, o = self.linear(a[2])
        lane = a[3] if len(a) > 3 else None
        if 'cb' in info and info['lanes'] == 1:
            return self.lane_read(i, a[2], base)
        if 'cb' in info:
            if d != 1:
                v, d, f, m, o = a[2], 1, 1, None, 0
            x, start = self.taken_away(a[2])
            if x is not None:
                at = f'(0u - {self.leaf(x, None).p}) + {start}'
            elif v is None:
                at = str(o)
            else:
                e = self.leaf(v, m)
                back = o >= 1 << 31
                at = e.text if f == 1 else f'({e.p} * {f})'
                at = f'({at} - {(1 << 32) - o}u)' if back else f'{at} + {o}' if o else at
            e = E(f'{base.text}[{at}]', T('float', 4, (), 'num', {'cb': info['cb'], 'place': 1}))
            if lane is not None:
                if self.number(lane) is None:
                    raise Unsupported('computed component of a constant')
                e = self.swizzle(e, [self.number(lane)])
                e.t.info['place'] = 1
            self.val[i], self.reads[i] = e, set(self.seen)
            return None
        n, size = base.t.n, info['words']
        k = self.number(lane) if lane is not None else 0
        if k is None:
            raise Unsupported('computed component of a buffer')
        count = n if lane is None else 1
        first = o * n + k                                            # in words
        if not size:                                                 # bytes
            if v is None:
                at = str(first * 4 & 0xffffffff)
            else:
                e, step = self.leaf(v, m), f * n * 4
                if step % d:
                    at = f'({e.p} / {d}u) * {step}u'
                else:
                    at = e.text if step == d else f'{e.p} * {step // d}u'
                at += f' + {first * 4 & 0xffffffff}u' if first else ''
            read = f'{base.text}.Load{count if count > 1 else ""}({at})'
            special = ('rawitem', base.text, at) if count == 1 else ('raws', base.text, at)
        else:
            if v is None:
                at, word = f'{first // size}', first % size
            elif d == 1 and f * n % size == 0 and first < 1 << 31:
                e, step = self.leaf(v, m), f * n // size
                at = (e.text if step == 1 else f'{e.p} * {step}u') + (f' + {first // size}u' if first >= size else '')
                word = first % size
            else:
                x = self.val[a[2]]
                self.seen |= self.reads.get(a[2], set())
                whole = f'{x.p} * {n}u' + (f' + {k}u' if k else '') if n > 1 else x.text
                at, word = f'({whole}) / {size}u', f'({whole}) % {size}u'
            if isinstance(word, int) and word + count > size:
                raise Unsupported('a read across two elements of a buffer')
            items = [f'{base.text}[{at}].word[{word + q if isinstance(word, int) else f"{word} + {q}u" if q else word}]' for q in range(count)]
            read = items[0] if count == 1 else f'uint{count}({", ".join(items)})'
            special = () if count == 1 else ('items', items)
        self.val[i] = E(read, T('uint', count, (), 'num', {'buffer': True, 'place': 1, 'bits': base.t.base}), True, special)
        self.reads[i] = {'memory', *self.seen}
        return None

    def lane_read(self, i, at, base):
        """A read of a constant buffer that the library addresses by single numbers."""
        self.seen = set()
        self.use(at)
        v, d, f, m, o = self.linear(at)
        lane = None
        if v is None:
            row, lane = str(o // 4), o % 4
        elif d == 1 and f % 4 == 0 and o < 1 << 31:
            e, lane = self.leaf(v, m), o % 4
            row = (e.text if f == 4 else f'({e.p} * {f // 4})') + (f' + {o // 4}' if o // 4 else '')
        else:
            x = self.val[at]
            self.seen |= self.reads.get(at, set())
            small = ~self.zeros(at) & 0xffffffff
            row = '0' if small < 4 else f'{x.p} >> 2u'
        t = T('float', 4, (), 'num', {'cb': base.t.info['cb'], 'place': 1})
        e = E(f'{base.text}[{row}]', t)
        if lane is None:
            e = E(f'{e.text}.xyzw[{self.val[at].text if row == "0" else f"{self.val[at].p} & 3u"}]', T('float', 1, (), 'num', t.info))
        else:
            e = self.swizzle(e, [lane])
            e.t.info['place'] = 1
        self.val[i], self.reads[i] = e, set(self.seen)

    def count_helper(self, name):
        text = self.resources[name].text
        kind = text[:text.index(f' {name} : ')]
        raw = 'ByteAddress' in kind
        self.helpers.add(('gl_count', kind, f'uint gl_count({kind} t) {{ uint n{"" if raw else ", s"}; t.GetDimensions(n{"" if raw else ", s"}); return n; }}'))
        return f'gl_count({name})'

    # ---- instructions
    def instruction(self, op, a):
        self.seen, self.operands = set(), []
        t = None
        if op == 59 and len(a) > 3:
            super().instruction(op, a)
            return self.out(f'{self.val[a[1]].text} = {self.val[a[3]].text};')
        if op == 61:
            p = self.val[a[2]]
            if p.special[:1] == ('each',):
                raise Unsupported('all clip distances at once')
            if 'cb' in p.t.info or 'words' in p.t.info or p.t.info.get('bits'):
                self.seen = set(self.reads.get(a[2], ()))
                t = self.typed(a[0])
                e = E(p.text, T(p.t.base, p.t.n, (), 'num', {'cb': 1} if 'cb' in p.t.info else {}), True, p.special if p.special[:1] == ('items',) else ())
                return self.give(a[1], self.cast(e, t.base))
        if op == 62:
            p = self.val[a[0]]
            if p.t.info.get('bits'):
                v = self.cast(self.use(a[1]), 'uint')
                self.changing('memory')
                if p.special[:1] == ('raws',):
                    return self.out(f'{p.special[1]}.Store{p.t.n}({p.special[2]}, {v.text});')
                if p.special[:1] == ('rawitem',):
                    return self.out(f'{p.special[1]}.Store({p.special[2]}, {v.text});')
                if p.t.n == 1:
                    return self.out(f'{p.text} = {v.text};')
                if not re.fullmatch(r'\w+', v.text):
                    name = self.fresh(v.t)
                    self.local.append((name, num('uint', v.t.n)))
                    self.out(f'{name} = {v.text};')
                    v = E(name, v.t)
                for k, item in enumerate(p.special[1]):
                    self.out(f'{item} = {v.text}.{AXES[k]};')
                return None
        if op == 68:
            b = self.val[a[2]]
            size, n = b.t.info['words'], b.t.n
            text = self.count_helper(b.text) + (f' * {size}u' if size else ' / 4u') + (f' / {n}u' if n > 1 else '')
            self.val[a[1]], self.reads[a[1]] = E(text, num('uint'), False), set()
            return None
        if op in (224, 225) and self.stage != 'hull':
            bits = self.number(a[-1]) or 0
            self.settle()
            shared, device = bits & 0x100, bits & 0x840
            name = 'AllMemoryBarrier' if bool(shared) == bool(device) else 'GroupMemoryBarrier' if shared else 'DeviceMemoryBarrier'
            return self.out(f'{name}{"WithGroupSync" if op == 224 else ""}();')
        if op in (5364, 5365):                                       # the buffer's own type orders the pixels
            return None
        if op == 5380:
            return self.out('discard;')
        if op in (236, 238) and self.val[a[2]].special[:1] != ('rawitem',):
            raise Unsupported('signed minimum in a buffer of unsigned words')
        if op == 130 and self.val.get(a[3]) and self.val[a[3]].text == '0u':
            e = self.use(a[2])
            return self.give(a[1], self.cast(e, self.typed(a[0]).base), simple=True)
        if op == 136 and self.val[a[2]].text == '1.0' and self.val.get(a[3]) and self.val[a[3]].text == 'gl_FragCoord.w':
            self.use(a[3])
            return self.give(a[1], E('gl_FragCoord.w', num('float')), simple=True)
        if op in (213, 214):                                         # what `ddx` compiles to
            return self.give(a[1], E(f'{"ddx" if op == 213 else "ddy"}({self.use(a[2]).text})', self.typed(a[0])))
        if op in (181, 182, 185, 187, 189, 191):
            x, y = self.use(a[2]), self.use(a[3])
            if op in (181, 182):
                e = E(f'{"!" if op == 181 else ""}({x.p} < {y.p} || {x.p} > {y.p})' if x.t.n == 1 else '', num('bool'))
                if not e.text:
                    raise Unsupported('ordered comparison of vectors')
                return self.give(a[1], e)
            return self.give(a[1], E(f'!({x.p} {UNORDERED[op]} {y.p})', self.typed(a[0]), False))
        if op in (113, 114, 115):
            x, t = self.use(a[2]), self.typed(a[0])
            if op != 115 and x.t.low:                                # the sign of the narrow number counts
                x = E(f'({lowered(num("int" if op == 114 else "uint", x.t.n), ("mediump",)).text}){x.p}', num('int' if op == 114 else 'uint', x.t.n), False)
            x = x if op == 115 else self.cast(x, self.sided(x.t.base, op == 114))
            to = t if op == 115 else num(self.sided(t.base, op == 114), t.n)
            return self.give(a[1], self.cast(E(f'({to.text}){x.p}', to, False), t.base))
        if op == 80 and self.typed(a[0]).dims:
            parts = [self.use(x) for x in a[2:]]
            self.val[a[1]], self.reads[a[1]] = E('{}', self.typed(a[0]), True, ('list', parts)), set(self.seen)
            return None
        if op == 107:
            im = self.val[a[2]]
            return self.give(a[1], self.cast(self.sample_count(im), self.typed(a[0]).base))
        if op in (149, 150, 151, 152):
            return self.pair(op, a)
        if op == 81 and self.val[a[2]].special[:1] == ('pair',):
            e = self.val[a[2]].special[1][a[3]]
            return self.give(a[1], self.cast(e, self.typed(a[0]).base), simple=True)
        if op == 5381:
            return self.give(a[1], E('IsHelperLane()', num('bool')))
        if 333 <= op <= 366:
            return self.give(a[1], self.wave(op, self.typed(a[0]), a[2:]))
        if op == 169 and self.typed(a[0]).n == 1 and self.number(a[4]) == 0 and self.number(a[3]):
            c = self.use(a[2])
            e = E(f'{c.p} ? {self.val[a[3]].p} : {self.val[a[4]].p}', self.typed(a[0]), False, ('flag', c))
            return self.give(a[1], e)
        if op == 171 and self.val[a[2]].special[:1] == ('flag',) and self.number(a[3]) == 0:
            return self.give(a[1], self.val[a[2]].special[1] if self.use(a[2]) else None)
        return super().instruction(op, a)

    def sample_count(self, im):
        i = im.t.info
        kind = f'Texture2DMS{"Array" if i["array"] else ""}<{i.get("low") or i["base"]}{"" if i.get("single") else 4}>'
        self.helpers.add(('gl_samples', kind, f'uint gl_samples({kind} t) {{ uint w, h, {"d, " if i["array"] else ""}s; t.GetDimensions(w, h, {"d, " if i["array"] else ""}s); return s; }}'))
        return E(f'gl_samples({im.text})', num('uint'))

    def extended(self, t, what, a):
        if what in (76, 77, 78):
            how = {76: 'EvaluateAttributeCentroid({0})', 77: 'EvaluateAttributeAtSample({0}, {1})', 78: 'EvaluateAttributeSnapped({0}, int2(round({1} * 16.0)))'}[what]
            return E(how.format(a[0].text, *(x.p for x in a[1:])), t)
        if what == 59:
            return E(f'asdouble({a[0].p}.x, {a[0].p}.y)', t)
        if what == 60:
            self.helpers.add('gl_wide')
            return E(f'uint2((uint)gl_long({a[0].text}), (uint)(gl_long({a[0].text}) >> 32))', t)
        if what == 50 and t.base == 'double':
            return E(f'fma({", ".join(x.text for x in a)})', t)
        return super().extended(t, what, a)

    def pair(self, op, a):
        """An operation with two results: the low word, and the carry or the high word."""
        x, y = self.use(a[2]), self.use(a[3])
        if x.t.n != 1:
            raise Unsupported('carries of vectors')
        signed = op == 152
        x, y = self.cast(x, 'int' if signed else 'uint'), self.cast(y, 'int' if signed else 'uint')
        names = []
        for text in ({149: f'{x.p} + {y.p}', 150: f'{x.p} - {y.p}'}.get(op, f'{x.p} * {y.p}'), None):
            n = self.fresh(num('uint'))
            self.local.append((n, num('int' if signed else 'uint')))
            if text is None:
                self.helpers.add('gl_mul_high') if op > 150 else None
                text = {149: f'{names[0]} < {x.p} ? 1u : 0u', 150: f'{x.p} < {y.p} ? 1u : 0u'}.get(op, f'gl_mul_high({x.text}, {y.text})')
            self.out(f'{n} = {text};')
            names.append(n)
        self.val[a[1]] = E('', T('pair', 1, (), 'pair'), True, ('pair', [E(n, num('int' if signed else 'uint')) for n in names]))
        self.reads[a[1]] = set()

    def wave(self, op, t, a):
        a = a[1:]                                                    # without the scope
        if op == 333:
            return E('WaveIsFirstLane()', t)
        if op in (334, 335, 336):
            return E(f'{ {334: "WaveActiveAllTrue", 335: "WaveActiveAnyTrue", 336: "WaveActiveAllEqual"}[op]}({self.use(a[0]).text})', t)
        if op in (337, 345):
            return E(f'WaveReadLaneAt({self.use(a[0]).text}, {self.use(a[1]).text})', t)
        if op == 338:
            return E(f'WaveReadLaneFirst({self.use(a[0]).text})', t)
        if op == 339:
            x = self.use(a[0])
            return E(f'WaveActiveBallot({x.text})', t, True, ('ballot', x.text))
        if op == 342:
            x = self.use(a[1])
            if x.special[:1] != ('ballot',) or a[0] not in (0, 2):
                raise Unsupported('count of a wave mask')
            return E(f'{"WaveActiveCountBits" if a[0] == 0 else "WavePrefixCountBits"}({x.special[1]})', t)
        if op in WAVE:
            x = self.cast(self.use(a[1]), {353: 'int', 356: 'int', 354: 'uint', 357: 'uint'}.get(op, t.base))
            if a[0] == 0:
                return self.cast(E(f'WaveActive{WAVE[op]}({x.text})', num(x.t.base, t.n)), t.base)
            if a[0] == 2 and WAVE[op] in ('Sum', 'Product'):
                return E(f'WavePrefix{WAVE[op]}({x.text})', t)
        if op == 365:
            return E(f'QuadReadLaneAt({self.use(a[0]).text}, {self.use(a[1]).text})', t)
        if op == 366:
            way = {0: 'X', 1: 'Y', 2: 'Diagonal'}.get(self.number(a[1]))
            return E(f'QuadReadAcross{way}({self.use(a[0]).text})', t)
        raise Unsupported(f'wave operation {op}')

    # ---- the file
    def input_points(self):
        psv = chunks(self.container).get(b'PSV0', b'')
        return struct.unpack_from('<I', psv, 4)[0] if len(psv) > 8 else super().input_points()

    def finish(self, links=None):
        import rebuild
        if self.stage == 'domain':
            self.points = self.input_points()
        text = super().finish(links)
        text = re.sub(r'gl_FragCoord = float4\((i\.m\d+)\.xyz, 1\.0 / \1\.w\);', r'gl_FragCoord = \1;', text)
        named, _ = naming.name_program(rebuild.plain_loops(text), self.params)
        return rebuild.cube_shadows(rebuild.plain_buffers(named, True))

    @property
    def needs(self):
        """The features only Unity's newer compiler (DXC) has that the program uses, as `#pragma require` names them."""
        text = '\n'.join([*self.lines, *(f'{t.text} {n}' for n, t in self.private.items())])
        found = {need for need, words in NEEDS.items() if re.search(rf'\b(?:{words})', text)}
        if self.stage == 'compute' and re.search(r'\.(?:Sample|SampleBias|SampleCmp|CalculateLevelOfDetail\w*)\(|\bdd[xy]\w*\(', text):
            raise Unsupported("gradients in a compute program (shader model 6.6), which Unity's compiler cannot be asked for")
        return found
