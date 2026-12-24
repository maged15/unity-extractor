#!/usr/bin/env python3
"""Put together the before/after GIF and the social preview from real output.

  make_pictures.py <built game> <recovery log> <recovered project> <rendered scene.png> <pictures folder>

Every name, size, count and log line is read from the folders and the log given; the scene is the picture that
RenderScene.cs made. Nothing is typed in by hand but the headings."""
import io, json, sys, textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import brand

game, log, project, scene, out = (Path(p) for p in sys.argv[1:6])
FONTS = Path('/usr/share/fonts/truetype')
BACK, CARD, LINE, TEXT, SOFT, ACCENT, GOOD = '#12151d', '#1b202b', '#2b3242', '#e9edf6', '#9aa6bd', '#7a9dff', '#5ecb95'
W, H = 800, 500


def font(size, bold=False, mono=False):
    return ImageFont.truetype(str(FONTS / ('dejavu/DejaVuSansMono.ttf' if mono else f"lato/Lato-{'Heavy' if bold else 'Medium'}.ttf")), size)


def drawn(svg, width):
    return Image.open(io.BytesIO(brand.png(svg, width))).convert('RGBA')


def rounded(im, r):
    """The picture with round corners, cut four times as fine as it is shown."""
    mask = Image.new('L', (im.width * 4, im.height * 4))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, im.width * 4 - 1, im.height * 4 - 1), r * 4, fill=255)
    im = im.convert('RGBA')
    im.putalpha(mask.resize(im.size, Image.LANCZOS))
    return im


def size(n):
    return f'{n / 1e6:.1f} MB' if n >= 1e6 else f'{n / 1e3:.0f} KB' if n >= 1e3 else f'{n} B'


def total(folder):
    return sum(p.stat().st_size for p in folder.rglob('*') if p.is_file())


def frame(title, sub):
    im = Image.new('RGB', (W, H), BACK)
    d = ImageDraw.Draw(im)
    im.paste(LOGO, (26, 22), LOGO)
    d.text((92, 18), title, font=font(29, True), fill=TEXT)
    d.text((92, 54), sub, font=font(18), fill=SOFT)
    d.rounded_rectangle((20, 100, W - 20, H - 20), 12, fill=CARD, outline=LINE)
    return im, d


def before():
    """Everything in the game's folder and in its data folder. Files that are not scene or asset files share one row,
    with their number and size, so the sizes listed add up to the size of the folder."""
    data = next(p for p in game.iterdir() if p.name.endswith('_Data'))
    entry = lambda p, depth: (p.name + ('/' if p.is_dir() else ''), total(p) if p.is_dir() else p.stat().st_size, depth)
    inside = sorted(data.iterdir(), key=lambda p: (not p.is_dir(), p.name))
    shown = [p for p in inside if p.is_dir() or p.suffix == '.assets' or (p.name.startswith(('level', 'globalgame')) and not p.suffix)]
    others = [p for p in inside if p not in shown]
    rows = [entry(data, 0)] + [entry(p, 1) for p in shown]
    if others:
        rows.append((f'... {len(others)} more files (.resS, .json and others)', sum(p.stat().st_size for p in others), 1))
    rows += [entry(p, 0) for p in sorted(game.iterdir()) if p != data]
    im, d = frame('Before: a built game', 'The files as they lie on disk')
    step = min(30, (H - 140) // len(rows))
    for i, (name, n, depth) in enumerate(rows):
        y = 110 + i * step
        d.text((44 + 36 * depth, y), name, font=font(16, mono=True), fill=ACCENT if name.endswith('/') else SOFT if name.startswith('...') else TEXT)
        d.text((W - 44, y), size(n), font=font(16, mono=True), fill=SOFT, anchor='ra')
    return im


def running(lines, shown):
    im, d = frame('The tool runs', 'One command, or one button in its window')
    rows = []
    for text, colour in [('$ python unity_extractor.py recover "Mini" "Mini project" --jobs 2', GOOD)] + [(x, TEXT) for x in lines[:shown]]:
        rows += [(part, colour) for part in textwrap.wrap(text, 72, subsequent_indent='         ', drop_whitespace=False)]
    # As in a terminal: when the card is full, the oldest rows move out at the top.
    for i, (part, colour) in enumerate(rows[-16:]):
        d.text((38, 114 + i * 22), part, font=font(16, mono=True), fill=colour)
    return im


def folders():
    report = json.loads((project / 'recovery-report.json').read_text(encoding='utf-8'))
    im, d = frame('After: a Unity project', f"Open it with Unity {report['unity']}")
    assets = project / 'Assets'
    rows = [('Assets/', None, 0)]
    for p in sorted(p for p in assets.iterdir() if p.is_dir()):
        n = sum(1 for f in p.rglob('*') if f.is_file() and f.suffix != '.meta' and not any(x.endswith('~') for x in f.parts))
        rows.append((p.name + '/', n, 1))
    rows += [(p.name + '/', None, 0) for p in (project / 'Packages', project / 'ProjectSettings') if p.is_dir()]
    rows.append(('recovery-report.json', None, 0))
    step = min(27, (H - 150) // len(rows))
    for i, (name, n, depth) in enumerate(rows):
        y = 112 + i * step
        d.text((44 + 36 * depth, y), name, font=font(17, mono=True), fill=ACCENT if name.endswith('/') else TEXT)
        if n is not None:
            d.text((470, y), f"{n} file{'s' if n != 1 else ''}", font=font(17, mono=True), fill=SOFT, anchor='ra')
    return im


def rendered():
    im = Image.new('RGB', (W, H), BACK)
    d = ImageDraw.Draw(im)
    small = LOGO.resize((34, 34), Image.LANCZOS)
    im.paste(small, (14, 8), small)
    d.text((62, 8), 'After: the scene "Main"', font=font(26, True), fill=TEXT)
    im.paste(Image.open(scene).convert('RGB').resize((800, 450), Image.LANCZOS), (0, H - 450))
    return im


def gif():
    lines = [x for x in log.read_text(encoding='utf-8').splitlines() if x.startswith('[')]
    # Short enough that the result, the recovered scene, is on screen within ten seconds.
    frames = [(before(), 2200), (running(lines, 0), 500)]
    frames += [(running(lines, n), 200) for n in range(1, len(lines))]
    frames += [(running(lines, len(lines)), 800), (folders(), 2200), (rendered(), 3800)]
    # One palette for all frames, without dithering: flat colours stay flat and the file stays small.
    sheet = Image.new('RGB', (W, H * 3))
    for i, im in enumerate((frames[-1][0], frames[-2][0], frames[-3][0])):
        sheet.paste(im, (0, H * i))
    sheet.paste(drawn(brand.logo(), 400).convert('RGB'), (200, H * 2 + 50))         # so that its colours are among the 256
    palette = sheet.quantize(256, method=Image.MEDIANCUT)
    images = [im.quantize(palette=palette, dither=Image.Dither.NONE) for im, _ in frames]
    images[0].save(out / 'before-after.gif', save_all=True, append_images=images[1:], duration=[t for _, t in frames], loop=0, optimize=True)
    print(f'before-after.gif: {sum(t for _, t in frames) / 1000:.1f} s')


def preview():
    """The picture that a link to the repository shows: the name, and the window after a real run."""
    im = Image.new('RGB', (1280, 640), BACK)
    d = ImageDraw.Draw(im)
    big = drawn(brand.logo(), 132)
    im.paste(big, (64, 74), big)
    d.text((64, 236), 'unity-extractor', font=ImageFont.truetype(str(FONTS / 'lato/Lato-Black.ttf'), 72), fill=TEXT)
    for i, line in enumerate(('Turns a built Unity game back', 'into a project you can open', 'and edit')):
        d.text((66, 334 + i * 46), line, font=font(36), fill='#c4cee2')
    d.text((66, 500), 'Scenes, prefabs, assets, shaders, C# code', font=font(25), fill=ACCENT)
    d.text((66, 540), 'Free and open source. Il2Cpp is experimental.', font=font(25), fill=SOFT)
    window = Image.open(out / 'app-done-dark.png').convert('RGB')
    window = rounded(window.resize((window.width * 560 // window.height, 560), Image.LANCZOS), 14)
    d.rounded_rectangle((674, 39, 674 + window.width + 1, 40 + window.height), 15, fill=LINE)
    im.paste(window, (675, 40), window)
    im.quantize(256, method=Image.MEDIANCUT).save(out / 'social-preview.png', optimize=True)


LOGO = drawn(brand.logo(), 52)
gif()
preview()
