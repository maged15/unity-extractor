"""Whole runs on small games made up on the spot, with the commands a user types. No Unity and no game is needed."""
import gc, json, re, struct, subprocess, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
SMOKE = HERE / 'packaging/smoke.py'
sys.path[:0] = [str(HERE), str(SMOKE.parent), str(HERE / 'tests')]
import project_files as pf  # noqa: E402

NOTHING = {'m_FileID': 0, 'm_PathID': 0}


def ref(i, file=0):
    return {'m_FileID': file, 'm_PathID': i}


def thing(i, name, x, *components, father=0, children=()):
    """A GameObject with number i and its Transform, number i + 1, at (x, 0, 0)."""
    return [(i, 1, {'m_Component': [{'component': ref(c)} for c in (i + 1, *components)], 'm_Name': name, 'm_IsActive': True}),
            (i + 1, 4, {'m_GameObject': ref(i), 'm_LocalRotation': {'x': 0.0, 'y': 0.0, 'z': 0.0, 'w': 1.0}, 'm_LocalPosition': {'x': x, 'y': 0.0, 'z': 0.0},
                        'm_LocalScale': {'x': 1.0, 'y': 1.0, 'z': 1.0}, 'm_Father': ref(father), 'm_Children': [ref(c) for c in children]})]


def mesh(i, name, *parts):
    """A Mesh with a part for each list of four corners."""
    corners = [c for part in parts for c in part]
    numbers = [4 * n + k for n in range(len(parts)) for k in (0, 1, 2, 0, 2, 3, 0, 3, 1, 1, 3, 2)]
    return (i, 43, {'m_Name': name, 'm_IsReadable': True, 'm_IndexBuffer': struct.pack(f'<{len(numbers)}H', *numbers),
                    'm_SubMeshes': [{'firstByte': 24 * n, 'indexCount': 12, 'firstVertex': 4 * n, 'vertexCount': 4} for n in range(len(parts))],
                    'm_VertexData': {'m_VertexCount': len(corners), 'm_Channels': [{'dimension': 3 if k == 0 else 0} for k in range(14)], 'm_DataSize': b''.join(struct.pack('<3f', *c) for c in corners)}})


def corners(size, x=0.0):
    return [(x, 0.0, 0.0), (x + size, 0.0, 0.0), (x, size, 0.0), (x, 0.0, 1.0)]


def scene(name, x, *more):
    """The objects of a scene with one GameObject at (x, 0, 0)."""
    return [(3, 104, {}), *thing(1, name, x), *more]


@unittest.skipUnless(SMOKE.is_file(), 'the packaging folder is not in the downloads')
class Games(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve()

    def game(self, name, scenes, assets=()):
        """scenes: {project path: objects}, assets: objects of sharedassets0.assets"""
        import smoke
        data = self.root / name / 'Probe_Data'
        smoke.small_game(data.parent)
        smoke.serialized(data / 'globalgamemanagers', [(1, 141, {'scenes': list(scenes), 'm_Version': smoke.UNITY}), (2, 78, {}), (3, 129, {'companyName': 'Nobody', 'productName': 'Probe'})])
        for i, objects in enumerate(scenes.values()):
            smoke.serialized(data / f'level{i}', objects)
        if assets:
            smoke.serialized(data / 'sharedassets0.assets', assets)
        return data

    def run_tool(self, *args):
        return subprocess.run([sys.executable, str(HERE / 'unity_extractor.py'), *map(str, args)], capture_output=True, encoding='utf-8', errors='replace', timeout=300)

    def good(self, *args):
        r = self.run_tool(*args)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
        return r

    def problems(self, project):
        return json.loads((project / 'recovery-report.json').read_text(encoding='utf-8'))['problems']

    def test_no_recorded_path_or_name_leads_out_of_the_project(self):
        data = self.game('game', {'Assets/../../outside/Main.unity': scene('One', 1.5), 'Packages/a/Main.unity': scene('Two', 2.5), 'Packages/b/Main.unity': scene('Three', 3.5)},
                         [(1, 21, {'m_Name': 'aux'}), (2, 21, {'m_Name': 'Auxiliary'}), (3, 49, {'m_Name': 'con', 'm_Script': 'x'})])
        (data / 'StreamingAssets/sub').mkdir(parents=True)
        (data / 'StreamingAssets/sub/list.txt').write_text('shipped', encoding='utf-8')
        out = self.root / 'below/project'
        self.good('recover', data.parent, out, '--jobs', '1')
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ['below', 'game'])
        self.assertEqual([p.name for p in out.parent.iterdir()], ['project'])
        got = {p.relative_to(out).as_posix(): p for p in out.rglob('*') if p.suffix in ('.unity', '.mat', '.txt') and p.parts[-2] != 'ProjectSettings'}
        self.assertEqual(sorted(got), ['Assets/Material/Auxiliary.mat', 'Assets/Material/aux_.mat', 'Assets/Scenes/1/Main.unity', 'Assets/Scenes/Main.unity', 'Assets/StreamingAssets/sub/list.txt',
                                       'Assets/TextAsset/con_.txt', 'Assets/TextAsset/note.txt', 'Assets/outside/Main.unity'])
        for rel, name in (('Assets/outside/Main.unity', 'One'), ('Assets/Scenes/Main.unity', 'Two'), ('Assets/Scenes/1/Main.unity', 'Three')):      # none of them over another
            self.assertIn(f'm_Name: {name}\n', got[rel].read_text(encoding='utf-8'))
        self.assertIn(pf.guid_for('Assets/StreamingAssets/sub'), (out / 'Assets/StreamingAssets/sub.meta').read_text(encoding='utf-8'))           # the same on Windows
        self.assertIn(pf.guid_for('Assets/StreamingAssets/sub/list.txt'), (out / 'Assets/StreamingAssets/sub/list.txt.meta').read_text(encoding='utf-8'))

    def test_a_run_that_was_stopped_can_be_started_again(self):
        import test_more
        data, out = self.game('game', {'Assets/Main.unity': scene('One', 1.5)}), self.root / 'project'
        packed = {p.name: p.read_bytes() for p in data.iterdir() if p.is_file()}
        for n in packed:
            (data / n).unlink()
        (data / 'data.unity3d').write_bytes(test_more.unity_fs(packed))
        r = self.run_tool('recover', data.parent, out, '--jobs', '1', '--scenes', '7')
        self.assertIn('this game has scenes 0 to 0; --scenes asks for 7', r.stderr)
        (out / '.unity-extractor/unpacked/Probe_Data').mkdir(parents=True)                  # what a run leaves that is not only refused but ended
        (out / '.unity-extractor/unpacked/Probe_Data/level9').write_bytes(b'half')
        self.good('recover', data.parent, out, '--jobs', '1')
        self.assertTrue((out / 'Assets/Main.unity').is_file())
        self.assertFalse((out / '.unity-extractor/unpacked').exists())
        r = self.run_tool('recover', data.parent, out, '--jobs', '1')
        self.assertIn('is not empty', r.stderr)

    def test_mistakes_in_the_options_are_named(self):
        data = self.game('game', {'Assets/Main.unity': scene('One', 1.5)})
        wrong, away, taken = (self.root / n for n in ('wrong.json', 'away.json', 'taken'))
        wrong.write_text('{"level0/1": ', encoding='utf-8')
        away.write_text(json.dumps({'level0/1': 'Assets/../../x.mat'}), encoding='utf-8')
        taken.write_text('a file', encoding='utf-8')
        for out, more, text in ((self.root / 'out', ('--paths', self.root / 'none.json'), 'none.json cannot be read'), (self.root / 'out', ('--paths', wrong), 'wrong.json is not JSON'),
                                (self.root / 'out', ('--paths', away), '"Assets/../../x.mat" for level0/1 is not a path below Assets/'), (taken, (), 'taken is a file, not a folder')):
            r = self.run_tool('recover', data.parent, out, *more)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn(text, r.stderr)
            self.assertNotIn('Traceback', r.stderr)
        self.assertFalse((self.root / 'out').exists())

    def test_a_scene_range_written_backwards_is_refused(self):
        """`1-0` was read as no scene at all: the run said it was done and wrote a project without its scenes."""
        data = self.game('game', {'Assets/Main.unity': scene('One', 1.5)})
        out = self.root / 'out'
        r = self.run_tool('recover', data.parent, out, '--jobs', '1', '--scenes', '1-0')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('"1-0" is not a scene range', r.stderr)
        self.assertNotIn('Traceback', r.stderr)
        self.assertFalse(out.exists())

    def test_recorded_resources_paths_get_names_that_windows_can_write(self):
        """Windows takes con for a device and drops a dot or a space at the end of a name: a Resources path with one was written as recorded and could not be opened there."""
        import smoke
        data = self.game('game', {'Assets/Main.unity': scene('One', 1.5)})
        smoke.serialized(data / 'resources.assets', [(1, 21, {'m_Name': 'con'}), (2, 21, {'m_Name': 'dot'})])
        smoke.serialized(data / 'globalgamemanagers', [(1, 141, {'scenes': ['Assets/Main.unity'], 'm_Version': smoke.UNITY}), (2, 78, {}), (3, 129, {'companyName': 'Nobody', 'productName': 'Probe'}),
                                                       (4, 147, {'m_Container': [('units/con', ref(1, 1)), ('dir ./dot', ref(2, 1))]})], ['resources.assets'])
        out = self.root / 'out'
        self.good('recover', data.parent, out, '--jobs', '1')
        got = {p.relative_to(out).as_posix() for p in (out / 'Assets/Resources').rglob('*.mat')}
        self.assertEqual(got, {'Assets/Resources/units/con_.mat', 'Assets/Resources/dir/dot.mat'})

    def test_addressables_keep_their_path_guid_address_and_labels(self):
        import catalogs, smoke, test_more
        part = self.root / 'part'
        def packed(name, objects):
            smoke.serialized(part, objects)
            return test_more.unity_fs({name: part.read_bytes()})
        asset = lambda i: {'preloadIndex': 0, 'preloadSize': 0, 'asset': {'m_FileID': 0, 'm_PathID': i}}
        units = packed('CAB-units', [(1, 142, {'m_Name': 'units', 'm_AssetBundleName': 'units', 'm_Container': [('assets/units/steel.mat', asset(5))]}), (5, 21, {'m_Name': 'Steel'})])
        entry = ('Assets/Units/Steel.mat', catalogs.ASSET, 'units/steel', 'units')
        keys = {'units': [('{Path}/StandaloneWindows64/units_assets_all.bundle', catalogs.BUNDLE, 'units', None)], 'units/steel': [entry], 'ab' * 16: [entry], 'metal': [entry]}
        json_form, binary_form = catalogs.as_json(keys), catalogs.as_binary(keys)
        forms = {'json': {'catalog.json': json_form}, 'binary': {'catalog.bin': binary_form}, 'both': {'catalog.json': json_form, 'catalog.bin': binary_form},
                 'packed': {'catalog.bundle': packed('CAB-catalog', [(1, 142, {'m_Name': 'catalog', 'm_AssetBundleName': 'catalog'}), (2, 49, {'m_Name': 'catalog', 'm_Script': json_form.decode()})])},
                 'damaged': {'catalog.bin': binary_form[:90]}}
        for form, files in forms.items():
            with self.subTest(form):
                data, out = self.game(form, {'Assets/Main.unity': scene('One', 1.5)}), self.root / f'{form}-project'
                (data / 'StreamingAssets/aa/StandaloneWindows64').mkdir(parents=True)
                (data / 'StreamingAssets/aa/StandaloneWindows64/units_assets_all.bundle').write_bytes(units)
                for name, content in files.items():
                    (data / 'StreamingAssets/aa' / name).write_bytes(content)
                self.good('recover', data.parent, out, '--jobs', '1')
                notes = self.problems(out).get('addressables catalog not readable', [])
                if form == 'damaged':
                    self.assertEqual(len(notes), 1)
                    self.assertTrue(notes[0].startswith('catalog.bin: ') and 'addresses, labels and original GUIDs are lost' in notes[0], notes)
                    self.assertFalse((out / 'AddressableAssets.tsv').exists())
                    continue
                self.assertEqual(notes, [])
                self.assertIn('m_Name: Steel\n', (out / 'Assets/Units/Steel.mat').read_text(encoding='utf-8'))
                self.assertIn('guid: ' + 'ab' * 16, (out / 'Assets/Units/Steel.mat.meta').read_text(encoding='utf-8'))
                self.assertEqual((out / 'AddressableAssets.tsv').read_text(encoding='utf-8').splitlines()[1:], ['Assets/Units/Steel.mat\tunits/steel\tunits\tmetal\t' + 'ab' * 16])

    def test_a_project_of_another_tool_is_updated_in_place(self):
        """Changed and new assets, a changed scene and a new one; the writer of new scenes had fallen behind the one for whole games and always failed."""
        material = lambda i, name, queue: (i, 21, {'m_Name': name, 'm_CustomRenderQueue': queue})
        text = lambda words: (50, 49, {'m_Name': 'words', 'm_Script': words})
        old = self.game('old', {'Assets/Main.unity': scene('One', 1.5)}, [material(1, 'Stone', 2000), material(2, 'Wood', 2000), text('before')])
        new = self.game('new', {'Assets/Main.unity': scene('One', 4.25), 'Assets/Levels/Second.unity': scene('Two', 7.0, (10, 74, {'m_Name': 'Swing', 'm_SampleRate': 60.0}))},
                        [material(1, 'Stone', 2450), material(2, 'Wood', 2000), material(3, 'Iron: cast', 3000), material(4, 'Lead', 3000), text('after')])
        project, work, paths = self.root / 'project', self.root / 'work', self.root / 'paths.json'
        self.good('recover', old.parent, project, '--jobs', '1')
        (project / 'recovery-report.json').unlink()                                          # what tells a project of this tool from others
        (project / 'Assets/Material/Wood.mat').write_text((project / 'Assets/Material/Wood.mat').read_text(encoding='utf-8').replace('2000', '2222'), encoding='utf-8', newline='\n')
        paths.write_text(json.dumps({'sharedassets0.assets/4': 'Assets/Metals/Lead.mat'}), encoding='utf-8')      # the form that a recovery takes and writes
        r = self.run_tool('update', old.parent, new.parent, project, work, '--apply', self.root / 'backup', '--jobs', '0', '--paths', paths)
        logs = ''.join(p.read_text(encoding='utf-8', errors='replace')[-1500:] for p in sorted(work.glob('*.log')))
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:] + logs)
        read = lambda rel: (project / rel).read_text(encoding='utf-8')
        for rel, words in (('Assets/Material/Stone.mat', 'm_CustomRenderQueue: 2450'), ('Assets/Material/Wood.mat', 'm_CustomRenderQueue: 2222'), ('Assets/Material/Iron_ cast.mat', 'm_CustomRenderQueue: 3000'),
                           ('Assets/Metals/Lead.mat', 'm_CustomRenderQueue: 3000'), ('Assets/TextAsset/words.txt', 'after'), ('Assets/Main.unity', 'm_LocalPosition: {x: 4.25, y: 0, z: 0}'),
                           ('Assets/Levels/Second.unity', 'm_LocalPosition: {x: 7, y: 0, z: 0}'), ('Assets/Levels/Second.unity', 'm_Name: Swing'),
                           ('ProjectSettings/EditorBuildSettings.asset', 'Assets/Levels/Second.unity')):
            self.assertIn(words, read(rel), rel)
        self.assertIn('m_CustomRenderQueue: 2000', (self.root / 'backup/Assets/Material/Stone.mat').read_text(encoding='utf-8'))
        self.assertNotIn('not readable', logs)

    def test_new_assets_of_an_update_in_place_get_the_paths_the_game_records(self):
        """What code loads by its Resources path is found only below such a folder, and a file with Unity's own text cannot be called .png or .fbx."""
        import catalogs, smoke, test_more
        text = lambda i, name: (i, 49, {'m_Name': name, 'm_Script': f'{name} text'})
        material = lambda i, name, queue: (i, 21, {'m_Name': name, 'm_CustomRenderQueue': queue})
        light = lambda i, on, power: (i, 108, {'m_GameObject': ref(on), 'm_Intensity': power})
        image = (7, 28, {'m_Name': 'Icon', 'm_Width': 2, 'm_Height': 2, 'm_CompleteImageSize': 16, 'm_TextureFormat': 4, 'm_MipCount': 1, 'm_ImageCount': 1, 'm_TextureDimension': 2, 'image data': bytes(range(16))})

        def build(name, loaded, packed):
            """loaded: [(Resources path, objects)], packed: [(path in the bundle, objects)]"""
            data, part = self.game(name, {'Assets/Main.unity': scene('One', 1.5)}), self.root / 'part'
            smoke.serialized(data / 'resources.assets', [o for _, objects in loaded for o in objects])
            table = [(path, ref(objects[0][0], 1)) for path, objects in loaded]
            smoke.serialized(data / 'globalgamemanagers', [(1, 141, {'scenes': ['Assets/Main.unity'], 'm_Version': smoke.UNITY}), (2, 78, {}), (3, 129, {'companyName': 'Nobody', 'productName': 'Probe'}),
                                                           (4, 147, {'m_Container': table})], ['resources.assets'])
            smoke.serialized(part, [(1, 142, {'m_Name': 'units', 'm_AssetBundleName': 'units', 'm_Container': [(path.lower(), {'preloadIndex': 0, 'preloadSize': 0, 'asset': ref(objects[0][0])}) for path, objects in packed]}),
                                    *(o for _, objects in packed for o in objects)])
            keys = {'units': [('{Path}/units_assets_all.bundle', catalogs.BUNDLE, 'units', None)]}
            for path, objects in packed:
                keys[path] = keys[f'{objects[0][0]:032x}'] = [(path, catalogs.ASSET, path, 'units')]
            (data / 'StreamingAssets/aa').mkdir(parents=True)
            (data / 'StreamingAssets/aa/units_assets_all.bundle').write_bytes(test_more.unity_fs({'CAB-units': part.read_bytes()}))
            (data / 'StreamingAssets/aa/catalog.bin').write_bytes(catalogs.as_binary(keys))
            return data.parent
        old = build('old', [('units/tank', [*thing(1, 'Tank', 0.0, 9, children=[4]), light(9, 1, 1.0), *thing(3, 'Gun', 1.5, father=2)]), ('levels/level1', [text(20, 'Level1')])],
                    [('Assets/Units/Steel.mat', [material(5, 'Steel', 2000)])])
        new = build('new', [('units/tank', [*thing(1, 'Tank', 0.0, 9, children=[4, 6]), light(9, 1, 3.5), *thing(3, 'Gun', 2.75, father=2), *thing(5, 'Wheel', -1.0, father=2)]), ('levels/level1', [text(20, 'Level1')]),
                            ('units/truck', thing(11, 'Truck', 0.25)), ('levels/level2', [text(21, 'Level2')]), ('units/rust', [material(22, 'Rust', 2100)])],
                    [('Assets/Units/Steel.mat', [material(5, 'Steel', 2450)]), ('Assets/Units/Iron.mat', [material(6, 'Iron', 3100)]), ('Assets/UI/Icon.png', [image]),
                     ('Assets/Models/Hull.fbx', thing(8, 'Hull', 0.5)), ('Assets/Docs/Notes.md', [text(13, 'Notes')])])
        for home in ('', 'AssetBundles/units/'):                                             # some tools give every bundle a folder
            with self.subTest(home or 'as recorded'):
                project, work = self.root / f'project{len(home)}', self.root / f'work{len(home)}'
                self.good('recover', old, project, '--jobs', '1')
                (project / 'recovery-report.json').unlink()
                if home:
                    (project / 'Assets' / home).mkdir(parents=True)
                    (project / 'Assets/Units').rename(project / 'Assets' / home / 'Units')
                had = {p for p in project.rglob('*')}
                r = self.run_tool('update', old, new, project, work, '--apply', self.root / f'backup{len(home)}', '--jobs', '1')
                self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:] + ''.join(p.read_text(encoding='utf-8', errors='replace')[-1500:] for p in sorted(work.glob('*.log'))))
                guid = lambda rel: re.search('guid: (.*)', (project / f'Assets/{rel}.meta').read_text(encoding='utf-8'))[1]
                read = lambda rel: (project / 'Assets' / rel).read_text(encoding='utf-8')
                self.assertEqual({p.relative_to(project / 'Assets').as_posix() for p in project.rglob('*') if p not in had and p.is_file() and p.suffix != '.meta'},
                                 {'Resources/units/Truck.prefab', 'Resources/units/Rust.mat', 'Resources/levels/Level2.txt', *(home + x for x in ('Units/Iron.mat', 'UI/Icon.asset', 'Models/Hull.prefab', 'Docs/Notes.txt'))})
                self.assertEqual([guid(home + x) for x in ('Units/Iron.mat', 'UI/Icon.asset', 'Models/Hull.prefab', 'Docs/Notes.txt')], [f'{i:032x}' for i in (6, 7, 8, 13)])
                self.assertIn('m_CustomRenderQueue: 2450', read(home + 'Units/Steel.mat'))
                self.assertIn('PrefabImporter', read(home + 'Models/Hull.prefab.meta'))
                tank = read('Resources/units/Tank.prefab')
                for words in ('m_Intensity: 3.5', 'm_LocalPosition: {x: 2.75, y: 0, z: 0}', 'm_Name: Wheel'):
                    self.assertIn(words, tank)

    def test_an_update_in_place_leaves_objects_their_own_meshes(self):
        self.update_static('own')

    def test_an_update_in_place_leaves_objects_their_own_meshes_when_the_merged_one_is_in_the_scene(self):
        self.update_static('own', inside=True)

    def test_an_update_in_place_keeps_merged_meshes_merged(self):
        self.update_static('merged', '--no-separate')

    def update_static(self, form, *options, inside=False):
        """A build draws static objects as parts of one merged mesh. Its numbers mean nothing in a project whose objects have their own meshes again."""
        import smoke

        def build(name, scenes, shipped=()):
            """scenes: {path: [(object number, name, x, size)]}, the order being that in the merged mesh; shipped: other meshes"""
            data = self.game(name, {path: [] for path in scenes})
            for n, (path, things) in enumerate(scenes.items()):
                objects = [(900, 104, {})]
                for part, (i, title, x, _) in enumerate(things):
                    objects += [*thing(i, title, x, i + 2, i + 3), (i + 2, 33, {'m_GameObject': ref(i), 'm_Mesh': ref(800) if inside else ref(1, 1)}),
                                (i + 3, 23, {'m_GameObject': ref(i), 'm_Enabled': True, 'm_Materials': [ref(2, 1)], 'm_StaticBatchInfo': {'firstSubMesh': part, 'subMeshCount': 1}})]
                whole = mesh(800 if inside else 1, 'Combined Mesh (root: scene)', *(corners(size, x) for _, _, x, size in things))
                smoke.serialized(data / f'sharedassets{n}.assets', [(2, 21, {'m_Name': f'Stone{n}'}), *shipped] + [whole] * (not inside))
                smoke.serialized(data / f'level{n}', objects + [whole] * inside, [f'sharedassets{n}.assets'])
            return data.parent
        old = build('old', {'Assets/Main.unity': [(10, 'Rock', 1.0, 1.0), (20, 'Post', 5.0, 2.0), (30, 'Gate', 7.0, 5.0)]})
        new = build('new', {'Assets/Main.unity': [(40, 'Wall', 9.0, 3.0), (20, 'Post', 6.0, 2.0), (50, 'Boulder', 11.0, 1.0), (30, 'Gate', 7.0, 6.0), (60, 'Arch', 20.0, 7.0), (10, 'Rock', 1.0, 1.0)],
                            'Assets/Second.unity': [(10, 'Tower', 2.0, 8.0), (20, 'Fence', 4.0, 3.0)]}, [mesh(5, 'ArchShape', corners(7.0))])
        project, work = self.root / 'project', self.root / 'work'
        self.good('recover', old, project, '--jobs', '1', *options)
        (project / 'recovery-report.json').unlink()
        rock = project / 'Assets/Mesh/Separated/Rock.asset'
        was = rock.read_bytes() if form == 'own' else b''
        r = self.run_tool('update', old, new, project, work, '--apply', self.root / 'backup', '--jobs', '1')
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:] + ''.join(p.read_text(encoding='utf-8', errors='replace')[-1500:] for p in sorted(work.glob('*.log'))))
        files = {re.search('guid: (.*)', p.read_text(encoding='utf-8'))[1]: p.with_suffix('') for p in (project / 'Assets').rglob('*.meta')}

        def drawn(path):
            """{object: (its mesh file, first part, number of parts)}"""
            docs = {m[1]: m[0] for m in re.finditer(r'(?ms)^--- !u!\d+ &(\d+)\n.*?(?=^--- |\Z)', (project / path).read_text(encoding='utf-8'))}
            of = lambda d: re.search(r'm_GameObject: \{fileID: (\d+)\}', d)[1]
            names = {i: re.search('m_Name: (.*)', d)[1] for i, d in docs.items() if '\nGameObject:' in d}
            at = {of(d): files[re.search(r'm_Mesh: \{fileID: 4300000, guid: (\w+)', d)[1]] for d in docs.values() if '\nMeshFilter:' in d}
            return {names[of(d)]: (at[of(d)], *(int(re.search(f'{k}: (.*)', d)[1]) for k in ('firstSubMesh', 'subMeshCount'))) for d in docs.values() if '\nMeshRenderer:' in d}
        first, second = drawn('Assets/Main.unity'), drawn('Assets/Second.unity')
        self.assertEqual((sorted(first), sorted(second)), (['Arch', 'Boulder', 'Gate', 'Post', 'Rock', 'Wall'], ['Fence', 'Tower']))
        if form == 'merged':
            self.assertEqual({n: x[1:] for n, x in first.items()}, {'Wall': (0, 1), 'Post': (1, 1), 'Boulder': (2, 1), 'Gate': (3, 1), 'Arch': (4, 1), 'Rock': (5, 1)})
            self.assertEqual({n: x[1:] for n, x in second.items()}, {'Tower': (0, 1), 'Fence': (1, 1)})
            self.assertEqual([len({x[0] for x in d.values()}) for d in (first, second)], [1, 1])
            self.assertEqual(self.width(first['Rock'][0]), 26.0)                      # the whole scene, up to the end of the arch
            return
        self.assertEqual({x[1:] for x in (*first.values(), *second.values())}, {(0, 0)})
        self.assertEqual({n: self.width(x[0]) for n, x in (*first.items(), *second.items())}, {'Rock': 1.0, 'Boulder': 1.0, 'Post': 2.0, 'Wall': 3.0, 'Fence': 3.0, 'Gate': 6.0, 'Arch': 7.0, 'Tower': 8.0})
        self.assertEqual((first['Rock'][0], first['Boulder'][0], first['Arch'][0].name), (rock, rock, 'ArchShape.asset'))
        self.assertEqual(first['Wall'][0], second['Fence'][0])                        # the same shape, whatever its object is called
        self.assertEqual(rock.read_bytes(), was)
        self.assertEqual([p.name for p in (project / 'Assets').rglob('*') if p.is_file() and b'Combined Mesh' in p.name.encode() + p.read_bytes()], [])
        self.assertIn('m_LocalPosition: {x: 6, y: 0, z: 0}', (project / 'Assets/Main.unity').read_text(encoding='utf-8'))

    def width(self, file):
        """How far a mesh reaches along x."""
        t = file.read_text(encoding='utf-8')
        size, data = int(re.search('m_DataSize: (.*)', t)[1]), bytes.fromhex(re.search('_typelessdata: (.*)', t)[1])
        self.assertEqual(size, len(data))
        x = struct.unpack(f'<{size // 4}f', data)[::3]
        return max(x) - min(x)

    def test_a_scene_outside_the_project_is_refused(self):
        import update
        data = self.game('game', {'../../Main.unity': scene('One', 1.5)})
        self.addCleanup(gc.collect)                                                         # Windows deletes no file that is still mapped
        with self.assertRaisesRegex(SystemExit, 'leads out of the project'):
            update.scenes(data.parent)


if __name__ == '__main__':
    unittest.main()
