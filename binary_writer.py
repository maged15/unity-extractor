"""Write one object as a binary Unity asset file: half the size of the text form for textures and meshes, and faster to import.

The file carries the layout of its object, so the editor reads it field by field whatever its own layout is."""
import struct

from UnityPy.helpers.TypeTreeHelper import write_typetree
from UnityPy.streams import EndianBinaryWriter

LIMIT = 1 << 16
NO_TARGET = -2


def nodes(root):
    out, stack = [], [root]
    while stack:
        n = stack.pop()
        out.append(n)
        stack.extend(reversed(n.m_Children))
    return out


def type_tree(root):
    flat, strings, at, rows = nodes(root), bytearray(), {}, bytearray()

    def name(s):
        if s not in at:
            at[s] = len(strings)
            strings.extend(s.encode() + b'\0')
        return at[s]
    for i, n in enumerate(flat):
        array = 1 if n.m_Type == 'Array' or (n.m_Type == 'TypelessData') else 0
        rows += struct.pack('<HBBIIiiIQ', n.m_Version, n.m_Level, array, name(n.m_Type), name(n.m_Name), n.m_ByteSize if n.m_ByteSize is not None else -1, i, n.m_MetaFlag or 0, 0)
    return struct.pack('<ii', len(flat), len(strings)) + bytes(rows) + bytes(strings)


def asset(version, class_id, file_id, root, tree):
    """The bytes of an asset file that holds this one object. It must not refer to other files."""
    w = EndianBinaryWriter(endian='<')
    write_typetree(tree, root, w)
    data = w.bytes
    meta = version.encode() + b'\0' + struct.pack('<i?i', NO_TARGET, True, 1)
    meta += struct.pack('<i?h', class_id, False, -1) + bytes(16) + type_tree(root) + struct.pack('<i', 0)
    meta += struct.pack('<i', 1)
    meta += bytes(-(48 + len(meta)) % 4) + struct.pack('<qqIi', file_id, 0, len(data), 0)
    meta += struct.pack('<iii', 0, 0, 0) + b'\0'                     # script types, other files, referenced types, user text
    start = (48 + len(meta) + 15) // 16 * 16
    head = struct.pack('>IIIIB3x', 0, 0, 22, 0, 0) + struct.pack('>Iqqq', len(meta), start + len(data), start, 0)
    return head + meta + bytes(start - len(head) - len(meta)) + data
