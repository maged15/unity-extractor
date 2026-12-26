"""Workers that share no memory with the first process, as on Windows, write what one process alone writes; and one that ends is noticed."""
import json, os, signal, subprocess, sys, tempfile, types, unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
SMOKE = HERE / 'packaging/smoke.py'
sys.path[:0] = [str(HERE)]
import processes  # noqa: E402


def files(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob('*') if p.is_file() and p.name != 'recovery-report.json'}


@unittest.skipUnless(SMOKE.is_file(), 'the packaging folder is not in the downloads')
class Fresh(unittest.TestCase):
    def test_fresh_workers_write_the_same_project(self):
        sys.path[:0] = [str(HERE), str(SMOKE.parent)]
        import smoke
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            smoke.small_game(t / 'game')
            got = {}
            for name, jobs, kind in ('alone', '1', ''), ('fresh', '2', 'spawn'):
                r = subprocess.run([sys.executable, str(HERE / 'unity_extractor.py'), 'recover', str(t / 'game'), str(t / name), '--jobs', jobs],
                                   capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300, env={**os.environ, 'UNITY_EXTRACTOR_WORKERS': kind})
                self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
                got[name] = files(t / name)
            self.assertIn('Assets/Scenes/Main.unity', got['alone'])
            self.assertEqual(got['alone'].keys(), got['fresh'].keys())
            self.assertEqual([k for k in got['alone'] if got['alone'][k] != got['fresh'][k]], [])

    def test_an_asset_that_ends_its_process_costs_only_itself(self):
        """Without this the recovery waited for ever for what the ended process was to write. Fresh workers import the script below
        and so end as well; they are asked for where a small game is otherwise done by the first process alone."""
        sys.path[:0] = [str(HERE), str(SMOKE.parent)]
        import smoke
        run = """if 1:
            import os, signal, sys
            sys.path[:0] = [os.environ['UNITY_EXTRACTOR_HERE']]
            import recover
            plain = recover.Recover.write_file
            def write_file(self, f):
                if f.rel.endswith('/Text 3.txt'):
                    if os.name == 'nt':
                        os._exit(7)
                    os.kill(os.getpid(), signal.SIGKILL)        # as Linux does when the memory runs out
                return plain(self, f)
            recover.Recover.write_file = write_file
            if __name__ == '__main__':
                recover.main()
        """
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            smoke.small_game(t / 'game')
            smoke.serialized(t / 'game/Probe_Data/sharedassets0.assets', [(i, 49, {'m_Name': f'Text {i}', 'm_Script': f'number {i}'}) for i in range(1, 7)])
            (t / 'run.py').write_text(run, encoding='utf-8')
            for kind in ('', 'spawn') if processes.forks() else ('spawn',):
                with self.subTest(kind or 'fork'):
                    out = t / f'out-{kind}'
                    r = subprocess.run([sys.executable, str(t / 'run.py'), str(t / 'game'), str(out), '--jobs', '2'], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120,
                                       env={**os.environ, 'UNITY_EXTRACTOR_WORKERS': kind, 'UNITY_EXTRACTOR_HERE': str(HERE)})
                    self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
                    self.assertEqual(sorted(p.name for p in (out / 'Assets/TextAsset').glob('Text *.txt')), [f'Text {i}.txt' for i in (1, 2, 4, 5, 6)])
                    self.assertTrue((out / 'Assets/Scenes/Main.unity').is_file())
                    report = json.loads((out / 'recovery-report.json').read_text(encoding='utf-8'))
                    self.assertEqual(list(report['problems']), ['asset not written'])
                    (line,) = report['problems']['asset not written']
                    self.assertTrue(line.startswith('Assets/TextAsset/Text 3.txt: ' + ('its process ended with code 7' if os.name == 'nt' else 'the system ended its process')), line)


# ---- work for the processes of the tests: a fresh one imports it from here
def double(n):
    return 2 * n


def end_at(work):
    n, bad = work
    if n == bad:
        os._exit(7)
    return n


def end_once(work):
    n, bad, mark = work
    if n == bad and not Path(mark).exists():
        Path(mark).touch()
        os.kill(os.getpid(), signal.SIGKILL)
    return n


class Odd(Exception):
    def __init__(self, a, b):                           # pickle can write it, but not read it
        super().__init__(f'{a} and {b}')


def fail(n):
    raise (KeyError if n == 1 else Odd)(*('gone',) if n == 1 else ('this', 'that'))


def whose(n):
    return os.getpid()


class Crews(unittest.TestCase):
    """Processes that share this one's memory, and fresh ones."""
    def crews(self, jobs=3, **more):
        for method in ('fork', 'spawn') if processes.forks() else ('spawn',):
            with self.subTest(method):
                said = []
                crew = processes.Crew(method, jobs, log=said.append, **more)
                try:
                    yield crew, said
                finally:
                    crew.close()

    def test_everything_comes_back(self):
        for crew, said in self.crews():
            self.assertEqual(list(crew.run(double, range(20))), [2 * n for n in range(20)])
            self.assertEqual(sorted(crew.run(double, range(20), False)), [2 * n for n in range(20)])
            self.assertEqual((list(crew.run(double, [])), said, crew.jobs), ([], [], 3))

    def test_work_that_ends_its_process_is_named_and_the_rest_done(self):
        for crew, said in self.crews():
            got = list(crew.run(end_at, [(n, 5) for n in range(12)], lost=lambda item, why: (item, why)))
            self.assertEqual(got, [*range(5), ((5, 5), 'its process ended with code 7'), *range(6, 12)])
            self.assertEqual((len(said), crew.jobs), (1, 3))
            with self.assertRaisesRegex(processes.Lost, 'tried twice, and both times its process ended with code 7'):
                list(crew.run(end_at, [(n, 5) for n in range(12)]))
            self.assertEqual(list(crew.run(double, range(4))), [0, 2, 4, 6])        # and it can still be used

    @unittest.skipIf(os.name == 'nt', 'os.kill is another thing there')
    def test_fewer_processes_when_the_memory_ran_out(self):
        for crew, said in self.crews(4):
            with tempfile.TemporaryDirectory() as t:
                self.assertEqual(list(crew.run(end_once, [(n, 5, f'{t}/mark') for n in range(12)])), list(range(12)))
            self.assertEqual(crew.jobs, 2)
            self.assertEqual(said, ['a part of the work is done again at the end: the system ended its process, most likely because the memory ran out; 2 instead of 4 processes from now on'])

    def test_errors_arrive(self):
        for crew, _ in self.crews(2):
            with self.assertRaisesRegex(KeyError, 'gone') as e:
                list(crew.run(fail, [1]))
            self.assertIn('in fail', str(e.exception.__cause__))
            with self.assertRaisesRegex(RuntimeError, 'Odd this and that'):
                list(crew.run(fail, [2]))
            with self.assertRaisesRegex(RuntimeError, 'a result cannot be sent'):
                list(crew.run(eval, ['lambda: 0']))

    def test_a_worker_is_replaced_after_its_time(self):
        for crew, _ in self.crews(1, lifetime=3):
            seen = list(crew.run(whose, range(7)))
            self.assertEqual([seen.index(x) for x in seen], [0, 0, 0, 3, 3, 3, 6])
            self.assertNotIn(os.getpid(), seen)


def rebuilt(work):
    """In place of il2cpp/managed.write()."""
    i = work[0] if isinstance(work, tuple) else work
    if i == 1:
        os._exit(7)
    return f'Library{i}', {'recovered': 1, 'not recovered': 0, 'not in the build': []}, None, ()


@unittest.skipUnless(processes.forks(), 'fresh workers do not get the stand-ins')
class Il2Cpp(unittest.TestCase):
    def test_an_assembly_that_ends_its_process_costs_only_itself(self):
        sys.path[:0] = [str(HERE / 'il2cpp')]
        import managed
        thing = types.SimpleNamespace
        m = thing(version=31, types=[thing(methodCount=1)] * 4, methods=[], images=[thing(typeStart=i, typeCount=1, name=f'Library{i}.dll') for i in range(4)], string=str)
        program = thing(m=m, l=thing(arch='x64')), thing(machine=True, prepare=lambda: None), None
        with tempfile.TemporaryDirectory() as t, mock.patch.object(managed, 'opened', lambda *_: program), mock.patch.object(managed, 'write', rebuilt), \
                mock.patch.dict(os.environ, {'UNITY_EXTRACTOR_WORKERS': ''}):
            got, problems = managed.rebuild(None, None, Path(t), 2, lambda text: None)
        self.assertEqual((sorted(got), problems), (['Library0', 'Library2', 'Library3'], ['Library1: its process ended with code 7']))


class Memory(unittest.TestCase):
    def test_only_as_many_processes_as_fit(self):
        sys.path[:0] = [str(HERE)]
        import memory
        gb = 1 << 30
        self.assertEqual(memory.fitting(4, now=lambda: (20 * gb, 4 * gb)), (4, 4 * gb))
        self.assertEqual(memory.fitting(4, now=lambda: (12 * gb, 4 * gb)), (2, 4 * gb))
        self.assertEqual(memory.fitting(4, now=lambda: (3 * gb, 4 * gb))[0], 1)
        self.assertEqual(memory.fitting(4, 2, now=lambda: (12 * gb, 2 * gb))[0], 2)

    def test_this_system_says_what_is_free(self):
        import memory
        free, own = {'nt': memory.windows}.get(os.name, memory.mac if sys.platform == 'darwin' else memory.linux)()
        self.assertGreater(free, 50 << 20)
        self.assertGreater(own, 2 << 20)
        self.assertLess(own, 8 << 30)


if __name__ == '__main__':
    unittest.main()
