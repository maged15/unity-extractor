"""Unit tests for small pure functions that no other test file calls directly.

Everything here is made up on the spot, needs no UnityPy, no network, and writes only inside
temporary folders."""
import ast, io, json, math, pickle, shutil, struct, sys, tempfile, unittest, zlib
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import animation_clips, animation_names, install_staged, muscles, package_versions, project_files, project_text, signatures, words  # noqa: E401,E402

crc = lambda s: zlib.crc32(s.encode('utf-8', 'surrogateescape'))


class YamlParsing(unittest.TestCase):
    def test_parse_empty_and_basic_scalars(self):
        """Empty assets, negative numbers, NaN/Infinity tokens, and field order survive parsing."""
        self.assertEqual(project_text.parse(''), {})
        self.assertEqual(project_text.parse('   \n\n'), {})
        got = project_text.parse('-1: -42\nm_Val: -3.5\nm_Nan: NaN\nm_Inf: -Infinity\nm_Empty: \nm_Next: ok\n')
        self.assertEqual(got, {'-1': '-42', 'm_Val': '-3.5', 'm_Nan': 'NaN', 'm_Inf': '-Infinity', 'm_Empty': '', 'm_Next': 'ok'})
        self.assertEqual(list(got.keys()), ['-1', 'm_Val', 'm_Nan', 'm_Inf', 'm_Empty', 'm_Next'])

    def test_parse_quoted_keys_non_ascii_and_folded_lines(self):
        """Quoted keys with colons, non-ASCII names, and wrapped text come back intact."""
        text = (
            '"key: one": "größe"\n'
            "'it''s: two': '日本語'\n"
            'm_Double: "first\n'
            '  second\n'
            '\n'
            '  third"\n'
            "m_Single: 'alpha\n"
            '  beta\n'
            '\n'
            "  gamma'\n"
        )
        got = project_text.parse(text)
        self.assertEqual(got, {
            'key: one': 'größe',
            "it's: two": '日本語',
            'm_Double': 'first second\nthird',
            'm_Single': 'alpha beta\ngamma',
        })

    def test_parse_flow_maps_and_lists(self):
        """Empty and nested flow maps and simple flow lists keep their structure."""
        got = project_text.parse('m_EmptyMap: {}\nm_EmptyList: []\nm_Nested: {a: {b: 1}, c: [2, 3]}\n')
        self.assertEqual(got, {'m_EmptyMap': {}, 'm_EmptyList': [], 'm_Nested': {'a': {'b': '1'}, 'c': ['2', '3']}})

    def test_parse_flow_map_quoted_key_with_colon(self):
        """A flow map key containing a colon must keep its name and value."""
        self.assertEqual(project_text.parse('m_Map: {"a:b": 1}\n'), {'m_Map': {'a:b': '1'}})
        self.assertEqual(project_text.parse("m_Map: {'a:b':1}\n"), {'m_Map': {'a:b': '1'}})

    def test_parse_flow_map_escaped_quote_before_comma(self):
        """A quoted value containing an escaped quote and comma must stay one entry."""
        self.assertEqual(project_text.parse('m_Map: {a: "x\\"y, z"}\n'), {'m_Map': {'a': 'x"y, z'}})
        self.assertEqual(project_text.parse('m_Map: {a: "x\\\\", b: 2}\n'), {'m_Map': {'a': 'x\\', 'b': '2'}})

    def test_parse_flow_list_with_nested_collections(self):
        """Nested maps or lists inside a flow list must be parsed as objects."""
        self.assertEqual(project_text.parse('m_List: [{x: 1}, [2, 3]]\n'), {'m_List': [{'x': '1'}, ['2', '3']]})

    def test_parse_folded_string_ending_with_escaped_backslash(self):
        """An even number of trailing backslashes is literal text, not a line continuation."""
        self.assertEqual(project_text.parse('m_Path: "C:\\\\\n  next"\n'), {'m_Path': 'C:\\ next'})
        self.assertEqual(project_text.parse('m_Path: "C:\\\\\\\n  next"\n'), {'m_Path': 'C:\\next'})
        self.assertEqual(project_text.parse('m_Path: "a\\\n  b"\n'), {'m_Path': 'ab'})

    def test_unquote_escaped_backslashes_and_unicode(self):
        """An escaped backslash before 0, x, e, space, quote, or U must stay literal text."""
        self.assertEqual(project_text.unquote(r'"C:\\0"'), 'C:\\0')
        self.assertEqual(project_text.unquote(r'"C:\\x41"'), 'C:\\x41')
        self.assertEqual(project_text.unquote(r'"C:\\e"'), 'C:\\e')
        self.assertEqual(project_text.unquote(r'"C:\\ "'), 'C:\\ ')
        self.assertEqual(project_text.unquote(r'"C:\\' + "'" + '"'), "C:\\'")
        self.assertEqual(project_text.unquote(r'"\U00000022"'), '"')
        self.assertEqual(project_text.unquote(r'"\0"'), '\0')
        self.assertEqual(project_text.unquote(r'"\x41"'), 'A')

    def test_parse_flow_map_with_brackets_in_quotes(self):
        """Brackets inside quoted flow values must not alter flow collection depth."""
        self.assertEqual(project_text.parse('m_Map: {a: "{hello", b: 1}\nm_Next: 2\n'), {'m_Map': {'a': '{hello', 'b': '1'}, 'm_Next': '2'})
        self.assertEqual(project_text.parse('m_Map: {a: "}",\n  b: 1}\n'), {'m_Map': {'a': '}', 'b': '1'}})

    def test_fields_preserves_order_blocks_and_empty_body(self):
        """Top-level object fields stay in order and rebuild the document byte for byte."""
        self.assertEqual(project_text.fields(b'--- !u!1 &1\nGameObject:\n'), (['--- !u!1 &1', 'GameObject:'], []))
        doc = (
            '--- !u!1 &5\n'
            'GameObject:\n'
            '  m_Component:\n'
            '  - component: {fileID: 6}\n'
            '  m_Name: größe\n'
            '  m_IsActive: 1\n'
        ).encode('utf-8')
        head, got = project_text.fields(doc)
        self.assertEqual(head, ['--- !u!1 &5', 'GameObject:'])
        self.assertEqual([name for name, _ in got], ['m_Component', 'm_Name', 'm_IsActive'])
        rebuilt = ('\n'.join(head) + '\n' + ''.join(block for _, block in got)).encode('utf-8')
        self.assertEqual(rebuilt, doc)

    def test_fields_does_not_add_blank_line_after_quoted_last_field(self):
        """A quoted last field must not gain a stray blank line when a document is split."""
        doc = b'--- !u!1 &5\nGameObject:\n  m_Name: "Hero: 1"\n'
        self.assertEqual(
            project_text.fields(doc),
            (['--- !u!1 &5', 'GameObject:'], [['m_Name', '  m_Name: "Hero: 1"\n']]),
        )

    def test_fields_recognizes_quoted_key_with_colon(self):
        """A quoted top-level field name containing a colon must not be dropped or merged into the previous field."""
        doc = b'--- !u!114 &1\nMonoBehaviour:\n  "a:b": 1\n  m_Other: 2\n'
        self.assertEqual(
            project_text.fields(doc),
            (['--- !u!114 &1', 'MonoBehaviour:'], [['a:b', '  "a:b": 1\n'], ['m_Other', '  m_Other: 2\n']]),
        )
        doc_after = b'--- !u!114 &1\nMonoBehaviour:\n  m_First: 0\n  "a:b": 1\n'
        self.assertEqual(
            project_text.fields(doc_after),
            (['--- !u!114 &1', 'MonoBehaviour:'], [['m_First', '  m_First: 0\n'], ['a:b', '  "a:b": 1\n']]),
        )

    def test_fields_preserves_blank_line_in_single_quoted_folded_string(self):
        """Blank lines inside single-quoted folded strings must stay, without adding one after the last field."""
        doc = b"--- !u!1 &5\nGameObject:\n  m_Name: 'alpha\n  beta\n\n  gamma'\n"
        self.assertEqual(
            project_text.fields(doc),
            (['--- !u!1 &5', 'GameObject:'], [['m_Name', "  m_Name: 'alpha\n  beta\n\n  gamma'\n"]]),
        )
        last = b"--- !u!1 &5\nGameObject:\n  m_Name: 'Hero: 1'\n"
        self.assertEqual(
            project_text.fields(last),
            (['--- !u!1 &5', 'GameObject:'], [['m_Name', "  m_Name: 'Hero: 1'\n"]]),
        )


class Signatures(unittest.TestCase):
    def test_compressed_number_boundaries_and_offsets(self):
        """Misreading ECMA-335 compressed integers corrupts every metadata field that follows."""
        cases = (
            (b'\x00', 0, (0, 1)),
            (b'\x7f', 0, (0x7f, 1)),
            (b'\x80\x80', 0, (0x80, 2)),
            (b'\xbf\xff', 0, (0x3fff, 2)),
            (b'\xc0\x00\x40\x00', 0, (0x4000, 4)),
            (b'\xdf\xff\xff\xff', 0, (0x1fffffff, 4)),
            (b'\xff\xff\x81\x02\xaa', 2, (0x0102, 4)),
        )
        for data, offset, expected in cases:
            self.assertEqual(signatures.number(data, offset), expected, (data, offset))

    def test_pointer_sized_primitives_arrays_generics_and_modifiers(self):
        """IntPtr/UIntPtr fields must be recognized so the layout generator does not shift following fields."""
        yes = (
            bytes([0x06, 0x18]),                                  # IntPtr
            bytes([0x06, 0x19]),                                  # UIntPtr
            bytes([0x06, 0x1D, 0x18]),                            # IntPtr[]
            bytes([0x06, 0x1D, 0x19]),                            # UIntPtr[]
            bytes([0x06, 0x15, 0x12, 0x05, 0x01, 0x18]),          # List<IntPtr>, 1-byte token
            bytes([0x06, 0x15, 0x12, 0x81, 0x05, 0x01, 0x19]),    # List<UIntPtr>, 2-byte token
            bytes([0x06, 0x1F, 0x05, 0x18]),                      # modreq(T) IntPtr
            bytes([0x06, 0x20, 0x05, 0x19]),                      # modopt(T) UIntPtr
        )
        no = (
            bytes([0x06, 0x0C]),                                  # float
            bytes([0x06, 0x1D, 0x08]),                            # int[]
            bytes([0x06, 0x15, 0x12, 0x05, 0x02, 0x18, 0x08]),    # Dictionary<IntPtr, int>
        )
        for sig in yes:
            self.assertTrue(signatures.pointer_sized(sig), sig.hex())
        for sig in no:
            self.assertFalse(signatures.pointer_sized(sig), sig.hex())

    def test_pointer_sized_array_with_custom_modifier(self):
        """An IntPtr[] element carrying a custom modifier must still be recognized as pointer-sized."""
        self.assertTrue(signatures.pointer_sized(bytes([0x06, 0x1D, 0x1F, 0x05, 0x18])))
        self.assertTrue(signatures.pointer_sized(bytes([0x06, 0x1D, 0x20, 0x05, 0x19])))
        self.assertFalse(signatures.pointer_sized(bytes([0x06, 0x1D, 0x1F, 0x05, 0x08])))


class NamesAndStrings(unittest.TestCase):
    def test_code_strings_extracts_ascii_utf16_and_handles_empty(self):
        """Missing or mangled assembly strings leave exposed mixer parameters unnamed."""
        self.assertEqual(words.code_strings([]), set())
        with tempfile.TemporaryDirectory() as d:
            empty = Path(d, 'empty.dll')
            empty.write_bytes(b'')
            self.assertEqual(words.code_strings([empty]), set())

            first = Path(d, 'first.dll')
            second = Path(d, 'second.dll')
            first.write_bytes(b'\x00A\x00!Volume\xff\x80' + 'Cutoff'.encode('utf-16-le') + b'\x00\x00')
            second.write_bytes(b'!Volume\x00Gain\x00')
            got = words.code_strings([first, second])
            self.assertNotIn('A', got)
            for name in ('!Volume', 'Volume', 'Cutoff', 'Gain'):
                self.assertIn(name, got)

    def test_wanted_bindings_masks_material_channels_and_deduplicates(self):
        """Wrong bit masks lose material property names or drop the high bit of blend shape hashes."""
        self.assertEqual(animation_names.wanted([]), set())
        bindings = [
            {'customType': 22, 'attribute': 0x01234567 | (1 << 28)},
            {'customType': 22, 'attribute': 0x01234567 | (5 << 28)},
            {'customType': 20, 'attribute': 0xF1234567},
            {'customType': 20, 'attribute': 0xF1234567},
            {'customType': 0, 'attribute': 12},
            {'customType': 21, 'attribute': 3},
            {'customType': 23, 'attribute': 0},
            {'customType': 31, 'attribute': 12},
        ]
        self.assertEqual(animation_names.wanted(bindings), {('material', 0x01234567), ('shape', 0xF1234567)})

    def test_learn_from_mesh_shader_and_material(self):
        """Missing blend shape or material property names leave animated properties broken or unnamed."""
        low = lambda s: crc(s) & 0x0fffffff
        want = {('shape', crc('Face: Smile')), ('shape', crc('笑顔'))}
        names = {}
        self.assertEqual(animation_names.learn({}, 'Mesh', names, want), want)
        mesh = {'m_Shapes': {'channels': [{'name': 'Face: Smile'}, {'name': '笑顔'}]}}
        self.assertEqual(animation_names.learn(mesh, 'Mesh', names, want), set())
        self.assertEqual(names[('shape', crc('Face: Smile'))], 'Face: Smile')
        self.assertEqual(names[('shape', crc('笑顔'))], '笑顔')

        prop = '_色'
        shader_want = {('material', low(prop + s)) for s in ('', '_ST', '_TexelSize', '_HDR')}
        shader_names = {}
        shader = {'m_ParsedForm': {'m_PropInfo': {'m_Props': [{'m_Name': prop}]}}}
        self.assertEqual(animation_names.learn(shader, 'Shader', shader_names, shader_want), set())
        for suffix in ('', '_ST', '_TexelSize', '_HDR'):
            self.assertEqual(shader_names[('material', low(prop + suffix))], prop + suffix)

        mat_names = {('material', low('_Tint')): 'ExistingName'}
        material = {
            'm_SavedProperties': {
                'serializedVersion': 3,
                'm_Colors': [{'first': '_Tint'}],
                'm_TexEnvs': [('_MainTex', {})],
            }
        }
        mat_want = {('material', low('_Tint')), ('material', low('_MainTex_ST'))}
        self.assertEqual(animation_names.learn(material, 'Material', mat_names, mat_want), set())
        self.assertEqual(mat_names[('material', low('_Tint'))], 'ExistingName')
        self.assertEqual(mat_names[('material', low('_MainTex_ST'))], '_MainTex_ST')

    def test_humanoid_muscle_names_count_uniqueness_and_order(self):
        """Wrong humanoid curve order binds animation channels to the wrong body parts."""
        names = muscles._names()
        self.assertEqual(names, muscles.NAMES)
        self.assertEqual(len(names), 200)
        self.assertEqual(len(set(names)), 200)
        self.assertEqual(names[0], 'MotionT.x')
        self.assertEqual(names[6], 'MotionQ.w')
        self.assertEqual(names[7], 'RootT.x')
        self.assertEqual(names[42], 'Spine Front-Back')
        self.assertEqual(names[136], 'RightHand.Little.3 Stretched')
        self.assertEqual(names[137], 'SpineTDOF.x')
        self.assertEqual(names[199], 'RightHandTDOF.z')


class ProjectNamingAndVersions(unittest.TestCase):
    def test_unity_version_major_minor_parsing(self):
        """Wrong major/minor parsing selects incompatible Unity package versions."""
        self.assertEqual(package_versions.unity('2022.3.62f2'), (2022, 3))
        self.assertEqual(package_versions.unity('6000.0.1f1'), (6000, 0))
        self.assertEqual(package_versions.unity('2019.4'), (2019, 4))
        self.assertEqual(package_versions.unity(''), ())
        self.assertEqual(package_versions.unity('not-a-version'), ())

    def test_file_name_sanitizes_illegal_chars_line_breaks_and_utf8_limit(self):
        """Illegal characters or overlong UTF-8 names stop Unity from importing recovered assets."""
        self.assertEqual(project_files.file_name(''), '')
        self.assertEqual(project_files.file_name('A:B/C\\D*E?F"G<H>I|J\nK\rL\x00'), 'A_B_C_D_E_F_G_H_I_J_K_L_')
        self.assertEqual(project_files.file_name('  Hero...  '), 'Hero')
        short = project_files.file_name('日本語テスト', limit=10)
        self.assertEqual(short, '日本語')
        self.assertLessEqual(len(short.encode('utf-8')), 10)

    def test_file_name_strips_trailing_space_before_dot_and_after_truncation(self):
        """Trailing spaces or dots left behind by trimming or truncation create invalid Windows file names."""
        self.assertEqual(project_files.file_name('Hero .'), 'Hero')
        self.assertEqual(project_files.file_name('hello   world', limit=8), 'hello')
        self.assertEqual(project_files.file_name('hello...world', limit=8), 'hello')
        self.assertEqual(project_files.file_name('normal.v2'), 'normal.v2')
        self.assertEqual(project_files.file_name('.hidden'), '.hidden')

    def test_file_name_avoids_windows_devices(self):
        """Windows takes these names for devices, with any extension: such a file cannot be written there, or checked out."""
        for name, want in (('aux', 'aux_'), ('CON', 'CON_'), ('nul.v2', 'nul_.v2'), ('COM1', 'COM1_'), ('Lpt9 .x', 'Lpt9_ .x'),
                           ('auxiliary', 'auxiliary'), ('my aux', 'my aux'), ('com', 'com'), ('COM10', 'COM10')):
            self.assertEqual(project_files.file_name(name), want)

    def test_recorded_paths_stay_in_the_project(self):
        """Paths in a game's data are somebody else's: following one with .. in it writes over files that are none of the project's."""
        for rel, want in (('Assets/../../a/b.mat', 'Assets/a/b.mat'), ('Assets\\..\\b.mat', 'Assets/b.mat'), ('Assets/./a//b.mat', 'Assets/a/b.mat'), ('Assets/.. /b.mat', 'Assets/b.mat'),
                          ('Assets/What?: a "b".mat', 'Assets/What__ a _b_.mat'), ('Assets/.hidden/My File v1..2.mat', 'Assets/.hidden/My File v1..2.mat')):
            self.assertEqual(project_files.inside(rel), want)
        with tempfile.TemporaryDirectory() as d:
            w = project_files.Writer(Path(d, 'project'))
            for rel in '../out.txt', 'Assets/../../out.txt', str(Path(d, 'out.txt')):
                with self.assertRaisesRegex(ValueError, 'is not in the project'):
                    w.put(rel, 'x')
            self.assertEqual(list(Path(d).iterdir()), [])

    def test_recorded_paths_get_names_that_windows_can_write(self):
        """A device name or a dot or space at the end of a part: Windows refuses such a file or drops the character, so a project with one cannot even be checked out there."""
        for rel, want in (('Assets/Resources/units/con.mat', 'Assets/Resources/units/con_.mat'), ('Assets/Resources/dir ./x.mat', 'Assets/Resources/dir/x.mat'),
                          ('Assets/Resources/aux.', 'Assets/Resources/aux_'), ('Assets/Resources/Sub/NUL .txt', 'Assets/Resources/Sub/NUL_ .txt'),
                          ('Assets/Resources/com1/x', 'Assets/Resources/com1_/x'), ('Assets/Resources/COM10/x', 'Assets/Resources/COM10/x')):
            self.assertEqual(project_files.inside(rel), want)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, 'paths.json')
            p.write_text(json.dumps({'level0/1': 'Assets/Resources/con.mat'}), encoding='utf-8')
            with self.assertRaisesRegex(SystemExit, '^--paths: '):
                project_files.chosen_paths(p)

    def test_chosen_paths_in_both_forms(self):
        """The update in place asked for another form than the one the recovery writes and the documentation shows."""
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, 'paths.json')
            for form in ({'CAB-1/-5': 'Assets/A.mat', 'level0/7': 'Assets\\B.mat'}, {'Files': {'CAB-1': {'-5': 'Assets/A.mat'}, 'level0': {'7': 'Assets/B.mat'}}}):
                p.write_text(json.dumps(form), encoding='utf-8-sig')
                self.assertEqual(project_files.chosen_paths(p), {'cab-1/-5': 'Assets/A.mat', 'level0/7': 'Assets/B.mat'})
            for wrong in ([], {'level0/7': 5}, {'level0/7': 'Library/A.mat'}, {'level0/7': 'C:/A.mat'}):
                p.write_text(json.dumps(wrong), encoding='utf-8')
                with self.assertRaisesRegex(SystemExit, '^--paths: '):
                    project_files.chosen_paths(p)

    def test_the_code_does_not_depend_on_the_system_it_runs_on(self):
        """Windows reads and writes text in another encoding unless told, and writes paths with a backslash, which gives other GUIDs and finds nothing in a project."""
        found = []
        for p in sorted(p for d in ('.', 'il2cpp', 'shader_rebuild') for p in (ROOT / d).glob('*.py')):
            for n in ast.walk(ast.parse(p.read_text(encoding='utf-8'))):
                if not isinstance(n, ast.Call):
                    continue
                name, given = getattr(n.func, 'attr', None) or getattr(n.func, 'id', ''), {k.arg for k in n.keywords}
                text = name in ('read_text', 'write_text') or isinstance(n.func, ast.Name) and name == 'open' and not any('b' in str(getattr(a, 'value', '')) for a in n.args[1:2]) or name in ('run', 'Popen') and 'text' in given
                if text and 'encoding' not in given or name == 'str' and n.args and getattr(getattr(n.args[0], 'func', None), 'attr', '') == 'relative_to':
                    found.append(f'{p.name}:{n.lineno} {ast.unparse(n)[:80]}')
        self.assertEqual(found, [])

    def test_with_scenes_appends_in_order_and_skips_existing(self):
        """New scenes must be added to EditorBuildSettings in order without duplicating existing GUIDs."""
        empty_settings = '%YAML 1.1\nEditorBuildSettings:\n  m_Scenes: []\n  m_configObjects: {}\n'
        self.assertEqual(install_staged.with_scenes(empty_settings, []), empty_settings)

        g1, g2, g3 = '1' * 32, '2' * 32, '3' * 32
        added = install_staged.with_scenes(empty_settings, [('Assets/One.unity', g1), ('Assets/Two.unity', g2)])
        self.assertEqual(
            added,
            '%YAML 1.1\nEditorBuildSettings:\n  m_Scenes:\n'
            f'  - enabled: 1\n    path: Assets/One.unity\n    guid: {g1}\n'
            f'  - enabled: 1\n    path: Assets/Two.unity\n    guid: {g2}\n'
            '  m_configObjects: {}\n',
        )
        again = install_staged.with_scenes(added, [('Assets/One.unity', g1), ('Assets/Three.unity', g3)])
        self.assertEqual(again.count(g1), 1)
        self.assertLess(again.index(g2), again.index(g3))
        with self.assertRaises(SystemExit):
            install_staged.with_scenes('%YAML 1.1\nEditorBuildSettings:\n  m_configObjects: {}\n', [('Assets/One.unity', g1)])

    def test_with_scenes_deduplicates_new_entries(self):
        """The same scene passed twice must appear once in Unity's Build Settings list."""
        base = '%YAML 1.1\nEditorBuildSettings:\n  m_Scenes: []\n  m_configObjects: {}\n'
        guid = 'a' * 32
        got = install_staged.with_scenes(base, [('Assets/A.unity', guid), ('Assets/A.unity', guid)])
        self.assertEqual(got.count(guid), 1)

    def test_install_staged_apply_broken_link_exits_3(self):
        """Applying staged files with a broken link must exit with code 3 and leave the project untouched."""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            staged, project, run, backup = (root / n for n in ('staged', 'project', 'run', 'backup'))
            for p in (staged / 'Assets', project / 'Assets', run):
                p.mkdir(parents=True)
            for name in ('project-index', 'merge'):
                (run / f'{name}.pkl').write_bytes(pickle.dumps({}))
            target = project / 'Assets/Main.unity'
            target.write_text('original', encoding='utf-8')
            (project / 'Assets/Main.unity.meta').write_text('guid: ' + 'c' * 32 + '\n', encoding='utf-8')
            (staged / 'Assets/Main.unity').write_text('%YAML 1.1\n--- !u!1 &1\nGameObject:\n  o: {fileID: 5}\n', encoding='utf-8')
            (staged / 'Assets/Main.unity.meta').write_text('guid: ' + 'c' * 32 + '\n', encoding='utf-8')
            argv = ['install_staged.py', str(staged), str(project), str(run), '--apply', str(backup)]
            with patch.object(sys, 'argv', argv), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as e:
                    install_staged.main()
            self.assertEqual(e.exception.code, 3)
            self.assertEqual(target.read_text(encoding='utf-8'), 'original')
            self.assertFalse(backup.exists())


class CurveSampling(unittest.TestCase):
    def test_sample_clamping_negatives_linear_cubic_nan_and_stepped_interior(self):
        """Wrong curve evaluation inserts keys at the wrong positions and bends animations."""
        single = [(1.0, 7.0, 0.0, 0.0)]
        self.assertEqual([animation_clips.sample(single, t) for t in (-5.0, 1.0, 9.0)], [7.0, 7.0, 7.0])

        negative = [(-2.0, -4.0, 2.0, 2.0), (0.0, 0.0, 2.0, 2.0)]
        self.assertEqual(animation_clips.sample(negative, -5.0), -4.0)
        self.assertEqual(animation_clips.sample(negative, -1.0), -2.0)
        self.assertEqual(animation_clips.sample(negative, 3.0), 0.0)

        cubic = [(0.0, 0.0, 0.0, 2.0), (2.0, 4.0, 0.0, 0.0)]
        self.assertAlmostEqual(animation_clips.sample(cubic, 1.0), 2.5)

        nan_curve = [(0.0, math.nan, 0.0, 0.0), (1.0, 2.0, 0.0, 0.0)]
        self.assertTrue(math.isnan(animation_clips.sample(nan_curve, 0.5)))

        for slope in (math.inf, -math.inf):
            stepped_out = [(0.0, 1.0, 0.0, slope), (2.0, 5.0, 0.0, 0.0)]
            stepped_in = [(0.0, 1.0, 0.0, 0.0), (2.0, 5.0, slope, 0.0)]
            self.assertEqual(animation_clips.sample(stepped_out, 1.0), 1.0)
            self.assertEqual(animation_clips.sample(stepped_in, 1.0), 1.0)

    def test_sample_at_exact_stepped_keyframe_time(self):
        """Evaluating a stepped curve right on a keyframe returns that keyframe's own value."""
        keys = [(0.0, 1.0, 0.0, 0.0), (1.0, 5.0, math.inf, 0.0), (2.0, 9.0, 0.0, 0.0)]
        self.assertEqual(animation_clips.sample(keys, 1.0), 5.0)
        out_stepped = [(0.0, 1.0, 0.0, math.inf), (1.0, 5.0, 0.0, math.inf), (2.0, 9.0, math.inf, 0.0)]
        self.assertEqual(animation_clips.sample(out_stepped, 1.0), 5.0)
        self.assertEqual(animation_clips.sample(out_stepped, 2.0), 9.0)


class NewerPackages(unittest.TestCase):
    def test_a_table_learns_the_libraries_of_a_newer_version(self):
        import package_table
        old = {'p': {'version': '1.0', 'needs': {'a': '1'}, 'assemblies': {'P': {'P.A': 'g1'}}, 'libraries': {}}}
        new = {'p': {'version': '2.0', 'needs': {'b': '1'}, 'assemblies': {'P': {'P.A': 'g9', 'P.B': 'g2'}, 'P.More': {'P.C': 'g3'}}, 'libraries': {}}}
        got = package_table.later(old, new)['p']
        self.assertEqual((got['version'], got['since'], got['needs']), ('1.0', {'P.More': '2.0'}, {'a': '1', 'b': '1'}))
        self.assertEqual(got['assemblies'], {'P': {'P.A': 'g1', 'P.B': 'g2'}, 'P.More': {'P.C': 'g3'}})

    def test_a_table_learns_precompiled_libraries_of_a_newer_version(self):
        import package_table
        old = {'p': {'version': '1.0', 'needs': {}, 'assemblies': {}, 'libraries': {'Old.dll': 'g1'}}}
        new = {'p': {'version': '2.0', 'needs': {}, 'assemblies': {}, 'libraries': {'Old.dll': 'g9', 'New.dll': 'g2'}}}
        got = package_table.later(old, new)['p']
        self.assertEqual(got['libraries'], {'Old.dll': 'g1', 'New.dll': 'g2'})
        self.assertEqual(got['since'], {'New': '2.0'})

    def test_the_library_of_a_newer_version_asks_for_that_version(self):
        import json
        import scripts
        here = Path(scripts.__file__).parent
        table = json.loads((here / 'package_scripts.json').read_text(encoding='utf-8'))['com.unity.purchasing']
        for name, version in (('Unity.Purchasing', table['since']['Unity.Purchasing']), ('UnityEngine.Purchasing', table['version'])):
            with tempfile.TemporaryDirectory() as d:
                (Path(d) / f'{name}.dll').write_bytes(b'')
                x = scripts.Scripts(Path(d), None, [], None)
                x.version = '2022.3.1f1'
                x.sort_out()
                shutil.rmtree(x.work)
                self.assertEqual((name, x.packages), (name, {'com.unity.purchasing': version}))


class DllTypes(unittest.TestCase):
    @staticmethod
    def _dll(*types):
        text, at = b'\0', {'': 0}
        for w in {w for ns, n, _ in types for w in (ns, n)} - {''}:
            at[w] = len(text)
            text += w.encode() + b'\0'
        rows = struct.pack('<IBBBBQQ', 0, 2, 0, 0, 1, 1 << 0 | 1 << 2, 0) + struct.pack('<2I', 1, len(types)) + bytes(10)
        rows += b''.join(struct.pack('<I5H', flags, at[n], at[ns], 0, 1, 1) for ns, n, flags in types)
        head = b'BSJB' + struct.pack('<HHI', 1, 1, 0) + struct.pack('<I', 4) + b'v4\0\0' + struct.pack('<HH', 0, 2)
        start = len(head) + 8 + 4 + 8 + 12
        head += struct.pack('<II', start, len(rows)) + b'#~\0\0' + struct.pack('<II', start + len(rows), len(text)) + b'#Strings\0\0\0\0'
        return b'MZ' + head + rows + text

    def test_types_skips_earlier_bsjb_bytes(self):
        """A DLL containing BSJB bytes before its metadata header must still be parsed."""
        import dll_types
        valid = self._dll(('Mine', 'Widget', 1), ('Mine', 'IWidget', 0x21))
        data = b'MZ...BSJB garbage...' + valid
        self.assertEqual(dll_types.types(data), [('Mine', 'Widget', True, False), ('Mine', 'IWidget', True, False)])
        self.assertEqual(dll_types.types(data, 0x20), [('Mine', 'IWidget', True, False)])


if __name__ == '__main__':
    unittest.main()
