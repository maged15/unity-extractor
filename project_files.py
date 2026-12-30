"""Paths, GUIDs and .meta files of a recovered project."""
import hashlib, json, re
from pathlib import Path

TAIL = '  userData: \n  assetBundleName: \n  assetBundleVariant: \n'
HEAD = 'fileFormatVersion: 2\nguid: {}\n'


def guid_for(rel):
    """The GUID of a file whose original one is not known: the same for the same path, every run."""
    return hashlib.md5(('unity-extractor/' + rel).encode()).hexdigest()


def leads_out(path):
    """Whether a path in somebody else's file can leave the folder it is meant for, on whatever system it is read."""
    return path.startswith(('/', '\\')) or '\\' in path or ':' in path or '..' in path.split('/')


RESERVED = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
DEVICE = re.compile(r'(?i)^(con|prn|aux|nul|com[0-9]|lpt[0-9])(?=\s*(\.|$))')          # to Windows these are devices, with any extension


def _part(text):
    """One part of a path as every system can write it: no reserved character, no dot or space at its end that Windows drops, not a device name."""
    return DEVICE.sub(r'\1_', re.sub(r'[\s.]+$', '', RESERVED.sub('_', text)))


def inside(rel):
    """A path recorded in a game's data, as one that stays in the project and that every system can write. Those of a real game stay as they are."""
    return '/'.join(_part(x) for x in re.split(r'[\\/]', rel) if x.strip('. '))


def spelled(rel, folders):
    """Folders whose names differ only in capitals are one folder to Unity: all paths use the spelling seen first, kept in `folders`.
    What the game's data records is not followed out of the project."""
    parts = inside(rel).split('/')
    for n in range(1, len(parts)):
        f = '/'.join(parts[:n])
        parts[:n] = folders.setdefault(f.lower(), f).split('/')
    return '/'.join(parts)


def spellings(paths):
    """The `folders` of spelled() for the files a project has."""
    out = {}
    for rel in paths:
        for at in (i for i, c in enumerate(rel) if c == '/'):
            out.setdefault(rel[:at].lower(), rel[:at])
    return out


def without_extension(rel):
    end = Path(rel).suffix
    return rel[:-len(end)] if re.fullmatch(r'\.\w{1,16}', end) else rel


def with_capitals(stem, name):
    """Many paths are recorded in lower case; the object knows the capitals of its own name."""
    name, last = file_name(name.split('/')[-1]), Path(stem).name
    return stem[:len(stem) - len(last)] + name if name and name.lower() == last.lower() else stem


def file_name(text, limit=120):
    text = _part(RESERVED.sub('_', text).lstrip())
    while len(text.encode('utf-8', 'replace')) > limit:
        text = text[:-1]
    return _part(text)


def chosen_paths(file):
    """{"<asset file>/<path id>" in lower case: project path} of what --paths names."""
    try:
        d = json.loads(Path(file).read_text(encoding='utf-8-sig'))
    except OSError as e:
        raise SystemExit(f'--paths: {file} cannot be read ({e.strerror})') from None
    except ValueError as e:
        raise SystemExit(f'--paths: {file} is not JSON ({e})') from None
    if isinstance(d, dict) and isinstance(d.get('Files'), dict):                # an older form: {"Files": {asset file: {path id: path}}}
        d = {f'{f}/{pid}': rel for f, x in d['Files'].items() for pid, rel in x.items()}
    if not isinstance(d, dict) or not all(isinstance(rel, str) for rel in d.values()):
        raise SystemExit(f'--paths: {file} has to be of the form {{"<asset file>/<path id>": "Assets/..."}}')
    d = {k.lower(): rel.replace('\\', '/') for k, rel in d.items()}
    for k, rel in d.items():
        if not rel.startswith('Assets/') or inside(rel) != rel:
            raise SystemExit(f'--paths: "{rel}" for {k} is not a path below Assets/ that every system can write')
    return d


def _split(rel):
    """(folders, name, where a numbered folder goes): before a Resources folder, else right above the file."""
    *folders, name = rel.split('/')
    at = next((i for i, f in enumerate(folders) if i and f.lower() == 'resources'), len(folders))
    return folders, name, at


def numbered(rel, n):
    """The n-th other place for a file whose name is taken. Unity names an asset after its file, so the name has to stay and
    a folder keeps the two apart. Above a Resources folder, so that the path Resources.Load asks for stays too."""
    folders, name, at = _split(rel)
    return '/'.join([*folders[:at], str(n), *folders[at:], name])


def older_name(rel):
    """What this tool called the file at `rel` when it still numbered names (name_1.ext), or None if `rel` is in no numbered folder."""
    folders, name, at = _split(rel)
    at -= 1                                                    # the folder before Resources, or the file's own
    if at < 1 or not re.fullmatch(r'[1-9]\d*', folders[at]):
        return None
    stem, dot, ext = name.rpartition('.')
    if not dot:
        stem, ext = name, ''
    return '/'.join([*folders[:at], *folders[at + 1:], f'{stem}_{folders[at]}{dot}{ext}'])


def native(guid, main):
    return HEAD.format(guid) + f'NativeFormatImporter:\n  externalObjects: {{}}\n  mainObjectFileID: {main}\n' + TAIL


def prefab(guid):
    return HEAD.format(guid) + 'PrefabImporter:\n  externalObjects: {}\n' + TAIL


def default(guid, folder=False):
    return HEAD.format(guid) + ('folderAsset: yes\n' if folder else '') + 'DefaultImporter:\n  externalObjects: {}\n' + TAIL


def text_asset(guid):
    return HEAD.format(guid) + 'TextScriptImporter:\n  externalObjects: {}\n' + TAIL


def assembly_definition(guid):
    return HEAD.format(guid) + 'AssemblyDefinitionImporter:\n  externalObjects: {}\n' + TAIL


def script(guid, order=0):
    return HEAD.format(guid) + f'MonoImporter:\n  externalObjects: {{}}\n  serializedVersion: 2\n  defaultReferences: []\n  executionOrder: {order}\n  icon: {{instanceID: 0}}\n' + TAIL


def library(guid, orders=None, apart=False):
    """A managed DLL for every platform. `orders`: {full class name: execution order}; apart: only what names it sees its classes (Auto Referenced off)."""
    o = '  executionOrder:\n' + ''.join(f'    {k}: {v}\n' for k, v in sorted(orders.items())) if orders else '  executionOrder: {}\n'
    return HEAD.format(guid) + 'PluginImporter:\n  externalObjects: {}\n  serializedVersion: 2\n  iconMap: {}\n' + o + \
        '  defineConstraints: []\n  isPreloaded: 0\n  isOverridable: 0\n  isExplicitlyReferenced: ' + str(int(apart)) + '\n  validateReferences: 0\n  platformData:\n' \
        '  - first:\n      Any: \n    second:\n      enabled: 1\n      settings: {}\n' \
        '  - first:\n      Editor: Editor\n    second:\n      enabled: 1\n      settings:\n        DefaultValueInitialized: true\n' + TAIL


def native_library(guid, cpu='x86_64'):
    """A native Windows DLL: used in 64-bit Windows players and in the Windows editor."""
    return plugin(guid, 'Windows', 'Win64' if cpu == 'x86_64' else 'Win', cpu)


def mac_library(guid, folder=False):
    """A native macOS plugin, a .dylib or the folder of a .bundle: used in macOS players and in the macOS editor."""
    return plugin(guid, 'OSX', 'OSXUniversal', 'AnyCPU', folder)


def plugin(guid, system, target, cpu, folder=False):
    return HEAD.format(guid) + ('folderAsset: yes\n' if folder else '') + 'PluginImporter:\n  externalObjects: {}\n  serializedVersion: 2\n  iconMap: {}\n  executionOrder: {}\n  defineConstraints: []\n' \
        '  isPreloaded: 0\n  isOverridable: 1\n  isExplicitlyReferenced: 0\n  validateReferences: 1\n  platformData:\n' \
        '  - first:\n      Any: \n    second:\n      enabled: 0\n      settings: {}\n' \
        f'  - first:\n      Editor: Editor\n    second:\n      enabled: 1\n      settings:\n        CPU: {cpu}\n        DefaultValueInitialized: true\n        OS: {system}\n' \
        f'  - first:\n      Standalone: {target}\n    second:\n      enabled: 1\n      settings:\n        CPU: {cpu}\n' + TAIL


def sprite_image(guid, rects=()):
    """(a picture's meta, the fileIDs of its sprites), pixel for pixel: no compression, mip maps or size limit that could change
    it. rects: (x, y from the bottom, width, height) of each sprite, when the one sprite is not the whole picture."""
    fids = [21300000 + 2 * n for n in range(len(rects) or 1)]
    table, sheet = ' []\n', ''
    if rects:
        table, sheet = '\n', '  spriteSheet:\n    serializedVersion: 2\n    sprites:\n'
        for n, (rect, fid) in enumerate(zip(rects, fids)):
            name = f'part_{n}' if n else 'part'
            table += f'  - first:\n      213: {fid}\n    second: {name}\n'
            sheet += f'    - serializedVersion: 2\n      name: {name}\n      rect:\n        serializedVersion: 2\n' \
                + ''.join(f'        {k}: {v}\n' for k, v in zip(('x', 'y', 'width', 'height'), rect)) \
                + f'      alignment: 0\n      pivot: {{x: 0.5, y: 0.5}}\n      border: {{x: 0, y: 0, z: 0, w: 0}}\n      spriteID: {guid_for(f"{guid}/{name}")}\n      internalID: {fid}\n'
    return HEAD.format(guid) + 'TextureImporter:\n  internalIDToNameTable:' + table + '  externalObjects: {}\n  serializedVersion: 13\n  mipmaps:\n    enableMipMap: 0\n    sRGBTexture: 1\n  isReadable: 0\n' \
        '  maxTextureSize: 16384\n  textureSettings:\n    serializedVersion: 2\n    filterMode: 1\n    aniso: 1\n    wrapU: 1\n    wrapV: 1\n    wrapW: 1\n  nPOTScale: 0\n' \
        f'  spriteMode: {2 if rects else 1}\n  spriteMeshType: 0\n  alignment: 0\n  spritePivot: {{x: 0.5, y: 0.5}}\n  spritePixelsToUnits: 100\n  alphaUsage: 1\n  textureType: 8\n  textureShape: 1\n' \
        '  platformSettings:\n  - serializedVersion: 3\n    buildTarget: DefaultTexturePlatform\n    maxTextureSize: 16384\n    textureFormat: -1\n    textureCompression: 0\n' + sheet + TAIL, fids


def shader(guid):
    return HEAD.format(guid) + 'ShaderImporter:\n  externalObjects: {}\n  defaultTextures: []\n  nonModifiableTextures: []\n  preprocessorOverride: 0\n' + TAIL


def compute(guid):
    return HEAD.format(guid) + 'ComputeShaderImporter:\n  externalObjects: {}\n  preprocessorOverride: 0\n' + TAIL


def font(guid, tree, fallbacks=()):
    """fallbacks: project references to the fonts this one falls back on."""
    names = ''.join(f'  - {n}\n' for n in tree.get('m_FontNames', [])) or ''
    return HEAD.format(guid) + f"TrueTypeFontImporter:\n  externalObjects: {{}}\n  serializedVersion: 4\n  fontSize: {int(tree.get('m_FontSize') or 16)}\n  forceTextureCase: -2\n" \
        f"  characterSpacing: {tree.get('m_CharacterSpacing', 0)}\n  characterPadding: {tree.get('m_CharacterPadding', 1)}\n  includeFontData: 1\n" + \
        ('  fontNames:\n' + names if names else '  fontNames: []\n') + ('  fallbackFontReferences:\n' + ''.join(f'  - {x}\n' for x in fallbacks) if fallbacks else '  fallbackFontReferences: []\n') + '  customCharacters: \n' \
        f"  fontRenderingMode: {tree.get('m_FontRenderingMode', 0)}\n  ascentCalculationMode: 1\n  useLegacyBoundsCalculation: {int(tree.get('m_UseLegacyBoundsCalculation', 0))}\n" \
        f"  shouldRoundAdvanceValue: {int(tree.get('m_ShouldRoundAdvanceValue', 1))}\n" + TAIL


def audio(guid, tree, quality=1.0, fmt=1):
    """fmt: 0 PCM, 1 Vorbis, 2 ADPCM."""
    return HEAD.format(guid) + 'AudioImporter:\n  externalObjects: {}\n  serializedVersion: 7\n  defaultSettings:\n    serializedVersion: 2\n' \
        f"    loadType: {tree.get('m_LoadType', 0)}\n    sampleRateSetting: 0\n    sampleRateOverride: 44100\n    compressionFormat: {fmt}\n    quality: {quality:g}\n    conversionMode: 0\n" \
        f"    preloadAudioData: {int(tree.get('m_PreloadAudioData', 1))}\n  platformSettingOverrides: {{}}\n  forceToMono: 0\n  normalize: 0\n" \
        f"  loadInBackground: {int(tree.get('m_LoadInBackground', 0))}\n  ambisonic: {int(tree.get('m_Ambisonic', 0))}\n  3D: {int(tree.get('m_Legacy3D', 1))}\n" + TAIL


def video(guid):
    return HEAD.format(guid) + 'VideoClipImporter:\n  externalObjects: {}\n  serializedVersion: 2\n  frameRange: 0\n  startFrame: -1\n  endFrame: -1\n  colorSpace: 0\n  deinterlace: 0\n' \
        '  encodeAlpha: 0\n  flipVertical: 0\n  flipHorizontal: 0\n  importAudio: 1\n  targetSettings: {}\n' + TAIL


class Writer:
    """Writes files with their .meta, and a .meta for every new folder."""

    def __init__(self, root):
        self.root, self.folders = Path(root), set()

    def put(self, rel, data, meta=None):
        self.folder(Path(rel).parent)
        p = self.root / rel
        if isinstance(data, str):
            p.write_text(data, encoding='utf-8', errors='surrogateescape', newline='\n')
        else:
            p.write_bytes(data)
        if meta:
            Path(f'{p}.meta').write_text(meta, encoding='utf-8', newline='\n')

    def folder(self, rel):
        rel = Path(rel)
        if rel.anchor or '..' in rel.parts:
            raise ValueError(f'{rel} is not in the project')
        (self.root / rel).mkdir(parents=True, exist_ok=True)
        while rel.parts and rel.parts[0] == 'Assets' and len(rel.parts) > 1 and rel not in self.folders:
            self.folders.add(rel)
            m = self.root / f'{rel}.meta'
            if not m.exists():
                m.write_text(default(guid_for(rel.as_posix()), True), encoding='utf-8', newline='\n')
            rel = rel.parent
