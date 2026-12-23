#!/usr/bin/env python3
"""Parser for Unity's per-variant shader parameter blob (magic 0x0c0a75ba).

Unity strips the DXBC reflection (RDEF) names out of shipped shader programs, so
a decompiled program only refers to `cb0[4]`, `t0`, `s2`. The names live instead
in two places on the shader asset:

  * the pass's `m_CommonParameters` (serialized, already in metadata.json), and
  * a per-variant *parameter blob*, stored as an ordinary entry in the same
    compressed blob array as the DXBC programs, selected by
    `m_ParameterBlobIndices[tier][subprogram]`.

The blob carries whatever the common parameters leave out, which for GHPC is
usually the Unity engine constant buffers (UnityPerDraw, UnityPerFrame,
UnityLighting, ...) and their register bindings. Union the two and every
`cbN[i]` / `tN` / `sN` in a decompiled program resolves to a real name.

Layout (little endian), reverse engineered from GHPC's 2022.3 shaders and
validated by exact-length consumption over every blob in the recovery set:

    u32   magic = 0x0c0a75ba
    u32   constant_buffer_count       (the first record is an empty placeholder)
    CB[]  constant_buffer_count records
    u32   binding_count
    BND[] binding_count records

    CB  := str name; u32 size; u32 param_count; PARAM[param_count];
           u32 struct_count; STRUCT[struct_count]
    PARAM  := str name; u32 array_size; u32 rows; u32 cols; u32 is_matrix;
              u32 flags; u32 byte_index
    STRUCT := str name; u32 index; u32 array_size; u32 size;
              u32 param_count; PARAM[param_count]
    BND := str name; u32 array_size; u32 index; u32 flags

    str := u32 length; `length` bytes; zero padding to a 4 byte boundary
"""
import struct

MAGIC = 0x0C0A75BA          # the blob version, a date: 2020-12-09
SPLIT = 202605290           # Unity 6000.6: another layout, see parse_split


class BlobError(Exception):
    pass


class _Reader:
    def __init__(self, data):
        self.d = data
        self.p = 0

    def u32(self):
        if self.p + 4 > len(self.d):
            raise BlobError("truncated u32 at %d" % self.p)
        v = struct.unpack_from("<I", self.d, self.p)[0]
        self.p += 4
        return v

    def string(self):
        n = self.u32()
        if n > 512 or self.p + n > len(self.d):
            raise BlobError("bad string length %d at %d" % (n, self.p))
        s = self.d[self.p:self.p + n].decode("utf-8", "replace")
        self.p += n
        pad = (-n) % 4
        if self.d[self.p:self.p + pad] != b"\0" * pad:
            raise BlobError("non-zero string padding at %d" % self.p)
        self.p += pad
        return s


def _param(r):
    name = r.string()
    param_type = r.u32()
    rows = r.u32()
    cols = r.u32()
    is_matrix = r.u32()
    array_size = r.u32()
    index = r.u32()
    if rows > 4 or cols > 4 or is_matrix > 1:
        raise BlobError("implausible param %r rows=%d cols=%d m=%d"
                        % (name, rows, cols, is_matrix))
    return {
        "name": name, "array_size": array_size, "rows": rows, "cols": cols,
        "is_matrix": bool(is_matrix), "param_type": param_type, "index": index,
        # bytes this parameter occupies in its constant buffer
        "size": (max(array_size, 1) * rows * 16) if is_matrix
                else (array_size * 16 if array_size else cols * 4),
    }


_NAME_OK = set("abcdefghijklmnopqrstuvwxyz"
               "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_$[]. ")


def _plausible_name(s):
    # An empty name is legitimate: anonymous sampler records carry no name.
    if not s:
        return True
    return (s[0].isalpha() or s[0] in "_$") and all(c in _NAME_OK for c in s)


def _parse_tail(data, start):
    # Unity 2022 record tags: texture=0, cbuffer=1, buffer=2, UAV=3, sampler=4.
    # Reference: AssetRipper 1.3.5 ShaderBlob/ShaderSubProgram.cs ReadParameters.
    r = _Reader(data); r.p = start
    textures, bindings, samplers, buffers, uavs = [], [], [], [], []
    try:
        count = r.u32()
        if count > 4096:
            raise BlobError("implausible record count")
        for _ in range(count):
            name = r.string()
            kind, index, extra = r.u32(), r.u32(), r.u32()
            if not _plausible_name(name):
                raise BlobError("implausible record name")
            if kind == 0:
                flags = r.u32()
                textures.append(dict(name=name, index=index, sampler_index=extra if extra < 2**31 else extra-2**32,
                                     kind=flags, dimension=flags >> 1, multisampled=bool(flags & 1)))
            elif kind == 1:
                bindings.append(dict(name=name, index=index, flags=extra))
            elif kind == 4:
                samplers.append(dict(index=index, sampler=extra))
            elif kind in (2, 3):
                (buffers if kind == 2 else uavs).append(dict(name=name, index=index, flags=extra))
            else:
                raise BlobError("unsupported record type %d" % kind)
        if r.p != len(data):
            raise BlobError("trailing bytes")
    except BlobError as exc:
        return None, str(exc)
    return dict(textures=textures, bindings=bindings, samplers=samplers, buffers=buffers, uavs=uavs,
                tail_shape="%dtex+%dbind+%dsampler" % (len(textures),len(bindings),len(samplers))), None


def parse_split(data):
    """The layout of Unity 6000.6, checked by using up every byte:

        u32 version; u32 count; CB[count]; then five counted lists: textures, one that was
        empty everywhere so far, constant buffer bindings, buffers, samplers

        CB      := str name; u32 size; counted VECTOR, MATRIX and STRUCT lists
        VECTOR  := str name; u16 components; u16 type; u32 array_size; u32 byte offset
        MATRIX  := the same with rows for components
        STRUCT  := str name; u32 offset; u32 array_size; u32 size; counted VECTOR and MATRIX lists
        BINDING := u32 encoded; u32 slot
        texture := str name; BINDING; BINDING of its sampler; u32 dimension << 1 | multisampled
        cbuffer := str name; BINDING        sampler := BINDING; u32 state
        buffer  := str name; BINDING; u32 array_size; u32 resource type
    """
    r = _Reader(data)
    r.u32()

    def many(read, *args):
        count = r.u32()
        if count > 4096:
            raise BlobError("implausible count %d at %d" % (count, r.p))
        return [read(*args) for _ in range(count)]

    def param(matrix):
        name, shape, array_size, index = r.string(), r.u32(), r.u32(), r.u32()
        lanes, kind = shape & 0xFFFF, shape >> 16
        if not 1 <= lanes <= 4 or kind > 5 or not _plausible_name(name):
            raise BlobError("implausible param %r %#x" % (name, shape))
        return {"name": name, "array_size": array_size, "rows": lanes if matrix else 1, "cols": 4 if matrix else lanes,
                "is_matrix": matrix, "param_type": kind, "index": index,
                "size": max(array_size, 1) * lanes * 16 if matrix else array_size * 16 if array_size else lanes * 4}

    def struct_():
        out = {"name": r.string(), "index": r.u32(), "array_size": r.u32(), "size": r.u32()}
        return {**out, "params": many(param, False) + many(param, True)}

    def buffer():
        name, size = r.string(), r.u32()
        return {"name": name, "size": size, "params": many(param, False) + many(param, True), "structs": many(struct_)}

    def binding():
        encoded, slot = r.u32(), r.u32()
        if encoded:
            raise BlobError("binding outside of register space 0 at %d" % r.p)
        return slot

    def texture():
        name, index, sampler, kind = r.string(), binding(), binding(), r.u32()
        return dict(name=name, index=index, sampler_index=sampler if sampler < 2**31 else sampler - 2**32,
                    kind=kind, dimension=kind >> 1, multisampled=bool(kind & 1))

    def named():
        return dict(name=r.string(), index=binding(), flags=0)

    def resource():
        out = named()
        if r.u32() != 1:
            raise BlobError("array of buffers %r" % out["name"])
        return dict(out, flags=r.u32())

    def unknown():
        raise BlobError("a record in the list that was empty so far")

    def sampler():
        return dict(index=binding(), sampler=r.u32())

    buffers = [b for b in many(buffer) if b["name"]]
    out = dict(constant_buffers=buffers, tail_note=None, textures=many(texture), uavs=many(unknown), bindings=many(named),
               buffers=many(resource), samplers=many(sampler))
    if r.p != len(data):
        raise BlobError("trailing bytes")
    return out


def parse(data, strict=True):
    """Parse a parameter blob.

    Returns a dict with `constant_buffers`, `bindings`, `textures` and
    `tail_note`. The constant-buffer section is decoded exactly; the trailing
    sections are resolved by unambiguous fit. If the tail cannot be resolved,
    `strict=True` raises and `strict=False` returns the constant buffers with
    `tail_note` set, so callers never receive guessed bindings.
    """
    r = _Reader(data)
    version = r.u32()
    if version >= SPLIT:
        return parse_split(data)
    if version != MAGIC:
        raise BlobError("unknown parameter blob version %d" % version)
    cbs = []
    for _ in range(r.u32()):
        name = r.string()
        size = r.u32()
        params = [_param(r) for _ in range(r.u32())]
        structs = []
        for _ in range(r.u32()):
            sname = r.string()
            sindex = r.u32()
            sarray = r.u32()
            ssize = r.u32()
            sparams = [_param(r) for _ in range(r.u32())]
            structs.append({"name": sname, "index": sindex, "array_size": sarray,
                            "size": ssize, "params": sparams})
        if name:
            cbs.append({"name": name, "size": size, "params": params,
                        "structs": structs})
    tail, note = _parse_tail(data, r.p)
    if tail is None:
        if strict:
            raise BlobError(note)
        return {"constant_buffers": cbs, "bindings": [], "textures": [],
                "tail_note": note}
    out = {"constant_buffers": cbs, "tail_note": None}
    out.update(tail)
    return out
