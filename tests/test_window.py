"""The parts of the window that can be checked without a screen."""
import base64, re, sys, unittest, zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import theme


def pixels(data):
    """The rows of a picture made by theme.draw, as (r, g, b)."""
    raw = base64.b64decode(data)
    w, h = (int.from_bytes(raw[i:i + 4], 'big') for i in (16, 20))
    at = raw.index(b'IDAT') + 4
    body = zlib.decompress(raw[at:at + int.from_bytes(raw[at - 8:at - 4], 'big')])
    return [[tuple(body[y * (3 * w + 1) + 1 + 3 * x:][:3]) for x in range(w)] for y in range(h)]


class Theme(unittest.TestCase):
    def test_round_box(self):
        for k in (1, 1.5, 2):
            p = pixels(theme.draw(22, 22, k, '#ffffff', [(theme.plate(0, 0, 22, 22, 9), '#204060')]))
            self.assertEqual((len(p), len(p[0])), (round(22 * k),) * 2)
            self.assertEqual(p[0][0], (255, 255, 255))                      # outside the corner
            self.assertEqual(p[len(p) // 2][len(p) // 2], (0x20, 0x40, 0x60))
            self.assertEqual(p, [r[::-1] for r in p[::-1]])                 # the same from every side

    def test_icons_stay_inside(self):
        for name, lines in theme.ICONS.items():
            p = pixels(theme.draw(20, 20, 1, '#ffffff', [(theme.pen(lines), '#000000')]))
            edge = p[0] + p[-1] + [r[0] for r in p] + [r[-1] for r in p]
            self.assertTrue(any(c != (255, 255, 255) for r in p for c in r), name)
            self.assertTrue(all(sum(c) > 380 for c in edge), name)

    def test_both_themes_name_the_same_colours(self):
        self.assertEqual(set(theme.LIGHT), set(theme.DARK))
        for t in (theme.LIGHT, theme.DARK):
            self.assertTrue(all(re.fullmatch('#[0-9a-f]{6}', c) for c in t.values()))

    def test_words_can_be_read(self):
        """Contrast of every word on what it stands on: 4.5 to 1, as WCAG asks for text."""
        def light(c):
            r, g, b = ((v / 255 / 12.92 if v <= 10 else ((v / 255 + .055) / 1.055) ** 2.4) for v in theme.rgb(c))
            return .2126 * r + .7152 * g + .0722 * b
        pairs = [(w, on) for w in ('text', 'soft') for on in ('back', 'side', 'card', 'field')] + [(w, on) for w in ('good', 'warn', 'bad', 'main') for on in ('back', 'card')] + [('text', 'chip'), ('text', 'pick'), ('on', 'main'), ('on', 'over')]
        for t in (theme.LIGHT, theme.DARK):
            for w, on in pairs:
                a, b = sorted((light(t[w]), light(t[on])))
                self.assertGreaterEqual((b + .05) / (a + .05), 4.5, f'{w} {t[w]} on {on} {t[on]}')

    def test_pictures_are_there(self):
        for n in ('icon.png', 'icon.ico', 'icon-36.png', 'icon-54.png', 'icon-72.png'):
            self.assertTrue((HERE / 'look' / n).is_file(), n)


class Window(unittest.TestCase):
    def test_version_comes_from_the_changelog(self):
        try:
            import app
        except SystemExit:
            self.skipTest('no window toolkit here')
        self.assertRegex(app.version(), r'^\d+\.\d+\.\d+( and later changes)?$')


if __name__ == '__main__':
    unittest.main()
