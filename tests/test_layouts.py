"""Layouts from assemblies, on invented metadata."""
import ctypes, os, struct, sys, time, types, unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import layouts, project_text, signatures, unity_text  # noqa: E401,E402


def assembly(fields, specs, types=(), module='Game.dll'):
    """The smallest .NET file that signatures can be read from: a Field and a TypeSpec table, and for `types`,
    [(flags, namespace, name)], the module's and the type definitions'."""
    blob, at = b'\0', []
    for s in fields + specs:
        at.append(len(blob))
        blob += bytes([len(s)]) + s
    strings = bytearray(b'\0')

    def word(s):
        strings.extend(s.encode() + b'\0')
        return len(strings) - len(s.encode()) - 1
    rows = {0: [struct.pack('<HHHHH', 0, word(module), 0, 0, 0)] if types else [],
            2: [struct.pack('<IHHHHH', flags, word(name), word(space), 0, 1, 1) for flags, space, name in types],
            4: [struct.pack('<HHH', 6, 0, a) for a in at[:len(fields)]], 27: [struct.pack('<H', a) for a in at[len(fields):]]}
    there = [t for t in rows if rows[t] or t in (4, 27)]
    tables = struct.pack('<IBBBBQQ', 0, 2, 0, 0, 1, sum(1 << t for t in there), 0) + b''.join(struct.pack('<I', len(rows[t])) for t in there)
    tables += b''.join(b''.join(rows[t]) for t in there)
    tables += bytes(-len(tables) % 4)
    strings += bytes(-len(strings) % 4)
    version = b'v4.0.30319\0\0'
    head = struct.pack('<IHHII', 0x424A5342, 1, 1, 0, len(version)) + version + struct.pack('<HH', 0, 3)
    start = len(head) + 12 + 16 + 20
    head += struct.pack('<II', start, len(tables)) + b'#~\0\0'
    head += struct.pack('<II', start + len(tables), len(blob)) + b'#Blob\0\0\0'
    head += struct.pack('<II', start + len(tables) + len(blob), len(strings)) + b'#Strings\0\0\0\0'
    metadata = head + tables + blob + bytes(strings)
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

    def test_an_array_of_a_generic_type_given_one_is_not_saved_either(self):
        of = lambda inner: bytes([0x15, 0x12, 5, 1]) + inner
        old = assembly([bytes([FIELD, 0x1D]) + of(MULTI), bytes([FIELD, 0x1D]) + of(bytes([R4])), bytes([FIELD]) + of(MULTI)], [])
        new = signatures.saved_only(old)
        self.assertEqual([new[row] & 0x80 for _, _, row in signatures.blobs(old)], [0x80, 0, 0x80])

    def test_an_element_that_is_an_array_itself(self):
        sig = bytearray([FIELD, 0x14, 0x14, R4, 2, 0, 0, 2, 0, 0])
        self.assertEqual(signatures.flatten(sig, 1), len(sig))
        self.assertNotIn(0x14, sig[1:])
        self.assertEqual(sig[-1], R4)


class TypesThatAreSavedOrNot(unittest.TestCase):
    def flags(self, types, module='Game.dll'):
        old = assembly([], [], types, module)
        found = []
        signatures.blobs(old, types=found)
        new = signatures.saved_only(old)
        return [struct.unpack_from('<I', new, row)[0] & 0x2000 != 0 for row, *_ in found]

    def test_engine_structs_and_fixed_buffers_are_saved_without_the_attribute(self):
        types = [(0, 'UnityEngine', 'RectInt'), (0, 'UnityEngine.Rendering', 'SphericalHarmonicsL2'), (0, '', '<cells>e__FixedBuffer'),
                 (0, 'Game', 'RectInt'), (0, 'UnityEngine', 'Ray'), (0x2000, 'Game', 'Plain')]
        self.assertEqual(self.flags(types), [True, True, True, False, False, True])

    def test_a_type_of_the_game_in_a_namespace_of_the_framework_is_not_saved(self):
        types = [(0x2000, 'System', 'A'), (0x2000, 'System.Mine', 'B'), (0x2000, 'SystemX', 'C'), (0x2000, 'Game.System', 'D')]
        self.assertEqual(self.flags(types), [False, False, True, True])
        self.assertEqual(self.flags(types, 'mscorlib.dll'), [True] * 4)          # the framework's own are left alone


class Completed(unittest.TestCase):
    def test_what_the_library_leaves_empty_gets_the_form_unity_saves(self):
        rows = [(0, 'MonoBehaviour', 'Base', 0), (1, 'RectInt', 'r', 0), (1, 'Hash128', 'h', 0), (1, '<b>e__FixedBuffer', 'b', 0),
                (2, 'UInt16', 'FixedElementField', 0x4000), (1, 'RectInt', 'many', 0), (2, 'Array', 'Array', 0x4000), (3, 'int', 'size', 0), (3, 'RectInt', 'data', 0)]
        got = layouts.completed(rows)
        self.assertEqual([r[1:3] for r in got[2:6]], [('int', 'x'), ('int', 'y'), ('int', 'width'), ('int', 'height')])
        at = got.index((1, 'vector', 'b', 0))
        self.assertEqual(got[at + 1:at + 4], [(2, 'Array', 'Array', 0x4000), (3, 'int', 'size', 0), (3, 'UInt16', 'data', 0)])
        self.assertEqual(sum(r[1] == 'UInt8' for r in got), 16)
        self.assertEqual([r[0] for r in got[-8:]], [1, 2, 3, 3, 4, 4, 4, 4])          # the elements of a list are filled, not the list


    def test_the_values_of_a_matrix_get_the_names_unity_reads(self):
        library = [f'm{row}{column}' for column in range(4) for row in range(4)]                # the order the library names them in
        rows = [(1, 'Matrix4x4', 'm', 0)] + [(2, 'float', n, 0) for n in library] + [(1, 'int', 'm00', 0)]
        got = [r[2] for r in layouts.completed(rows)]
        self.assertEqual(got, ['m'] + [f'e{a}{b}' for a in range(4) for b in range(4)] + ['m00'])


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


class Registry(unittest.TestCase):
    def test_referenced_objects_are_saved_once_behind_all_fields(self):
        field = lambda name: [(1, 'int', name, 0)]
        registry = [(1, 'ManagedReferencesRegistry', 'references', 0), (2, 'int', 'version', 0)]
        rows = [(0, 'Derived', 'Base', 0), *field('a'), *registry, *field('b'), *registry]
        self.assertEqual(layouts.completed(rows), [(0, 'Derived', 'Base', 0), *field('a'), *field('b'), *registry])


class Engine(unittest.TestCase):
    def test_a_built_in_script_is_looked_for_in_the_module_that_has_it(self):
        side = types.SimpleNamespace(modules={'UnityEngine.EmptyModule.dll': b'\0Other\0', 'UnityEngine.TileModule.dll': b'\0Invented.Tiles\0Slab\0'})
        homes = lambda a, n: list(layouts.ShippedLayouts.homes(side, a, n))
        self.assertEqual(homes('UnityEngine.dll', 'Invented.Tiles.Slab'), ['UnityEngine.TileModule.dll', 'UnityEngine.dll'])
        self.assertEqual(homes('Game.dll', 'Invented.Tiles.Slab'), ['Game.dll'])


class Written(unittest.TestCase):
    def test_a_character_beyond_the_first_plane_is_one_escape(self):
        for name in ('Box \U0001F600', '\U00020BB7\u540d', 'a\\ud83d \u00e9'):
            written = unity_text.text(name)
            self.assertNotRegex(written, r'(?<!\\)\\ud[89ab]')
            self.assertEqual(project_text.unquote(written), name)
        self.assertEqual(unity_text.text('\U0001F600'), '"\\U0001F600"')

    def test_a_hash_is_one_word(self):
        node = unity_text.Node('Hash128', 'h', 1, [unity_text.Node('UInt8', f'bytes[{i}]', 1, []) for i in range(16)])
        value = {f'bytes[{i}]': i for i in range(16)}
        self.assertEqual(unity_text.field_text(node, value, None), '  h:\n    serializedVersion: 2\n    Hash: 000102030405060708090a0b0c0d0e0f\n')

    def test_a_property_name_is_written_as_the_name_that_has_its_number(self):
        node = unity_text.Node('PropertyName', 'speed', 1, [unity_text.Node('string', 'id', 1, [])])
        known = {-77: ('quick', None), 5: ('unknown_x', 'made up')}
        unity_text.NAME_OF = known.__getitem__
        try:
            for number, text, noted in (('0', '', []), ('-77', 'quick', []), ('5', 'unknown_x', [('speed', 'made up')])):
                unity_text.numbered.clear()
                self.assertEqual(unity_text.field_text(node, {'id': number}, None), f'  speed: {text}\n')
                self.assertEqual(unity_text.numbered, noted)
            array = unity_text.Node('Array', 'Array', 1, [unity_text.Node('int', 'size', 1, []), unity_text.Node('PropertyName', 'data', 1, node.children)])
            listed = unity_text.Node('PropertyName', 'names', 1, [array])            # as generated layouts name it
            self.assertEqual(unity_text.field_text(listed, [{'id': '-77'}], None), '  names:\n  - quick\n')
        finally:
            unity_text.NAME_OF = None
            unity_text.numbered.clear()

    def test_the_table_of_exposed_references_is_a_list_keyed_by_names(self):
        table = unity_text.Node('ExposedReferenceTable', 'm_ExposedReferences', 1, [])
        unity_text.NAME_OF = {254213878: ('speed', None), -77: ('a b', None)}.__getitem__
        try:
            got = unity_text.field_text(table, {'m_References': [('254213878', 'x'), ('-77', 'y'), ('0', 'z')]}, lambda v, n: f'<{v}>')
            self.assertEqual(got, '  m_ExposedReferences:\n    m_References:\n    - speed: <x>\n    - a b: <y>\n    - : <z>\n')
            self.assertEqual(unity_text.field_text(table, {'m_References': []}, None), '  m_ExposedReferences:\n    m_References: []\n')
        finally:
            unity_text.NAME_OF = None


class Silence(unittest.TestCase):
    def test_windows_keeps_the_native_console_handle_even_on_failure(self):
        with mock.patch.object(sys, 'platform', 'win32'), mock.patch.object(os, 'dup2') as redirect:
            with self.assertRaisesRegex(ValueError, 'missing'):
                with layouts.silenced():
                    raise ValueError('missing')
            redirect.assert_not_called()

    def test_no_spare_descriptor_does_not_leak_the_copy_of_stdout(self):
        with mock.patch.object(sys, 'platform', 'linux'), mock.patch.object(os, 'dup', return_value=42), \
                mock.patch.object(os, 'open', side_effect=OSError), mock.patch.object(os, 'close') as close:
            with layouts.silenced():
                pass
            close.assert_called_once_with(42)

    def test_a_missing_class_is_asked_for_once_until_more_code_is_loaded(self):
        generate = mock.Mock(return_value=1)
        native = types.SimpleNamespace(TypeTreeNodeNative=ctypes.c_int, DLL=types.SimpleNamespace(TypeTreeGenerator_generateTreeNodesRaw=generate))
        with mock.patch.dict(sys.modules, {'TypeTreeGeneratorAPI.TypeTreeGenerator': native}), \
                mock.patch.object(layouts.TypeTreeGenerator, 'load_dll'), mock.patch.object(signatures, 'saved_only', return_value=b''):
            class Generator(layouts.ShippedLayouts):
                def __init__(self):
                    self.ptr = None

                def __del__(self):
                    pass
            g = Generator()
            for expected in (1, 2):
                for _ in range(3):
                    with self.assertRaisesRegex(AssertionError, 'Game.Gun.*Game.dll'):
                        g.get_nodes('Game.dll', 'Game.Gun')
                self.assertEqual(generate.call_count, expected)
                g.load_dll(b'')

    def test_threads_that_overlap_leave_the_output_as_it_was(self):
        def quiet(i):
            with layouts.silenced():
                time.sleep(0.001 * (i % 3))
        before = os.fstat(1)
        with ThreadPoolExecutor(3) as ex:
            list(ex.map(quiet, range(60)))
        self.assertTrue(os.path.samestat(before, os.fstat(1)))


if __name__ == '__main__':
    unittest.main()
