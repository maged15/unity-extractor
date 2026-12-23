"""Checks for recovered assets: atlases, names that are taken, fonts and terrain light. Everything here is made up on the spot."""
import collections, struct, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import editor_forms as ef, game_settings, project_files as pf, recover, three_way  # noqa: E401,E402
from PIL import Image  # noqa: E402


class TakenNames(unittest.TestCase):
    def test_the_name_stays_and_a_folder_tells_two_files_apart(self):
        self.assertEqual(pf.numbered('Assets/Material/Paint.mat', 1), 'Assets/Material/1/Paint.mat')
        self.assertEqual(pf.numbered('Assets/Resources/units/Tank.prefab', 2), 'Assets/2/Resources/units/Tank.prefab')     # Resources.Load still finds units/Tank
        self.assertEqual(pf.numbered('Assets/Art/resources/x.asset', 1), 'Assets/Art/1/resources/x.asset')

    def test_the_old_name_of_a_numbered_file(self):
        for new, old in (('Assets/Material/1/Paint.mat', 'Assets/Material/Paint_1.mat'), ('Assets/2/Resources/u/T.prefab', 'Assets/Resources/u/T_2.prefab')):
            self.assertEqual(pf.older_name(new), old)
        for plain in ('Assets/Material/Paint.mat', 'Assets/Paint.mat', 'Assets/Resources/u/T.prefab'):
            self.assertIsNone(pf.older_name(plain), plain)

    def test_free_keeps_names_and_ignores_capitals(self):
        r = SimpleNamespace(folders={'assets': 'Assets', 'assets/resources': 'Assets/Resources'}, taken=set())
        r.spell = lambda rel: recover.Recover.spell(r, rel)
        got = [recover.Recover.free(r, x) for x in ('Assets/Material/Paint.mat', 'Assets/Material/paint.mat', 'Assets/Material/Paint.mat', 'Assets/Resources/a.asset', 'Assets/Resources/a.asset')]
        self.assertEqual(got, ['Assets/Material/Paint.mat', 'Assets/Material/1/paint.mat', 'Assets/Material/2/Paint.mat', 'Assets/Resources/a.asset', 'Assets/1/Resources/a.asset'])

    def test_a_project_with_the_old_names_still_pairs(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)

            def put(rel, text):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(text, encoding='utf-8')
            new, old = 'Assets/Material/1/Paint.mat', 'Assets/Material/Paint_1.mat'
            put(new, '%YAML 1.1\nm_Name: Paint\n')
            put(new + '.meta', pf.native(pf.guid_for(new), 2100000))
            put('Assets/Material/1.meta', pf.default(pf.guid_for('Assets/Material/1'), True))
            put('Assets/Prefab/a.prefab', '%%YAML 1.1\n  m: {fileID: 2100000, guid: %s, type: 2}\n' % pf.guid_for(new))
            put('Assets/Own/1/b.mat', '%YAML 1.1\n')                  # a numbered folder of the game's own: not in the project under another name
            put('Assets/Own/1/b.mat.meta', pf.native(pf.guid_for('Assets/Own/1/b.mat'), 2100000))
            put('AddressableAssets.tsv', f'path\taddress\n{new}\tpaint\t{pf.guid_for(new)}\n')
            self.assertEqual(three_way.older_layout(root, set()), 0)                                     # a project that already has the new names
            self.assertEqual(three_way.older_layout(root, {pf.guid_for(old).encode()}), 1)
            self.assertTrue((root / old).is_file() and (root / 'Assets/Own/1/b.mat').is_file())
            self.assertFalse((root / 'Assets/Material/1').exists() or (root / 'Assets/Material/1.meta').exists())
            self.assertIn(pf.guid_for(old), (root / (old + '.meta')).read_text(encoding='utf-8'))
            self.assertIn(pf.guid_for(old), (root / 'Assets/Prefab/a.prefab').read_text(encoding='utf-8'))
            self.assertEqual((root / 'AddressableAssets.tsv').read_text(encoding='utf-8'), f'path\taddress\n{old}\tpaint\t{pf.guid_for(old)}\n')


class FontsAndTerrain(unittest.TestCase):
    def test_a_font_keeps_its_fallbacks(self):
        ref = '{fileID: 12800000, guid: ' + 'a' * 32 + ', type: 3}'
        self.assertIn(f'  fallbackFontReferences:\n  - {ref}\n  customCharacters:', pf.font('b' * 32, {}, [ref]))
        self.assertIn('  fallbackFontReferences: []\n', pf.font('b' * 32, {}))

    def test_a_terrain_with_a_probe_hash_has_an_entry_without_lightmaps(self):
        hashed = {'m_LightmapIndex': 65535, 'm_ExplicitProbeSetHash': {'bytes[0]': 108, 'bytes[1]': 0}}
        self.assertTrue(game_settings.lit(hashed, 'Terrain', False))
        self.assertFalse(game_settings.lit({**hashed, 'm_ExplicitProbeSetHash': {'bytes[0]': 0}}, 'Terrain', True))
        self.assertFalse(game_settings.lit({'m_LightmapIndex': 0}, 'MeshRenderer', False))
        self.assertTrue(game_settings.lit({'m_LightmapIndex': 0}, 'MeshRenderer', True))


class Settings(unittest.TestCase):
    def test_shaders_a_build_adds_are_not_listed_twice(self):
        ref = lambda n, f=1: {'m_FileID': f, 'm_PathID': n}
        added = [ref(n) for n in game_settings.ADDED_BY_BUILDS]
        listed = [ref(7), ref(8, 2)] + added + [ref(17000)]
        builtin = lambda p: p['m_FileID'] == 1
        self.assertEqual(game_settings.own_shaders(listed, builtin), [ref(7), ref(8, 2), ref(17000)])
        part = [ref(7)] + added[:-1]
        self.assertEqual(game_settings.own_shaders(part, builtin), part)                                 # not the whole block: as shipped
        self.assertEqual(game_settings.own_shaders([ref(p['m_PathID'], 2) for p in added], builtin)[0], ref(19, 2))     # the game's own shaders with such numbers


if __name__ == '__main__':
    unittest.main()
