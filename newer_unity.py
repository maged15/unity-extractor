"""File format changes of recent Unity versions that UnityPy does not read yet. Importing this module adds them."""
from UnityPy.helpers.TypeTreeNode import TypeTreeNode
from UnityPy.streams import EndianBinaryReader

MAGIC = b'mhtt'
known = TypeTreeNode.parse_blob.__func__


def parse_blob(cls, reader, version):
    """Serialized file version 23 (Unity 6000.5 and newer): a type tree has its content's hash and size in front of it,
    then a small header. Size 0: the tree is kept elsewhere and the built-in layouts have to do."""
    if version < 23:
        return known(cls, reader, version)
    reader.read_bytes(16)
    size = reader.read_int()
    if not size:
        return None
    blob = reader.read_bytes(size)
    if blob[:4] != MAGIC:
        raise ValueError(f'unknown type tree format {blob[:4]!r}')
    return known(cls, EndianBinaryReader(blob[8:], reader.endian), version)


TypeTreeNode.parse_blob = classmethod(parse_blob)
