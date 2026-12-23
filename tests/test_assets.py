"""Checks for recovered assets: atlases, names that are taken, fonts and terrain light. Everything here is made up on the spot."""
import collections, struct, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import editor_forms as ef, game_settings, project_files as pf, recover, three_way  # noqa: E401,E402
from PIL import Image  # noqa: E402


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
