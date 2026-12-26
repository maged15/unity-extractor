import json, re, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / 'packaging'


@unittest.skipUnless(PACKAGING.is_dir(), 'a release download has no packaging folder')
class Release(unittest.TestCase):
    def test_same_packages_as_requirements(self):
        """The archive is made from packaging/requirements.lock, a source checkout from requirements.txt: the same versions, each a fixed one."""
        name = lambda line: re.split(r'[=<>\s]', line)[0].lower().replace('-', '_')
        locked = {name(l): l.split()[0].split('==')[1] for l in (PACKAGING / 'requirements.lock').read_text().splitlines() if '==' in l}
        for line in (l for l in (ROOT / 'requirements.txt').read_text().splitlines() if l and not l.startswith('#')):
            package, _, older = line.partition(';')
            self.assertRegex(package, r'^\w+==[\w.]+$')
            if name(line) == 'fmod_toolkit':                        # holds FMOD: a stand-in goes into the archive
                self.assertNotIn(name(line), locked)
            elif '<' not in older:                                  # the archive has a newer Python than the oldest that a checkout runs with
                self.assertEqual(package.split('==')[1], locked[name(line)], package)

    def test_same_decompiler_sources_as_docs(self):
        pins, page = json.loads((PACKAGING / 'pins.json').read_text()), (ROOT / 'docs/d3dasm.md').read_text(encoding='utf-8')
        for name in ('d3dasm', 'cfglib'):
            self.assertIn(pins[name]['commit'], page)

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
