"""Layouts from assemblies, on invented metadata."""
import ctypes, struct, sys, types, unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import layouts, signatures  # noqa: E401,E402


def assembly(fields, specs):
    """The smallest .NET file that signatures can be read from: a Field and a TypeSpec table."""
    blob, at = b'\0', []
    for s in fields + specs:
        at.append(len(blob))
        blob += bytes([len(s)]) + s
    tables = struct.pack('<IBBBBQQ', 0, 2, 0, 0, 1, 1 << 4 | 1 << 27, 0) + struct.pack('<II', len(fields), len(specs))
    tables += b''.join(struct.pack('<HHH', 6, 0, a) for a in at[:len(fields)]) + b''.join(struct.pack('<H', a) for a in at[len(fields):])
    tables += bytes(-len(tables) % 4)
    version = b'v4.0.30319\0\0'
    head = struct.pack('<IHHII', 0x424A5342, 1, 1, 0, len(version)) + version + struct.pack('<HH', 0, 2)
    start = len(head) + 12 + 16
    head += struct.pack('<II', start, len(tables)) + b'#~\0\0'
    head += struct.pack('<II', start + len(tables), len(blob)) + b'#Blob\0\0\0'
    metadata = head + tables + blob
    cli = struct.pack('<IHHII', 72, 2, 5, 0x2000 + 72, len(metadata)) + bytes(56)
    body = cli + metadata
    optional = bytearray(224)
    struct.pack_into('<H', optional, 0, 0x10B)
    struct.pack_into('<II', optional, 208, 0x2000, 72)
    dos = bytearray(64)
    dos[:2], dos[0x3C:] = b'MZ', struct.pack('<I', 64)
    pe = b'PE\0\0' + struct.pack('<HHIIIHH', 0x14C, 1, 0, 0, 0, len(optional), 0)
    place = 64 + len(pe) + len(optional) + 40
    section = b'.text\0\0\0' + struct.pack('<IIII', len(body), 0x2000, len(body), place) + bytes(16)
    return bytes(dos) + pe + bytes(optional) + section + body


R4, FIELD = 0x0C, 0x06
MULTI = bytes([0x14, R4, 2, 0, 2, 0, 0])                                 # float[,]
JAGGED = bytes([0x1D] * 6 + [R4])


class ArraysOfSeveralDimensions(unittest.TestCase):
    def test_only_their_signatures_change_and_keep_their_length(self):
        fields = [bytes([FIELD]) + MULTI, bytes([FIELD, R4]), bytes([FIELD, 0x1D, R4]),
                  bytes([FIELD, 0x15, 0x12, 5, 1]) + MULTI]                 # List<float[,]>
        specs = [bytes([0x15, 0x12, 9, 2, 0x08]) + MULTI]                   # a base class Name<int, float[,]>
        old = assembly(fields, specs)
        new = signatures.saved_only(old)
        self.assertEqual(len(new), len(old))
        want = bytearray(assembly([bytes([FIELD]) + JAGGED, fields[1], fields[2], bytes([FIELD, 0x15, 0x12, 5, 1]) + JAGGED],
                                  [bytes([0x15, 0x12, 9, 2, 0x08]) + JAGGED]))
        for n in 0, 3:                                                    # a float[,], and a generic type given one, are not saved at all
            want[signatures.blobs(old)[n][2]] |= 0x80
        self.assertEqual(new, bytes(want))

    def test_pointer_sized_fields_are_marked_as_not_saved(self):
        old = assembly([bytes([FIELD, 0x18]), bytes([FIELD, 0x1D, 0x19]), bytes([FIELD, 0x15, 0x12, 5, 1, 0x18]), bytes([FIELD, R4])], [])
        new = signatures.saved_only(old)
        self.assertEqual([new[row] & 0x80 for _, _, row in signatures.blobs(old)], [0x80, 0x80, 0x80, 0])
        self.assertEqual(sum(a != b for a, b in zip(old, new)), 3)

    def test_what_is_never_saved_is_told_by_shape(self):
        names = {1: ('System.Collections.Generic', 'List`1'), 2: ('System.Collections.Generic', 'Dictionary`2'), 3: ('Game', 'Gen`1')}
        of = lambda kind, *args: bytes([0x15, 0x12, kind << 2 | 1, len(args)]) + b''.join(args)
        saved = lambda body, flags=6: not signatures.never_saved(bytes([FIELD]) + body, flags, names)
        number_, array = bytes([R4]), bytes([0x1D, R4])
        self.assertEqual([saved(x) for x in (number_, array, of(1, number_), of(3, array), bytes([0x1D]) + of(3, number_))], [True] * 5)
        self.assertEqual([saved(x) for x in (bytes([0x1D]) + array, bytes([0x1D]) + of(1, number_), MULTI, of(1, array), of(1, of(1, number_)), of(2, number_, number_))], [False] * 6)
        self.assertFalse(saved(number_, 0x16))                                # static

    def test_an_element_that_is_an_array_itself(self):
        sig = bytearray([FIELD, 0x14, 0x14, R4, 2, 0, 0, 2, 0, 0])
        self.assertEqual(signatures.flatten(sig, 1), len(sig))
        self.assertNotIn(0x14, sig[1:])
        self.assertEqual(sig[-1], R4)


class Names(unittest.TestCase):
    def test_names_of_any_script_go_to_the_library_and_come_back(self):
        class Native(ctypes.Structure):
            _fields_ = [('m_Type', ctypes.c_char_p), ('m_Name', ctypes.c_char_p), ('m_Level', ctypes.c_int), ('m_MetaFlag', ctypes.c_int)]
        asked = []
        rows = (Native * 1)(Native('Данные'.encode(), '速度'.encode(), 0, 4))

        def generate(ptr, assembly, name, nodes, count):
            asked.append((assembly.decode(), name.decode()))
            nodes._obj.contents = rows[0]
            count._obj.value = 1
            return 0
        native = types.SimpleNamespace(TypeTreeNodeNative=Native, TypeTreeNode=lambda *a: a,
                                       DLL=types.SimpleNamespace(TypeTreeGenerator_generateTreeNodesRaw=generate, TypeTreeGenerator_freeTreeNodesRaw=lambda *a: None))
        with mock.patch.dict(sys.modules, {'TypeTreeGeneratorAPI.TypeTreeGenerator': native}):
            got = layouts.ShippedLayouts.get_nodes(types.SimpleNamespace(ptr=None), 'Spiel.dll', 'Игра.Танк')
        self.assertEqual((asked, got), ([('Spiel.dll', 'Игра.Танк')], [('Данные', '速度', 0, 4)]))


if __name__ == '__main__':
    unittest.main()
