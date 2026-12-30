"""Bringing a project up to a newer build, and exporting parts of one: nothing old is taken for new, nothing in use is lost,
and a project is either brought up to date or left as it was."""
import importlib.util, io, json, os, pickle, subprocess, sys, tarfile, tempfile, unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import changes, install_staged, package, three_way, update  # noqa: E401,E402


def put(root, rel, text):
    p = Path(root, rel)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding='utf-8', newline='\n')
    return p


def content(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in Path(root).rglob('*') if p.is_file()}


class Folder(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve()
        self.base, self.theirs, self.ours, self.work, self.backup = (self.root / n for n in ('base', 'theirs', 'ours', 'work', 'backup'))
        for p in (self.base, self.theirs, self.ours, self.work):
            p.mkdir()

    def asset(self, root, name, key, *refs):
        put(root, f'Assets/{name}.asset', '%YAML 1.1\n--- !u!114 &11400000\nMonoBehaviour:\n' + ''.join(f'  o{i}: {{fileID: 11400000, guid: {r * 32}, type: 2}}\n' for i, r in enumerate(refs)))
        put(root, f'Assets/{name}.asset.meta', f'guid: {key * 32}\n')

    def merge(self):
        return three_way.ThreeWay(self.base, self.theirs, self.ours, self.work, lambda _: None)


class Merge(Folder):
    def test_what_a_kept_file_needs_is_kept_too(self):
        for root in (self.base, self.ours):
            self.asset(root, 'A', 'a', 'b')
            self.asset(root, 'B', 'b', 'c')
            self.asset(root, 'C', 'c', 'a')                                 # round and round
            self.asset(root, 'Unused', 'd')
        self.asset(self.ours, 'Mine', 'e', 'a')
        m = self.merge()
        self.assertTrue(m.run())
        m.apply(self.backup)
        self.assertEqual(sorted(p.stem for p in (self.ours / 'Assets').glob('*.asset')), ['A', 'B', 'C', 'Mine'])
        self.assertTrue((self.backup / 'Assets/Unused.asset').exists())

    def test_what_a_merged_file_needs_is_kept(self):
        for root, more in ((self.base, ()), (self.ours, 'b'), (self.theirs, ())):
            self.asset(root, 'A', 'a', 'f', *more)
            self.asset(root, 'F', 'f')
        text = (self.theirs / 'Assets/A.asset').read_text()
        put(self.theirs, 'Assets/A.asset', text + '  added: 1\n')
        for root in (self.base, self.ours):
            self.asset(root, 'B', 'b')
        m = self.merge()
        self.assertTrue(m.run())
        m.apply(self.backup)
        self.assertTrue((self.ours / 'Assets/B.asset').exists())
        self.assertIn('added: 1', (self.ours / 'Assets/A.asset').read_text())

    def json(self, base, ours, theirs):
        got = self.merge_json(*(json.dumps(x).encode() for x in (base, ours, theirs)))
        return json.loads(got)

    def merge_json(self, *files):
        m = self.merge()
        m.t = {}
        self.notes = m.notes
        return m.merge_json('a.json', *files)

    def test_null_is_a_value_and_a_missing_key_is_none(self):
        self.assertEqual(self.json(dict(n=None, x=0, y=0), dict(n=None, x=1, y=0), dict(n=None, x=0, y=2)), dict(n=None, x=1, y=2))
        self.assertEqual(self.json(dict(n=None, x=0), dict(x=0), dict(n=None, x=2)), dict(x=2))                 # you took it out
        self.assertEqual(self.json(dict(n=1, x=0), dict(n=None, x=0), dict(n=1, x=2)), dict(n=None, x=2))       # you set it to nothing
        self.assertEqual(self.json(dict(n=1, x=0, y=0), dict(n=None, x=0, y=0), dict(x=0, y=1)), dict(n=None, y=1, x=0))
        self.assertEqual(self.notes['both changed, yours kept'], ['a.json: n'])

    def test_two_additions_at_one_place_of_code(self):
        def code(root, *lines):
            put(root, 'Assets/C.cs', ''.join(x + '\n' for x in lines))
        code(self.base, 'using System;', 'class C {', '}')
        code(self.ours, 'using System;', 'using Mine;', 'class C {', '  int count = 1;', '}')
        code(self.theirs, 'using System;', 'using Theirs;', 'class C {', '  int count = 2;', '}')
        m = self.merge()
        self.assertTrue(m.run())
        self.assertEqual((m.out / 'Assets/C.cs').read_text(), 'using System;\nusing Mine;\nusing Theirs;\nclass C {\n  int count = 1;\n}\n')
        self.assertEqual(m.notes['both changed, yours kept'], ['Assets/C.cs: 1 places'])
        self.assertTrue((m.clash / 'Assets/C.cs').exists())

    def test_a_failed_installation_leaves_the_project_as_it_was(self):
        for root in (self.base, self.ours):
            put(root, 'Assets/a.txt', 'old')
            put(root, 'Assets/gone.txt', 'gone')
        put(self.theirs, 'Assets/a.txt', 'new')
        put(self.theirs, 'Assets/New/b.txt', 'b')
        before, m = content(self.ours), self.merge()
        self.assertTrue(m.run())
        real, done = os.replace, []

        def fails(*a):
            done.append(a)
            if len(done) == 2:
                raise OSError('disk full')
            real(*a)
        with patch.object(changes.os, 'replace', fails), redirect_stdout(io.StringIO()), self.assertRaises(OSError):
            m.apply(self.backup)
        self.assertEqual(content(self.ours), before)
        self.assertFalse((self.ours / 'Assets/New').exists())

    def test_a_backup_folder_inside_the_project_is_refused(self):
        """Unity imports what is kept there, and every old .meta brings along the GUID that its file still has."""
        for root in (self.base, self.ours):
            put(root, 'Assets/a.txt', 'old')
        put(self.theirs, 'Assets/a.txt', 'new')
        before, m = content(self.ours), self.merge()
        self.assertTrue(m.run())
        with self.assertRaisesRegex(SystemExit, 'inside the project'):
            m.apply(self.ours / 'Assets/Backup')
        self.assertEqual(content(self.ours), before)


class Steps(Folder):
    def test_a_step_is_known_by_what_it_was_made_from(self):
        self.assertFalse(changes.Made(self.work).same('base', {'tool': 1}))
        self.assertTrue(changes.Made(self.work).same('base', {'tool': 1}))
        self.assertFalse(changes.Made(self.work).same('base', {'tool': 2}))
        self.assertFalse(changes.Made(self.work).same('theirs', {'tool': 2}))

    def test_another_build_in_the_same_place_is_seen(self):
        p = put(self.base, 'Data/level0', 'a' * 200000 + 'end')
        first, time = changes.fingerprint(self.base), p.stat().st_mtime_ns
        self.assertEqual(changes.fingerprint(self.base), first)
        p.write_text('a' * 200000 + 'END', newline='\n')
        os.utime(p, ns=(time, time))                                         # even with the old time
        self.assertNotEqual(changes.fingerprint(self.base), first)

    def test_only_what_was_compared_can_be_applied(self):
        changes.ready_for(self.work, self.base, self.theirs, self.ours)
        self.assertTrue(changes.is_ready(self.work, self.base, self.theirs, self.ours))
        self.assertFalse(changes.is_ready(self.work, self.base, self.base, self.ours))
        changes.not_yet(self.work)
        self.assertFalse(changes.is_ready(self.work, self.base, self.theirs, self.ours))

    def test_a_blocked_comparison_is_no_success(self):
        changes.ready_for(self.work, self.base, self.theirs, self.ours)
        a = SimpleNamespace(old=self.base, new=self.theirs, project=self.ours, apply=None, jobs=1, paths=None)
        with patch.object(update.subprocess, 'run', lambda *_, **k: SimpleNamespace(returncode=0)), patch.object(three_way, 'ThreeWay', lambda *_: SimpleNamespace(run=lambda: False)), \
                redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as e:
            update.three_ways(a, self.work, {})
        self.assertEqual(e.exception.code, update.NOT_READY)
        self.assertFalse(changes.is_ready(self.work, self.base, self.theirs, self.ours))

    @unittest.skipUnless((ROOT / 'packaging/smoke.py').is_file(), 'the downloads do not hold the packaging folder')
    def test_a_new_build_replaces_what_was_kept_of_another(self):
        spec = importlib.util.spec_from_file_location('smoke', ROOT / 'packaging/smoke.py')
        smoke = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(smoke)
        for folder, name in ((self.base, b'Probe object'), (self.theirs, b'Stale object'), (self.root / 'new', b'Fresh object')):
            smoke.small_game(folder)
            level = folder / 'Probe_Data/level0'
            level.write_bytes(level.read_bytes().replace(b'Probe object', name))
        run = lambda *a: subprocess.run([sys.executable, str(ROOT / 'unity_extractor.py'), *map(str, a)], capture_output=True, text=True, timeout=300)
        project, scene = self.root / 'project', 'Assets/Scenes/Main.unity'
        for args in (('recover', self.base, project), ('update', self.base, self.theirs, project, self.work)):
            r = run(*args)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Stale object', (self.work / 'staged' / scene).read_text())
        r = run('update', self.base, self.root / 'new', project, self.work, '--apply', self.backup)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Fresh object', (project / scene).read_text())
        self.assertIn('base: already recovered', r.stdout)                   # that one is still the same


class InPlace(Folder):
    SETTINGS = 'ProjectSettings/EditorBuildSettings.asset'

    def prepare(self, scenes='  m_Scenes: []\n', new=True):
        for f in ('project-index', 'merge'):
            (self.work / f'{f}.pkl').write_bytes(pickle.dumps({}))
        put(self.work, 'staged/Assets/Sub/Test.txt', 'updated')
        put(self.ours, 'Assets/Sub/Test.txt', 'original')
        put(self.ours, 'Assets/Sub/Test.txt.meta', 'guid: ' + 'b' * 32 + '\n')
        put(self.ours, self.SETTINGS, '%YAML 1.1\nEditorBuildSettings:\n' + scenes + '  m_configObjects: {}\n')
        if new:
            put(self.work, 'new-scenes.json', json.dumps([[0, 'Assets/Main.unity', 'c' * 32]]))
            put(self.work, 'staged/Assets/Main.unity', '%YAML 1.1\n--- !u!1 &1\nGameObject:\n  m_Name: Test\n')
            put(self.work, 'staged/Assets/Main.unity.meta', 'guid: ' + 'c' * 32 + '\n')

    def install(self, *more):
        with patch.object(sys, 'argv', ['install_staged.py', *map(str, (self.work / 'staged', self.ours, self.work, *more))]), redirect_stdout(io.StringIO()):
            install_staged.main()

    def test_it_works_where_the_disk_cannot_be_asked_for_everything(self):
        self.prepare()
        with patch.object(changes, 'os', SimpleNamespace(replace=os.replace, fsync=os.fsync)):          # as on Windows
            self.install('--apply', self.backup)
        self.assertEqual((self.ours / 'Assets/Sub/Test.txt').read_text(), 'updated')
        self.assertEqual((self.backup / 'Assets/Sub/Test.txt').read_text(), 'original')

    def test_the_first_scene_and_one_more(self):
        one, two = (f'  - enabled: 1\n    path: Assets/{n}.unity\n    guid: {g * 32}\n' for n, g in (('Old', 'd'), ('Main', 'c')))
        for scenes, want in (('  m_Scenes: []\n', two), ('  m_Scenes:\n', two), ('  m_Scenes:\n' + one, one + two), ('  m_Scenes:\n' + two, two)):
            with tempfile.TemporaryDirectory() as d:
                self.backup = Path(d)
                self.prepare(scenes)
                self.install('--apply', self.backup)
                self.assertEqual((self.ours / self.SETTINGS).read_text(), '%YAML 1.1\nEditorBuildSettings:\n  m_Scenes:\n' + want + '  m_configObjects: {}\n')

    def test_settings_that_make_no_sense_stop_it_before_anything_is_touched(self):
        self.prepare('')
        before = content(self.ours)
        with self.assertRaises(SystemExit):
            self.install('--apply', self.backup)
        self.assertEqual(content(self.ours), before)

    def test_a_broken_link_is_told_by_the_exit_code(self):
        self.prepare()
        self.install()
        put(self.work, 'staged/Assets/Main.unity', '%YAML 1.1\n--- !u!1 &1\nGameObject:\n  o: {fileID: 5}\n')
        with self.assertRaises(SystemExit) as e:
            self.install()
        self.assertEqual(e.exception.code, update.NOT_READY)

    def test_a_backup_folder_inside_the_project_is_refused(self):
        self.prepare()
        before = content(self.ours)
        with self.assertRaisesRegex(SystemExit, 'inside the project'):
            self.install('--apply', self.ours / 'Assets/Backup')
        self.assertEqual(content(self.ours), before)

    def test_every_file_is_read_back_even_when_a_texture_became_native(self):
        """A texture made native turned the read-back of every other file into a check of its size: a write that kept the size and lost the bytes went through."""
        self.prepare(new=False)
        old = 'a' * 32
        put(self.ours, 'Assets/Tex/T.png', 'png')
        put(self.ours, 'Assets/Tex/T.png.meta', f'guid: {old}\n')
        put(self.work, 'replaced-files.json', json.dumps([{'guid': old, 'old': 'Assets/Tex/T.png', 'new': 'Assets/Tex/T.asset'}]))
        put(self.work, 'staged/Assets/Tex/T.asset', '%YAML 1.1\n--- !u!28 &2800000\nTexture2D:\n  m_Name: T\n')
        put(self.work, 'staged/Assets/Tex/T.asset.meta', f'guid: {old}\n')
        put(self.work, 'staged/Assets/Mat/M.mat', '%YAML 1.1\n--- !u!21 &2100000\nMaterial:\n  m_Tex: {fileID: 2800000, guid: ' + old + ', type: 3}\n')
        put(self.work, 'staged/Assets/Mat/M.mat.meta', 'guid: ' + 'e' * 32 + '\n')
        real = changes.to_disk

        def corrupt(paths):                                             # what a write that kept its size and lost its bytes would leave
            (self.ours / 'Assets/Sub/Test.txt').write_text('UPDATED', encoding='utf-8', newline='\n')
            real(paths)
        with patch.object(changes, 'to_disk', corrupt), redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as e:
            self.install('--apply', self.backup)
        self.assertIn('read back differently', str(e.exception))
        self.assertEqual((self.ours / 'Assets/Sub/Test.txt').read_text(), 'original')


class Export(Folder):
    def test_an_export_that_fails_leaves_no_package(self):
        self.file('Assets/A.txt', 'text')
        with patch.object(tarfile.TarFile, 'addfile', side_effect=OSError('disk full')), self.assertRaisesRegex(OSError, 'disk full'):
            self.exported('Assets/A.txt')
        self.assertFalse((self.root / 'p.unitypackage').exists())
        self.assertEqual(self.exported('Assets/A.txt')[0], ['Assets/A.txt'])
        self.assertEqual([p.name for p in self.root.glob('p.unitypackage*')], ['p.unitypackage'])

    def exported(self, *assets):
        out = self.root / 'p.unitypackage'
        out.unlink(missing_ok=True)
        said = io.StringIO()
        with patch.object(sys, 'argv', ['package.py', str(self.ours), str(out), *assets]), redirect_stdout(said):
            package.main()
        with tarfile.open(out) as f:
            return sorted(f.extractfile(e).read().decode() for e in f if e.name.endswith('/pathname')), said.getvalue()

    def file(self, rel, text):
        put(self.ours, rel, text)
        put(self.ours, rel + '.meta', f'guid: {len(content(self.ours)):032x}\n')

    def test_scripts_bring_the_code_they_need(self):
        self.file('Assets/A/A.asmdef', json.dumps(dict(name='A', references=['B', 'Unity.Mathematics'], precompiledReferences=['Tool.dll'])))
        self.file('Assets/B/B.asmdef', json.dumps(dict(name='B')))
        self.file('Assets/A/A.cs', 'class A : B { void M() { 1.Twice(); } /* Never */ string s = "Never"; }')
        self.file('Assets/B/B.cs', 'public class B { public C c; }')
        self.file('Assets/B/C.cs', 'public struct C {}')
        self.file('Assets/B/More.cs', 'public static class More { public static int Twice(this int x) => 2 * x; }')
        self.file('Assets/B/Never.cs', 'public class Never {}')
        self.file('Assets/Plugins/Tool.dll', 'MZ')
        self.file('Assets/Other/Other.asmdef', json.dumps(dict(name='Other')))
        got, said = self.exported('Assets/A/A.cs')
        self.assertEqual(got, ['Assets/A/A.asmdef', 'Assets/A/A.cs', 'Assets/B/B.asmdef', 'Assets/B/B.cs', 'Assets/B/C.cs', 'Assets/B/More.cs', 'Assets/Plugins/Tool.dll'])
        self.assertIn('packages it needs: Unity.Mathematics', said)
        self.assertEqual(self.exported('Assets/A/A.cs', '--alone')[0], ['Assets/A/A.cs'])


if __name__ == '__main__':
    unittest.main()
