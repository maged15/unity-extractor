import json, re, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / 'packaging'


@unittest.skipUnless(PACKAGING.is_dir(), 'a release download has no packaging folder')
class Release(unittest.TestCase):
    def test_same_packages_as_requirements(self):
        """The archive is made from packaging/requirements.lock, a source checkout from requirements.txt."""
        name = lambda line: re.split(r'[=<>\s]', line)[0].lower().replace('-', '_')
        locked = {name(l): l for l in (PACKAGING / 'requirements.lock').read_text().splitlines() if '==' in l}
        for line in filter(None, (ROOT / 'requirements.txt').read_text().splitlines()):
            if name(line) == 'fmod_toolkit':                        # holds FMOD: a stand-in goes into the archive
                self.assertNotIn(name(line), locked)
                continue
            self.assertIn(name(line), locked)
            if '==' in line:
                self.assertEqual(locked[name(line)].split()[0], line.strip())

    def test_same_decompiler_sources_as_readme(self):
        pins, readme = json.loads((PACKAGING / 'pins.json').read_text()), (ROOT / 'README.md').read_text(encoding='utf-8')
        for name in ('d3dasm', 'cfglib'):
            self.assertIn(pins[name]['commit'], readme)

    def test_stand_in_for_fmod_imports(self):
        sys.path.append(str(PACKAGING / 'stubs'))
        try:
            import fmod_toolkit
            if 'stubs' in fmod_toolkit.__file__:
                with self.assertRaises(ModuleNotFoundError):
                    fmod_toolkit.raw_to_wav
        finally:
            sys.path.remove(str(PACKAGING / 'stubs'))


if __name__ == '__main__':
    unittest.main()
