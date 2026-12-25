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


if __name__ == '__main__':
    unittest.main()
