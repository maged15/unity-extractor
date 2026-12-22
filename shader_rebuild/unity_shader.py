"""Read a shipped Unity 2022.3 Shader object into passes, variants, programs and parameters.

A player-built shader keeps its compiled programs in `compressedBlob`: per platform, LZ4 segments
whose first segment starts with an entry table `u32 count; (u32 offset, u32 length, u32 segment)[]`.
Two kinds of entry share that table, both opening with the magic 0x0c0a75ba:

  program    magic, gpu program type, requirements, keywords..., then the DXBC container
  parameters magic, then the constant-buffer / binding / texture records that
             `unity_param_blob.parse` decodes (the names Unity strips from the DXBC)

Each pass stage (`progVertex`, `progFragment`, ...) lists its variants in `m_PlayerSubPrograms`
(program entry index plus keyword indices) with `m_ParameterBlobIndices` alongside, and hoists the
parameters every variant shares into `m_CommonParameters`, whose names are indices into the pass's
`m_NameIndices`. A variant's full parameter set is the common set unioned with its own blob.
"""
from __future__ import annotations

import hashlib
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

from UnityPy.helpers import CompressionHelper

sys.path.insert(0, str(Path(__file__).resolve().parent))
import unity_param_blob  # noqa: E402

D3D11 = 4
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

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.dxbc).hexdigest()


def _program_dxbc(entry: bytes) -> bytes:
    at = entry.find(b'DXBC')
    if at < 0:
        raise ValueError('program entry without a DXBC container')
    size = struct.unpack_from('<I', entry, at + 24)[0]
    return entry[at:at + size]


class ShaderBlob:
    """The decompressed D3D11 program store of one shader object."""

    def __init__(self, tree: dict):
        try:
            p = tree['platforms'].index(D3D11)
        except ValueError:
            raise ValueError('shader has no D3D11 programs') from None
        packed = bytes(tree['compressedBlob'])
        self.segments = []
        for off, clen, dlen in zip(tree['offsets'][p], tree['compressedLengths'][p],
                                   tree['decompressedLengths'][p]):
            self.segments.append(CompressionHelper.decompress_lz4(packed[off:off + clen], dlen))
        table = self.segments[0]
        count = struct.unpack_from('<I', table, 0)[0]
        self.entries = [struct.unpack_from('<3I', table, 4 + 12 * i) for i in range(count)]

    def entry(self, index: int) -> bytes:
        off, length, segment = self.entries[index]
        return self.segments[segment][off:off + length]


def _names(pass_tree: dict) -> dict:
    return {index: name for name, index in pass_tree['m_NameIndices']}


def _common(stage: dict, names: dict) -> Parameters:
    cp = stage['m_CommonParameters']
    out = Parameters()

    def param(p, matrix):
        return Param(name=names[p['m_NameIndex']], offset=p['m_Index'], kind=PARAM_TYPES.get(p['m_Type'], 'float'),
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
        buf.structs = cb.get('m_StructParams', [])
        out.buffers[buf.name] = buf
    for b in cp['m_ConstantBufferBindings']:
        out.bindings[names[b['m_NameIndex']]] = b['m_Index']
    for t in cp['m_TextureParams']:
        out.textures[names[t['m_NameIndex']]] = dict(index=t['m_Index'], sampler=t['m_SamplerIndex'],
                                                     dim=t['m_Dim'], multisampled=t['m_MultiSampled'])
    for s in cp['m_Samplers']:
        out.samplers[s['bindPoint']] = s['sampler']
    for b in cp['m_BufferParams']:
        out.buffers_srv[names[b['m_NameIndex']]] = b['m_Index']
    for u in cp['m_UAVParams']:
        out.uavs[names[u['m_NameIndex']]] = u['m_Index']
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
    """Every shipped variant of one pass stage (tiers merged; GHPC ships a single tier list)."""
    stage = pass_tree[stage_name]
    names = _names(pass_tree)
    common = _common(stage, names)
    variants = []
    for tier, programs in enumerate(stage['m_PlayerSubPrograms']):
        param_indices = stage['m_ParameterBlobIndices'][tier] if stage['m_ParameterBlobIndices'] else []
        for i, sub in enumerate(programs):
            params = common
            if i < len(param_indices):
                parsed = unity_param_blob.parse(blob.entry(param_indices[i]), strict=True)
                params = _merge_blob(common, parsed)
            variants.append(Variant(
                keywords=frozenset(keyword_names[k] for k in sub['m_KeywordIndices']),
                dxbc=_program_dxbc(blob.entry(sub['m_BlobIndex'])),
                gpu_type=sub['m_GpuProgramType'], requirements=sub['m_ShaderRequirements'],
                params=params))
    return variants
