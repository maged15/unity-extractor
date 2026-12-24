"""Read a shipped Shader object into passes, variants, programs and parameters.

A player-built shader keeps its compiled programs in `compressedBlob`: per platform, LZ4 segments
whose first segment starts with an entry table `u32 count; (u32 offset, u32 length, u32 segment)[]`.
Two kinds of entry share that table, both opening with the magic 0x0c0a75ba:

  program    magic, gpu program type, four counters, keywords, then the program itself: a DXBC
             container, OpenGL or Metal text, or packed SPIR-V; then the vertex channels it reads
  parameters magic, then the constant-buffer / binding / texture records that
             `unity_param_blob.parse` decodes (the names Unity strips from the DXBC)

Each pass stage (`progVertex`, `progFragment`, ...) lists its variants in `m_PlayerSubPrograms`
(program entry index plus keyword indices) with `m_ParameterBlobIndices` alongside, and hoists the
parameters every variant shares into `m_CommonParameters`, whose names are indices into the pass's
`m_NameIndices`. A variant's full parameter set is the common set unioned with its own blob.

A build for several graphics APIs lists the programs of all of them together, told apart by their gpu
program type. OpenGL and Vulkan keep both stages in one program, listed under the vertex stage.
"""
from __future__ import annotations

import hashlib
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

from UnityPy.helpers import CompressionHelper

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dxil  # noqa: E402
import unity_param_blob  # noqa: E402

D3D11, GLES2, GLES3, METAL, GLCORE, VULKAN = 4, 5, 9, 14, 15, 18
PLATFORMS = {D3D11: 'Direct3D 11', VULKAN: 'Vulkan', METAL: 'Metal', GLCORE: 'OpenGL', GLES3: 'OpenGL ES 3', GLES2: 'OpenGL ES 2'}      # best source first
GPU_TYPES = {D3D11: set(range(15, 23)), VULKAN: {25}, METAL: {23, 24}, GLCORE: {6, 7, 8}, GLES3: {2, 3, 4}, GLES2: {5}}
JOINED = {VULKAN, GLCORE, GLES3, GLES2}             # one program holds every stage
STAGES = ('progVertex', 'progFragment', 'progGeometry', 'progHull', 'progDomain')
STAGE_NAMES = {'progVertex': 'vertex', 'progFragment': 'fragment', 'progGeometry': 'geometry',
               'progHull': 'hull', 'progDomain': 'domain'}
# Unity ShaderParamType
PARAM_TYPES = {0: 'float', 1: 'int', 2: 'bool', 3: 'half', 4: 'short', 5: 'uint'}


@dataclass
class Param:
    name: str
    offset: int          # bytes within the constant buffer
    kind: str            # float / int / uint / bool
    rows: int            # 1 for vectors and scalars
    cols: int            # components (vectors) or columns (matrices)
    array: int           # 0 = not an array
    matrix: bool

    @property
    def registers(self) -> int:
        """Registers occupied (16 bytes each), from `offset`'s register."""
        elements = max(self.array, 1)
        if self.matrix:
            return elements * self.cols
        return elements if self.array else 1


@dataclass
class ConstantBuffer:
    name: str
    size: int
    params: dict = field(default_factory=dict)   # name -> Param
    structs: list = field(default_factory=list)


@dataclass
class Parameters:
    buffers: dict = field(default_factory=dict)      # name -> ConstantBuffer
    bindings: dict = field(default_factory=dict)     # name -> slot (b#)
    textures: dict = field(default_factory=dict)     # name -> dict(index, sampler, dim, multisampled)
    samplers: dict = field(default_factory=dict)     # slot -> inline sampler state bits
    buffers_srv: dict = field(default_factory=dict)  # name -> slot (t#) for (Structured)Buffers
    uavs: dict = field(default_factory=dict)         # name -> slot (u#)


@dataclass
class Variant:
    keywords: frozenset
    dxbc: bytes
    gpu_type: int
    requirements: int
    params: Parameters
    program: object = None          # a translated program (cross.py, spirv.py), when it is not Direct3D
    code: bytes = b''

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.dxbc or self.code).hexdigest()


def _program_dxbc(entry: bytes) -> bytes:
    at = entry.find(b'DXBC')
    if at < 0:
        raise ValueError('program entry without a DXBC container')
    size = struct.unpack_from('<I', entry, at + 24)[0]
    return entry[at:at + size]


def program(entry: bytes):
    """(gpu program type, keywords, code, [(vertex channel, input)]) of a program entry."""
    return _program(entry)[:4]


def _program(entry: bytes):
    version, kind = struct.unpack_from('<2I', entry, 0)
    at = 20 + 4 * (version >= 201608170)

    def names():
        nonlocal at
        count = struct.unpack_from('<I', entry, at)[0]
        at += 4
        out = []
        for _ in range(count):
            n = struct.unpack_from('<I', entry, at)[0]
            out.append(entry[at + 4:at + 4 + n].decode())
            at += 4 + (n + 3 & ~3)
        return out
    keywords = names()
    if 201806140 <= version < 202012090:
        keywords += names()
    size = struct.unpack_from('<I', entry, at)[0]
    code = entry[at + 4:at + 4 + size]
    at += 4 + (size + 3 & ~3)
    channels = []
    if at + 8 <= len(entry):
        count = struct.unpack_from('<I', entry, at + 4)[0]
        if count <= 32 and at + 8 + 8 * count <= len(entry):
            channels = [struct.unpack_from('<2I', entry, at + 8 + 8 * i) for i in range(count)]
            at += 8 + 8 * count
    return kind, keywords, code, channels, at


def attached(entry: bytes) -> dict | None:
    """The parameters of a program, which follow it before Unity 2021.2 and are an entry of their own later."""
    rest = entry[_program(entry)[4]:]
    return unity_param_blob.parse(struct.pack('<I', unity_param_blob.MAGIC) + rest, strict=True) if len(rest) > 4 else None


def platforms(tree: dict) -> list[int]:
    """The graphics APIs this shader has programs for, the best source first."""
    return [p for p in PLATFORMS if p in tree['platforms']]


def _list(x):
    return x if isinstance(x, list) else [x]


class ShaderBlob:
    """The decompressed program store of one shader object for one graphics API."""

    def __init__(self, tree: dict, platform: int = D3D11):
        try:
            p = tree['platforms'].index(platform)
        except ValueError:
            raise ValueError(f'shader has no {PLATFORMS.get(platform, platform)} programs') from None
        self.platform = platform
        packed = bytes(tree['compressedBlob'])
        self.segments = []
        for off, clen, dlen in zip(_list(tree['offsets'][p]), _list(tree['compressedLengths'][p]),
                                   _list(tree['decompressedLengths'][p])):
            self.segments.append(CompressionHelper.decompress_lz4(packed[off:off + clen], dlen))
        table = self.segments[0]
        count = struct.unpack_from('<I', table, 0)[0]
        self.entries = [struct.unpack_from('<3I', table, 4 + 12 * i) for i in range(count)]

    def entry(self, index: int) -> bytes:
        off, length, segment = self.entries[index]
        return self.segments[segment][off:off + length]


def _names(pass_tree: dict) -> dict:
    return {index: name for name, index in pass_tree['m_NameIndices']}


def _slot(record: dict, key: str = 'm_Index') -> int:
    """A register: a plain number, or since Unity 6000.6 a record with a register space that Direct3D 11 has no use for."""
    if key in record:
        return record[key]
    binding = record[{'m_Index': 'm_Binding', 'm_SamplerIndex': 'm_SamplerBinding', 'bindPoint': 'm_Binding'}[key]]
    if binding['m_EncodedData']:
        raise ValueError(f'binding outside of register space 0: {binding}')
    slot = binding['m_Slot']
    return slot if slot < 2**31 else slot - 2**32


def _listed(sub: dict) -> list:
    """[(index of the name, is it local)] of a variant's keywords, before Unity 2021.2: they are among the names of the pass."""
    if 'm_GlobalKeywordIndices' in sub:
        return [(k, False) for k in sub['m_GlobalKeywordIndices']] + [(k, True) for k in sub['m_LocalKeywordIndices']]
    return [(k, False) for k in sub['m_KeywordIndices']]


def tiers(stage: dict) -> list:
    """[(variants, where their parameters are)]. Before Unity 2021.2 there is one list, and each variant holds its parameters itself."""
    if 'm_PlayerSubPrograms' in stage:
        places = stage['m_ParameterBlobIndices']
        return [(programs, places[i] if places else []) for i, programs in enumerate(stage['m_PlayerSubPrograms'])]
    return [(stage['m_SubPrograms'], [])]


def keywords(form: dict) -> tuple[list, list]:
    """(names, flags) of a shader's keywords. The lowest flag says that a keyword is local."""
    if 'm_KeywordNames' in form:
        return form['m_KeywordNames'], form['m_KeywordFlags']
    found = {}
    for p in (p for s in form['m_SubShaders'] for p in s['m_Passes']):
        names = _names(p)
        for stage in STAGES:
            for programs, _ in tiers(p[stage]):
                for sub in programs:
                    for k, local in _listed(sub):
                        found[names[k]] = found.get(names[k], 0) | local
    return [*found], [*found.values()]


def _common(cp: dict, names: dict) -> Parameters:
    out = Parameters()

    def param(p, matrix):
        return Param(name=names[p['m_NameIndex']], offset=p['m_Index'] if 'm_Index' in p else p['m_OffsetInConstantBuffer'], kind=PARAM_TYPES.get(p['m_Type'], 'float'),
                     rows=p['m_RowCount'] if matrix else 1,
                     cols=p.get('m_ColumnCount', 4) if matrix else p['m_Dim'],
                     array=p['m_ArraySize'], matrix=matrix)

    for cb in cp['m_ConstantBuffers']:
        buf = ConstantBuffer(names[cb['m_NameIndex']], cb['m_Size'])
        for p in cb['m_VectorParams']:
            q = param(p, False)
            buf.params[q.name] = q
        for p in cb['m_MatrixParams']:
            q = param(p, True)
            buf.params[q.name] = q
        for st in cb.get('m_StructParams', []):
            members = [(param(q, m)) for m, key in ((False, 'm_VectorParams'), (True, 'm_MatrixParams')) for q in st.get(key, st.get(key.replace('Params', 'Members'), []))]
            buf.structs.append(dict(name=names[st['m_NameIndex']], index=st['m_Index'] if 'm_Index' in st else st['m_OffsetInConstantBuffer'], array_size=st['m_ArraySize'], size=st['m_StructSize'],
                                    params=[dict(name=q.name, index=q.offset, rows=q.rows, cols=q.cols, array_size=q.array, is_matrix=q.matrix, param_type={v: k for k, v in PARAM_TYPES.items()}[q.kind]) for q in members]))
        out.buffers[buf.name] = buf
    for b in cp['m_ConstantBufferBindings']:
        out.bindings[names[b['m_NameIndex']]] = _slot(b)
    for t in cp['m_TextureParams']:
        out.textures[names[t['m_NameIndex']]] = dict(index=_slot(t), sampler=_slot(t, 'm_SamplerIndex'),
                                                     dim=t['m_Dim'], multisampled=t['m_MultiSampled'])
    for s in cp['m_Samplers']:
        out.samplers[_slot(s, 'bindPoint')] = s['sampler']
    for b in cp['m_BufferParams']:
        out.buffers_srv[names[b['m_NameIndex']]] = _slot(b)
    for u in cp['m_UAVParams']:
        out.uavs[names[u['m_NameIndex']]] = _slot(u)
    return out


def _merge(base: Parameters, own: Parameters) -> Parameters:
    out = Parameters(**{k: {**getattr(own, k), **getattr(base, k)} for k in ('bindings', 'textures', 'samplers', 'buffers_srv', 'uavs')})
    for name in [*base.buffers, *(n for n in own.buffers if n not in base.buffers)]:
        a, b = base.buffers.get(name), own.buffers.get(name)
        out.buffers[name] = ConstantBuffer(name, max(x.size for x in (a, b) if x), {**(b.params if b else {}), **(a.params if a else {})}, list(a and a.structs or b and b.structs or []))
    return out


def _merge_blob(base: Parameters, blob: dict) -> Parameters:
    out = Parameters(
        buffers={n: ConstantBuffer(b.name, b.size, dict(b.params), list(b.structs)) for n, b in base.buffers.items()},
        bindings=dict(base.bindings), textures=dict(base.textures), samplers=dict(base.samplers),
        buffers_srv=dict(base.buffers_srv), uavs=dict(base.uavs))
    for cb in blob['constant_buffers']:
        buf = out.buffers.setdefault(cb['name'], ConstantBuffer(cb['name'], cb['size']))
        buf.size = max(buf.size, cb['size'])
        for p in cb['params']:
            buf.params.setdefault(p['name'], Param(
                name=p['name'], offset=p['index'], kind=PARAM_TYPES.get(p['param_type'], 'float'),
                rows=p['rows'] if p['is_matrix'] else 1, cols=p['cols'], array=p['array_size'],
                matrix=p['is_matrix']))
        buf.structs = buf.structs or cb['structs']
    for b in blob.get('bindings', []):
        out.bindings.setdefault(b['name'], b['index'])
    for t in blob.get('textures', []):
        out.textures.setdefault(t['name'], dict(index=t['index'], sampler=t['sampler_index'],
                                                dim=t['dimension'], multisampled=t['multisampled']))
    for s in blob.get('samplers', []):
        out.samplers.setdefault(s['index'], s['sampler'])
    for b in blob.get('buffers', []):
        out.buffers_srv.setdefault(b['name'], b['index'])
    for u in blob.get('uavs', []):
        out.uavs.setdefault(u['name'], u['index'])
    return out


def stage_variants(blob: ShaderBlob, pass_tree: dict, stage_name: str, keyword_names: list) -> list[Variant]:
    """Every shipped variant of one pass stage for the blob's graphics API (tiers merged)."""
    joined = blob.platform in JOINED                    # its vertex entries hold the programs of all stages
    stage = pass_tree['progVertex' if joined else stage_name]
    names = _names(pass_tree)
    common = _common(stage['m_CommonParameters'], names) if 'm_CommonParameters' in stage else Parameters()
    variants = []
    for programs, param_indices in tiers(stage):
        for i, sub in enumerate(programs):
            if sub['m_GpuProgramType'] not in GPU_TYPES[blob.platform]:
                continue
            params = common
            if i < len(param_indices):
                parsed = unity_param_blob.parse(blob.entry(param_indices[i]), strict=True)
                params = _merge_blob(common, parsed)
            elif 'm_PlayerSubPrograms' not in stage:
                params = _merge(common, _common(sub.get('m_Parameters', sub), names))
            keywords = frozenset(keyword_names[k] for k in sub['m_KeywordIndices']) if 'm_PlayerSubPrograms' in stage else frozenset(names[k] for k, _ in _listed(sub))
            entry = blob.entry(sub['m_BlobIndex'])
            if 'm_PlayerSubPrograms' not in stage:
                own = attached(entry)
                params = _merge_blob(params, own) if own else params
            if blob.platform == D3D11:
                container, program = _program_dxbc(entry), None
                if dxil.is_dxil(container):
                    key = (sub['m_BlobIndex'], param_indices[i] if i < len(param_indices) else -1)
                    store = blob.__dict__.setdefault('programs', {})
                    program = store[key] = store.get(key) or dxil.Dxil(container, params)
                variants.append(Variant(keywords=keywords, dxbc=b'' if program else container, gpu_type=sub['m_GpuProgramType'],
                                        requirements=sub['m_ShaderRequirements'], params=params, program=program, code=container if program else b''))
                continue
            stages, code = translated(blob, sub['m_BlobIndex'], entry, param_indices[i] if i < len(param_indices) else -1, params, stage_name)
            if STAGE_NAMES[stage_name] in stages:
                variants.append(Variant(keywords=keywords, dxbc=b'', gpu_type=sub['m_GpuProgramType'], requirements=sub['m_ShaderRequirements'],
                                        params=params, program=stages[STAGE_NAMES[stage_name]], code=code))
    return variants


def translated(blob: ShaderBlob, index: int, entry: bytes, param_index: int, params: Parameters, stage_name: str):
    """({stage: program}, code) of a program that is not Direct3D."""
    import cross
    import gl_depth
    import spirv
    key = (index, param_index, stage_name if blob.platform == METAL else '')
    store = blob.__dict__.setdefault('programs', {})
    if key not in store:
        _, _, code, channels = program(entry)
        if blob.platform == VULKAN:
            stages = spirv.vulkan(code, params, channels)
        elif blob.platform == METAL:
            stages = {STAGE_NAMES[stage_name]: cross.Metal(code.decode('latin1'), STAGE_NAMES[stage_name])}
        else:
            stages = cross.opengl(code.decode('latin1'))
            found = gl_depth.unfold(stages)
            blob.__dict__.setdefault('depth_notes', set()).update(found)
        store[key] = stages, code
    return store[key]
