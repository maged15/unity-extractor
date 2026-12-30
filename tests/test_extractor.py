"""Checks that need no game: python -m unittest discover tests

Everything here is made up on the spot. Tests that need ffmpeg are skipped without it."""
import collections, io, json, random, re, shutil, struct, subprocess, sys, tarfile, tempfile, unittest, unittest.mock, zlib
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
import animation_clips, animation_names, audio_clips, avatar_masks, binary_writer, catalog, catalogs, controllers, project_files, raw_files, three_way, unity_fileid, words  # noqa: E401,E402
import editor_forms as ef, unity_text as ut  # noqa: E401,E402

crc = lambda s: zlib.crc32(s.encode())


class Text(unittest.TestCase):
    def test_numbers_come_back_bit_for_bit(self):
        rnd = random.Random(1)
        for _ in range(20000):
            v, = struct.unpack('<f', struct.pack('<I', rnd.getrandbits(32)))
            t = ut.number('float', v)
            if v == v and abs(v) != float('inf'):
                self.assertEqual(struct.pack('<f', float(t)), struct.pack('<f', v), t)
        self.assertEqual([ut.number('float', struct.unpack('<f', struct.pack('<f', x))[0]) for x in (0.1, 1.0, -0.0, 1e-7)], ['0.1', '1', '-0', '1e-07'])

    def test_text_is_quoted_when_yaml_would_read_it_differently(self):
        for s in ('plain name', 'a/b_c.d (1)'):
            self.assertEqual(ut.text(s), s)
        for s in ('true', 'null', '12 rounds', '- dash', 'a: b', 'two\r\nlines', 'ends ', 'größe', '"quoted"', '#5'):
            self.assertEqual(json.loads(ut.text(s)), s)

    def test_script_ids_match_unity(self):
        self.assertEqual(unity_fileid.file_id('UnityEngine.UI', 'Image'), -765806418)
        self.assertEqual(unity_fileid.file_id('UnityEngine.UI', 'Text'), 708705254)
        self.assertEqual(unity_fileid.file_id('UnityEngine.UI', 'Button'), 1392445389)

    def test_guids_are_stable_and_distinct(self):
        self.assertEqual(project_files.guid_for('Assets/A.mat'), project_files.guid_for('Assets/A.mat'))
        self.assertNotEqual(project_files.guid_for('Assets/A.mat'), project_files.guid_for('Assets/B.mat'))
        self.assertRegex(project_files.guid_for('Assets/A.mat'), '^[0-9a-f]{32}$')


class Names(unittest.TestCase):
    def test_words_from_the_code_give_parameter_names(self):
        self.assertEqual(words.find({crc('IsMoving'), crc('turretSpeed')}, {'IsMoving', 'Other', 'turretSpeed'}), {crc('IsMoving'): 'IsMoving', crc('turretSpeed'): 'turretSpeed'})

    def test_an_invented_path_has_the_hash_asked_for(self):
        for wanted in (0xdeadbeef, 1, 0xffffffff):
            self.assertEqual(crc(ef.PathNames().invent(wanted)), wanted)

    def test_a_stepped_key_stays_stepped(self):
        segments = [(0.0, 0.0, 0.0, 0.0, 1.0), (1.0, 0.0, 0.0, 0.0, 2.0), (2.0, 0.0, 0.0, 0.0, 2.0), (3.0, 0.0, 0.0, 0.0, 2.0)]
        self.assertEqual([k[2] for k in animation_clips.keys_of(segments, 3.0)], [0.0, float('inf'), 0.0, 0.0])

    def test_material_and_constraint_bindings(self):
        low = lambda s: crc(s) & 0x0fffffff
        names = {('material', low('_Glow')): '_Glow'}
        self.assertEqual(animation_names.name_of({'customType': 22, 'attribute': low('_Glow') | 5 << 28}, names), 'material._Glow.g')
        self.assertEqual(animation_names.name_of({'customType': 21, 'attribute': 3}, {}), 'm_Materials.Array.data[3]')
        self.assertEqual(animation_names.name_of({'customType': 31, 'attribute': 2 << 4 | 12}, {}), 'm_Sources.Array.data[2].weight')

    def test_masks(self):
        self.assertEqual(sum(avatar_masks.body_parts((0xffffffff, 0xffffffff, 0x7ffff))), len(avatar_masks.PARTS))
        start, bits = next((at, n) for at, n in avatar_masks.PARTS if n > 1)
        with self.assertRaises(ValueError):                              # half a body part has no editor form
            avatar_masks.body_parts([1 << start >> 32 * i & 0xffffffff for i in range(3)])
        self.assertIn("m_Path: 'Arm: left'", avatar_masks.mask_text('M', [1, 0], [('Arm: left', 1.0)]))


def machine(states, selectors, default=0):
    zero = dict.fromkeys(('m_TagID', 'm_SpeedParamID', 'm_MirrorParamID', 'm_CycleOffsetParamID', 'm_TimeParamID', 'm_CycleOffset', 'm_IKOnFeet', 'm_Mirror'), 0)
    return {'m_StateConstantArray': [{'data': {**zero, 'm_NameID': crc(s.rsplit('.', 1)[1]), 'm_FullPathID': crc(s), 'm_PathID': 0, 'm_Speed': 1.0, 'm_WriteDefaultValues': True, 'm_Loop': False, 'm_TransitionConstantArray': [],
                                               'm_BlendTreeConstantIndexArray': [], 'm_BlendTreeConstantArray': []}} for s in states],
            'm_SelectorStateConstantArray': [{'data': {'m_FullPathID': crc(p), 'm_IsEntry': e, 'm_TransitionConstantArray': [{'data': {'m_Destination': d, 'm_ConditionConstantArray': []}}]}} for p, e, d in selectors],
            'm_AnyStateTransitionConstantArray': [], 'm_DefaultState': default}


class Controllers(unittest.TestCase):
    def docs(self):
        states = ['Base.Idle', 'Base.Move.Walk', 'Base.Move.Fast.Run']
        known = {crc(x): x for s in states for x in (s, s.rsplit('.', 1)[1])} | {crc('Base'): 'Base'}          # like a build: no path of a nested machine
        layer = {'m_StateMachineIndex': 0, 'm_StateMachineSynchronizedLayerIndex': 0, 'm_Binding': crc('Base'), '(int&)m_LayerBlendingMode': 0, 'm_DefaultWeight': 1.0, 'm_IKPass': False, 'm_SyncedLayerAffectsTiming': False,
                 'm_BodyMask': {'word0': 0xffffffff, 'word1': 0xffffffff, 'word2': 0x7ffff}, 'm_SkeletonMask': {'data': {'m_Data': []}}}
        tree = {'m_Name': 'C', 'm_TOS': list(known.items()), 'm_AnimationClips': [], 'm_StateMachineBehaviours': [],
                'm_Controller': {'m_LayerArray': [{'data': layer}], 'm_Values': {'data': {'m_ValueArray': []}}, 'm_DefaultValues': {'data': {}}, 'm_StateMachineArray': [
                    {'data': machine(states, [('Base', True, 0), ('Base', False, -1), ('Base.Move', True, 1), ('Base.Move', False, 0), ('Base.Move.Fast', True, 2), ('Base.Move.Fast', False, 1)])}]}}
        warnings = []
        return controllers.docs(tree, '0' * 32, lambda v, n=None: '{fileID: 0}', ef.PathNames(), warnings.append), warnings

    def test_a_blend_tree_without_motions_is_kept(self):
        writer = controllers.Controller({'m_TOS': [(crc('Speed'), 'Speed')], 'm_AnimationClips': []}, '0' * 32, None, ef.PathNames(), None)
        node = {'m_ClipID': 0xffffffff, 'm_ChildIndices': [], 'm_BlendType': 0, 'm_BlendEventID': crc('Speed'), 'm_BlendEventYID': 0xffffffff, 'm_CycleOffset': 0.0}
        self.assertRegex(writer.blend([node], 0, (), 'Blend Tree'), r'{fileID: \d+}')
        self.assertIn('m_Childs: []', writer.out[0][1])
        self.assertIn('m_BlendParameter: Speed', writer.out[0][1])
        self.assertEqual(writer.blend([{**node, 'm_BlendEventID': 0xffffffff}], 0, (), 'Blend Tree'), '{fileID: 0}')

    def test_nested_state_machines_get_their_names_and_places(self):
        docs, warnings = self.docs()
        named = {i: re.search(r'm_Name: ?(.*)', d)[1] for i, d in docs}
        kids = {named[i]: ([named[int(x)] for x in re.findall(r'm_State: {fileID: (\d+)}', d)], [named[int(x)] for x in re.findall(r'm_StateMachine: {fileID: (\d+)}', d)]) for i, d in docs if '!u!1107 ' in d}
        self.assertEqual(kids, {'Base': (['Idle'], ['Move']), 'Move': (['Walk'], ['Fast']), 'Fast': (['Run'], [])})
        self.assertEqual(warnings, [])
        self.assertEqual(len({i for i, _ in docs}), len(docs))


def bank(packets, channels, rate, samples, setup):
    """An FSB5 bank as the games hold it: packets without their headers, and the checksum of the setup header."""
    body = b''.join(struct.pack('<H', len(p)) + p for p in packets) + b'\0\0'
    body += bytes(-len(body) % 32)
    code = {v: k for k, v in audio_clips.RATES.items()}[rate]
    head = struct.pack('<Q', 1 | code << 1 | (channels - 1) << 5 | samples << 34) + struct.pack('<I', 4 << 1 | 11 << 25) + struct.pack('<I', zlib.crc32(setup))
    return struct.pack('<4s6I', b'FSB5', 1, 1, len(head), 0, len(body), 15) + bytes(60 - 28) + head + body


needs_ffmpeg = unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg is not installed')


class Sound(unittest.TestCase):
    def sound(self, path):
        r = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-f', 's16le', '-'], capture_output=True)
        self.assertEqual(r.stderr, b'')
        return r.stdout

    def test_no_ffmpeg_is_no_reason_to_stop(self):
        import raw_files
        from unittest import mock
        with mock.patch.dict('os.environ', PATH=''):
            self.assertEqual(raw_files.make_setups({1, 2}), {})

    def test_block_sizes_of_a_header_without_them_follow_from_the_length(self):
        short, long = b'\x00' * 8, b'\x02' * 8                   # the mode bit of a packet says which of the two it is
        for blocks, packets in ((0xb8, [short] * 3 + [long] * 5), (0x88, [long] * 40), (0x99, [short] * 20 + [long] * 20)):
            samples = audio_clips.granule(packets, blocks)[-1] - 9                 # the encoder cuts the last block
            self.assertEqual(audio_clips.fitting_blocks(bank(packets, 1, 8000, samples, b'setup')), blocks, hex(blocks))
        self.assertIsNone(audio_clips.fitting_blocks(bank([long] * 40, 1, 8000, 999999, b'setup')))

    @needs_ffmpeg
    def test_vorbis_goes_back_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            for channels, seconds in ((2, 7), (1, 0.3)):
                a, b = Path(d, f'a{channels}.ogg'), Path(d, f'b{channels}.ogg')
                subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'anoisesrc=d={seconds}:r=44100:a=0.3', '-ac', str(channels), '-c:a', 'libvorbis', '-q:a', '3', str(a)], check=True)
                found = audio_clips.ogg_packets(a.read_bytes())
                (ident, _), _, (setup, _), *audio = found
                data = bank([p for p, _ in audio], channels, 44100, audio[-1][1], setup)
                self.assertEqual(audio_clips.fsb(data)[:4], (channels, 44100, audio[-1][1], zlib.crc32(setup)))
                b.write_bytes(audio_clips.rebuild(data, {zlib.crc32(setup): setup}, ident[28]))
                self.assertEqual(self.sound(b), self.sound(a))
                self.assertGreaterEqual(b.stat().st_size, audio_clips.ROOM * channels * seconds * 0.99)          # or Unity lowers the quality

    @needs_ffmpeg
    def test_checksum_is_the_one_ogg_uses(self):
        with tempfile.TemporaryDirectory() as d:
            a = Path(d, 'a.ogg')
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'anullsrc', '-t', '0.1', '-c:a', 'libvorbis', str(a)], check=True)
            b = a.read_bytes()
        n = b[26]
        page = b[:27 + n + sum(b[27:27 + n])]
        self.assertEqual(audio_clips.ogg_crc(page[:22] + bytes(4) + page[26:]), struct.unpack('<I', page[22:26])[0])

    def test_quality_table(self):
        self.assertGreater(len(raw_files.QUALITY), 100)
        self.assertTrue(all(0 <= q <= 1 and re.fullmatch(r'\d+/[12]/[0-9a-f]{8}', k) for k, q in raw_files.QUALITY.items()))


class Adpcm(unittest.TestCase):
    def one_by_one(self, data, ch, samples):
        """The decoder as it is written down: one value after the other."""
        out = [[] for _ in range(ch)]
        for at in range(0, len(data) - 36 * ch + 1, 36 * ch):
            for c in range(ch):
                v, i = struct.unpack_from('<hB', data, at + 4 * c)
                i, mine = min(i, 88), [v]
                for g in range(8):
                    for x in data[at + 4 * ch + (g * ch + c) * 4:][:4]:
                        for n in (x & 15, x >> 4):
                            s = raw_files.IMA_STEP[i]
                            d = (s >> 3) + (s if n & 4 else 0) + (s >> 1 if n & 2 else 0) + (s >> 2 if n & 1 else 0)
                            v = max(-32768, min(32767, v - d if n & 8 else v + d))
                            i = max(0, min(88, i + raw_files.IMA_INDEX[n & 7]))
                            mine.append(v)
                out[c] += mine[:64]
        n = min(samples, len(out[0]))
        return struct.pack(f'<{n * ch}h', *(out[c][k] for k in range(n) for c in range(ch)))

    def test_all_blocks_at_once_give_the_same_as_one_by_one(self):
        rnd = random.Random(7)
        for ch in 1, 2, 6:
            for blocks, more in (0, 5), (1, 0), (40, 36 * ch - 1):
                data = rnd.randbytes(36 * ch * blocks + more)
                for samples in 0, 1, 64 * blocks - 3, 64 * blocks + 9:
                    self.assertEqual(raw_files.ima(data, ch, max(samples, 0)), self.one_by_one(data, ch, max(samples, 0)), (ch, blocks, samples))
        loud = struct.pack('<hBx', 32767, 88) + b'\x77\x77\xff\xff' * 8                  # against both limits
        self.assertEqual(raw_files.ima(loud, 1, 64), self.one_by_one(loud, 1, 64))


class Files(unittest.TestCase):
    def test_binary_assets_read_back(self):
        import UnityPy
        version = '2022.3.62f2'
        ut.set_version(version)
        from UnityPy.helpers.TypeTreeHelper import TypeTreeNode
        node = lambda level, kind, name, *kids, flag=0, size=-1: TypeTreeNode(m_Level=level, m_Type=kind, m_Name=name, m_ByteSize=size, m_Version=1, m_MetaFlag=flag, m_Children=list(kids))
        string = lambda level, name: node(level, 'string', name, node(level + 1, 'Array', 'Array', node(level + 2, 'int', 'size', size=4), node(level + 2, 'char', 'data', size=1), flag=0x4000), flag=0x8000)
        root = node(0, 'TextAsset', 'Base', string(1, 'm_Name'), string(1, 'm_Script'))
        tree = {'m_Name': 'hello', 'm_Script': 'some text\n'}
        o, = UnityPy.load(io.BytesIO(binary_writer.asset(version, 49, 4900000, root, tree))).objects
        self.assertEqual((o.path_id, o.type.name, o.read_typetree()), (4900000, 'TextAsset', tree))

    def test_catalog(self):
        import base64
        keys, offs = b'', []
        for k in ('tank', 'a' * 32, 'units', 'units.bundle'):
            offs.append(len(keys))
            keys += b'\0' + struct.pack('<i', len(k)) + k.encode()
        members = [[0], [0], [0], [1]]
        buckets = struct.pack('<i', 4) + b''.join(struct.pack(f'<ii{len(m)}i', o, len(m), *m) for o, m in zip(offs, members))
        rows = [(0, 0, 3, 0, -1, 0, 0), (1, 1, -1, 0, -1, 3, 0)]
        entries = struct.pack('<i', 2) + b''.join(struct.pack('<7i', *r) for r in rows)
        d = {'m_InternalIds': ['Assets/Tank.prefab', 'x/units_assets_all.bundle'], 'm_ProviderIds': ['a.BundledAssetProvider', 'a.AssetBundleProvider']}
        d |= {k: base64.b64encode(v).decode() for k, v in (('m_KeyDataString', keys), ('m_BucketDataString', buckets), ('m_EntryDataString', entries))}
        with tempfile.TemporaryDirectory() as t:
            p = Path(t, 'catalog.json')
            for bundle in 'x/units_assets_all.bundle', 'x\\units_assets_all.bundle', 'units_assets_all.bundle':        # the last in no folder
                p.write_text(json.dumps({**d, 'm_InternalIds': ['Assets/Tank.prefab', bundle]}))
                self.assertEqual(catalog.decode(p), [{'internal': 'Assets/Tank.prefab', 'address': 'tank', 'bundle': 'units_assets_all.bundle', 'group': 'units', 'guid': 'a' * 32, 'labels': ['units']}])

    def test_a_binary_catalog_says_the_same_as_a_json_one(self):
        pack = ('{Addressables.RuntimePath}\\StandaloneWindows64\\units_assets_all_' + 'c' * 32 + '.bundle', catalogs.BUNDLE, 'units.bundle', None)
        shared = ('aa/shared.bundle', catalogs.BUNDLE, 'shared.bundle', None)
        tank, wood = ('Assets/Units/Heavy/Tank.prefab', catalogs.ASSET, 'Units/Heavy/Tank', 77), ('Assets/Units/Bäume/Eiche.prefab', catalogs.ASSET, 'eiche', 'units.bundle')
        keys = {'units.bundle': [pack], 'shared.bundle': [shared], 77: [pack, shared], 0: [shared], 'Units/Heavy/Tank': [tank], 'a' * 32: [tank], 'eiche': [wood], 'b' * 32: [wood], 'on-every_level.of,it': [tank, wood], '木': [wood]}
        row = lambda internal, address, guid, *labels: {'internal': internal, 'address': address, 'bundle': f'units_assets_all_{"c" * 32}.bundle', 'group': 'units', 'guid': guid * 32, 'labels': list(labels)}
        want = [row(tank[0], tank[2], 'a', 'on-every_level.of,it'), row(wood[0], 'eiche', 'b', 'on-every_level.of,it', '木')]
        self.assertEqual(catalog.parse(catalogs.as_json(keys, ['Assets/Units', 'aa'])), want)
        for version in (1, 2, 3):
            data = catalogs.as_binary(keys, version)
            self.assertEqual(catalog.parse(data), want, version)
            self.assertNotIn(tank[0].encode(), data)                    # it is there in parts
            self.assertRaises(Exception, catalog.parse, data[:len(data) // 2])
        with self.assertRaisesRegex(ValueError, 'version 4 of the binary form'):
            catalog.parse(data[:4] + struct.pack('<i', 4) + data[8:])

    def test_a_binary_catalog_with_a_text_that_never_ends_is_refused(self):
        data = bytearray(catalogs.as_binary({'x/y/z/longer/text/here': [('i', catalogs.ASSET, 'a', None)]}))
        last = data.index(struct.pack('<I', 3) + b'x/y') + 4
        link = data.index(struct.pack('<II', last, catalogs.NONE))
        struct.pack_into('<I', data, link + 4, link)
        with self.assertRaisesRegex(ValueError, 'no end'):
            catalog.parse(bytes(data))

    def test_package_brings_what_an_asset_needs(self):
        with tempfile.TemporaryDirectory() as t:
            w, g = project_files.Writer(Path(t, 'P')), project_files.guid_for
            for rel, needs in (('Assets/A/Tank.prefab', 'Assets/B/Steel.mat'), ('Assets/B/Steel.mat', 'Assets/B/Rust.asset'), ('Assets/B/Rust.asset', None), ('Assets/B/Unused.asset', None)):
                w.put(rel, f'%YAML 1.1\nx: {{guid: {g(needs)}, type: 2}}\n'.encode() if needs else b'%YAML 1.1\n', project_files.default(g(rel)))
            w.put('Assets/A/Glow.shader', 'Shader "Glow" {\n#include "Glow_programs~/ps_1.hlsl"\n}\n', project_files.default(g('Assets/A/Glow.shader')))
            Path(t, 'P/Assets/A/Glow_programs~').mkdir()
            Path(t, 'P/Assets/A/Glow_programs~/ps_1.hlsl').write_text('void frag() {}\n')
            out = Path(t, 'o.unitypackage')
            r = subprocess.run([sys.executable, str(ROOT / 'package.py'), str(Path(t, 'P')), str(out), 'Assets/A/*'], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            with tarfile.open(out) as f:
                read = lambda n: f.extractfile(n).read().decode()
                names = {read(m.name): m.name.split('/')[0] for m in f.getmembers() if m.name.endswith('/pathname')}
                self.assertEqual({n for n in names if Path(n).suffix}, {'Assets/A/Tank.prefab', 'Assets/B/Steel.mat', 'Assets/B/Rust.asset', 'Assets/A/Glow.shader', 'Assets/A/Glow_programs/ps_1.hlsl'})
                self.assertIn('#include "Glow_programs/ps_1.hlsl"', read(names['Assets/A/Glow.shader'] + '/asset'))      # hidden folders do not survive in a package


HEADER = '%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n'


def scene(objects, extra=''):
    """A scene of plain objects: [(name, id, parent id, x)]; an object's transform has its id plus one."""
    kids = lambda i: ''.join(f'  - {{fileID: {n + 1}}}\n' for _, n, up, _ in objects if up == i)
    return HEADER + ''.join(
        f'--- !u!1 &{i}\nGameObject:\n  m_Component:\n  - component: {{fileID: {i + 1}}}\n  m_Layer: 0\n  m_Name: {name}\n'
        f'--- !u!4 &{i + 1}\nTransform:\n  m_GameObject: {{fileID: {i}}}\n  m_LocalPosition: {{x: {x}, y: 0, z: 0}}\n  m_Children:{chr(10) + kids(i) if kids(i) else " []" + chr(10)}  m_Father: {{fileID: {up + 1 if up else 0}}}\n'
        for name, i, up, x in objects) + extra


class InPlace(unittest.TestCase):
    def test_new_numbers_stay_below_scene_roots(self):
        import unity_text
        self.assertEqual(unity_text.next_id(5, 2 ** 63 - 1, -8), 6)
        self.assertEqual(unity_text.next_id(), 1)

    def test_loop_of_a_clip_without_keys(self):
        import editor_forms
        clip = {'m_MuscleClip': {'m_LoopTime': False, 'm_StopTime': 1.0}, 'm_ClipBindingConstant': {'genericBindings': [], 'pptrCurveMapping': []}}
        self.assertTrue(editor_forms.with_loop(clip, True)['m_MuscleClip']['m_LoopTime'])
        self.assertIs(editor_forms.with_loop(clip, False), clip)
        clip['m_ClipBindingConstant']['genericBindings'] = [{}]
        self.assertIs(editor_forms.with_loop(clip, True), clip)

    def test_links_to_textures_made_native(self):
        import install_staged
        a, b = 'a' * 32, 'b' * 32
        text = '%YAML 1.1\n' + ''.join(f'  t: {{fileID: 2800000, guid: {g}, type: 3}}\n' for g in (a, b))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, 'project/Assets/M.mat')
            p.parent.mkdir(parents=True)
            p.write_text(text)
            self.assertEqual(install_staged.make_native({a.encode()}, Path(d, 'project'), Path(d, 'backup')), {'Assets/M.mat'})
            self.assertEqual(p.read_text(), text.replace(f'{a}, type: 3', f'{a}, type: 2'))
            self.assertEqual(Path(d, 'backup/Assets/M.mat').read_text(), text)


class Work(unittest.TestCase):
    def test_a_folder_with_other_files_is_refused(self):
        import update
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            work, project = root / 'work', root / 'project'
            (work / 'base').mkdir(parents=True)
            (work / 'base/thesis.txt').write_text('mine')
            project.mkdir()
            with self.assertRaises(SystemExit):
                update.work_folder(work, project)
            self.assertEqual((work / 'base/thesis.txt').read_text(), 'mine')
            with self.assertRaises(SystemExit):
                update.work_folder(project / 'Assets/work', project)
            update.work_folder(root / 'new', project)
            update.work_folder(root / 'new', project)                          # and again, to carry on


class Packages(unittest.TestCase):
    def test_an_assembly_shared_by_two_packages(self):
        import scripts
        with tempfile.TemporaryDirectory() as d:
            for a in ('Main', 'Shared'):
                (Path(d) / f'{a}.dll').write_bytes(b'')
            s = scripts.Scripts.__new__(scripts.Scripts)
            s.table = {'a.base': {'version': '1.0', 'needs': {}, 'libraries': {}, 'assemblies': {'Shared': {'N.X': ''}}},
                       'b.extra': {'version': '2.12', 'needs': {}, 'libraries': {}, 'assemblies': {'Main': {'N.Y': ''}, 'Shared': {}}}}
            s.editor, s.managed, s.versions, s.fate, s.why, s.packages = None, Path(d), {}, {}, {}, {}
            s.monos = [('Main', 'N', 'Y', None), ('Shared', 'N', 'X', None)]
            s.sort_out()
            self.assertEqual(s.packages, {'a.base': '1.0', 'b.extra': '2.12'})
            self.assertEqual(s.fate, {'Main': 'package', 'Shared': 'package'})


class Joining(unittest.TestCase):
    def joined(self, assets, prefabs=(), given=(), catalog=()):
        """assets: {(file, id): (name, content, [what it points at], vertex data)}; returns {copy: asset}."""
        import collections
        import joining
        types = lambda k: types_[k] if k in types_ else 'MonoBehaviour'
        types_ = {t[0]: 'GameObject' for v in prefabs for t in v}
        obj = lambda k: type('O', (), {'type': type('T', (), {'name': types(k)})})
        files = collections.defaultdict(dict)
        for k in assets:
            files[k[0]][k[1]] = obj(k)
        r = type('R', (), {})()
        r.b = type('B', (), {'side': type('S', (), {'file': staticmethod(lambda n: type('F', (), {'objects': files[n]}))})})
        r.given, r.catalog_file, r.bare, r.stats, r.variants = dict(given), dict(catalog), set(), collections.Counter(), collections.defaultdict(list)
        r.notes, r.log, r.stem = collections.defaultdict(list), lambda s: None, lambda k: r.given[k]
        r.map = lambda f, items: [f(r, i) for i in items]
        parts = {k for v in prefabs for t in v for k in t}
        names = collections.defaultdict(list)
        for k, a in assets.items():
            if k not in parts:
                names[a[0]].append(k)
        old = joining.candidates, joining.facts
        joining.candidates = lambda r: ({n: v for n, v in names.items() if len(v) > 1}, {n: v for n, v in enumerate(prefabs)})
        joining.facts = lambda r, k: (joining.digest(assets[k][1].encode()), assets[k][2], assets[k][3] if len(assets[k]) > 3 else None)
        try:
            joining.join(r)
        finally:
            joining.candidates, joining.facts = old
        return r

    def test_copies_that_point_at_each_other_in_a_circle(self):
        a = lambda f, x='m': {(f, 1): ('Ammo', 'a', [(f, 2)]), (f, 2): ('Round', 'root', [(f, 3)]), (f, 3): ('', 'part', [(f, 1), (f, 4)]), (f, 4): ('Mat', x, [])}
        tree = lambda f: [(f, 2), (f, 3)]
        r = self.joined({**a('A'), **a('B')}, [[tree('A'), tree('B')]])
        self.assertEqual(r.same, {('B', n): ('A', n) for n in (1, 2, 3, 4)})
        r = self.joined({**a('A'), **a('B', 'another colour')}, [[tree('A'), tree('B')]])
        self.assertEqual(r.same, {})

    def test_the_fullest_mesh_is_kept(self):
        r = self.joined({('A', 1): ('Hull', 'h', [], {0: 'p'}), ('B', 1): ('Hull', 'h', [], {0: 'p', 2: 't'}), ('C', 1): ('Hull', 'h', [], {0: 'q'})})
        self.assertEqual(r.same, {('A', 1): ('B', 1)})

    def test_two_recorded_paths_stay_two_files(self):
        two = {('A', 1): ('Icon', 'i', []), ('B', 1): ('Icon', 'i', [])}
        self.assertEqual(self.joined(two, given={('A', 1): 'Assets/a', ('B', 1): 'Assets/b'}).same, {})
        r = self.joined(two, given={('B', 1): 'Assets/b'})
        self.assertEqual((r.same, r.given[('B', 1)]), ({('A', 1): ('B', 1)}, 'Assets/b'))

    def test_what_points_at_two_assets_stays_two_assets(self):
        a = {('A', 1): ('Icon', 'i', []), ('B', 1): ('Icon', 'i', []), ('A', 2): ('Menu', 'm', [('A', 1)]), ('B', 2): ('Menu', 'm', [('B', 1)])}
        self.assertEqual(self.joined(a, given={('A', 1): 'Assets/a', ('B', 1): 'Assets/b'}).same, {})
        self.assertEqual(len(self.joined(a).same), 2)


class Folders(unittest.TestCase):
    def test_one_spelling_for_a_folder(self):
        import recover
        r = recover.Recover.__new__(recover.Recover)
        r.folders, r.taken = {'assets': 'Assets', 'assets/resources': 'Assets/Resources'}, set()
        self.assertEqual(r.free('Assets/Resources/Prefabs/Infantry/A.prefab'), 'Assets/Resources/Prefabs/Infantry/A.prefab')
        self.assertEqual(r.free('assets/resources/prefabs/infantry/a.prefab'), 'Assets/1/Resources/Prefabs/Infantry/a.prefab')
        r.given, r.bare = {1: 'Assets/Resources/x v1.asset', 2: 'Assets/Resources/x v1.asset'}, {2}
        self.assertEqual((r.stem(1), r.stem(2)), ('Assets/Resources/x v1', 'Assets/Resources/x v1.asset'))


class Variants(unittest.TestCase):
    def test_a_shader_gets_the_variants_of_all_its_copies(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'shader_rebuild'))
        try:
            import plan
            import unity_shader as us
        except ImportError:
            self.skipTest('UnityPy is not installed')
        variant = lambda copy, *k: type('V', (), {'keywords': frozenset(k), 'gpu_type': 17, 'copy': copy})()
        one = {'progVertex': [()], 'progFragment': [(), ('FOG',)]}
        two = {'progVertex': [()], 'progFragment': [(), ('SNOW',), ('FOG', 'SNOW')]}
        blob = lambda n: type('B', (), {'platform': us.D3D11, 'copy': n})()
        old = us.stage_variants
        us.stage_variants = lambda b, p, stage, names: [variant(b.copy, *k) for k in p.get(stage, [])]
        try:
            alone = plan.plan_pass(blob(1), one, ['FOG'], [0])
            both = plan.plan_pass(blob(1), one, ['FOG'], [0], [(blob(2), two, ['FOG', 'SNOW'], [0, 1])])
        finally:
            us.stage_variants = old
        sets = lambda *c: {frozenset(k) for k in c}
        self.assertEqual(alone.combos, sets((), ('FOG',)))
        self.assertEqual(both.combos, sets((), ('FOG',), ('SNOW',), ('FOG', 'SNOW')))
        self.assertEqual([(v.copy, sorted(v.keywords)) for v in both.stages['progFragment']], [(1, []), (1, ['FOG']), (2, ['SNOW']), (2, ['FOG', 'SNOW'])])
        self.assertIn('#pragma multi_compile_local _ SNOW', both.declarations)      # still local, although only the second copy knows it
        self.assertIn('#pragma multi_compile _ FOG', both.declarations)


class OlderShaders(unittest.TestCase):
    """Before Unity 2021.2 every variant holds its keywords and parameters itself."""
    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'shader_rebuild'))
        try:
            import unity_shader
        except ImportError:
            self.skipTest('UnityPy is not installed')
        self.us = unity_shader

    @staticmethod
    def entry(keywords, code, parameters=b''):
        text = lambda t: struct.pack('<I', len(t)) + t.encode() + bytes(-len(t) % 4)
        names = lambda n: struct.pack('<I', len(n)) + b''.join(map(text, n))
        return struct.pack('<6I', 201806140, 17, 0, 0, 0, 0) + names(keywords) + names([]) + struct.pack('<I', len(code)) + code + bytes(-len(code) % 4) + struct.pack('<4I', 1, 1, 0, 0) + parameters

    def test_parameters_follow_the_program(self):
        buffer = struct.pack('<I', 8) + b'$Globals' + struct.pack('<2I', 16, 1) + struct.pack('<I', 5) + b'_Tint' + bytes(3) + struct.pack('<6I', 0, 1, 4, 0, 0, 0) + struct.pack('<I', 0)
        tail = struct.pack('<2I', 1, 8) + b'$Globals' + struct.pack('<3I', 1, 0, 0)
        e = self.entry(['FOG'], b'DXBCcode!!', struct.pack('<I', 1) + buffer + tail)
        self.assertEqual(self.us.program(e), (17, ['FOG'], b'DXBCcode!!', [(0, 0)]))
        got = self.us.attached(e)
        self.assertEqual([(b['name'], b['size'], [p['name'] for p in b['params']]) for b in got['constant_buffers']], [('$Globals', 16, ['_Tint'])])
        self.assertIsNone(self.us.attached(self.entry([], b'DXBC')))

    def test_keywords_are_names_of_the_pass(self):
        sub = lambda g, l: {'m_GlobalKeywordIndices': g, 'm_LocalKeywordIndices': l}
        empty = {'m_SubPrograms': []}
        first = {'m_NameIndices': [('FOG', 4), ('SNOW', 1), ('_Color', 0)], **{s: empty for s in self.us.STAGES}, 'progFragment': {'m_SubPrograms': [sub([4], []), sub([4], [1])]}}
        old = {'m_SubShaders': [{'m_Passes': [first]}]}
        self.assertEqual(self.us.keywords(old), (['FOG', 'SNOW'], [0, 1]))
        self.assertEqual(self.us.keywords({'m_KeywordNames': ['A'], 'm_KeywordFlags': [1]}), (['A'], [1]))

    def test_common_and_own_parameters_are_joined(self):
        us = self.us
        p = lambda n, at: us.Param(n, at, 'float', 1, 4, 0, False)
        a = us.Parameters(buffers={'B': us.ConstantBuffer('B', 16, {'x': p('x', 0)})}, textures={'T': 1})
        b = us.Parameters(buffers={'B': us.ConstantBuffer('B', 32, {'x': p('x', 8), 'y': p('y', 16)}), 'C': us.ConstantBuffer('C', 4)}, textures={'U': 2})
        got = us._merge(a, b)
        self.assertEqual({k: (v.size, {n: q.offset for n, q in v.params.items()}) for k, v in got.buffers.items()}, {'B': (32, {'x': 0, 'y': 16}), 'C': (4, {})})
        self.assertEqual(got.textures, {'T': 1, 'U': 2})


class ReferencedObjects(unittest.TestCase):
    """[SerializeReference] lists of Unity 2019.3 to 2021.1: no numbers, no count."""
    def test_written_by_place(self):
        old = ut.REFERENCE_NODE
        ut.REFERENCE_NODE = lambda t: type('N', (), {'children': [], 'version': 1, 'type': 'Rule'})()
        try:
            e = ut.Emitter(None)
            kind = {'class': 'Rule', 'ns': 'Game', 'asm': 'Assembly-CSharp'}
            e.registry(2, 'references', {'version': 1, 'chain': [{'type': kind, 'data': {}}, {'type': kind, 'data': {}}]})
        finally:
            ut.REFERENCE_NODE = old
        self.assertEqual(e.out[:3], ['  references:', '    version: 1', '    00000000:'])
        self.assertIn('    00000001:', e.out)
        self.assertNotIn('RefIds', ''.join(e.out))


class Assemblies(unittest.TestCase):
    """Which assemblies come from a package."""
    def sort(self, table, monos, names):
        import scripts
        with tempfile.TemporaryDirectory() as d:
            for n in names:
                (Path(d) / f'{n}.dll').touch()
            x = scripts.Scripts(Path(d), None, monos, None)
            x.table = table
            return x.sort_out()

    def test_a_package_is_taken_whole_or_not_at_all(self):
        table = {'com.a': {'version': '1.0.0', 'libraries': {}, 'assemblies': {'A': {'N.One': 'g1'}, 'A.More': {'N.Two': 'g2'}}}}
        both = [('A', 'N', 'One', 0), ('A.More', 'N', 'Two', 0)]
        x = self.sort(table, both, ['A', 'A.More', 'Game'])
        self.assertEqual((x.fate, dict(x.packages)), ({'A': 'package', 'A.More': 'package', 'Game': 'own'}, {'com.a': '1.0.0'}))
        x = self.sort(table, both + [('A.More', 'N', 'Gone', 0)], ['A', 'A.More', 'Game'])
        self.assertEqual((x.fate, dict(x.packages)), ({'A': 'library', 'A.More': 'library', 'Game': 'own'}, {}))

    def test_game_code_kept_as_a_dll_gets_a_name_of_its_own(self):
        import scripts
        x = object.__new__(scripts.Scripts)
        dll = b'\0Assembly-CSharp\0Assembly-CSharp.dll\0Assembly-CSharp-firstpass\0' + 'A, Assembly-CSharp'.encode('utf-16-le')
        self.assertEqual(x.in_dll(dll), dll)
        x.renamed = ['Assembly-CSharp']
        self.assertEqual(x.in_dll(dll), b'\0Assembly_CSharp\0Assembly_CSharp.dll\0Assembly-CSharp-firstpass\0' + 'A, Assembly_CSharp'.encode('utf-16-le'))
        text = 'm_TargetAssemblyTypeName: Menu, Assembly-CSharp\n    type: {class: A, ns: , asm: Assembly-CSharp}\n  m_Text: Assembly-CSharp\n'
        self.assertEqual(x.in_text(text), text.replace('Assembly-CSharp', 'Assembly_CSharp', 2))

    def test_methods_are_counted_by_who_needs_them(self):
        import recover
        found = {'Game': {'recovered': 9, 'not recovered': 1}, 'Net': {'recovered': 5, 'not recovered': 2}, 'Unity.X': {'recovered': 70, 'not recovered': 30}}
        got = recover.methods(found, {'Game': 'source', 'Net': 'library', 'Unity.X': 'package'})
        self.assertEqual(list(got.values()), [[14, 3], [70, 30]])

    def test_versions_follow_unity(self):
        table = {'com.unity.a': {'version': '14.0.0', 'libraries': {}, 'assemblies': {'A': {'N.One': 'g1'}}}}
        import scripts
        rows = {'2019.3': '7.5.0', '2020.3': '10.9.0', '2021.1': '11.0.0', '6000.0': '17.0.0'}
        for version, want in ('2020.3.18f1', '10.9.0'), ('2021.3.2f1', '11.0.0'), ('2018.4.1f1', '14.0.0'), ('2022.3.62f2', '14.0.0'):
            with tempfile.TemporaryDirectory() as d:
                (Path(d) / 'A.dll').touch()
                x = scripts.Scripts(Path(d), None, [('A', 'N', 'One', 0)], None)
                x.table, x.listed, x.version = table, {'com.unity.a': rows}, version
                self.assertEqual(x.sort_out().packages, {'com.unity.a': want}, version)

    def test_order_of_versions(self):
        import package_versions as pv
        self.assertLess(pv.order('1.0.0-pre.8'), pv.order('1.0.0'))
        self.assertLess(pv.order('1.9.0'), pv.order('1.10.0'))
        self.assertEqual(pv.best({'versions': {'1.2.0': {'unity': '2020.3'}, '1.10.0': {'unity': '2020.3'}, '2.0.0-pre.1': {'unity': '2020.3'}, '3.0.0-pre.1': {'unity': '2021.1'}, '0.1.0': {}}}),
                         {'2017.1': '0.1.0', '2020.3': '1.10.0', '2021.1': '3.0.0-pre.1'})
        self.assertEqual(pv.choose({'2020.3': '1.10.0', '2021.1': '3.0.0-pre.1'}, '2022.1.0f1'), '1.10.0')


def dll(*types):
    """The metadata of a DLL with these types: (namespace, name, visibility)."""
    text, at = b'\0', {}
    for w in {w for ns, n, _ in types for w in (ns, n)} - {''}:
        at[w] = len(text)
        text += w.encode() + b'\0'
    at[''] = 0
    rows = struct.pack('<IBBBBQQ', 0, 2, 0, 0, 1, 1 << 0 | 1 << 2, 0) + struct.pack('<2I', 1, len(types)) + bytes(10)
    rows += b''.join(struct.pack('<I5H', seen, at[n], at[ns], 0, 1, 1) for ns, n, seen in types)
    head = b'BSJB' + struct.pack('<HHI', 1, 1, 0) + struct.pack('<I', 4) + b'v4\0\0' + struct.pack('<HH', 0, 2)
    start = len(head) + 8 + 4 + 8 + 12
    head += struct.pack('<II', start, len(rows)) + b'#~\0\0' + struct.pack('<II', start + len(rows), len(text)) + b'#Strings\0\0\0\0'
    return b'MZ' + head + rows + text


class SameNames(unittest.TestCase):
    """The game's classes and those of C#, Unity and packages in one project."""
    GAME = dll(('', '<Module>', 0), ('', 'Console', 1), ('', 'Menu', 1), ('', 'Random', 0), ('', 'Debug', 2), ('Mine', 'Input', 1))
    ENGINE = dll(('UnityEngine', 'Random', 1), ('UnityEngine', 'Debug', 1), ('UnityEngine', 'Input', 1), ('System', 'Console', 1))

    def test_types_are_read(self):
        import dll_types
        self.assertEqual(dll_types.types(self.GAME), [('', '<Module>', False, False), ('', 'Console', True, False), ('', 'Menu', True, False), ('', 'Random', False, False),
                                                      ('', 'Debug', True, True), ('Mine', 'Input', True, False)])
        self.assertEqual(dll_types.types(b'MZ no metadata'), [])
        self.assertEqual(dll_types.types(self.GAME[:120]), [])

    def hidden(self, fate, **more):
        import scripts
        with tempfile.TemporaryDirectory() as d:
            for a, data in {'Game': self.GAME, 'UnityEngine.CoreModule': self.ENGINE, **more}.items():
                (Path(d) / f'{a}.dll').write_bytes(data)
            x = scripts.Scripts(Path(d), None, [], None, log=lambda *a: None)
            x.nearest, x.fate = None, {'UnityEngine.CoreModule': 'engine', **fate}
            return x.hidden(), x.why

    def test_a_dll_whose_class_hides_another_is_not_referenced_by_itself(self):
        got, why = self.hidden({'Game': 'library'})
        self.assertEqual(got, {'Game': ['Console']})                 # not the one in a namespace, inside another class or not public
        self.assertIn('Console', why['Game'])
        self.assertEqual(self.hidden({'Game': 'source'})[0], {})

    def test_it_stays_referenced_where_code_needs_it(self):
        got, why = self.hidden({'Game': 'library', 'User': 'source'}, User=b'\0Game\0')
        self.assertEqual(got, {})
        self.assertIn('can hide', why['Game'])

    def test_a_copy_where_links_are_not_allowed(self):
        import scripts
        with tempfile.TemporaryDirectory() as d, unittest.mock.patch('os.symlink', side_effect=OSError(1314, 'A required privilege is not held by the client')):
            (Path(d) / 'a').write_bytes(b'x')
            scripts.link(Path(d) / 'a', Path(d) / 'b')
            self.assertEqual((Path(d) / 'b').read_bytes(), b'x')

    def test_not_all_that_is_named_like_the_engine_is_part_of_it(self):
        import scripts
        with tempfile.TemporaryDirectory() as d:
            names = 'UnityEngine', 'UnityEngine.CoreModule', 'UnityEngine.NewerThanThisModule', 'UnityEngine.Advertisements', 'Game'
            for n in names:
                (Path(d) / f'{n}.dll').write_bytes(b'')
            x = scripts.Scripts(Path(d), None, [], None)
            x.version = '2022.3.1f1'
            x.sort_out()
            shutil.rmtree(x.work)
            self.assertEqual([x.fate[n] for n in names], ['engine', 'engine', 'engine', 'package', 'own'])

    def test_pairs_made_with_an_initializer(self):
        import scripts
        made = '\n\t{\n\t\tItem1 = 1'
        for x, want in (('int, float', 'int, float'), ('int a, Dictionary<int, string> b', 'int, Dictionary<int, string>'), ('(int, int) a, T[] b', '(int, int), T[]')):
            self.assertEqual(scripts.tuples(f'x = new({x}){made}'), f'x = new global::System.ValueTuple<{want}>{made}')
        for same in ('x = new(1, 2);', 'x = new (int, int)[3];', 'x = new(a, b)\n{\n\tName = 1'):
            self.assertEqual(scripts.tuples(same), same)

    def test_what_a_constructor_does_before_the_other_one(self):
        import scripts
        for t, want in (('a, f(b, c), "x, y", new D<int, F<G>>(1, 2)', ['a', 'f(b, c)', '"x, y"', 'new D<int, F<G>>(1, 2)']), ('a < b, c', ['a < b', 'c']), ('D<int, F> a, (int, int) b', ['D<int, F> a', '(int, int) b']),
                        ('(C x) => x.y, 2', ['(C x) => x.y', '2']), ('a, "x\\\\\\", b", c', ['a', '"x\\\\\\", b"', 'c']), ('"x\\\\", b', ['"x\\\\"', 'b']), ('', [])):
            self.assertEqual(scripts.pieces(t), want)
        text = '\tpublic A(int x, string s = null)\n\t{\n\t\tList<int> list = new List<int>();\n\t\tlist.Add(x);\n\t\tbase._002Ector(K.A, list);\n\t\tb = 1;\n\t}\n'
        got = scripts.before_base(text)
        self.assertIn('\tpublic A(int x, string s = null)\n\t\t: base(K.A, BeforeConstructor1(x, s))\n\t{\n\t\tb = 1;\n\t}\n', got)
        self.assertIn('\tprivate static List<int> BeforeConstructor1(int x, string s)\n\t{\n\t\tList<int> list = new List<int>();\n\t\tlist.Add(x);\n\t\treturn list;\n\t}\n', got)
        got = scripts.before_base(text.replace('b = 1', 'b = list'))      # used again afterwards
        self.assertIn(': base((BeforeConstructor1(x, s, out List<int> list), K.A).Item2, list)', got)
        self.assertIn('private static bool BeforeConstructor1(int x, string s, out List<int> list_out)', got)
        self.assertIn('\t\tlist_out = list;\n\t\treturn true;\n', got)
        for other in (text.replace('int x', 'ref int x'), text.replace('K.A, list', ''), text.replace('list.Add(x);', 'x = x + 1;'), text.replace('list.Add(x);', 'x++;')):
            self.assertEqual(scripts.before_base(other), other)

    def test_an_event_the_compiler_wrote(self):
        import scripts
        event = 'class A\n{{\n{}\tpublic event Action<int> Hit\n\t{{\n\t\t[CompilerGenerated]\n\t\tadd\n\t\t{{\n\t\t\tx();\n\t\t}}\n\t\tremove\n\t\t{{\n\t\t}}\n\t}}\n{}}}\n'
        field = '\t[CompilerGenerated]\n\tinternal Action<int> Hit;\n\n'
        self.assertEqual(scripts.events(event.format(field, '')), 'class A\n{\n\tpublic event Action<int> Hit;\n}\n')
        self.assertEqual(scripts.events(event.format('', '\n' + field + '\tint b;\n')), 'class A\n{\n\tpublic event Action<int> Hit;\n\n\tint b;\n}\n')
        private = event.replace('\t\tremove', '\t\t[CompilerGenerated]\n\t\tremove').replace('x();', 'x(m_Hit);')
        field = '\t[CompilerGenerated]\n\tprivate Action<int> m_Hit;\n\n'
        self.assertEqual(scripts.events(private.format(field, '\n\tint a = m_Hit.b;\n')), 'class A\n{\n\tpublic event Action<int> Hit;\n\n\tint a = Hit.b;\n}\n')
        both = private.format(field, '').replace('\n}\n', '\n\n') + private.format(field, '').replace('Hit', 'Miss').split('{\n', 1)[1]
        self.assertEqual(scripts.events(both), 'class A\n{\n\tpublic event Action<int> Hit;\n\n\tpublic event Action<int> Miss;\n}\n')
        for own in (private.format(field.replace('\t[CompilerGenerated]\n', ''), ''), event.format(field, '')):        # somebody wrote those by hand
            self.assertEqual(scripts.events(own), own)
        for other in (event.format('', ''), event.format('\tinternal Action Hit;\n', '')):          # one with code of its own
            self.assertEqual(scripts.events(other), other)

    def test_a_late_call_of_a_harmless_constructor_goes(self):
        import scripts
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'Game.dll').write_bytes(dll(('Mine', 'Plain', 1), ('Mine', 'Twice', 1), ('Other', 'Twice', 1), ('Mine', 'Busy', 1)))
            x = scripts.Scripts(Path(d), None, [], None)
            x.inert = {'Mine.Plain', 'Mine.Twice'}
            says = lambda c: f"'{c}' does not contain a definition for '_002Ector'"
            self.assertEqual([x.harmless(says(c)) for c in ('Plain', 'Plain<int>', 'Twice', 'Busy', 'UnknownBase')], [True, True, False, False, False])
            f = Path(d) / 'A.cs'
            f.write_text('a = 1;\nbase._002Ector();\n')
            self.assertTrue(x.repair([(str(f), 2, 'CS0117', says('Plain'))]))
            self.assertEqual(f.read_text(), 'a = 1;\n\n')
            f.write_text('a = 1;\nbase._002Ector();\n')
            self.assertFalse(x.repair([(str(f), 2, 'CS0117', says('Busy'))]))

    def test_global_namespace_interface_does_not_mark_package_newer(self):
        import scripts
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'Pkg.dll').write_bytes(dll(('', 'IKnown', 0x21)))
            x = scripts.Scripts(Path(d), None, [], None)
            x.version = '2022.3.1f1'
            x.table = {'com.example.pkg': {'version': '1.0.0', 'needs': {}, 'assemblies': {'Pkg': {'IKnown': 'a' * 32}}, 'libraries': {}}}
            x.listed = {'com.example.pkg': {'2022.3': '2.0.0'}}
            x.sort_out()
            shutil.rmtree(x.work)
            self.assertEqual(x.packages, {'com.example.pkg': '1.0.0'})


class Clashes(unittest.TestCase):
    """A game's cut-down class library hides that a name means two types in Unity."""
    TEXT = 'using System.Diagnostics;\nusing UnityEngine;\n\nnamespace Mine.Deep\n{\n\tpublic class A { void F() { Debug.Log("x"); } }\n}\n'

    def aliased(self, *has, text=TEXT):
        import scripts
        x = object.__new__(scripts.Scripts)
        x.has_type = lambda full: full in has
        return x.aliased(text)

    def test_the_type_the_game_has_is_named(self):
        new, names = self.aliased('UnityEngine.Debug')
        self.assertEqual(names, ['Debug'])
        self.assertIn('using UnityEngine;\nusing Debug = UnityEngine.Debug;\n\nnamespace', new)

    def test_nothing_when_it_cannot_be_told(self):
        for has in ((), ('UnityEngine.Debug', 'System.Diagnostics.Debug'), ('UnityEngine.Debug', 'Debug'), ('UnityEngine.Debug', 'Mine.Debug')):
            self.assertEqual(self.aliased(*has)[1], [], has)

    def test_only_where_the_name_is_used(self):
        text = self.TEXT.replace('Debug.Log("x")', 'Print("Debug"); // Debug')
        self.assertEqual(self.aliased('UnityEngine.Debug', text=text)[1], [])


class Buffers(unittest.TestCase):
    def test_buffers_become_plain_variables_on_opengl_only(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'shader_rebuild'))
        try:
            import rebuild
        except ImportError:
            self.skipTest('UnityPy is not installed')
        plain = 'float _a;\ncbuffer UnityLighting : register(b2)\n{\n    float4 _Light : packoffset(c0.x);\n    float4 _Array[8] : packoffset(c7);\n};\nvoid vert() {}\n'
        kept = 'cbuffer Lights : register(b3)\n{\n    struct { float4 a; } x[2] : packoffset(c0);\n};\n'
        text = rebuild.plain_buffers(plain + kept)
        self.assertTrue(text.endswith(kept))
        body = text[len(rebuild.PLAIN_BUFFERS):]
        direct3d = re.sub(r'BUFFER\((\w+), (\w+)\)', r'cbuffer \1 : register(\2)\n{', re.sub(r' AT\(([\w.]+)\)', r' : packoffset(\1)', body)).replace('END_{', '{').replace('END_BUFFER', '};')
        self.assertEqual(direct3d, plain + kept)
        self.assertEqual(rebuild.plain_buffers(kept), kept)


class ThreeWay(unittest.TestCase):
    def test_lines(self):
        m = lambda *v: tuple((''.join(got), n) for got, n in [three_way.merge_lines(*(x.splitlines(True) for x in v))])[0]
        base = 'a\nb\nc\nd\ne\n'
        self.assertEqual(m(base, 'a\nB\nc\nd\ne\n', 'a\nb\nc\nd\nE\n'), ('a\nB\nc\nd\nE\n', 0))
        self.assertEqual(m(base, 'a\nB\nc\nd\ne\n', 'a\nX\nc\nd\nE\n'), ('a\nB\nc\nd\nE\n', 1))        # yours stays, the rest is taken over
        rnd = random.Random(2)
        for _ in range(300):
            b, o = ([str(rnd.randint(0, 9)) for _ in range(rnd.randint(0, 12))] for _ in range(2))
            self.assertEqual((three_way.merge_lines(b, b, o), three_way.merge_lines(b, o, b), three_way.merge_lines(b, o, o)), ((o, 0),) * 3)

    def test_lists_of_objects(self):
        text = lambda *n: '  m_Children:\n' + ''.join(f'  - {{fileID: {x}}}\n' for x in n) if n else '  m_Children: []\n'
        self.assertEqual(three_way.merge_items('m_Children', text(1, 2), text(1, 9), text(3, 1, 2)), text(3, 1, 9))
        self.assertEqual(three_way.merge_items('m_Children', text(), text(9), text(3)), text(3, 9))
        self.assertEqual(three_way.merge_items('m_Children', text(1), text(), text(1)), text())

    def run_merge(self, base, theirs, ours):
        with tempfile.TemporaryDirectory() as d:
            for where, files in (('base', base), ('theirs', theirs), ('project', {**base, **ours})):
                for rel, text in files.items():
                    if text is not None:
                        p = Path(d, where, 'Assets', rel)
                        p.parent.mkdir(parents=True, exist_ok=True)
                        p.write_text(text)
                        Path(f'{p}.meta').write_text(f'fileFormatVersion: 2\nguid: {project_files.guid_for(rel)}\n')
                (Path(d, where, 'Assets')).mkdir(parents=True, exist_ok=True)
            m = three_way.ThreeWay(Path(d, 'base'), Path(d, 'theirs'), Path(d, 'project'), Path(d), lambda s: None)
            ready = m.run()
            m.apply(Path(d, 'backup'))
            at = Path(d, 'project', 'Assets')
            return ready, {p.relative_to(at).as_posix(): p.read_text() for p in at.rglob('*') if p.is_file() and p.suffix != '.meta'}, m

    def test_a_scene_both_changed(self):
        mine = '--- !u!114 &90\nMonoBehaviour:\n  m_GameObject: {fileID: 3}\n  target: {fileID: 6}\n'
        base = {'S.unity': scene([('Hull', 3, 0, 0), ('Gun', 5, 3, 1), ('Tree', 7, 0, 4)])}
        theirs = {'S.unity': scene([('Mast', 3, 5, 2), ('Hull', 5, 0, 0), ('Gun', 7, 5, 1), ('Tree', 9, 0, 6)])}        # one object more: every number moved
        ours = {'S.unity': scene([('Hull', 3, 0, 8), ('Gun', 5, 3, 1), ('Tree', 7, 0, 4)], mine)}
        ready, got, m = self.run_merge(base, theirs, ours)
        self.assertTrue(ready)
        self.assertEqual(got['S.unity'], scene([('Mast', 3, 5, 2), ('Hull', 5, 0, 8), ('Gun', 7, 5, 1), ('Tree', 9, 0, 6)], mine.replace('fileID: 6', 'fileID: 8').replace('fileID: 3', 'fileID: 5')))
        self.assertEqual(dict(m.notes), {})

    def test_your_own_files_follow_what_they_point_at(self):
        g = project_files.guid_for('Gun.prefab')
        own = HEADER + '--- !u!114 &1\nMonoBehaviour:\n  gun: {fileID: NUMBER, guid: ' + g + ', type: 3}\n'
        ready, got, _ = self.run_merge({'Gun.prefab': scene([('Gun', 3, 0, 0)]), 'Old.txt': 'x'}, {'Gun.prefab': scene([('Base', 3, 0, 0), ('Gun', 5, 0, 0)]), 'New.txt': 'y'}, {'Mine.asset': own.replace('NUMBER', '4')})
        self.assertTrue(ready)
        self.assertEqual((got['Mine.asset'], sorted(got)), (own.replace('NUMBER', '6'), ['Gun.prefab', 'Mine.asset', 'New.txt']))

    def test_what_you_changed_or_still_use_is_not_taken_away(self):
        g = project_files.guid_for('Used.mat')
        mat = HEADER + '--- !u!21 &2100000\nMaterial:\n  m_Name: Used\n'
        base = {'Used.mat': mat, 'Unused.mat': mat, 'Edited.txt': 'a\n', 'Gone.txt': 'b\n'}
        ready, got, m = self.run_merge(base, {'Gone.txt': 'b\n'}, {'Mine.asset': HEADER + '--- !u!114 &1\nMonoBehaviour:\n  m: {fileID: 2100000, guid: %s, type: 2}\n' % g, 'Edited.txt': 'mine\n', 'Gone.txt': None})
        self.assertTrue(ready)
        self.assertEqual((sorted(got), got['Edited.txt']), (['Edited.txt', 'Mine.asset', 'Used.mat'], 'mine\n'))
        self.assertIn('deleted by you: left out', m.notes)


    def test_programs_of_a_shader_both_changed(self):
        text = lambda *names, v=0, at='Glow': f'Shader "Glow"\n{{\n#define PROGRAMS_VERSION {v}\n  one\n  two\n' + ''.join(f'#include "{at}_programs~/{n}.hlsl"\n  next\n' for n in names) + '}\n'
        folder = lambda at='Glow', **p: {f'{at}_programs~/{n}.hlsl': t for n, t in p.items()}
        base = {'Glow.shader': text('a', 'b', 'c'), **folder(a='1', b='2', c='3')}
        theirs = {'Glow.shader': text('a', 'd', 'e'), **folder(a='1', d='4', e='5')}
        ready, got, m = self.run_merge(base, theirs, {'Glow.shader': text('a', 'b', 'c', v=7), **folder(a='mine')})
        self.assertEqual((ready, got), (True, {'Glow.shader': text('a', 'd', 'e', v=7), **folder(a='mine', d='4', e='5')}))
        # you chose another program where they did too: yours stays, and so does the program it needs
        ready, got, m = self.run_merge(base, theirs, {'Glow.shader': text('a', 'c', 'c')})
        self.assertEqual((ready, got['Glow_programs~/c.hlsl']), (True, '3'))
        self.assertTrue(all((Path(n).name in {Path(g).name for g in got}) for n in re.findall(r'include "([^"]+)', got['Glow.shader'])))

    def test_programs_follow_a_renamed_shader(self):
        text = lambda at, *names: 'Shader "Glow"\n{\n' + ''.join(f'#include "{at}_programs~/{n}.hlsl"\n  next\n' for n in names) + '}\n'
        base, theirs = ({'Glow.shader': text('Glow', *n), **{f'Glow_programs~/{x}.hlsl': x for x in n}} for n in ('ab', 'ac'))
        with tempfile.TemporaryDirectory() as d:
            for where, files in (('base', base), ('theirs', theirs), ('project', {k.replace('Glow', 'Sub/Shine'): v.replace('Glow_', 'Shine_') for k, v in base.items()})):
                for rel, t in files.items():
                    p = Path(d, where, 'Assets', rel)
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text(t)
                    if rel.endswith('.shader'):
                        Path(f'{p}.meta').write_text(f'guid: {"a" * 32}\n')
            m = three_way.ThreeWay(Path(d, 'base'), Path(d, 'theirs'), Path(d, 'project'), Path(d), lambda s: None)
            self.assertTrue(m.run())
            m.apply(Path(d, 'backup'))
            at = Path(d, 'project', 'Assets')
            got = {p.relative_to(at).as_posix(): p.read_text() for p in at.rglob('*') if p.is_file() and p.suffix != '.meta'}
        self.assertEqual(got, {'Sub/Shine.shader': text('Shine', 'a', 'c'), 'Sub/Shine_programs~/a.hlsl': 'a', 'Sub/Shine_programs~/c.hlsl': 'c'})


class NamesWithCombiningMarks(unittest.TestCase):
    def test_what_the_decompiler_escapes_is_given_back(self):
        import package_table, scripts
        cafe, hindi = 'Cafe\u0301', '\u0939\u093f\u0928\u094d\u0926\u0940'
        data = b'\0' + b'\0'.join(s.encode() for s in (cafe, '<nai\u0308ve>k__BackingField', f'Game.{hindi}', 'Plain_1', 'Caf\u00e9')) + b'\0'
        got = scripts.escaped_names(data)
        self.assertEqual(got, {'Cafe_0301': cafe, 'nai_0308ve': 'nai\u0308ve', '\u0939_093F\u0928_094D\u0926_0940': hindi})
        self.assertEqual(scripts.escaped_names(data + b'Cafe_0301\0').get('Cafe_0301'), None)        # that name is its own
        with tempfile.TemporaryDirectory() as d:
            space = Path(d) / '\u0939-\u0928-\u0926-'
            space.mkdir()
            (space / 'Cafe-.cs').write_text('', encoding='utf-8')
            scripts.file_names(Path(d), got)
            self.assertEqual([p.relative_to(d).as_posix() for p in sorted(Path(d).rglob('*.cs'))], [f'{hindi}/{cafe}.cs'])
        source = f'namespace {hindi}\n{{\n\tpublic class {cafe} : MonoBehaviour\n\t{{\n\t}}\n}}\n'
        self.assertEqual((package_table.SPACE.search(source)[1], package_table.TYPE.findall(source)), (hindi, [cafe]))



class LinuxGraphics(unittest.TestCase):
    ROW = '  - m_BuildTarget: iOSSupport\n    m_APIs: 10000000\n    m_Automatic: 1\n'
    OWN = '  - m_BuildTarget: LinuxStandaloneSupport\n    m_APIs: 11000000\n    m_Automatic: 0\n'

    def settings(self, apis):
        import game_settings
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'ProjectSettings/ProjectSettings.asset'
            p.parent.mkdir()
            p.write_text('%YAML 1.1\n  a: 1\n' + (f'  m_BuildTargetGraphicsAPIs:{apis}  m_BuildTargetVRSettings: []\n' if apis else ''), encoding='utf-8')
            return game_settings.vulkan_on_linux(d), p.read_text(encoding='utf-8')

    def test_vulkan_comes_first(self):
        for apis in (' []\n', '\n' + self.ROW):
            done, text = self.settings(apis)
            self.assertTrue(done)
            self.assertIn('LinuxStandaloneSupport\n    m_APIs: 1500000011000000\n    m_Automatic: 0\n  m_BuildTargetVRSettings', text)
        self.assertIn(self.ROW, text)

    def test_a_file_without_the_list(self):
        done, text = self.settings('')
        self.assertTrue(done)
        self.assertEqual(text, '%YAML 1.1\n  a: 1\n  m_BuildTargetGraphicsAPIs:\n' + self.OWN.replace('11000000', '1500000011000000'))

    def test_the_games_own_choice_stays(self):
        done, text = self.settings('\n' + self.OWN + self.ROW)
        self.assertFalse(done)
        self.assertIn('\n' + self.OWN + self.ROW, text)

class RendererSettings(unittest.TestCase):
    TEXT = '''%YAML 1.1
--- !u!114 &11400000
MonoBehaviour:
  m_Script: {fileID: 11500000, guid: de640fe3d0db1804a85f9fc8f5cadab6, type: 3}
  m_RendererFeatures: []
  postProcessData: {fileID: 11400000, guid: 5325ed43afafc2e245df6ea61ab6f4ce, type: 2}
  shaders:
    blitPS: {fileID: 4800000, guid: 5ebcff3bb8b30b49054209f69d8214aa, type: 3}
    tileDepthInfoPS: {fileID: 0}
  m_OpaqueLayerMask:
    m_Bits: 55
'''

    def test_the_shaders_are_those_of_the_package(self):
        import pipeline
        with tempfile.TemporaryDirectory() as d:
            for n, t in (('R.asset', self.TEXT), ('Other.asset', self.TEXT.replace('de640', 'aa640'))):
                Path(d, n).write_text(t, encoding='utf-8', newline='\n')
            self.assertEqual(pipeline.own_resources(d, ['R.asset', 'Other.asset', 'Gone.asset']), ['R.asset'])
            self.assertEqual(pipeline.own_resources(d, ['R.asset']), [])
            text = Path(d, 'R.asset').read_text(encoding='utf-8')
        self.assertIn('postProcessData: {fileID: 11400000, guid: 41439944d30ece34e96484bdb6645b55, type: 2}\n', text)
        self.assertIn('  shaders:\n    blitPS: {fileID: 4800000, guid: c17132b1f77d20942aa75f8429c0f8bc', text)
        self.assertNotIn('tileDepthInfoPS', text)
        self.assertTrue(text.endswith('type: 3}\n  m_OpaqueLayerMask:\n    m_Bits: 55\n'))
        other = self.TEXT[self.TEXT.index('--- '):].replace('de640', 'aa640').replace('blitPS', 'myShader')        # another object in the same file
        self.assertEqual(pipeline.renderer(self.TEXT + other), text + other)
        self.assertEqual(pipeline.renderer(self.TEXT.split('--- ')[0] + other + self.TEXT[self.TEXT.index('--- '):]), text.split('--- ')[0] + other + text[text.index('--- '):])

    def test_shaders_of_a_used_package_are_not_copied(self):
        import pipeline
        lit = '933532a4fcc9baf4fa0491de14d08ed7'
        def shader(name, *props):
            return {'m_ParsedForm': {'m_Name': name, 'm_PropInfo': {'m_Props': [{'m_Name': p} for p in props]}}}
        trees = {1: shader('Universal Render Pipeline/Lit', '_BaseMap', '_Cutoff'), 2: shader('Universal Render Pipeline/Unlit', '_BaseMap', '_Mine'), 3: shader('Mine/Toon', '_BaseMap')}
        for packages, left in ((['com.unity.render-pipelines.universal'], ['b', 'c']), (['com.unity.timeline'], ['a', 'b', 'c'])):
            sf = SimpleNamespace(objects={k: SimpleNamespace(read_typetree=lambda t=t: t, type=SimpleNamespace(name='Shader'), path_id=k) for k, t in trees.items()})
            files = {g: SimpleNamespace(rel=f'Assets/Shader/{g}.shader', kind='raw', guid=g, objects=[('x', n, 4800000)]) for n, g in enumerate('abc', 1)}
            r = SimpleNamespace(files=files, taken={f.rel.lower() for f in files.values()}, at={('x', n): (4800000, g, 3) for n, g in enumerate('abc', 1)}, stats=collections.Counter(), notes=collections.defaultdict(list),
                                b=SimpleNamespace(side=SimpleNamespace(env=SimpleNamespace(get_cab=lambda n: None), file=lambda n: sf)), code=SimpleNamespace(packages=dict.fromkeys(packages), table={}))
            pipeline.use_packages(r)
            self.assertEqual(sorted(r.files), left)
            self.assertEqual(r.at[('x', 1)][1], lit if len(left) == 2 else 'a')
            self.assertEqual(r.notes['shader differs from the one in its package, recovered copy used'], ['Universal Render Pipeline/Unlit'] if len(left) == 2 else [])

    def test_the_guid_the_old_class_had(self):
        import scripts
        code, p = object.__new__(scripts.Scripts), 'com.unity.render-pipelines.universal'
        for version, guid in (('10.6.0', 'de640fe3d0db1804a85f9fc8f5cadab6'), ('12.1.7', None), ('14.0.12', None)):
            code.packages = {p: version}
            self.assertEqual(code.former(p, 'ForwardRendererData'), guid)
            self.assertIsNone(code.former(p, 'PostProcessData'))


if __name__ == '__main__':
    unittest.main()
