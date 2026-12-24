"""Checks for recovered assets: atlases, names that are taken, fonts and terrain light. Everything here is made up on the spot."""
import collections, struct, sys, tempfile, unittest, zlib
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import animation_names, editor_forms as ef, game_settings, project_files as pf, recover, three_way  # noqa: E401,E402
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


def sprite(width, height, corners, ppu=1.0):
    """A sprite whose mesh is one quad: corners in pixels of its rectangle."""
    data = b''.join(struct.pack('<3f', (x - width / 2) / ppu, (y - height / 2) / ppu, 0) for x, y in corners)
    return {'m_Rect': {'x': 0.0, 'y': 0.0, 'width': width, 'height': height}, 'm_PixelsToUnits': ppu, 'm_Pivot': {'x': 0.5, 'y': 0.5},
            'm_RD': {'m_IndexBuffer': list(struct.pack('<6H', 0, 1, 2, 0, 2, 3)), 'm_VertexData': {'m_VertexCount': 4, 'm_DataSize': data, 'm_Channels': [{'stream': 0, 'offset': 0, 'format': 0, 'dimension': 3}]}}}


def entry(x, y, w, h, ox=0.0, oy=0.0, turn=0, page=1, tight=False):
    return {'texture': {'m_PathID': page}, 'alphaTexture': {'m_PathID': 0}, 'textureRect': {'x': x, 'y': y, 'width': w, 'height': h}, 'textureRectOffset': {'x': ox, 'y': oy},
            'settingsRaw': 1 | (0 if tight else 2) | turn << 2, 'downscaleMultiplier': 1.0}


class Atlases(unittest.TestCase):
    def cut(self, turn):
        """A 4x3 sprite of which the pixels x 1..3 were kept, on a page where a neighbour lies inside its rectangle."""
        ink = lambda x, y: (10 * x, 10 * y, 7, 255)
        page = Image.new('RGBA', (12, 8), (0, 0, 0, 0))
        mirrored, upside = ef.FLIPS[turn]
        for y in range(3):
            for x in range(1, 4):                                       # where the sprite's rectangle starts on the page: (5, 2), bottom up
                page.putpixel((5 + (3 - x if mirrored else x), 8 - 1 - (2 + (2 - y if upside else y))), ink(x, y))
        data = entry(5 + (0 if mirrored else 1), 2.0, 3.0, 3.0, 1.0, 0.0, turn)
        pixels, w, h = ef.cut_out(page, sprite(4.0, 3.0, ((1, 0), (4, 0), (4, 3), (1, 3))), data)
        self.assertEqual((w, h), (4, 3))
        for y in range(3):
            for x in range(1, 4):                                       # bottom row first, as Texture2D keeps it
                self.assertEqual(tuple(pixels[4 * (y * 4 + x):][:4]), ink(x, y), (turn, x, y))

    def test_a_sprite_is_cut_out_of_its_page_however_it_was_turned(self):
        for turn in ef.FLIPS:
            self.cut(turn)

    def test_neighbours_outside_the_shape_are_left_out(self):
        page = Image.new('RGBA', (8, 8), (1, 2, 3, 255))
        pixels, w, h = ef.cut_out(page, sprite(8.0, 8.0, ((0, 0), (3, 0), (3, 3), (0, 3))), entry(0.0, 0.0, 8.0, 8.0))
        self.assertEqual(pixels[4 * (7 * 8 + 7) + 3], 0)
        self.assertEqual(pixels[3], 255)

    def test_a_pixel_is_the_sprites_when_its_middle_is_in_the_mesh(self):
        """One pixel beyond the slanted side would be a neighbour's: a mask widened 'to be safe' takes it along."""
        mask = ef.covered(6, 6, [[(0, 0), (6, 0), (0, 6)]])
        self.assertEqual([[mask.getpixel((x, y)) // 255 for x in range(6)] for y in range(6)], [[int(x + y <= 5) for x in range(6)] for y in range(6)])
        self.assertIsNone(ef.covered(4, 4, [[(0, 0), (2, 2), (4, 4)]]).getbbox())                           # no area, nothing drawn
        self.assertEqual(ef.covered(4, 4, [[(-3, -3), (9, -3), (-3, 9)]]).getpixel((3, 0)), 255)            # clipped to the sprite

    def test_a_neighbour_next_to_the_mesh_is_not_taken(self):
        page = Image.new('RGBA', (8, 8), (1, 2, 3, 255))
        pixels, w, h = ef.cut_out(page, sprite(8.0, 8.0, ((0, 0), (3, 0), (3, 3), (0, 3))), entry(0.0, 0.0, 8.0, 8.0))
        self.assertEqual([sum(pixels[4 * (y * 8 + x) + 3] == 255 for x in range(8)) for y in range(5)], [3, 3, 3, 0, 0])

    def test_secondary_textures_are_cut_from_their_own_pages(self):
        sf = SimpleNamespace(name='shared', objects={})
        obj = lambda kind, tree: SimpleNamespace(type=SimpleNamespace(name=kind), read_typetree=lambda: tree)
        second = lambda name, page: {'texture': {'m_PathID': page}, 'name': name}
        data = {**entry(0, 0, 4, 4), 'secondaryTextures': [second('_NormalMap', 3), second('_MaskTex', 4)]}
        own = [second('_NormalMap', 0), second('_MaskTex', 0)]
        sf.objects[10] = obj('Sprite', {'m_Name': 'lamp', 'm_RenderDataKey': (0, 0), 'm_RD': {'texture': {'m_PathID': 0}, 'secondaryTextures': own}})
        sf.objects[1] = obj('SpriteAtlas', {'m_PackedSprites': [{'m_PathID': 10}], 'm_RenderDataMap': [[(0, 0), data]]})
        for pid, width in ((2, 16), (3, 16), (4, 8)):                  # the page, a page like it, and one of another size
            sf.objects[pid] = obj('Texture2D', {'m_Width': width, 'm_Height': 16})
        data['texture'] = {'m_PathID': 2}
        target = lambda f, p: (f.name, f, p['m_PathID']) if p['m_PathID'] else None
        side = SimpleNamespace(env=SimpleNamespace(get_cab=lambda name: sf))
        files = {str(n): SimpleNamespace(objects=[('shared', n)]) for n in (2, 3, 4)}
        r = SimpleNamespace(shared=[sf], at={('shared', n): (None, str(n)) for n in (1, 2, 3, 4, 10)}, same={}, files=files,
                            b=SimpleNamespace(target=target, side=side), free=lambda rel: rel, notes=collections.defaultdict(list))
        ef.plan_cutouts(r, lambda rel, guid, kind, main, source: SimpleNamespace(rel=rel, objects=[]))
        k = ('shared', 10)
        self.assertEqual(list(r.secondary[k]), ['_NormalMap'])
        made = r.files[r.secondary[k]['_NormalMap']]
        self.assertEqual((made.rel, made.recipe[3]['texture'], made.recipe[3]['name']), ('Assets/Texture2D/lamp_NormalMap.asset', {'m_PathID': 3}, 'lamp_NormalMap'))
        self.assertIn('lamp _MaskTex', r.notes['sprite secondary texture not recovered'][0])
        self.assertNotIn('3', r.files)                                  # a page that was cut from goes, one that was not stays
        self.assertIn('4', r.files)
        rd = ef.with_cutouts(r, k, sf.objects[10].read_typetree())['m_RD']
        self.assertIn(r.secondary[k]['_NormalMap'], rd['secondaryTextures'][0]['texture']['raw'])
        self.assertEqual(rd['secondaryTextures'][1], second('_MaskTex', 0))
        self.assertIn(r.cutouts[k], rd['texture']['raw'])

    def test_what_is_not_understood_is_said_and_not_guessed(self):
        page = Image.new('RGBA', (8, 8))
        for data, why in ((entry(0, 0, 4, 4, turn=4), '90 degrees'), ({**entry(0, 0, 4, 4), 'alphaTexture': {'m_PathID': 9}}, 'does not fit'), ({**entry(0, 0, 4, 4), 'downscaleMultiplier': .5}, 'scaled down')):
            with self.assertRaisesRegex(ValueError, why):
                ef.cut_out(page, sprite(4.0, 4.0, ((0, 0), (4, 0), (4, 4), (0, 4))), data)

    def test_alpha_in_a_second_texture_is_taken_from_its_red_channel(self):
        page = Image.new('RGB', (8, 8), (1, 2, 3))
        alpha = Image.new('RGB', (8, 8), (0, 90, 90))
        alpha.putpixel((1, 7), (200, 0, 0))                             # the pixel at (1, 0), counted from the bottom
        data = {**entry(0, 0, 4, 4), 'alphaTexture': {'m_PathID': 9}}
        pixels, w, h = ef.cut_out(page, sprite(4.0, 4.0, ((0, 0), (4, 0), (4, 4), (0, 4))), data, alpha)
        self.assertEqual(tuple(pixels[4:8]), (1, 2, 3, 200))
        self.assertEqual(tuple(pixels[:4]), (1, 2, 3, 0))
        with self.assertRaisesRegex(ValueError, 'does not fit'):
            ef.cut_out(page, sprite(4.0, 4.0, ((0, 0), (4, 0), (4, 4), (0, 4))), data, alpha.resize((4, 4)))

    def test_a_sprite_that_cannot_be_cut_out_gets_no_texture_file(self):
        """A reference to a file that is never written would be worse than the empty one the build has."""
        sf = SimpleNamespace(name='shared', objects={})
        obj = lambda kind, tree: SimpleNamespace(type=SimpleNamespace(name=kind), read_typetree=lambda: tree)
        data = {0: entry(0, 0, 4, 4), 1: entry(8, 0, 4, 4, turn=4, page=2)}
        for k in data:
            sf.objects[10 + k] = obj('Sprite', {'m_Name': f's{k}', 'm_RenderDataKey': (k, 0), 'm_RD': {'texture': {'m_PathID': 0}}})
        sf.objects[1] = obj('SpriteAtlas', {'m_PackedSprites': [{'m_PathID': 10}, {'m_PathID': 11}], 'm_RenderDataMap': [[(k, 0), v] for k, v in data.items()]})
        target = lambda f, p: (f.name, f, p['m_PathID']) if p['m_PathID'] else None
        side = SimpleNamespace(env=SimpleNamespace(get_cab=lambda name: sf))
        r = SimpleNamespace(shared=[sf], at={('shared', n): (None, str(n)) for n in (1, 2, 10, 11)}, same={}, files={'2': SimpleNamespace(objects=[('shared', 2)])},
                            b=SimpleNamespace(target=target, side=side), free=lambda rel: rel, notes=collections.defaultdict(list))
        ef.plan_cutouts(r, lambda rel, guid, kind, main, source: SimpleNamespace(rel=rel, objects=[]))
        self.assertEqual(list(r.cutouts), [('shared', 10)])
        self.assertIn('90 degrees', r.notes['sprite texture not recovered'][0])
        self.assertIn(('shared', 2), r.at)                                                               # its page stays

    def test_padding_is_the_smallest_gap_between_sprites(self):
        self.assertEqual(ef.padding([(1, 0, 0, 10, 10), (1, 14.2, 0, 10, 10), (1, 40, 0, 2, 2)]), 4)
        self.assertEqual(ef.padding([(1, 0, 0, 10, 10), (1, 12, 0, 10, 10)]), 2)
        self.assertEqual(ef.padding([(1, 0, 0, 10, 10), (1, 5, 5, 10, 10), (2, 11, 0, 1, 1)]), 4)     # overlapping and another page: nothing to learn

    def test_the_editor_form_lists_the_sprites_and_takes_the_settings_shown(self):
        tree = {'m_Name': 'Icons', 'm_PackedSprites': ['a', 'b'], 'm_RenderDataMap': [[0, entry(0, 0, 10, 10, turn=1, tight=True)], [1, entry(14, 0, 10, 10)]]}
        page = {'m_Width': 4096, 'm_Height': 1024, 'm_TextureFormat': 29, 'm_MipCount': 1, 'm_IsReadable': False, 'm_ColorSpace': 1, 'm_TextureSettings': {'m_FilterMode': 0, 'm_Aniso': 2}}
        got = ef.atlas_editor(tree, {1: page}, ['x', 'y'])
        e = got['m_EditorData']
        self.assertEqual((e['packables'], e['packingSettings']['padding'], e['packingSettings']['enableRotation'], e['packingSettings']['enableTightPacking']), (['x', 'y'], 4, True, True))
        self.assertEqual((e['textureSettings']['filterMode'], e['textureSettings']['crunchedCompression'], e['textureSettings']['maxTextureSize']), (0, True, 4096))
        self.assertEqual([(p['m_BuildTarget'], p['m_TextureFormat']) for p in e['platformSettings']], [('DefaultTexturePlatform', -1), ('Standalone', 29)])
        self.assertEqual(got['m_RenderDataMap'], [])


class Splash(unittest.TestCase):
    def test_the_darkening_measured_in_builds(self):
        for peak, opacity, left in ((100, 1.0, 256), (128, 1.0, 256), (129, 1.0, 3), (200, 1.0, 93), (250, 1.0, 126), (255, 1.0, 128), (250, .75, 159), (220, .6000000238, 167), (100, .5, 256)):
            self.assertEqual(game_settings.darkening(peak, opacity), left, (peak, opacity))

    def test_the_picture_given_back_is_darkened_into_the_same_texture(self):
        for peak in (129, 150, 200, 238, 255):
            for opacity in (.5, .6000000238, .75, 1.0):
                k = game_settings.darkening(peak, opacity)
                image = Image.new('RGB', (peak + 1, 1))
                image.putdata([(v * k >> 8, v * k >> 9, 0) for v in range(peak + 1)])
                back, found = game_settings.splash_source(image, opacity)
                again = game_settings.darkening(max(high for _, high in back.getextrema()), opacity)
                self.assertEqual([tuple(x * again >> 8 for x in back.getpixel((v, 0))) for v in range(peak + 1)], [image.getpixel((v, 0)) for v in range(peak + 1)], (peak, opacity))
                self.assertGreaterEqual(found, peak - 1)

    def test_a_texture_no_bright_picture_gives_is_left_alone(self):
        image = Image.new('RGB', (2, 2), (200, 10, 10))
        self.assertEqual(game_settings.splash_source(image, 1.0), (image, None))

    def recovered(self, images, uvs):
        """The PlayerSettings fields and the files written for two backgrounds; images: what each side's texture shows."""
        pictures = {pid: SimpleNamespace(type=SimpleNamespace(name='Texture2D'), read=lambda image=image: SimpleNamespace(image=image)) for pid, image in images.items()}
        sf, written = SimpleNamespace(name='global', objects=pictures), {}
        r = SimpleNamespace(b=SimpleNamespace(target=lambda f, p: (sf.name, sf, p['m_PathID'])), at={}, files={}, same={}, free=lambda rel: rel,
                            notes=collections.defaultdict(list), w=SimpleNamespace(put=lambda rel, data, meta: written.setdefault(rel, meta)))
        tree = {'m_SplashScreenOverlayOpacity': 0}
        for side, pid, uv in zip(('Landscape', 'Portrait'), (min(images), max(images)), uvs):
            tree[f'm_SplashScreenBackground{side}'] = {'m_PathID': pid}
            tree[f'm_SplashScreenBackground{side}Uvs'] = dict(zip(('x', 'y', 'width', 'height'), uv))
        return game_settings.splash_backgrounds(r, None, tree), written

    def test_one_picture_on_both_sides_is_one_file(self):
        """Of two files that look the same, the build keeps one and leaves the other side without a background."""
        picture, other, whole = Image.new('RGB', (8, 4), (9, 9, 9)), Image.new('RGB', (8, 4), (7, 7, 7)), (0, 0, 1, 1)
        for images in ({1: picture}, {1: picture, 2: picture.copy()}):
            out, written = self.recovered(images, (whole, whole))
            self.assertEqual(list(written), ['Assets/Splash/Landscape.png'])
            self.assertEqual(out['splashScreenBackgroundSourceLandscape'], out['splashScreenBackgroundSourcePortrait'])
        out, written = self.recovered({1: picture}, ((0, 0, .5, 1), (.5, 0, .5, 1)))                       # two sprites of one sheet
        self.assertEqual(list(written), ['Assets/Splash/Landscape.png'])
        self.assertIn('spriteMode: 2', written['Assets/Splash/Landscape.png'])
        self.assertIn('fileID: 21300000,', out['splashScreenBackgroundSourceLandscape']['raw'])
        self.assertIn('fileID: 21300002,', out['splashScreenBackgroundSourcePortrait']['raw'])
        out, written = self.recovered({1: picture, 2: other}, (whole, whole))
        self.assertEqual(list(written), ['Assets/Splash/Landscape.png', 'Assets/Splash/Portrait.png'])

    def test_the_sprite_of_a_part_of_a_picture(self):
        meta, fid = pf.sprite_image('a' * 32)
        self.assertIn('spriteMode: 1', meta)
        self.assertNotIn('spriteSheet', meta)
        meta, (fid,) = pf.sprite_image('a' * 32, [(100, 40, 270, 440)])
        self.assertIn('spriteMode: 2', meta)
        self.assertIn('        x: 100\n        y: 40\n        width: 270\n        height: 440\n', meta)
        self.assertIn(f'213: {fid}', meta)


class PropertyNames(unittest.TestCase):
    def test_a_number_two_names_give_is_not_chosen(self):
        other = ef.PathNames().made_up(zlib.crc32(b'speed'), 'other_')
        got = animation_names.by_number(['speed', other, 'jump', 'speed', other])
        self.assertEqual(got[zlib.crc32(b'jump')], 'jump')
        self.assertEqual(got[zlib.crc32(b'speed')], tuple(sorted(('speed', other))))

    def test_one_name_is_written_and_otherwise_a_made_up_one_with_the_same_number(self):
        x = object.__new__(recover.Recover)
        x.names, x.words, x.strings = ef.PathNames(), {}, lambda: {'speed'}
        x.names.names[1] = 'Root/door'
        twin = x.names.made_up(zlib.crc32(b'jump'), 'other_')
        x.words = {1: 'jump', 2: twin}
        signed = lambda s: zlib.crc32(s.encode()) - (1 << 32 if zlib.crc32(s.encode()) >> 31 else 0)
        for name in ('speed', 'door'):
            self.assertEqual(x.property_name(signed(name)), (name, None))
        for name, why in (('jump', 'two names'), ('nowhere', 'no name')):
            got, said = x.property_name(signed(name))
            self.assertNotIn(got, ('jump', twin, 'nowhere'))
            self.assertEqual(zlib.crc32(got.encode()), zlib.crc32(name.encode()))
            self.assertIn(why, said)


class FontsAndTerrain(unittest.TestCase):
    def test_a_tree_at_the_far_edge_stays_below_it_and_one_without_a_kind_is_counted(self):
        tree = lambda x, z, index=0: {'position': {'x': x, 'y': 1.0, 'z': z}, 'index': index}
        data = {'m_Name': 't', 'm_DetailDatabase': {'m_TreePrototypes': [{}], 'm_TreeInstances': [tree(1.0, .5), tree(.5, 1.0), tree(.5, 1.5), tree(.5, .5, 1), tree(.5, .5, -1)]}}
        got, moved, lost = ef.terrain_trees(data)
        self.assertEqual((moved, lost), (2, 2))
        self.assertEqual([(t['position']['x'], t['position']['z']) for t in got['m_DetailDatabase']['m_TreeInstances'][:3]], [(1.0, .5), (.5, ef.LAST_BELOW_ONE), (.5, ef.LAST_BELOW_ONE)])
        self.assertLess(struct.unpack('<f', struct.pack('<f', ef.LAST_BELOW_ONE))[0], 1.0)
        self.assertEqual(data['m_DetailDatabase']['m_TreeInstances'][1]['position']['z'], 1.0)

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
