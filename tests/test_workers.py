"""Workers that share no memory with the first process, as on Windows, write what one process alone writes."""
import os, subprocess, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
SMOKE = HERE / 'packaging/smoke.py'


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
