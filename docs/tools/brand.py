#!/usr/bin/env python3
"""The logo, the banner and the program's icons.

  brand.py <repository>

Everything is drawn here from a few numbers, so a colour or a proportion is changed in one place. Needs fontTools and
the font Lato (Open Font License) for the banner's words, which become outlines; Inkscape and Pillow for the PNG and
ICO files."""
import io, math, subprocess, sys
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

FONTS = Path('/usr/share/fonts/truetype/lato')
BLUE, DEEP, AMBER = '#3d6bf5', '#1f3fae', '#ffb02e'
C, S = math.cos(math.pi / 6), math.sin(math.pi / 6)


def poly(points, fill, more=''):
    return f'<path d="M{" L".join(f"{x:.2f} {y:.2f}" for x, y in points)}Z" fill="{fill}"{more}/>'


def slab(cx, cy, a, t, top, left, right):
    """A square plate seen from above at an angle: its upper face is centred on cx, cy; a is half a side, t its height."""
    n, e, s, w = (cx, cy - 2 * a * S), (cx + 2 * a * C, cy), (cx, cy + 2 * a * S), (cx - 2 * a * C, cy)
    down = lambda p: (p[0], p[1] + t)
    # A hairline in the same colour closes the seam between two faces.
    line = lambda c: f' stroke="{c}" stroke-width=".6" stroke-linejoin="round"'
    return poly([w, s, down(s), down(w)], left, line(left)) + poly([s, e, down(e), down(s)], right, line(right)) + poly([n, e, s, w], top, line(top))


def mark(cx, cy, k):
    """A block taken apart into its layers."""
    return (slab(cx, cy + 25 * k, 23 * k, 13 * k, '#b9ccff', '#6f93f7', '#8facff')
            + slab(cx, cy + 0 * k, 23 * k, 9 * k, AMBER, '#d9860b', '#f09c1a')
            + slab(cx, cy - 25 * k, 23 * k, 9 * k, '#ffffff', '#b9ccff', '#dce6ff'))


def tile(x, y, size, radius=.225):
    k = size / 128
    return (f'<rect x="{x}" y="{y}" width="{size}" height="{size}" rx="{size * radius:.1f}" fill="url(#tile)"/>'
            + mark(x + size / 2, y + size / 2 - 5.5 * k, k))


DEFS = f'<defs><linearGradient id="tile" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{BLUE}"/><stop offset="1" stop-color="{DEEP}"/></linearGradient></defs>'


def words(text, font, size, x, y, fill, track=0.0):
    f = TTFont(FONTS / f'{font}.ttf')
    glyphs, names, k = f.getGlyphSet(), f.getBestCmap(), size / f['head'].unitsPerEm
    pen = SVGPathPen(glyphs, lambda v: f'{v:.1f}'.rstrip('0').rstrip('.'))
    for c in text:
        g = glyphs[names[ord(c)]]
        g.draw(TransformPen(pen, (k, 0, 0, -k, x, y)))
        x += g.width * k + track
    return f'<path d="{pen.getCommands()}" fill="{fill}"/>', x


def field(w, h, base, colours, lift):
    """The level on the right: plates of different height, most of them in the background's colour."""
    out, a, ox, oy = [], 25, w - 176, 28
    heights = ((0, 0, 1, 0, 0, 0, 1, 0), (0, 2, 0, 0, 1, 0, 0, 0), (1, 0, 0, 3, 0, 0, 2, 0), (0, 0, 1, 0, 0, 1, 0, 0), (0, 1, 0, 0, 2, 0, 0, 1), (0, 0, 0, 1, 0, 0, 1, 0), (0, 0, 2, 0, 0, 1, 0, 0), (0, 0, 0, 0, 0, 0, 0, 0))
    bright = {(1, 1): 'blue', (2, 3): 'amber', (4, 4): 'blue', (0, 6): 'blue', (4, 1): 'amber', (6, 5): 'amber', (1, 4): 'blue'}
    for i, row in enumerate(heights):
        for j, up in enumerate(row):
            x, y = ox + (j - i) * 2 * a * C, oy + (i + j) * 2 * a * S - up * lift
            faces = {'blue': ('#8facff', '#3d6bf5', '#5f86f8'), 'amber': (AMBER, '#d9860b', '#f09c1a')}.get(bright.get((i, j)), colours)
            out.append(slab(x, y + up * lift, a - 2.2, 9, *colours))
            if up:
                out.append(slab(x, y, a - 2.2, up * lift, *faces))
    return ''.join(out)


def banner(dark):
    w, h = 1280, 320
    back, text, soft, line, faces = ('#14171f', '#f2f5fc', '#a9b4c8', '#2a3040', ('#262c3a', '#1b202b', '#202633')) if dark else ('#f3f6fd', '#141a29', '#4c5870', '#d6deef', ('#e3e9f7', '#c9d3ea', '#d6deef'))
    name, _ = words('unity-extractor', 'Lato-Black', 90, 268, 150, text, -1.5)
    first, _ = words('Turns a built Unity game back into', 'Lato-Medium', 33, 272, 206, soft)
    second, _ = words('a project you can open and edit', 'Lato-Medium', 33, 272, 248, soft)
    fade = f'<linearGradient id="fade" x1="0" x2="1"><stop offset="0" stop-color="{back}"/><stop offset="1" stop-color="{back}" stop-opacity="0"/></linearGradient>'
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-label="unity-extractor: turns a built Unity game back into a project you can open and edit">'
            + DEFS.replace('</defs>', f'{fade}<clipPath id="card"><rect width="{w}" height="{h}" rx="28"/></clipPath></defs>')
            + f'<g clip-path="url(#card)"><rect width="{w}" height="{h}" fill="{back}"/>' + field(w, h, back, faces, 13)
            + f'<rect x="889" width="170" height="{h}" fill="url(#fade)"/><rect width="890" height="{h}" fill="{back}"/></g>'
            + f'<rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="27" fill="none" stroke="{line}" stroke-width="2"/>'
            + tile(64, 75, 170) + name + first + second + '</svg>\n')


def logo(size=128):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" role="img" aria-label="unity-extractor">{DEFS}{tile(0, 0, size)}</svg>\n'


def png(svg, width):
    return subprocess.run(['inkscape', '--pipe', '--export-type=png', '--export-filename=-', f'--export-width={width}'], input=svg.encode(), capture_output=True, check=True).stdout


if __name__ == '__main__':
    from PIL import Image
    repo = Path(sys.argv[1])
    images = repo / 'docs/images'
    (images / 'logo.svg').write_text(logo(), encoding='utf-8')
    for n, dark in (('banner-light', False), ('banner-dark', True)):
        (images / f'{n}.svg').write_text(banner(dark), encoding='utf-8')
    big = Image.open(io.BytesIO(png(logo(), 256))).convert('RGBA')
    (repo / 'look').mkdir(exist_ok=True)
    big.resize((128, 128), Image.LANCZOS).save(repo / 'look/icon.png', optimize=True)
    for n in (36, 54, 72):                  # beside the name in the window, at 100, 150 and 200 % of the usual size
        big.resize((n, n), Image.LANCZOS).save(repo / f'look/icon-{n}.png', optimize=True)
    big.save(repo / 'look/icon.ico', sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
