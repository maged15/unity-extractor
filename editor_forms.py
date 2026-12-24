#!/usr/bin/env python3
"""Editable forms of assets the player only has compiled: animation clips and animator controllers.

Anything not understood raises ValueError, so it lands on the to-do list and is never written wrong.
"""
import hashlib, math, re, struct, zlib
from collections import defaultdict

from animation_clips import AXES, FIELD, curves
import broken
import animation_names
import muscles
import project_files as pf
import unity_text as ut

SETTINGS = {'m_StartTime': 'm_StartTime', 'm_StopTime': 'm_StopTime', 'm_OrientationOffsetY': 'm_OrientationOffsetY', 'm_Level': 'm_Level',
            'm_CycleOffset': 'm_CycleOffset', 'm_LoopTime': 'm_LoopTime', 'm_LoopBlend': 'm_LoopBlend', 'm_LoopBlendOrientation': 'm_LoopBlendOrientation',
            'm_LoopBlendPositionY': 'm_LoopBlendPositionY', 'm_LoopBlendPositionXZ': 'm_LoopBlendPositionXZ',
            'm_KeepOriginalOrientation': 'm_KeepOriginalOrientation', 'm_KeepOriginalPositionY': 'm_KeepOriginalPositionY',
            'm_KeepOriginalPositionXZ': 'm_KeepOriginalPositionXZ', 'm_HeightFromFeet': 'm_HeightFromFeet', 'm_Mirror': 'm_Mirror'}


def sprite_key(text, tree):
    """Sprite.m_RenderDataKey in the project's form: "<guid>: <file id>"."""
    k = tree['m_RenderDataKey']
    first, second = (k['first'], k['second']) if isinstance(k, dict) else k
    guid = ''.join(f'{w:08x}'[::-1] for w in (first.values() if isinstance(first, dict) else first))
    return re.sub(r'(?m)^  m_RenderDataKey:\n(?:    .*\n)+', f'  m_RenderDataKey:\n    {guid}: {second}\n', text, count=1)


# ---- sprite atlases -----------------------------------------------------------------------------
# A build keeps an atlas as its packed page and throws away what it packed. The editor form lists the sprites again, and a
# sprite that only had the atlas gets its source texture cut out of the page, so that Unity can pack it again.
FLIPS = {0: (False, False), 1: (True, False), 2: (False, True), 3: (True, True)}          # SpritePackingRotation: (mirrored, upside down)
# 4 is a quarter turn. The packer of Unity 2022.3 never makes it and its runtime gives such a sprite no UVs, so which way it
# turns could not be measured: those are reported, not cut out.
NO_REF = {'m_FileID': 0, 'm_PathID': 0}


def pairs(v):
    return v.items() if isinstance(v, dict) else v


def render_key(k):
    """A sprite's render data key as something to look up with."""
    first, second = (k['first'], k['second']) if isinstance(k, dict) else k
    return tuple(first.values()) if isinstance(first, dict) else first, second


def padding(rects):
    """The distance the packer left between sprites: 2, 4 or 8, from the closest two that do not overlap. rects: [(page, x, y, w, h)]."""
    gaps = []
    for n, (p, x, y, w, h) in enumerate(rects):
        for q, a, b, c, d in rects[n + 1:]:
            gap = max(a - x - w, x - a - c, b - y - h, y - b - d)
            if p == q and gap > 0:
                gaps.append(gap)
    return max((v for v in (2, 4, 8) if v <= min(gaps) + 0.5), default=2) if gaps else 4


def atlas_editor(tree, pages, packables):
    """The editor form of a shipped SpriteAtlas. pages: {path id: Texture2D tree of a page}; packables: references to its sprites.
    Settings come from what was shipped: how the sprites lie on the pages, and the pages' own format."""
    used = [v for _, v in pairs(tree['m_RenderDataMap'])]
    rects = [(v['texture']['m_PathID'], v['textureRect']['x'], v['textureRect']['y'], v['textureRect']['width'], v['textureRect']['height']) for v in used]
    raw = [v['settingsRaw'] for v in used]
    first = next(iter(pages.values()), {})
    fmt = first.get('m_TextureFormat', 4)
    crunch = fmt in (28, 29, 64, 65)
    packed = 0 if fmt in (1, 3, 4, 5, 13, 15, 17, 20) else 2 if fmt in (24, 25, 26, 27) else 1
    side = max((max(t['m_Width'], t['m_Height']) for t in pages.values()), default=2048)
    limit = side if len(pages) > 1 else max(2048, side)
    settings = first.get('m_TextureSettings', {})
    platform = lambda name, override, form: {'serializedVersion': 3, 'm_BuildTarget': name, 'm_MaxTextureSize': limit, 'm_ResizeAlgorithm': 0, 'm_TextureFormat': form, 'm_TextureCompression': packed,
                                            'm_CompressionQuality': 50, 'm_CrunchedCompression': crunch, 'm_AllowsAlphaSplitting': False, 'm_Overridden': override, 'm_IgnorePlatformSupport': False,
                                            'm_AndroidETC2FallbackOverride': 0, 'm_ForceMaximumCompressionQuality_BC6H_BC7': False}
    editor = {'textureSettings': {'anisoLevel': settings.get('m_Aniso', 1), 'compressionQuality': 50, 'maxTextureSize': limit, 'textureCompression': packed, 'filterMode': settings.get('m_FilterMode', 1),
                                  'generateMipMaps': first.get('m_MipCount', 1) > 1, 'readable': first.get('m_IsReadable', False), 'crunchedCompression': crunch, 'sRGB': first.get('m_ColorSpace', 1) == 1},
              'platformSettings': [platform('DefaultTexturePlatform', False, -1), platform('Standalone', True, fmt)],
              'packingSettings': {'padding': padding(rects), 'blockOffset': 1, 'allowAlphaSplitting': any(v['alphaTexture']['m_PathID'] for v in used), 'enableRotation': any(r >> 2 & 15 for r in raw),
                                  'enableTightPacking': any(not r >> 1 & 1 for r in raw), 'enableAlphaDilation': False},
              'secondaryTextureSettings': {}, 'variantMultiplier': 1, 'packables': packables, 'bindAsDefault': True, 'isAtlasV2': False, 'cachedData': NO_REF, 'packedSpriteRenderDataKeys': []}
    return {**tree, 'm_EditorData': editor, 'm_MasterAtlas': NO_REF, 'm_RenderDataMap': []}


def outline_points(rd):
    """Vertex positions of a sprite's mesh in units, or None when they are not plain floats."""
    v = rd['m_VertexData']
    channels = v['m_Channels']
    if not channels or channels[0]['format'] != 0 or channels[0]['dimension'] & 15 < 2:
        return None
    stride = sum((c['dimension'] & 15) * 4 for c in channels if c['stream'] == channels[0]['stream'])
    data, at = bytes(v['m_DataSize']), channels[0]['offset']
    if channels[0]['stream'] or len(data) < stride * v['m_VertexCount']:
        return None
    return [struct.unpack_from('<2f', data, at + stride * n) for n in range(v['m_VertexCount'])]


def why_not(data):
    """Why a sprite's source texture cannot be cut out of its page, or None. data: the sprite's entry in the atlas."""
    if data['settingsRaw'] >> 2 & 15 not in FLIPS:
        return 'packed turned by 90 degrees'
    if abs(data.get('downscaleMultiplier', 1) - 1) > 1e-6:
        return 'packed scaled down (variant atlas)'
    return None


def covered(wide, high, triangles):
    """A mask of the pixels whose middle lies in one of the triangles. That is what a player draws of a sprite's mesh, and
    measured in builds it is all the packer copies: a pixel more may be a neighbour's."""
    from PIL import Image
    mask, eps = bytearray(wide * high), 1e-3
    for t in triangles:
        (ax, ay), (bx, by), (cx, cy) = t
        if abs((bx - ax) * (cy - ay) - (by - ay) * (cx - ax)) < eps:
            continue
        for row in range(max(0, math.floor(min(ay, by, cy) - .5)), min(high, math.ceil(max(ay, by, cy)))):
            y, xs = row + .5, []
            for (x0, y0), (x1, y1) in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
                if y0 != y1 and min(y0, y1) - eps <= y <= max(y0, y1) + eps:
                    xs.append(x0 + (x1 - x0) * min(1, max(0, (y - y0) / (y1 - y0))))
            if xs:
                first, end = max(0, math.ceil(min(xs) - .5 - eps)), min(wide, math.floor(max(xs) - .5 + eps) + 1)
                mask[row * wide + first:row * wide + end] = b'\xff' * max(0, end - first)
    return Image.frombytes('L', (wide, high), bytes(mask))


def cut_out(page, sprite, data, alpha=None):
    """(source texture of a packed sprite as RGBA bytes, bottom row first, width, height).
    page: the atlas page as a PIL image; data: the sprite's entry in the atlas; alpha: the page of the entry's alphaTexture,
    which Unity's sprite shaders read the alpha from, in its red channel. Raises ValueError for what is not understood."""
    from PIL import Image, ImageChops, ImageDraw
    rect, raw = sprite['m_Rect'], data['settingsRaw']
    if why := why_not(data):
        raise ValueError(why)
    if data['alphaTexture']['m_PathID']:
        if alpha is None or alpha.size != page.size:
            raise ValueError('its alpha is in a second texture that does not fit its page')
        page = page.convert('RGBA')
        page.putalpha(alpha.convert('RGBA').getchannel('R'))
    mirrored, upside = FLIPS[raw >> 2 & 15]
    w, h = rect['width'], rect['height']
    tight, offset = data['textureRect'], data['textureRectOffset']
    left = tight['x'] - (w - offset['x'] - tight['width'] if mirrored else offset['x'])             # where the sprite's whole rectangle would lie on the page
    bottom = tight['y'] - (h - offset['y'] - tight['height'] if upside else offset['y'])
    left, bottom, wide, high = round(left), round(bottom), math.ceil(w - 1e-3), math.ceil(h - 1e-3)
    part = page.convert('RGBA').crop((left, page.height - bottom - high, left + wide, page.height - bottom))
    if mirrored:
        part = part.transpose(Image.FLIP_LEFT_RIGHT)
    if upside:
        part = part.transpose(Image.FLIP_TOP_BOTTOM)
    points = outline_points(sprite['m_RD'])                                                         # only the sprite's own shape: neighbours reach into its rectangle
    if points:
        ppu, pivot = sprite['m_PixelsToUnits'], sprite['m_Pivot']
        at = [(x * ppu + pivot['x'] * w, high - (y * ppu + pivot['y'] * h)) for x, y in points]
        ib = bytes(sprite['m_RD']['m_IndexBuffer'])
        index = struct.unpack(f'<{len(ib) // 2}H', ib)
        mask = covered(wide, high, [[at[i] for i in index[n:n + 3]] for n in range(0, len(index) - 2, 3)])
    else:
        mask = Image.new('L', (wide, high), 0)
        ImageDraw.Draw(mask).rectangle((offset['x'], high - offset['y'] - tight['height'], offset['x'] + tight['width'], high - offset['y']), fill=255)
    part.putalpha(ImageChops.multiply(part.getchannel('A'), mask))
    x, y = math.floor(rect['x']), math.floor(rect['y'])
    whole = Image.new('RGBA', (x + wide, y + high), (0, 0, 0, 0))
    whole.paste(part, (x, 0))
    return whole.transpose(Image.FLIP_TOP_BOTTOM).tobytes(), whole.width, whole.height


def as_large(r, sf, page, other):
    """Whether another page of an atlas entry is in the build and as large as its page: only then do places on it match."""
    sizes = []
    for t in (r.b.target(sf, page), r.b.target(sf, other)):
        if t and t[1] is not None and t[2] in t[1].objects:
            tree = t[1].objects[t[2]].read_typetree()
            sizes.append((tree['m_Width'], tree['m_Height']))
    return len(sizes) == 2 and sizes[0] == sizes[1]


def second_page(r, sf, data):
    """Why the alpha page of an atlas entry cannot be used, or None."""
    if not data['alphaTexture']['m_PathID'] or as_large(r, sf, data['texture'], data['alphaTexture']):
        return None
    return 'its alpha is in a second texture that does not fit its page'


def with_cutouts(r, k, tree):
    """A packed sprite that draws from the textures cut out for it, its secondary ones included."""
    ref = lambda guid: {'raw': '{fileID: 2800000, guid: %s, type: 2}' % guid}
    rd, more = {**tree['m_RD'], 'texture': ref(r.cutouts[k])}, dict(getattr(r, 'secondary', {}).get(k, ()))
    if more:
        rd['secondaryTextures'] = [{**s, 'texture': ref(more.pop(s['name']))} if s['name'] in more else s for s in rd.get('secondaryTextures', ())]
        rd['secondaryTextures'] += [{'texture': ref(guid), 'name': name} for name, guid in more.items()]
    return {**tree, 'm_RD': rd}


def plan_cutouts(r, file):
    """A file for the source texture of every packed sprite that has none. file: recover.File."""
    r.cutouts, r.secondary, taken, pages, kept, lost = {}, {}, set(), set(), set(), {}

    def cutout(sf, pid, k, name, data):
        rel = r.free(f'Assets/Texture2D/{pf.file_name(name) or "Sprite"}.asset')
        guid = pf.guid_for(rel)
        f = r.files[guid] = file(rel, guid, 'cutout', 2800000, sf.name)
        f.recipe = (sf.name, pid, k, {**data, 'name': name})
        return guid
    for sf in r.shared:
        for pid, o in sf.objects.items():
            if o.type.name != 'SpriteAtlas' or (sf.name, pid) not in r.at or (sf.name, pid) in r.same:
                continue
            tree = broken.tree(o)
            if tree is None:
                continue
            entries = {render_key(k): v for k, v in pairs(tree['m_RenderDataMap'])}
            for v in entries.values():                                  # a page stays only where a sprite could not be cut out of it
                usable = not (why_not(v) or second_page(r, sf, v))
                others = [(s['texture'], usable and as_large(r, sf, v['texture'], s['texture'])) for s in v.get('secondaryTextures', ())]
                for p, spent in [(v['texture'], usable), (v['alphaTexture'], usable)] + others:
                    t = r.b.target(sf, p)
                    if t and t[1] is not None:
                        (pages if spent else kept).add((t[1].name, t[2]))
            for p in tree['m_PackedSprites']:
                t = r.b.target(sf, p)
                if not t or t[1] is None or t[2] not in t[1].objects:
                    continue
                k = (t[1].name, t[2])
                k = r.same.get(k, k)
                if k in taken or k not in r.at:
                    continue
                home = r.b.side.env.get_cab(k[0]) or r.b.side.file(k[0])
                sprite = broken.tree(home.objects[k[1]])
                if sprite is None:
                    continue
                data = entries.get(render_key(sprite['m_RenderDataKey']))
                if sprite['m_RD']['texture']['m_PathID'] or data is None:
                    continue
                if why := why_not(data) or second_page(r, sf, data):    # another atlas may hold a usable copy
                    second = ', '.join(s['name'] for s in sprite['m_RD'].get('secondaryTextures', ()))
                    lost[k] = f"{sprite['m_Name']}: {why}" + (f' (its secondary textures too: {second})' if second else '')
                    continue
                taken.add(k)
                r.cutouts[k] = cutout(sf, pid, k, sprite['m_Name'], data)
                found = {s['name']: s['texture'] for s in data.get('secondaryTextures', ())}
                for s in sprite['m_RD'].get('secondaryTextures', ()):
                    if not s['texture']['m_PathID']:
                        found.setdefault(s['name'], NO_REF)
                for name, page in found.items():
                    if as_large(r, sf, data['texture'], page):
                        r.secondary.setdefault(k, {})[name] = cutout(sf, pid, k, sprite['m_Name'] + name, {**data, 'texture': page, 'alphaTexture': NO_REF})
                    else:
                        r.notes['sprite secondary texture not recovered'].append(f"{sprite['m_Name']} {name}: the atlas has no page of it that fits")
    for k, v in lost.items():
        if k not in r.cutouts:
            r.notes['sprite texture not recovered'].append(v)
    for sf in r.shared:
        for pid, o in sf.objects.items():
            k = (sf.name, pid)
            if o.type.name != 'Sprite' or k in r.same or k in r.cutouts or k in lost:
                continue
            sprite = broken.tree(o)
            if sprite is None:
                continue
            t = r.b.target(sf, sprite['m_RD']['texture'])
            for s in sprite['m_RD'].get('secondaryTextures', ()):
                own = r.b.target(sf, s['texture'])
                if own and own[1] is not None:
                    kept.add((own[1].name, own[2]))
            if t and t[1] is not None:
                kept.add((t[1].name, t[2]))                             # an older packer's sprite draws from the page itself
            elif t is None:
                r.notes['sprite without a texture: the atlas that packed it is not in the build'].append(sprite['m_Name'])
    for k in pages - kept:                                              # Unity makes these again when it packs
        made = r.at.get(k)
        if made and made[1] in r.files and [x[:2] for x in r.files[made[1]].objects] == [k]:
            del r.files[made[1]], r.at[k]


def write_cutout(r, f):
    name, atlas, k, data = f.recipe
    sf = r.b.side.env.get_cab(name) or r.b.side.file(name)
    home = r.b.side.env.get_cab(k[0]) or r.b.side.file(k[0])
    sprite = home.objects[k[1]].read_typetree()
    t, a = r.b.target(sf, data['texture']), r.b.target(sf, data['alphaTexture'])
    page = t[1].objects[t[2]]
    at = tuple((x[1].name, x[2]) for x in (t, a) if x and x[1] is not None)
    if getattr(r, 'page', (None,))[0] != at:
        second = a[1].objects[a[2]].read().image if len(at) > 1 else None
        r.page = (at, page.read().image, page.read_typetree(), second)
    pixels, width, height = cut_out(r.page[1], sprite, data, r.page[3])
    old = r.page[2]
    tree = {**old, 'm_Name': data.get('name', sprite['m_Name']), 'm_Width': width, 'm_Height': height, 'm_CompleteImageSize': len(pixels), 'm_TextureFormat': 4, 'm_MipCount': 1, 'm_IsReadable': False,
            'm_ImageCount': 1, 'image data': pixels, 'm_StreamData': {'offset': 0, 'size': 0, 'path': ''}}
    r.w.put(f.rel, ut.HEADER + ut.document(page.type.value, 2800000, ut.editor_layout(page.type.value), tree, r.refs(sf, f.guid)), pf.native(f.guid, 2800000))
    r.stats['sprite textures cut out of atlas pages'] += 1


LAST_BELOW_ONE = 1 - 2 ** -24          # the largest single precision number below 1


def terrain_trees(data):
    """(TerrainData that keeps its trees on import, trees moved, trees Unity will take out). Measured: reading the text form,
    the editor drops a tree at z = 1 or beyond without a word, though the game's own data may hold one; it keeps one a single
    step below. It also removes a tree whose kind is not in the list of prototypes, and says so only in its log."""
    d = data['m_DetailDatabase']
    trees, moved, lost = [], 0, 0
    for t in d['m_TreeInstances']:
        if t['position']['z'] >= 1:
            t = {**t, 'position': {**t['position'], 'z': LAST_BELOW_ONE}}
            moved += 1
        lost += not 0 <= t['index'] < len(d['m_TreePrototypes'])
        trees.append(t)
    return {**data, 'm_DetailDatabase': {**d, 'm_TreeInstances': trees}}, moved, lost


def atlas_tree(r, sf, tree):
    """atlas_editor() for one object of the game."""
    pages = {}
    for _, v in pairs(tree['m_RenderDataMap']):
        t = r.b.target(sf, v['texture'])
        if t and t[1] is not None and t[2] in t[1].objects:
            pages[t[2]] = t[1].objects[t[2]].read_typetree()
    if tree.get('m_IsVariant'):
        r.notes['variant sprite atlas written as a master atlas'].append(tree['m_Name'])
    return atlas_editor(tree, pages, list(tree['m_PackedSprites']))


class PathNames:
    """Transform paths behind the CRC32 values clips store, looked up in the hierarchies of the build."""
    def __init__(self):
        self.names, self.hierarchies = {0: ''}, []
        self.properties = {}                      # names of material properties and blend shapes, see animation_names

    def add(self, h):
        self.hierarchies.append(h)
        for o in h.sf.objects.values():
            if o.type.name == 'Avatar':
                for c, p in broken.tree(o, {'m_TOS': ()})['m_TOS']:
                    self.names.setdefault(c, p)

    def invent(self, crc, stem='unknown_'):
        """A path with exactly this CRC32, for a path no hierarchy has: the build binds the same hash as shipped."""
        name = self.made_up(crc, stem)
        if name:
            self.names[crc] = name
        return name

    def made_up(self, crc, stem):
        """A name that has this CRC32 and says that it is made up."""
        chars = b'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789'
        if not hasattr(self, 'tails'):
            self.tails = {}                       # effect of the last three characters on any CRC state
            zero = zlib.crc32(b'\0\0\0')
            for a in chars:
                for b in chars:
                    for c in chars:
                        self.tails[zlib.crc32(bytes((a, b, c))) ^ zero] = bytes((a, b, c))
        head = f'{stem}{crc:08x}_'.encode()
        for a in chars:
            for b in chars:
                for c in chars:
                    start = head + bytes((a, b, c))
                    tail = self.tails.get(zlib.crc32(start + b'\0\0\0') ^ crc)
                    if tail:
                        assert zlib.crc32(start + tail) == crc
                        return (start + tail).decode()
        return None

    def find(self, wanted):
        left = set(wanted) - self.names.keys()
        while left and self.hierarchies:
            h = self.hierarchies.pop(0)
            kids = defaultdict(list)
            for t, f in h.father.items():
                kids[f].append(t)
            stack = [(t, ()) for t in h.t_go if not h.father.get(t) or h.father[t] not in h.t_go]
            while stack:
                t, above = stack.pop()
                name = h.go[h.t_go[t]][0]
                here = tuple((zlib.crc32((('/' if p else '') + name).encode('utf-8', 'surrogateescape'), c), (p + '/' if p else '') + name) for c, p in above)
                for c, p in here:
                    if c in left:
                        self.names[c] = p
                        left.discard(c)
                stack += [(k, here + ((0, ''),)) for k in kids[t]]
        return left

    def find_below_animators(self, wanted, sf):
        """The same for a scene, which can be large: only what hangs below its animated objects is read."""
        left, trees = set(wanted) - self.names.keys(), {}

        def tree(pid):
            if pid not in trees:
                trees[pid] = broken.tree(sf.objects.get(pid))
            return trees[pid]

        def body(go):
            for c in go['m_Component']:
                p = (c['component'] if 'component' in c else c)['m_PathID']
                if p in sf.objects and sf.objects[p].type.name in ('Transform', 'RectTransform'):
                    return p
        for o in [o for o in sf.objects.values() if o.type.name in ('Animator', 'Animation')]:
            if not left:
                break
            v = broken.tree(o)
            go = v and tree(v['m_GameObject']['m_PathID'])
            stack = [(k['m_PathID'], '') for k in (tree(body(go)) or {'m_Children': []})['m_Children']] if go else []
            while stack and left:
                t, above = stack.pop()
                t = tree(t)
                go = t and tree(t['m_GameObject']['m_PathID'])
                if not go:
                    continue
                path = above + go['m_Name']
                c = zlib.crc32(path.encode('utf-8', 'surrogateescape'))
                if c in left:
                    self.names[c] = path
                    left.discard(c)
                stack += [(k['m_PathID'], path + '/') for k in t['m_Children']]
        return left


def learn_names(names, words, files, strings, scenes=()):
    """Fills `names` and `words` ({CRC32: animator parameter}) with what the clips of these files need. `scenes` are read one
    by one, and only while paths are missing. Returns (paths, those made up)."""
    import words as search
    paths, params, unnamed = set(), set(), set()
    for sf in files:
        for o in sf.objects.values():
            if o.type.name == 'AnimatorController':
                words.update((k, v) for k, v in broken.tree(o, {'m_TOS': ()})['m_TOS'])
            elif o.type.name == 'AnimationClip':
                bound = broken.tree(o, {'m_ClipBindingConstant': {'genericBindings': ()}})['m_ClipBindingConstant']['genericBindings']
                unnamed |= animation_names.wanted(bound)
                for g in bound:
                    paths.add(g['path'])
                    if g['typeID'] == 95 and g['customType'] == 0:
                        params.add(g['attribute'])
    if params - words.keys():
        words.update(search.find(params - words.keys(), strings(), [w for w in words.values() if '.' not in w and ' ' not in w], 2))
    for kind in ('Shader', 'Material', 'Mesh') if unnamed else ():
        for sf in files:
            for o in sf.objects.values():
                if o.type.name == kind and any(w[0] == ('shape' if kind == 'Mesh' else 'material') for w in unnamed) and (v := broken.tree(o)):
                    unnamed = animation_names.learn(v, kind, names.properties, unnamed)
    lost = names.find(paths)
    for sf in scenes if lost else ():
        lost = names.find_below_animators(lost, sf)
        if not lost:
            break
    for c in lost:
        names.invent(c)
    return paths, lost


def scene_files(side):
    """The scenes of a build, one at a time."""
    for p in sorted(side.data.glob('level*')):
        if p.name[5:].isdigit():
            held = side.env.get_cab(p.name) is not None
            try:
                yield side.file(p.name)
            finally:
                if not held:
                    side.unload(p.name)


def script_fields(build, sf, v, cache):
    """{CRC32: name} of the fields the script behind reference `v` serializes."""
    t = build.target(sf, v)
    if t is None or t[1] is None:
        return {}
    s = broken.tree(t[1].objects.get(t[2]))
    if s is None:
        return {}
    k = (s['m_AssemblyName'], (s['m_Namespace'] + '.' if s['m_Namespace'] else '') + s['m_ClassName'])
    if k not in cache:
        out = cache[k] = {}

        def walk(n, path):
            for c in n.m_Children:
                if c.m_Name == 'Array':
                    for i in range(32):
                        out[zlib.crc32(f'{path}.Array.data[{i}]'.encode())] = f'{path}.Array.data[{i}]'
                    continue
                p = f'{path}.{c.m_Name}' if path else c.m_Name
                out[zlib.crc32(p.encode())] = p
                walk(c, p)
        try:
            walk(build.side.generator.get_nodes_up(*k), '')
        except Exception:  # noqa: BLE001 -- reported as unnamed curves
            pass
    return cache[k]


def key(time, value, a, b, wide):
    third = {x: 0.33333334 for x in wide} if wide else 0.33333334
    return {'time': time, 'value': value, 'inSlope': a, 'outSlope': b, 'tangentMode': 1, 'weightedMode': 0, 'inWeight': third, 'outWeight': third}


def curve(keys, wide=None, order=4):
    return {'m_Curve': [key(*k, wide) for k in keys], 'm_PreInfinity': 2, 'm_PostInfinity': 2, 'm_RotationOrder': order}


def attribute_of(b, fields, names=None):
    """Editor name of the animated property of a binding, or None."""
    a = b['attribute']
    if b['typeID'] == 95 and b['customType'] == 8:
        return muscles.NAMES[a] if a < len(muscles.NAMES) else None
    try:
        return animation_names.name_of(b, names.properties if names else {}, names.invent if names else None)
    except KeyError:
        pass
    known = animation_names.BUILT_IN.get(a)
    if b['typeID'] == 114:
        return (fields(b['script']) if fields else {}).get(a) or known
    if b['typeID'] == 95:
        known = (fields(None) if fields else {}).get(a) or known
        return known or (names.invent(a, 'parameter_') if names else None)      # another name with the same hash binds the same
    return known


def settings(m):
    return {'m_AdditiveReferencePoseClip': {'m_FileID': 0, 'm_PathID': 0}, 'm_AdditiveReferencePoseTime': 0.0, 'm_HasAdditiveReferencePose': bool(m.get('m_ValueArrayReferencePose')),
            **{a: m[b] for a, b in SETTINGS.items() if b in m}}


def reference_pose(tree):
    """The pose an additive clip is measured from, as a clip of its own that holds still; None for other clips."""
    m = tree['m_MuscleClip']
    pose = m.get('m_ValueArrayReferencePose')
    if not pose or tree.get('m_Legacy'):
        return None
    clip = dict(m['m_Clip']['data'])
    clip['m_StreamedClip'] = {**clip['m_StreamedClip'], 'data': [], 'curveCount': 0, 'discreteCurveCount': 0}
    clip['m_DenseClip'] = {**clip['m_DenseClip'], 'm_CurveCount': 0, 'm_FrameCount': 0, 'm_SampleArray': []}
    clip['m_ConstantClip'] = {'data': pose}
    keep = [b for b in tree['m_ClipBindingConstant']['genericBindings'] if not b['isPPtrCurve']]
    if len(keep) < len(tree['m_ClipBindingConstant']['genericBindings']):
        return None
    return {**tree, 'm_Name': tree['m_Name'] + ' reference pose', 'm_Events': [], 'm_MuscleClip': {**m, 'm_Clip': {'data': clip}, 'm_ValueArrayReferencePose': [], 'm_StartTime': 0.0, 'm_StopTime': 0.0}}


def clip_tree(tree, names, warn=None, fields=None):
    """The clip with its curves back in m_PositionCurves and so on, and its settings.

    `fields(script)`: {CRC32: field path} of a script's fields, or of animator parameters for None.
    With `warn`, a curve that cannot be named is reported and left out; without it the clip raises."""
    def fail(why):
        if warn is None:
            raise ValueError(why)
        warn(why)
    if tree.get('m_Legacy'):                             # these keep their curves, packed or not, the way the editor stores them
        return {**{k: v for k, v in tree.items() if k not in ('m_MuscleClip', 'm_MuscleClipSize')}, 'm_AnimationClipSettings': settings(tree['m_MuscleClip']), 'm_EditorCurves': [], 'm_EulerEditorCurves': []}
    got = curves(tree)
    lost = names.find({b['path'] for b, _, _ in got})
    lost = [c for c in lost if not (len(lost) < len(got) and names.invent(c))]
    if lost:
        fail(f'{len(lost)} animated paths not found in any hierarchy')
        got = [g for g in got if g[0]['path'] not in lost]
    mapping = tree['m_ClipBindingConstant']['pptrCurveMapping']
    out = {k: v for k, v in tree.items() if k not in ('m_MuscleClip', 'm_MuscleClipSize')}
    for f in (*FIELD.values(), 'm_FloatCurves', 'm_PPtrCurves'):
        out[f] = []
    group = defaultdict(dict)
    for b, k, keys in got:
        if b['typeID'] == 4:
            group[(b['attribute'], b['path'])][k] = (keys, b)
            continue
        attribute = attribute_of(b, fields, names)
        if not attribute:
            fail(f"animated property {b['typeID']}/{b['customType']}/{b['attribute']} not known")
            continue
        if b['isPPtrCurve']:
            picks = [{'time': t, 'value': mapping[int(v)]} for t, v, _, _ in keys]
            out['m_PPtrCurves'].append({'curve': picks, 'attribute': attribute, 'path': names.names[b['path']], 'classID': b['typeID'], 'script': b['script'], 'flags': 2})
            continue
        out['m_FloatCurves'].append({'curve': curve(keys), 'attribute': attribute, 'path': names.names[b['path']], 'classID': b['typeID'], 'script': b['script'], 'flags': 16 if b.get('isIntCurve') else 0})
    for (attribute, path), axes in group.items():
        wide = AXES[:len(axes)]
        times = sorted({k[0] for keys, _ in axes.values() for k in keys})
        table = [{k[0]: k for k in axes[i][0]} for i in range(len(axes))]
        if any(len(t) != len(times) for t in table):
            if warn is None:
                raise ValueError('axes with different key times')
            from animation_clips import fill
            table = [fill(axes[i][0], times) for i in range(len(axes))]        # the missing keys lie on the curve: adding them changes nothing
        keys = [(t, *({a: table[i][t][n] for i, a in enumerate(wide)} for n in (1, 2, 3))) for t in times]
        order = axes[0][1]['customType'] if attribute == 4 else 4
        out[FIELD[attribute]].append({'curve': curve(keys, wide, order), 'path': names.names[path]})
    out['m_AnimationClipSettings'] = settings(tree['m_MuscleClip'])
    out['m_EditorCurves'], out['m_EulerEditorCurves'] = [], []
    return out


def clip_docs(fid, node, tree, ref, names, warn=None, fields=None):
    """[(file id, text)] of a clip, followed by the pose it is added to when it has one."""
    pose = reference_pose(tree)
    out = [(fid, ut.document(74, fid, node, clip_tree(tree, names, warn, fields), ref))]
    if pose:
        other = fid + 1
        out[0] = (fid, out[0][1].replace('m_AdditiveReferencePoseClip: {fileID: 0}', 'm_AdditiveReferencePoseClip: {fileID: %d}' % other, 1))
        out.append((other, ut.document(74, other, node, clip_tree(pose, names, warn, fields), ref)))
    return out


def looping_placeholders(build, files):
    """{(file name, id)} of the clips a looping state plays. For a clip without keys, such as the ones an override controller
    fills in, a build writes default settings, and whether it loops is left in the state only."""
    out = set()
    for sf in files:
        for o in sf.objects.values():
            if o.type.name != 'AnimatorController':
                continue
            t = broken.tree(o)
            if t is None:
                continue
            for m in t['m_Controller']['m_StateMachineArray']:
                for st in (x['data'] for x in m['data']['m_StateConstantArray']):
                    nodes = [n['data']['m_ClipID'] for b in st['m_BlendTreeConstantArray'][:1] for n in b['data']['m_NodeArray']]
                    if st.get('m_Loop') and len(nodes) == 1 and nodes[0] < len(t['m_AnimationClips']):
                        x = build.target(sf, t['m_AnimationClips'][nodes[0]])
                        if x and x[1] is not None:
                            out.add((x[1].name, x[2]))
    return out


def with_loop(tree, loops):
    if not loops or tree['m_ClipBindingConstant']['genericBindings'] or tree['m_ClipBindingConstant']['pptrCurveMapping']:
        return tree
    return {**tree, 'm_MuscleClip': {**tree['m_MuscleClip'], 'm_LoopTime': True}}


def controller_docs(tree, guid, ref, names=None, warn=None):
    """[(file id, text)] of a controller, its state machines, states and transitions."""
    import controllers

    def stop(why):
        raise ValueError(why)
    return controllers.docs(tree, guid, ref, names or PathNames(), warn or stop)
