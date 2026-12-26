"""More checks that need no game. Everything here is made up on the spot. Belongs in tests/."""
import collections, gc, json, os, struct, sys, tempfile, types, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'shader_rebuild'), str(ROOT / 'il2cpp')]
import animation_clips, broken, game_settings, project_files, project_text, recover, restore_burst, smolv, unpack  # noqa: E401,E402
import assembly  # noqa: E402
import UnityPy  # noqa: E402
import compare_player_data as cpd  # noqa: E402


def unity_fs(files):
    """An uncompressed UnityFS archive (format 6) of {name: bytes}, all in one block."""
    body = b''.join(files.values())
    table = bytes(16) + struct.pack('>I', 1) + struct.pack('>IIH', len(body), len(body), 0) + struct.pack('>I', len(files))
    at = 0
    for name, data in files.items():
        table += struct.pack('>qqI', at, len(data), 4) + name.encode() + b'\0'
        at += len(data)
    head = b'UnityFS\0' + struct.pack('>I', 6) + b'5.x.x\0' + b'2022.3.0f1\0'
    size = len(head) + 20 + len(table) + len(body)
    return head + struct.pack('>qIII', size, len(table), len(table), 0) + table + body


class GameFolders(unittest.TestCase):
    def test_a_packed_build_is_unpacked_beside_its_other_files(self):
        files = {'globalgamemanagers': b'G' * 40, 'Resources/unity_builtin_extra': b'R' * 7}
        with tempfile.TemporaryDirectory() as d:
            data = Path(d, 'game', 'Invented_Data')
            data.mkdir(parents=True)
            (data / 'data.unity3d').write_bytes(unity_fs(files))
            (data / 'app.info').write_bytes(b'nobody\nInvented')
            self.assertEqual(unpack.data_dir(Path(d, 'game')), data)
            got = unpack.loose(Path(d, 'game'), Path(d, 'work')) / 'Invented_Data'
            self.assertEqual({n: (got / n).read_bytes() for n in files}, files)
            self.assertEqual((got / 'app.info').read_bytes(), b'nobody\nInvented')

    def test_linked_folders_can_be_walked_and_the_game_is_not_written_into(self):
        with tempfile.TemporaryDirectory() as d:
            data = Path(d, 'game', 'Invented_Data')
            (data / 'Resources').mkdir(parents=True)
            (data / 'Resources/builtin').write_bytes(b'engine')
            (data / 'Resources/both').write_bytes(b'shipped')
            (data / 'data.unity3d').write_bytes(unity_fs({'globalgamemanagers': b'G' * 4, 'Resources/both': b'packed', 'Resources/new': b'n'}))
            got = unpack.loose(Path(d, 'game'), Path(d, 'work')) / 'Invented_Data'
            self.assertIn('builtin', [n for _, _, files in os.walk(got) for n in files])          # os.walk skips linked folders
            self.assertEqual((got / 'Resources/both').read_bytes(), b'packed')
            self.assertEqual((data / 'Resources/both').read_bytes(), b'shipped')
            self.assertFalse((data / 'Resources/new').exists())

    def test_an_archive_cannot_write_outside_its_folder(self):
        with tempfile.TemporaryDirectory() as d:
            a, to = Path(d, 'data.unity3d'), Path(d, 'to')
            to.mkdir()
            for name in '../outside', '/outside', '\\outside', 'C:outside', 'C:\\outside', 'in\\..\\..\\outside', '':          # those of Windows on every system
                a.write_bytes(unity_fs({name: b'x'}))
                with self.assertRaisesRegex(ValueError, 'unsafe name', msg=name):
                    unpack.archive(a, to)
            self.assertFalse(Path(d, 'outside').exists())
            self.assertEqual(list(to.iterdir()), [])


class OwnAssetBundles(unittest.TestCase):
    def test_bundles_are_found_by_their_content_and_what_is_left_out_is_named(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d, 'StreamingAssets')
            (root / 'more').mkdir(parents=True)
            (root / 'sounds').write_bytes(unity_fs({'CAB-one.resS': b'x' * 8}))
            (root / 'more/pictures.pack').write_bytes(unity_fs({'CAB-one.resS': b'y' * 8}))
            (root / 'half').write_bytes(unity_fs({'CAB-two.resS': b'z' * 800})[:200])
            (root / 'odd').write_bytes(unity_fs({'CAB-three': b'?' * 8}))
            (root / 'old_build').write_bytes(unity_fs({'sharedassets0.assets': b'o' * 8}))
            Path(d, 'sharedassets0.assets').write_bytes(b'the game')
            (root / 'broken').write_bytes(b'UnityFS\0' + b'\xff' * 20)
            (root / 'notes.txt').write_bytes(b'not a bundle')
            side = object.__new__(cpd.Side)
            side.data, side.env = Path(d), UnityPy.Environment()
            side.own_bundles, side.bundles_left = [], []
            side.load_bundles()
            self.assertEqual(side.own_bundles, [])                  # nothing in them is an asset
            self.assertEqual([n for n, _ in side.bundles_left], ['broken', 'half', 'odd', 'old_build', 'sounds'])
            self.assertNotIn('sharedassets0.assets', side.env.cabs)      # the game's own file is still to be read
            self.assertEqual(side.env.cabs['cab-one.ress'].bytes, b'y' * 8)
            side.env = None                                         # bundles stay open while they are read, and Windows deletes no open file
            gc.collect()


class UnreadableCode(unittest.TestCase):
    def test_metadata_the_tool_cannot_read_costs_the_code_and_not_the_run(self):
        with tempfile.TemporaryDirectory() as d:
            meta = Path(d, 'Invented_Data', 'il2cpp_data', 'Metadata')
            meta.mkdir(parents=True)
            (meta / 'global-metadata.dat').write_bytes(struct.pack('<Ii', 0xFAB11BAF, 99) + bytes(600))
            Path(d, 'GameAssembly.so').write_bytes(b'')
            r = object.__new__(recover.Recover)
            r.shipped, r.data, r.a, said = Path(d), meta.parents[1], types.SimpleNamespace(jobs=1), []
            r.notes, r.codeless, r.log = collections.defaultdict(list), False, said.append
            folder = r.from_il2cpp()
            self.assertEqual((r.codeless, list(folder.glob('*'))), (True, []))
            why, = r.notes['code not recovered']
            self.assertRegex(why, 'metadata version 99 .*reads Il2Cpp metadata of versions .*Scenes, prefabs and assets')
            self.assertEqual(len(said), 1)
            (meta / 'global-metadata.dat').write_bytes(b'')
            r.notes, r.codeless = collections.defaultdict(list), False
            r.from_il2cpp()
            why, = r.notes['code not recovered']
            self.assertRegex(why, 'is empty, cut short or damaged')
            self.assertNotIn('versions', why)


class Report(unittest.TestCase):
    def test_a_cut_file_is_said_to_be_one(self):
        obj = types.SimpleNamespace(assets_file=types.SimpleNamespace(name='invented.assets'), path_id=4, type=types.SimpleNamespace(name='MonoBehaviour'))
        broken.note(obj, AttributeError("'EndianBinaryReader_Streamable' object has no attribute 'objects'"))
        self.assertIn('MonoBehaviour 4 in invented.assets: a file it refers to is cut short or damaged', [line for _, line in broken.take()])

    def test_a_name_that_is_not_text_does_not_stop_the_report(self):
        name = b'Odd\x80'.decode('utf-8', 'surrogateescape')
        with tempfile.TemporaryDirectory() as d:
            r = object.__new__(recover.Recover)
            r.a, r.out, r.name, r.version, r.t0 = types.SimpleNamespace(), Path(d), 'Invented', '2022.3.0f1', 0
            r.notes, r.stats, r.missing = collections.defaultdict(list, {'left out': [name]}), collections.Counter(), collections.Counter()
            r.code, r.methods, r.log = None, {}, lambda text: None
            f = recover.File('Assets/Mesh/Hull.asset', 'a' * 32, 'asset', 4300000, 'sharedassets0.assets')
            f.objects.append(('sharedassets0.assets', 123, 4300000))
            r.files = {f.guid: f}
            r.report()
            self.assertEqual(json.loads(Path(d, '.unity-extractor/asset-paths.json').read_text(encoding='utf-8')), {'sharedassets0.assets/123': 'Assets/Mesh/Hull.asset'})
            self.assertEqual(json.loads(Path(d, 'recovery-report.json').read_text(encoding='utf-8'))['problems'], {'left out': [name]})


class TextAssets(unittest.TestCase):
    def test_objects_are_read_and_written_back_byte_for_byte(self):
        data = (b'%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n'
                b'--- !u!1 &5\nGameObject:\n  m_Name: \'It\'\'s: here\'\n  m_Component:\n  - component: {fileID: 6}\n  m_Layer: 0\n'
                b'--- !u!4 &-7 stripped\nTransform:\n  m_Children: []\n')
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, 'a.prefab')
            p.write_bytes(data)
            a = project_text.Asset(p)
        self.assertEqual((a.order, a.kind, a.bytes()), ([5, -7], {5: 1, -7: 4}, data))
        self.assertEqual(a.tree(5), {'m_Name': "It's: here", 'm_Component': [{'component': {'fileID': '6'}}], 'm_Layer': '0'})


class Curves(unittest.TestCase):
    def clip(self, constants):
        muscle = {'m_StopTime': 1.0, 'm_Clip': {'data': {
            'm_StreamedClip': {'data': [], 'curveCount': 0},
            'm_DenseClip': {'m_CurveCount': 1, 'm_FrameCount': 3, 'm_SampleRate': 2.0, 'm_BeginTime': 0.0, 'm_SampleArray': [0.0, 1.0, 3.0]},
            'm_ConstantClip': {'data': constants}}}}
        bound = [{'typeID': 95, 'attribute': 7}, {'typeID': 4, 'attribute': 1}]
        return {'m_MuscleClip': muscle, 'm_ClipBindingConstant': {'genericBindings': bound}}

    def test_sampled_and_constant_curves_become_keys(self):
        got = animation_clips.curves(self.clip([4.0, 5.0, 6.0]))
        self.assertEqual([axis for _, axis, _ in got], [None, 0, 1, 2])
        self.assertEqual(got[0][2], [(0.0, 0.0, 2.0, 2.0), (0.5, 1.0, 2.0, 4.0), (1.0, 3.0, 4.0, 4.0)])
        self.assertEqual(got[2][2], [(0.0, 5.0, 0.0, 0.0), (1.0, 5.0, 0.0, 0.0)])

    def test_curves_left_over_are_refused(self):
        with self.assertRaisesRegex(ValueError, '4 curves bound, 5 stored'):
            animation_clips.curves(self.clip([4.0, 5.0, 6.0, 7.0]))


class Burst(unittest.TestCase):
    def test_the_body_goes_back_into_its_method(self):
        source = ('class Sum\n{\n'
                  '\tpublic static int Add(int a, int b)\n\t{\n\t\treturn Add_0AF_0024BurstDirectCall.Invoke(a, b);\n\t}\n'
                  '\t[BurstCompile]\n\tinternal static int Add_0024BurstManaged(int a, int b)\n\t{\n\t\treturn a + b;\n\t}\n'
                  '\tinternal static class Add_0AF_0024BurstDirectCall\n\t{\n\t}\n}\n')
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, 'Sum.cs')
            p.write_text(source, encoding='utf-8')
            self.assertEqual(restore_burst.restore(d), ['Sum.cs: Add'])
            self.assertEqual(p.read_text(encoding='utf-8'), 'class Sum\n{\n\tpublic static int Add(int a, int b)\n\t{\n\t\treturn a + b;\n\t}\n}\n')


class VulkanPrograms(unittest.TestCase):
    def test_a_packed_program_of_one_instruction(self):
        words = [0x07230203, 0x10000, 8, 1, 0, 2 << 16 | 17, 1]                  # OpCapability Shader
        packed = struct.pack('<6I', smolv.MAGIC, 0x10000, 8, 1, 0, 4 * len(words)) + b'\x91\x02\x01'
        self.assertEqual(smolv.programs(b'junk' + packed), [words])
        with self.assertRaisesRegex(ValueError, 'another length'):
            smolv.decode(packed[:20] + struct.pack('<I', 4 * len(words) - 4) + packed[24:])


class CompressedNumbers(unittest.TestCase):
    def test_sizes_and_values_at_every_border(self):
        for n, size in (0, 1), (0x7f, 1), (0x80, 2), (0x3fff, 2), (0x4000, 4), (0x1fffffff, 4):
            b = assembly.packed(n)
            self.assertEqual((len(b), assembly.unpack(b, 0)), (size, (n, size)), hex(n))


class NativeFilesTest(unittest.TestCase):
    def test_the_library_of_burst_stays_out_on_every_system(self):
        with tempfile.TemporaryDirectory() as d:
            for f in ('libgame.so', 'lib_burst_generated.so', 'x86_64/game.dll', 'x86_64/lib_burst_generated.dll', 'x86_64/lib_burst_generated.txt',
                      'lib_burst_generated.bundle/Contents/MacOS/lib_burst_generated', 'left.dll'):
                p = Path(d) / 'Plugins' / f
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b'x')
            self.assertEqual({f.name for f in game_settings.native_files(Path(d), {'left.dll'})}, {'libgame.so', 'game.dll'})

    def test_a_macos_game_keeps_its_plugins_beside_its_resources(self):
        with tempfile.TemporaryDirectory() as d:
            data = Path(d) / 'Game.app/Contents/Resources/Data'
            data.mkdir(parents=True)
            for f in ('libsound.dylib', 'store.bundle/Contents/MacOS/store', 'store.bundle/Contents/Info.plist', 'left.bundle/Contents/MacOS/left', 'lib_burst_generated.bundle'):
                p = Path(d) / 'Game.app/Contents/PlugIns' / f
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b'x')
            w = project_files.Writer(Path(d) / 'project')
            r = types.SimpleNamespace(data=data, w=w, catalog=None, skip_plugins={'left.bundle'}, stats=collections.Counter())
            game_settings.loose(r)
            made = {p.relative_to(w.root / 'Assets/Plugins').as_posix() for p in (w.root / 'Assets/Plugins').rglob('*') if p.is_file()}
            self.assertEqual(made, {'libsound.dylib', 'libsound.dylib.meta', 'store.bundle.meta', 'store.bundle/Contents/MacOS/store', 'store.bundle/Contents/Info.plist'})
            self.assertEqual(r.stats['native plugins'], 2)
            meta = (w.root / 'Assets/Plugins/store.bundle.meta').read_text()
            self.assertIn('folderAsset: yes\nPluginImporter:', meta)
            self.assertIn('Standalone: OSXUniversal', meta)


if __name__ == '__main__':
    unittest.main()
