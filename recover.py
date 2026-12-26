#!/usr/bin/env python3
"""Recover a complete Unity project from a built game.

  recover.py <game folder> <new project folder> [options]

Reads the folder that holds <Name>_Data and writes a project that opens in the same Unity version:
scenes, prefabs, every asset, code, packages, project settings and streaming files. Nothing from an
existing project is needed. Engine data is written as shipped (textures and meshes byte for byte,
numbers in the shortest form that reads back to the same bits), and whatever could not be recovered
is listed in recovery-report.json instead of being guessed.
"""
import hashlib, argparse, atexit, collections, functools, gc, json, os, re, shutil, struct, sys, tempfile, time, traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import broken, catalog, project_files as pf, unity_text as ut, unpack  # noqa: E402
import editor_forms as ef  # noqa: E402
import animation_names, binary_writer, game_settings, joining, mixers, outline, pipeline, raw_files, words, workers  # noqa: E402
from merge_assets import inline  # noqa: E402
from pairing import BUILTIN, IGNORED, Build, Hierarchy  # noqa: E402
import compare_player_data as cpd  # noqa: E402
from version import VERSION  # noqa: E402

EXT = {'GameObject': '.prefab', 'Material': '.mat', 'AnimationClip': '.anim', 'AnimatorController': '.controller', 'AnimatorOverrideController': '.overrideController', 'PhysicMaterial': '.physicMaterial',
       'PhysicsMaterial2D': '.physicsMaterial2D', 'RenderTexture': '.renderTexture', 'CustomRenderTexture': '.asset', 'TerrainLayer': '.terrainlayer', 'AvatarMask': '.mask', 'Flare': '.flare',
       'LightingSettings': '.lighting', 'AudioMixerController': '.mixer', 'SpriteAtlas': '.spriteatlas', 'GUISkin': '.guiskin', 'ShaderVariantCollection': '.shadervariants', 'BlendTree': '.asset', 'Font': '.fontsettings'}
# types Unity imports from a file of their own format: extension and file ID of the main object
RAW = {'Shader': ('.shader', 4800000), 'ComputeShader': ('.compute', 7200000), 'AudioClip': ('.ogg', 8300000), 'TextAsset': ('.txt', 4900000), 'Font': ('.ttf', 12800000), 'VideoClip': ('.mp4', 32900000)}
SKIP = {'PreloadData', 'AssetBundle', 'MonoScript', 'ResourceManager', 'AssetBundleManifest'}
# assets a scene file can hold itself; anything else found inside a level gets a file next to the scene
INSIDE = {'Mesh', 'Material', 'Texture2D', 'MonoBehaviour', 'PhysicMaterial', 'PhysicsMaterial2D', 'Sprite', 'RenderTexture', 'AnimationClip'}
# project-wide managers, which are written as project settings
ENGINE = {'GameManager', 'GlobalGameManager', 'LevelGameManager', 'TimeManager', 'AudioManager', 'InputManager', 'Physics2DSettings', 'GraphicsSettings', 'QualitySettings', 'PhysicsManager', 'TagManager',
          'BuildSettings', 'ScriptMapper', 'MonoManager', 'PlayerSettings', 'DelayedCallManager', 'NavMeshProjectSettings', 'VFXManager', 'UnityConnectSettings', 'StreamingManager', 'RuntimeInitializeOnLoadManager', 'EditorExtension', 'Component', 'Behaviour'}
LOCAL = re.compile(r'\{fileID: (-?\d+)\}')
DOCUMENT = re.compile(r'^--- !u!\d+ &(-?\d+)', re.M)
SETTINGS = {'OcclusionCullingSettings', 'RenderSettings', 'LightmapSettings', 'NavMeshSettings'}
MOVED_BODY = 'interpolated bodies'


class File:
    __slots__ = ('rel', 'guid', 'kind', 'main', 'source', 'objects', 'recipe', 'copies')

    def __init__(self, rel, guid, kind, main, source):
        self.rel, self.guid, self.kind, self.main, self.source, self.objects, self.copies = rel, guid, kind, main, source, [], []


def scene_numbers(text):
    """The numbers in a list such as 0,3,7-9."""
    out = []
    for part in filter(None, (x.strip() for x in text.split(','))):
        m = re.fullmatch(r'(\d+)(?:\s*-\s*(\d+))?', part)
        if not m:
            raise SystemExit(f'"{part}" is not a scene number; write them like 0,3,7-9')
        out += range(int(m[1]), int(m[2] or m[1]) + 1)
    return list(dict.fromkeys(out))


def tool_version():
    """A fingerprint of this tool's own code: an update compares it, because another version may write the same asset differently."""
    here = Path(__file__).resolve().parent
    files = sorted(p.relative_to(here).as_posix() for d in ('.', 'il2cpp', 'shader_rebuild', 'editor') for p in (here / d).glob('*') if p.suffix in ('.py', '.json', '.txt', '.cs', '.cginc', '.hlsl'))
    return hashlib.sha256(b''.join(f.encode() + (here / f).read_bytes().replace(b'\r\n', b'\n') for f in files)).hexdigest()[:12]


class Recover:
    OPENED = ('a', 't0', 'out', 'shipped', 'game', 'data', 'name', 'version', 'il2cpp', 'managed', 'codeless', 'size')        # what a fresh worker opens the game with

    def __init__(self, a):
        self.a, self.t0, self.codeless = a, time.time(), False
        self.workers = workers.Workers(self)
        self.out = Path(a.project).resolve()
        self.shipped = Path(a.game).resolve()            # the game's own folder; self.game has its files unpacked
        self.overrides = pf.chosen_paths(a.paths) if a.paths else {}             # what is wrong with the options is said before anything is done
        scene_numbers(a.scenes or '')
        temporary = self.out / '.unity-extractor/unpacked'
        if self.out.exists() and not self.out.is_dir():
            raise SystemExit(f'{self.out} is a file, not a folder')
        if unpack.in_use(self.out):
            raise SystemExit(f'{self.out} is not empty')
        self.step(0.0, 'Opening the game')
        atexit.register(self.tidy, temporary, os.getpid())
        self.game = unpack.loose(self.shipped, temporary)
        self.data = cpd.data_dir(self.game)
        self.name = unpack.game_name(self.data)
        self.version = game_settings.unity_version(self.data)
        self.size = sum(p.stat().st_size for p in self.data.rglob('*') if p.is_file())
        self.il2cpp = any((self.shipped / n).exists() for n in ('GameAssembly.dll', 'GameAssembly.so', 'Contents/Frameworks/GameAssembly.dylib')) or (self.data / 'il2cpp_data').exists()
        self.log(f'{self.name}: Unity {self.version}, {"Il2Cpp" if self.il2cpp else "Mono"}')
        self.managed, self.methods, self.inert = self.data / 'Managed', {}, set()
        self.missing, self.stats, self.notes = collections.Counter(), collections.Counter(), collections.defaultdict(list)
        if self.il2cpp:
            self.step(0.01, 'Recovering code from the machine code')
            self.managed = self.from_il2cpp()
        self.open()
        if self.codeless:
            a.no_join = True                                # without their values, different assets would pass for copies
        self.at, self.files, self.taken, self.same = {}, {}, set(), {}
        self.folders = {f.lower(): f for f in ('Assets', 'Assets/Editor', 'Assets/Plugins', 'Assets/Resources', 'Assets/Scripts', 'Assets/StreamingAssets')}
        self.h, self.script_refs, self.words, self.field_names = {}, {}, {}, {}
        self.names = ef.PathNames()
        self.skip_plugins = {x.strip().lower() for x in (a.skip_plugins or '').split(',') if x.strip()}
        self.ready()

    def tidy(self, temporary, pid):
        """At the end of the run the unpacked game goes. Windows deletes no file that is still mapped, so what was read from it goes first."""
        if os.getpid() == pid and temporary.exists():
            sys.last_exc = sys.last_value = sys.last_traceback = None            # an error that ended the run holds on to all it went through
            vars(self).clear()
            broken.forget()
            gc.unfreeze()
            gc.collect()
            shutil.rmtree(temporary, True)

    def open(self):
        """Opens the game: here, and in every worker that does not share this process's memory."""
        broken.install()
        ut.set_version(self.version)
        self.w = pf.Writer(self.out)
        self.b = Build(self.game, None, True, self.version, self.managed if self.il2cpp else None)
        if self.codeless:
            broken.headers_only()
            self.b.codeless = self.b.side.generator.codeless = True

    def ready(self):
        ut.NAME_OF = self.property_name

    def log(self, text):
        print(f'[{time.time() - self.t0:6.0f}s] {text}', flush=True)

    def from_il2cpp(self):
        """DLLs like those of a Mono build, made from the game's metadata and machine code."""
        sys.path.insert(0, str(Path(__file__).resolve().parent / 'il2cpp'))
        import managed
        folder = Path(tempfile.mkdtemp(prefix='recover-il2cpp-'))
        atexit.register(shutil.rmtree, folder, True)
        where = managed.find(self.shipped, self.data)
        try:
            if where is None:
                raise ValueError('its GameAssembly library or global-metadata.dat is missing')
            table = json.loads((Path(__file__).parent / 'package_scripts.json').read_text(encoding='utf-8'))
            closed = None if getattr(self.a, 'originals', None) else {a for t in table.values() for a in t['assemblies']}        # an original release opens nothing
            self.methods, problems = managed.rebuild(*where, folder, self.a.jobs, self.log, closed=closed)
            self.inert = {c for r in self.methods.values() for c in r.pop('inert')}
        except Exception as e:  # noqa: BLE001 -- the assets do not depend on the code
            why = str(e) if isinstance(e, ValueError) else f'{type(e).__name__} {e}'
            if isinstance(e, (struct.error, IndexError)):          # a table that ends early: the library's words say nothing
                why = f'global-metadata.dat or the GameAssembly library is empty, cut short or damaged ({why})'
            if 'metadata version' in why:
                why += f'; this tool reads Il2Cpp metadata of versions {managed.READS}'
            why = f'{why}. Scenes, prefabs and assets are recovered without it: ' \
                  'MonoBehaviours keep their name and place, but have no script and none of their values, unless the game\'s data says itself how they are laid out'
            self.log(f'Il2Cpp: no code, as {why}')
            self.notes['code not recovered'].append(why)
            self.codeless = True
            shutil.rmtree(folder, True)
            folder.mkdir()
            return folder
        for p in problems:
            self.notes['assembly not rebuilt'].append(p)
        return folder

    def step(self, share, text):
        """How far the work is, for the window (app.py)."""
        if os.environ.get('UNITY_EXTRACTOR_PROGRESS'):
            print(f'@{share:.3f} {text}', flush=True)

    # ---- planning ------------------------------------------------------------------------------
    def plan(self):
        side, ggm = self.b.side, self.b.side.file('globalgamemanagers')
        by = {o.type.name: o for o in ggm.objects.values()}
        listed = broken.tree(by['BuildSettings'])
        numbers = sorted(int(p.name[5:]) for p in self.data.glob('level*') if p.name[5:].isdigit())
        self.scenes = listed['scenes'] if listed else [f'Assets/Scenes/level{i}.unity' for i in numbers]         # their names are lost with that object
        self.given = {}                       # (file, path id) -> path the game itself records
        self.bare = set()                     # those of them that come without an extension
        self.variants = collections.defaultdict(list)       # shader -> its other copies
        if 'ResourceManager' in by:
            for path, p in (broken.tree(by['ResourceManager']) or {'m_Container': ()})['m_Container']:
                t = self.b.target(ggm, p)
                if t and t[1] is not None and (t[1].name, t[2]) not in self.given:
                    self.given[(t[1].name, t[2])] = f'Assets/Resources/{path}'
                    self.bare.add((t[1].name, t[2]))
        self.catalog = []
        for f in sorted((self.data / 'StreamingAssets').rglob('catalog*.json')) if (self.data / 'StreamingAssets').exists() else ():
            try:
                self.catalog += catalog.decode(f)
            except Exception as e:  # noqa: BLE001
                self.notes['addressables catalog not readable'].append(f'{f.name}: {type(e).__name__} {e}')
        if not self.catalog:
            for f in sorted((self.data / 'StreamingAssets').rglob('catalog*.bin')):
                self.notes['addressables catalog not readable'].append(f'{f.name}: it is in the binary form of newer Addressables versions, which this tool does not know yet. '
                                                                       'Its assets come back from their bundles, but their addresses, labels and original GUIDs are lost')
        for rel, why in side.bundles_left:
            self.notes['asset bundle not read'].append(f'{rel}: {why}')
        for rel in side.own_bundles:
            self.notes['asset bundle also written as assets: the game still loads the shipped file, so changes to them show only once the bundle is built again'].append(rel)
        entry = {r['internal'].lower(): r for r in self.catalog}
        self.catalog_file = {}
        for sf in side.bundle_files:
            for o in sf.objects.values():
                if o.type.name == 'AssetBundle':
                    for path, info in (broken.tree(o) or {'m_Container': ()})['m_Container']:
                        p = info['asset']
                        if p['m_FileID'] or not p['m_PathID']:
                            continue
                        r = entry.get(path.lower())
                        k = (sf.name, p['m_PathID'])
                        rel = r['internal'] if r else path
                        if not rel.lower().startswith('assets/'):
                            rel = 'Assets/' + (rel if '.' in rel.rsplit('/', 1)[-1] else f'AssetBundles/{rel}')
                        if k not in self.given:
                            self.given[k] = 'Assets/' + rel[7:]
                        if r and r['guid']:
                            self.catalog_file.setdefault(k, r)
        self.shared = [side.file(p.name) for p in sorted(self.data.iterdir(), key=lambda p: (p.name != 'resources.assets', len(p.name), p.name)) if p.suffix == '.assets'] + list(side.bundle_files)
        self.log(f'{len(self.scenes)} scenes, {len(self.shared)} asset files, {len(self.given)} assets with a recorded path')
        self.picked()                                  # a wrong scene number is said now, not after minutes
        for sf in self.shared:
            self.h[sf.name] = Hierarchy(self.b, sf)
            self.names.add(self.h[sf.name])
        paths, lost = ef.learn_names(self.names, self.words, self.shared, self.strings, ef.scene_files(side))
        self.log(f'{sum(len(s.objects) for s in self.shared)} shared objects read; {len(paths) - len(lost)} of {len(paths)} animated paths found')
        self.loops = ef.looping_placeholders(self.b, self.shared)
        self.scene_guids = game_settings.scene_guids(self.shared)
        self.scene_files = {}
        for k, rel in self.given.items():
            if k not in self.bare:                          # Resources paths are recorded in lower case: the others know the capitals
                self.spell(rel)
        for i, rel in enumerate(self.scenes):
            rel = self.free(rel if rel.startswith('Assets/') else f'Assets/Scenes/{Path(rel).name}')
            self.scene_files[i] = (rel, self.scene_guids.get(self.scenes[i]) or pf.guid_for(rel))
        if not self.a.no_join:
            joining.join(self)
        self.batched, self.unmerged = {}, set()
        separate = None
        if not self.a.no_separate:
            try:
                import separate
            except (ImportError, KeyError):
                self.log('static meshes: numpy is not installed, so objects stay in their merged meshes')
        if separate:
            separate.find(self, self.picked())
        self.assign()
        if separate:
            separate.place(self, File)
        self.log(f'{len(self.files)} asset files planned: {dict(collections.Counter(f.kind for f in self.files.values()))}')

    def map(self, func, items):
        """func(self, item) for every item, spread over the worker processes."""
        with self.workers.run(func, items) as results:
            for result, notes in results:
                broken.add(notes)
                yield result

    def picked(self):
        got = range(len(self.scenes)) if self.a.scenes is None else scene_numbers(self.a.scenes)
        if any(not 0 <= i < len(self.scenes) for i in got):
            raise SystemExit(f'this game has scenes 0 to {len(self.scenes) - 1}; --scenes asks for {self.a.scenes}')
        return sorted(got, key=lambda i: -(self.data / f'level{i}').stat().st_size)

    # ---- a file, GUID and file ID for every object ----------------------------------------------
    def stem(self, k):
        """The recorded path of an asset without its extension."""
        rel = self.given[k]
        return rel if k in self.bare or not re.fullmatch(r'\.\w{1,16}', Path(rel).suffix) else rel[:-len(Path(rel).suffix)]

    def spell(self, rel):
        """Folders whose names differ only in capitals are one folder to Unity: all paths use the spelling seen first.
        What the game's data records is not followed out of the project."""
        parts = pf.inside(rel).split('/')
        for n in range(1, len(parts)):
            f = '/'.join(parts[:n])
            parts[:n] = self.folders.setdefault(f.lower(), f).split('/')
        return '/'.join(parts)

    def free(self, rel):
        rel = first = self.spell(rel)
        n = 0
        while rel.lower() in self.taken:
            n += 1
            rel = self.spell(pf.numbered(first, n))
        self.taken.add(rel.lower())
        return rel

    def place(self, sf, pid, ext):
        k = (sf.name, pid)
        t = sf.objects[pid].type.name
        chosen = self.overrides.get(f'{sf.name}/{pid}'.lower())
        if chosen:
            return self.free(chosen)
        if k in self.given:
            stem = self.stem(k)
            shown = pf.file_name(self.b.ident(sf, pid)[1].split('/')[-1]) if t != 'MonoScript' else ''
            if shown and shown.lower() == Path(stem).name.lower():                      # Resources paths are recorded in lower case; the object knows its capitals
                stem = stem[:len(stem) - len(Path(stem).name)] + shown
            return self.free(stem + ext)
        i = self.b.ident(sf, pid)
        name = pf.file_name(i[1].split('/')[-1] if t == 'Shader' else i[1]) or t
        folder = t
        if t == 'Shader' and '/' in i[1]:
            folder += '/' + '/'.join(pf.file_name(x) for x in i[1].split('/')[:-1])
        elif t == 'MonoBehaviour':
            folder = 'ScriptableObject/' + pf.file_name(i[2].split('.')[-1] or 'Unknown')
        elif t == 'GameObject':
            folder = 'Prefab'
        return self.free(f'Assets/{folder}/{name}{ext}')

    def new_file(self, sf, pid, kind, ext, main):
        rel = self.place(sf, pid, ext)
        r = self.catalog_file.get((sf.name, pid))
        guid = r['guid'] if r and r['guid'] not in self.files else pf.guid_for(rel)
        if r and guid == r['guid']:
            r['project'] = rel
        f = self.files[guid] = File(rel, guid, kind, main, sf.name)
        return f

    def extension(self, kind, sf, p, default):
        """The file extension an asset's own data asks for."""
        try:
            return kind(self.b, sf, p)
        except Exception as e:  # noqa: BLE001 -- it is not written then, and named
            broken.note(sf.objects[p], e)
            return default

    def assign(self):
        at_path = {}
        for sf in self.shared:
            h, top = self.h[sf.name], {}
            for g in h.go:
                if (sf.name, g) in self.same:
                    continue
                r = g
                while True:
                    up = h.father.get(h.transform.get(r), 0)
                    if not up or up not in h.t_go:
                        break
                    r = h.t_go[up]
                if r not in top:
                    top[r] = self.new_file(sf, r, 'prefab', '.prefab', r)
                f = top[r]
                for q in [g] + [c for c in h.go[g][1] if c in sf.objects]:
                    fid = q if not 0 < q < 4 else q + (1 << 40)                     # Unity keeps the first ids of a prefab for itself
                    self.at[(sf.name, q)] = (fid, f.guid, 3)
                    f.objects.append((sf.name, q, fid))
            owner = {}                                                        # behaviours of a state machine live in the controller's file
            for p in h.rest:
                if sf.objects[p].type.name == 'AnimatorController':
                    for v in broken.tree(sf.objects[p], {}).get('m_StateMachineBehaviours', ()):
                        if not v['m_FileID'] and v['m_PathID'] in sf.objects:
                            owner[v['m_PathID']] = p
                elif sf.objects[p].type.name in mixers.PARTS:                  # and groups and snapshots in their mixer's
                    v = broken.tree(sf.objects[p], {}).get('m_AudioMixer', {'m_FileID': 0, 'm_PathID': 0})
                    if not v['m_FileID'] and v['m_PathID'] in sf.objects:
                        owner[p] = v['m_PathID']
            parts = collections.defaultdict(list)                             # a font asset with its texture and material was one file, like every object with others inside
            for p in h.rest:
                if (sf.name, p) in self.given and (sf.name, p) not in self.same and sf.objects[p].type.name not in RAW:
                    parts[self.stem((sf.name, p)).lower()].append(p)
            for stem, v in parts.items():
                main = [p for p in v if sf.objects[p].type.name == 'MonoBehaviour' and self.b.ident(sf, p)[1].lower() == stem.split('/')[-1]]
                if len(main) == 1:
                    owner.update({p: main[0] for p in v if p != main[0] and p not in owner})
            rest = sorted(h.rest, key=lambda p: (p in owner, sf.objects[p].type.name == 'Sprite'))
            for p in rest:
                o = sf.objects[p]
                t, k = o.type.name, (sf.name, p)
                if t in SKIP or k in self.same or k in self.unmerged or t in ENGINE or ((t.endswith('Settings') or t.endswith('Manager')) and t != 'LightingSettings'):
                    continue
                if t in RAW and not (t == 'Font' and self.extension(raw_files.font_ext, sf, p, '.ttf') == '.fontsettings'):
                    f = self.new_file(sf, p, 'raw', RAW[t][0], RAW[t][1])
                    if t in raw_files.EXTENSION:
                        old = f.rel
                        ext = self.extension(raw_files.EXTENSION[t], sf, p, RAW[t][0])
                        if ext != RAW[t][0]:
                            self.taken.discard(old.lower())
                            f.rel = self.free(old[:-len(RAW[t][0])] + ext)
                            if f.guid == pf.guid_for(old):
                                del self.files[f.guid]
                                f.guid = pf.guid_for(f.rel)
                                self.files[f.guid] = f
                    f.objects.append((sf.name, p, f.main))
                    self.at[k] = (f.main, f.guid, 3)
                    continue
                fid, path = o.type.value * 100000, self.given.get(k, '').lower()
                f = at_path.get(path) if path and t == 'Sprite' else None        # a sprite and its texture were one file
                if p in owner and (sf.name, owner[p]) in self.at:
                    f = self.files[self.at[(sf.name, owner[p])][1]]
                if f is None:
                    f = self.new_file(sf, p, 'native', EXT.get(t, '.asset'), fid)
                    if path and t == 'Texture2D':
                        at_path.setdefault(path, f)
                else:
                    used = {x[2] for x in f.objects}
                    while fid in used:
                        fid += 2
                f.objects.append((sf.name, p, fid))
                self.at[k] = (fid, f.guid, 2)
        for k, main in self.same.items():
            if main in self.at:
                self.at[k] = self.at[main]
        ef.plan_cutouts(self, File)

    # ---- references ------------------------------------------------------------------------------
    def script(self, sf, pid):
        k = (sf.name, pid)
        if k not in self.script_refs:
            o = broken.tree(sf.objects[pid])
            if o is None:
                return '{fileID: 0}'
            self.script_refs[k] = self.code.ref(o['m_AssemblyName'], o['m_Namespace'], o['m_ClassName']) if self.code else None
            if self.script_refs[k] is None:
                self.missing[f"script {o['m_AssemblyName']} {o['m_Namespace']}.{o['m_ClassName']}"] += 1
        return self.script_refs[k] or '{fileID: 0}'

    def refs(self, sf, home, local=None):
        """Turns a shipped reference into project text, for a file whose GUID is `home`."""
        def f(v, node=None):
            if 'raw' in v:
                return v['raw']
            t = self.b.target(sf, v)
            if t is None:
                return '{fileID: 0}'
            if t[1] is None:
                if t[0] in BUILTIN:
                    return '{fileID: %d, guid: %s, type: 0}' % (t[2], BUILTIN[t[0]])
                self.missing[f'file not shipped: {t[0]}'] += 1
                return '{fileID: 0}'
            if local is not None and t[1] is sf:
                s = local.get(t[2])
                if s:
                    return '{fileID: %d}' % s[0] if s[1] == home else '{fileID: %d, guid: %s, type: %d}' % s
                if t[2] in sf.objects and sf.objects[t[2]].type.name != 'MonoScript':      # a scene file may hold script records
                    return '{fileID: %d}' % t[2]
            o = t[1].objects.get(t[2])
            if o is None:
                self.missing['object not shipped'] += 1
                return '{fileID: 0}'
            if o.type.name == 'MonoScript':
                return self.script(t[1], t[2])
            s = self.at.get((t[1].name, t[2]))
            if s is None:
                self.missing[f'{o.type.name} without a file'] += 1
                return '{fileID: 0}'
            return '{fileID: %d}' % s[0] if s[1] == home else '{fileID: %d, guid: %s, type: %d}' % s
        return f

    # ---- writing -----------------------------------------------------------------------------------
    def plain(self, sf, pid):
        """One shipped object with this tool's own repairs applied."""
        tree = inline(self.b, sf, sf.objects[pid].type.name, self.b.tree(sf, pid))
        if self.batched and sf.name.startswith('level'):
            import separate
            tree = separate.change(self, int(sf.name[5:]), pid, tree)
        return tree

    def docs(self, sf, pid, fid, guid, ref):
        """[(file id, text)] of one shipped object; nothing for one that cannot be written."""
        try:
            return self.written(sf, pid, fid, guid, ref)
        except Exception as e:  # noqa: BLE001 -- only this object is left out, and named
            broken.note(sf.objects[pid], e)
            return []

    def written(self, sf, pid, fid, guid, ref):
        obj = sf.objects[pid]
        t, node = obj.type.name, None
        try:
            tree = self.plain(sf, pid)
        except Exception as e:  # noqa: BLE001
            broken.note(obj, e)
            if t != 'MonoBehaviour':
                return []
            head = obj.parse_monobehaviour_head()
            g = lambda p: {'m_FileID': p.m_FileID, 'm_PathID': p.m_PathID}
            tree = {'m_GameObject': g(head.m_GameObject), 'm_Enabled': head.m_Enabled, 'm_Script': g(head.m_Script), 'm_Name': head.m_Name}
            node = ut.editor_layout(obj.type.value)                    # the script's own layout is what could not be had
        if t == 'AnimatorController':
            return ef.controller_docs(tree, guid, ref, self.names, lambda why: self.notes['controller simplified'].append(f"{tree['m_Name']}: {why}"))
        if t == 'AnimationClip':
            return ef.clip_docs(fid, self.b.node(sf, pid), ef.with_loop(tree, (sf.name, pid) in self.loops), ref, self.names, lambda why: self.notes['animation incomplete'].append(f"{tree['m_Name']}: {why}"), lambda v: self.fields(sf, v))
        if t == 'AudioMixerController' or t in mixers.PARTS:
            mixer = tree if t == 'AudioMixerController' else sf.objects[tree['m_AudioMixer']['m_PathID']].read_typetree()
            return mixers.docs(t, fid, tree, mixer, guid, ref, self.strings, lambda why: self.notes['mixer simplified'].append(f"{mixer['m_Name']}: {why}"))
        if t == 'TerrainData':
            tree, moved, lost = ef.terrain_trees(tree)
            if moved:
                self.notes['terrain tree at the far edge moved in by one step, where Unity would drop it on import'].append(f"{tree['m_Name']}: {moved}")
            if lost:
                self.notes['terrain tree of a kind the terrain does not list: Unity removes it on import'].append(f"{tree['m_Name']}: {lost}")
        if t == 'Rigidbody' and tree.get('m_Interpolate') and int(self.version.split('.')[0]) < 2022:
            self.stats[MOVED_BODY] += 1
        if t == 'SpriteAtlas':
            tree = ef.atlas_tree(self, sf, tree)
        elif t == 'Sprite' and (sf.name, pid) in getattr(self, 'cutouts', ()):
            tree = ef.with_cutouts(self, (sf.name, pid), tree)
        node = node or self.b.node(sf, pid)
        if self.codeless and t == 'MonoBehaviour' and tree.keys() <= {'m_GameObject', 'm_Enabled', 'm_Script', 'm_Name', 'm_ObjectHideFlags'}:
            self.stats['MonoBehaviour without its values'] += 1
        ut.numbered.clear()
        text = ut.document(obj.type.value, fid, node, tree, ref)
        for why in dict.fromkeys(why for _, why in ut.numbered):
            self.notes[f'PropertyName: {why}'].append(f'{t} {pid} in {sf.name}: {", ".join(dict.fromkeys(f for f, w in ut.numbered if w == why))}')
        return [(fid, ef.sprite_key(text, tree) if t == 'Sprite' else text)]

    def strings(self):
        """Every string in the game's code, read once."""
        if not hasattr(self, 'code_words'):
            folder = self.managed
            self.code_words = words.code_strings(sorted(folder.glob('*.dll'))) if folder.is_dir() else set()
        return self.code_words

    def property_name(self, number):
        """(a name with this PropertyName number, None or why it is not the original): looked up among everything the build
        names; where that does not give exactly one, a made-up name that has the number, so that the rebuilt game finds the same."""
        if not hasattr(self, 'by_number'):
            paths = (part for path in self.names.names.values() for part in path.split('/'))
            found = (*self.words.values(), *self.names.properties.values(), *paths)
            self.by_number = animation_names.by_number([*self.strings(), *(s for s in found if not s.startswith(('unknown_', '_unknown_')))])
        number &= 0xffffffff
        name = self.by_number.get(number)
        if isinstance(name, str):
            return name, None
        why = 'two names in the build give the same number, so neither was chosen; a made-up name that gives it too was written' if name else \
            'the build keeps only a number made from the name, and no name in it gives the number; a made-up name that does was written'
        return self.names.made_up(number, 'unknown_'), why

    def fields(self, sf, v):
        """{CRC32: name} of the fields a script serializes; for None, of every animator parameter in the game."""
        if v is None:
            return self.words
        return ef.script_fields(self.b, sf, v, self.field_names)

    def compact(self, f):
        """Large textures and meshes go in Unity's binary form: the same bytes, half the size of text."""
        (name, pid, fid), = f.objects
        sf = self.b.side.env.get_cab(name) or self.b.side.file(name)
        o = sf.objects[pid]
        if self.a.text or o.type.name not in ('Texture2D', 'Texture2DArray', 'Texture3D', 'Cubemap', 'CubemapArray', 'Mesh'):
            return False
        tree = inline(self.b, sf, o.type.name, o.read_typetree())
        if max(len(tree.get('image data', b'')), len(tree.get('m_VertexData', {}).get('m_DataSize', b''))) < binary_writer.LIMIT:
            return False
        self.w.put(f.rel, binary_writer.asset(self.version, o.type.value, fid, o._get_typetree_node(), tree), pf.native(f.guid, f.main))
        self.stats['native files'] += 1
        return True

    def linked(self, rel, text):
        """Checks what was written: a reference inside a file must lead to an object of that file."""
        lost = {int(x) for x in LOCAL.findall(text)} - {int(x) for x in DOCUMENT.findall(text)} - {0}
        if lost:
            self.missing['object of the same file not written'] += len(lost)
            self.notes['references into nothing'].append(f'{rel}: {len(lost)}, first {sorted(lost)[:5]}')
        return self.code.in_text(text) if self.code else text

    @staticmethod
    def watched(ref, owner, asked):
        """ref(), noting which objects of prefab instances are referred to."""
        def f(v, node=None):
            if not v.get('m_FileID', 1) and v['m_PathID'] in owner:
                asked.add(v['m_PathID'])
            return ref(v, node)
        return f

    def instances(self, sf, copies, owner, asked, plain, ref):
        """The documents of prefab instances and of the stand-ins for their objects."""
        docs = [outline.instance(self, c, ref({'m_FileID': 0, 'm_PathID': c.parent})[9:-1], ref) for c in copies]
        for p in sorted(asked):
            s = sf.objects[p].parse_monobehaviour_head().m_Script if sf.objects[p].type.name == 'MonoBehaviour' else None
            docs.append(outline.stripped(self, sf, owner[p], p, plain({'m_FileID': s.m_FileID, 'm_PathID': s.m_PathID}) if s else ''))
        self.stats['prefab instances'] += len(copies)
        self.stats['objects in prefab instances'] += len(owner)
        return docs

    def write_file(self, f):
        if f.kind == 'made':
            self.w.put(f.rel, self.linked(f.rel, f.recipe), pf.prefab(f.guid))
            self.stats['new prefabs'] += 1
            return
        if f.kind == 'cutout':
            ef.write_cutout(self, f)
            return
        if f.kind == 'mesh':
            import separate
            separate.write(self, f)
            return
        if len(f.objects) == 1 and self.compact(f):
            return
        docs, asked = [], set()
        owner = {p: c for c in f.copies for p in c.pairs}
        gone = []
        for name, pid, fid in f.objects:
            sf = self.b.side.env.get_cab(name) or self.b.side.file(name)
            plain = ref = self.refs(sf, f.guid)
            if owner:
                ref = self.watched(plain, owner, asked)
            if f.kind == 'raw':
                raw_files.write(self, sf, pid, f)
                self.stats[f'raw {sf.objects[pid].type.name}'] += 1
                return
            got = self.docs(sf, pid, fid, f.guid, ref)
            docs += got
            if not got:
                gone.append(fid)
        docs = [(i, broken.unlisted(d, gone)) for i, d in docs]
        if not docs and not f.copies:                     # a variant can be nothing but its instance
            return
        if f.kind == 'prefab':
            docs.sort(key=lambda d: not d[1].startswith('--- !u!1 '))
            if owner:
                if not f.objects:
                    sf = self.b.side.env.get_cab(f.source) or self.b.side.file(f.source)
                    plain = self.refs(sf, f.guid)
                    ref = self.watched(plain, owner, asked)
                docs += [(0, d) for d in self.instances(sf, f.copies, {p: c for p, c in owner.items() if p in sf.objects}, asked, plain, ref)]
                self.stats['prefabs inside prefabs'] += len(f.copies)
        self.w.put(f.rel, self.linked(f.rel, ut.HEADER + ''.join(d for _, d in docs)), pf.prefab(f.guid) if f.kind == 'prefab' else pf.native(f.guid, f.main))
        self.stats[f'{f.kind} files'] += 1

    def write_scene(self, i):
        rel, guid = self.scene_files[i]
        sf = self.b.side.file(f'level{i}')
        stem = rel[:-len('.unity')]
        light_rel = f'{stem}/LightingData.asset'
        light, local, side = pf.guid_for(light_rel), {}, {}
        for pid, o in sf.objects.items():
            t = o.type.name
            if t == 'LightProbes':
                local[pid] = (25800000, light, 2)
            elif not t in ENGINE and t not in SKIP and t not in INSIDE and t not in SETTINGS and self.asset(sf, o, pid):
                base = pf.file_name(self.b.ident(sf, pid)[1]) or t
                r = self.free(f'{stem}/{base}{EXT.get(t, RAW.get(t, (".asset",))[0])}')
                g = pf.guid_for(r)
                fid = RAW[t][1] if t in RAW else o.type.value * 100000 if t != 'LightingSettings' else 850595691
                local[pid] = (fid, g, 3 if t in RAW else 2)
                side[pid] = File(r, g, 'raw' if t in RAW else 'native', fid, sf.name)
        ref, docs, sky, settings = self.refs(sf, guid, local), [], {}, {}
        hierarchy, copies = outline.find(self, sf, functools.lru_cache(4096)(lambda p: self.plain(sf, p))) if self.prefabs else (outline.Tree(self, sf), [])
        owner, asked, gone = {}, set(), []
        for c in copies:
            for p in c.pairs:
                if p in sf.objects:
                    owner[p] = c
                    local[p] = (outline.object_id(c, c.source.file_id(self, c.pairs[p])), guid, 0)
        if copies:
            plain_ref, ref = ref, self.watched(ref, owner, asked)
        for pid, o in sorted(sf.objects.items()):
            t = o.type.name
            if t in SKIP or pid in local or pid in owner or t in ENGINE:
                continue
            if t in ('RenderSettings', 'LightmapSettings'):
                try:
                    tree = self.b.tree(sf, pid)
                except Exception as e:  # noqa: BLE001 -- Unity gives the scene its default settings
                    broken.note(o, e)
                    continue
                if t == 'RenderSettings':
                    sky = tree
                else:
                    settings = tree
                    tree = {**tree, 'm_GIWorkflowMode': 1, 'm_LightingDataAsset': {'raw': '{fileID: 112000000, guid: %s, type: 2}' % light}}
                docs.append(ut.document(o.type.value, pid, self.b.node(sf, pid), tree, ref))
                continue
            got = self.docs(sf, pid, pid, guid, ref)
            docs += [d for _, d in got]
            if not got:
                gone.append(pid)
        docs = [broken.unlisted(d, gone) for d in docs]
        if copies:
            docs += self.instances(sf, copies, owner, asked, plain_ref, ref)
        if hierarchy.roots and self.lists_roots:
            docs.append('--- !u!1660057539 &9223372036854775807\nSceneRoots:\n  m_ObjectHideFlags: 0\n  m_Roots:\n' + ''.join('  - {fileID: %d}\n' % (owner[p].id if p in owner else p) for p in hierarchy.roots))
        self.w.put(rel, self.linked(rel, ut.HEADER + ''.join(docs)), pf.default(guid))
        tree, extra = game_settings.lighting(self.b, sf, sky, settings, guid), ''
        for x in tree['m_LightmappedRendererDataIDs'] + tree['m_BakedReflectionProbes']:             # an object of an instance is known by its prefab's id plus the instance
            c = owner.get(x['targetObject'])
            if c:
                x['targetObject'], x['targetPrefab'] = c.source.file_id(self, c.pairs[x['targetObject']]), c.id
        for pid, s in local.items():
            if pid in owner:
                continue
            r = self.refs(sf, s[1], local)
            if pid in side:
                if side[pid].kind == 'raw':
                    try:
                        raw_files.write(self, sf, pid, side[pid])
                    except Exception as e:  # noqa: BLE001
                        broken.note(sf.objects[pid], e)
                else:
                    d = self.docs(sf, pid, s[0], s[1], r)
                    if d:
                        self.w.put(side[pid].rel, self.linked(side[pid].rel, ut.HEADER + ''.join(x for _, x in d)), pf.native(s[1], s[0]))
            else:
                d = self.docs(sf, pid, s[0], s[1], r)
                if d:
                    tree['m_LightProbes'] = {'m_FileID': 0, 'm_PathID': pid}
                    extra += ''.join(x for _, x in d)
        self.w.put(light_rel, self.linked(light_rel, ut.HEADER + ut.document(1120, 112000000, ut.editor_layout(1120), tree, self.refs(sf, light, local)) + extra), pf.native(light, 112000000))
        self.stats['scenes'] += 1
        self.stats['scene objects'] += len(docs)
        self.b.side.unload(f'level{i}')

    def asset(self, sf, o, pid):
        """True for an object that is not part of the scene's hierarchy."""
        if not hasattr(self, 'owned') or self.owned[0] != sf.name:
            own = set()
            for q, x in sf.objects.items():
                if x.type.name == 'GameObject':
                    own.add(q)
                    own.update((c['component'] if 'component' in c else c)['m_PathID'] for c in broken.tree(x, {'m_Component': ()})['m_Component'])
            self.owned = (sf.name, own)
        return pid not in self.owned[1]

    # ---- workers -------------------------------------------------------------------------------------
    def job(self, item):
        before = (collections.Counter(self.missing), collections.Counter(self.stats))
        self.notes = collections.defaultdict(list)
        t = time.time()
        try:
            if item[0] == 'scene':
                self.write_scene(item[1])
            else:
                for g in item[1]:
                    f = self.files[g]
                    try:
                        self.write_file(f)
                    except Exception as e:  # noqa: BLE001 -- one bad asset must not lose the others
                        self.notes['asset not written'].append(f'{f.rel}: {type(e).__name__} {str(e)[:200]}')
        except Exception:  # noqa: BLE001
            self.notes['scene not written'].append(f'{self.scenes[item[1]]}: {traceback.format_exc()[-600:]}')
        self.notes['object not readable'] += [line for _, line in broken.take()]
        gc.collect()
        return item[0], item[1] if item[0] == 'scene' else len(item[1]), time.time() - t, self.missing - before[0], self.stats - before[1], dict(self.notes)

    def apart(self, item):
        """job() in this process, without its counts being taken twice."""
        kept = self.missing, self.stats, self.notes
        self.missing, self.stats = collections.Counter(), collections.Counter()
        try:
            return self.job(item)
        finally:
            self.missing, self.stats, self.notes = kept

    def write(self):
        todo = []
        todo += [('scene', i) for i in self.picked()]
        if not self.a.no_assets:
            groups = collections.defaultdict(list)
            for g, f in self.files.items():
                if not self.a.limit or {f.source, f.kind} & set(self.a.limit.split(',')):
                    groups[f.source].append(g)
            for source, l in groups.items():
                todo += [('files', l[i:i + 150]) for i in range(0, len(l), 150)]
        done, count, last, single = 0, len(todo), time.time(), []

        def lost(item, why):
            """The result of a part whose process ends every time. Its files are tried again one by one, so that only the one it is about is missing."""
            kind, what = item
            if kind == 'files' and len(what) > 1:
                single.extend((kind, [g]) for g in what)
                notes = {}
            else:
                notes = {'scene not written': [f'{self.scenes[what]}: {why}']} if kind == 'scene' else {'asset not written': [f'{self.files[what[0]].rel}: {why}']}
            return kind, what if kind == 'scene' else len(what), 0, collections.Counter(), collections.Counter(), notes
        self.step(0.4, f'Writing files, 0 of {count} parts')
        while todo:
            with self.workers.run(Recover.apart if self.workers.alone() else Recover.job, todo, False, 40, lost) as results:
                for (kind, what, took, missing, stats, notes), _ in results:
                    done += 1
                    self.step(0.4 + 0.57 * done / (count + len(single)), f'Writing files, {done} of {count + len(single)} parts')
                    self.missing.update(missing)
                    self.stats.update(stats)
                    for k, v in notes.items():
                        self.notes[k] += v
                    if time.time() - last > 20:
                        self.log(f'{done} of {count + len(single)} parts written')
                        last = time.time()
            todo, single = single[:], []
            count += len(todo)
        if n := self.stats.pop(MOVED_BODY, 0):
            self.notes['works differently in a newer Unity'].append(f'{n} Rigidbody components interpolate: Unity 2022.3 ignores a new transform.position that a script gives such an object '
                                                                    'in the frame it is made in, which 2019.4 does not. Set Rigidbody.position there too, or stay with the version of the game')
        if any('reversed depth buffer' in k for k in self.notes) and game_settings.vulkan_on_linux(self.out):
            self.notes['setting changed'].append('Linux builds use Vulkan before OpenGL: the shaders above are for its depth buffer')
        if done := pipeline.own_resources(self.out, [f.rel for f in self.files.values()]):
            self.notes['setting changed'].append(f'{", ".join(done)}: the shaders of the Universal Render Pipeline itself are those of the package, not the copies in the game')
        for f in self.files.values():
            self.w.folder(Path(f.rel).parent)
        for rel, _ in self.scene_files.values():
            self.w.folder(Path(rel).parent)

    def run(self):
        import scripts
        self.step(0.01, 'Reading the game')
        self.plan()
        self.step(0.12, 'Recovering code')
        monos, seen, used = [], set(), set()
        for sf in self.shared + [self.b.side.file(f'level{i}') for i in self.picked()]:              # the scripts that something is made of
            for s in sf.script_types or ():
                used.add((id(self.b.side.external(sf, s.local_serialized_file_index)[1]), s.local_identifier_in_file))
        for sf in self.shared + [self.b.side.file('globalgamemanagers.assets')] + [self.b.side.file(f'level{i}') for i in self.picked()]:
            for o in sf.objects.values():
                if o.type.name == 'MonoScript':
                    x = broken.tree(o)
                    if x is None:
                        continue
                    a = x['m_AssemblyName']
                    k = (a[:-4] if a.endswith('.dll') else a, x['m_Namespace'], x['m_ClassName'])
                    blank = x.get('m_PropertiesHash')
                    if isinstance(blank, dict) and not any(blank.values()) and (id(sf), o.path_id) not in used:
                        continue                         # before Unity 2021 code files without a component are listed too
                    if k not in seen:
                        seen.add(k)
                        monos.append((*k, x['m_ExecutionOrder']))
        self.code = None
        if self.managed and not self.codeless:
            self.code = scripts.Scripts(self.managed, self.b.side.generator, monos, self.w, scripts.find_editor(self.version, self.a.editor), self.a.scripts,
                                        json.loads(Path(self.a.manifest).read_text(encoding='utf-8-sig'))['dependencies'] if self.a.manifest else None, self.log)
            self.code.names, self.code.inert, self.code.il2cpp = game_settings.product(self.b), self.inert, self.il2cpp
            self.code.originals = [x for x in (self.a.originals or '').split(',') if x]
            self.code.skip_plugins = self.skip_plugins
            self.code.native_files = {f.name.lower() for f in game_settings.native_files(self.data, self.skip_plugins)}
            self.code.run(self.version)
            pipeline.use_packages(self)
        self.step(0.3, 'Finding prefabs and shaders')
        game_settings.write(self)
        self.lists_roots = tuple(int(x) for x in re.findall(r'\d+', self.version)[:2]) >= (2022, 2)
        self.prefabs = {} if self.a.no_outline else outline.sources(self)
        outline.nest(self)
        if self.a.new_prefabs:
            outline.invent(self, File, pf)
        raw_files.prepare(self)
        gc.collect()
        gc.freeze()
        self.write()
        self.step(0.97, 'Finishing')
        raw_files.finish(self)
        self.report()
        self.step(1, 'Done')

    def report(self):
        options = {k: v for k, v in vars(self.a).items() if k not in ('game', 'project', 'jobs', 'limit', 'editor') and v not in (None, False)}
        self.notes['object not readable'] += [line for _, line in broken.take()]
        self.notes = {k: sorted(dict.fromkeys(v), key=str) for k, v in self.notes.items() if v}        # not in the order in which the workers came to them
        r = {'made by': 'unity-extractor', 'version': VERSION, 'tool': tool_version(), 'game': self.name, 'unity': self.version, 'options': options, 'seconds': round(time.time() - self.t0), 'written': dict(sorted(self.stats.items())),
             'references without a target': dict(sorted(self.missing.items(), key=lambda x: (-x[1], str(x[0])))), 'problems': {k: v for k, v in sorted(self.notes.items())},
             'assemblies': {a: [f, self.code.why.get(a, '')] for a, f in sorted(self.code.fate.items()) if f != 'engine'} if self.code else {}}
        if self.methods:                        # packages and the engine come from Unity, so only the rest matters
            r['methods recovered from machine code'] = {a: m for a, m in sorted(self.methods.items()) if not self.code or self.code.fate.get(a) in ('source', 'library')}
            r['methods in all'] = count = methods(self.methods, self.code.fate if self.code else {})
            self.log('Il2Cpp: ' + '; '.join(f'{text} {good} of {good + bad} methods recovered' for text, (good, bad) in count.items() if good + bad))
        if self.code and self.code.originals:
            for a, x in self.code.libraries.items():
                x['methods no longer to recover'] = self.methods.get(a, {}).get('not recovered', 0)
            r['libraries from original releases'] = self.code.libraries
        # what --paths takes, for every asset that is a file of its own: copy the lines to change
        keys = {f'{name}/{pid}': f.rel for f in self.files.values() for name, pid, *_ in f.objects[:1]}
        (self.out / '.unity-extractor').mkdir(parents=True, exist_ok=True)
        (self.out / '.unity-extractor/asset-paths.json').write_text(json.dumps(dict(sorted(keys.items(), key=lambda x: x[1])), indent=0, ensure_ascii=False), encoding='utf-8', errors='backslashreplace')
        # a name that is not text (obfuscated code has them) is written as its escape, which JSON reads back as it was
        (self.out / 'recovery-report.json').write_text(json.dumps(r, indent=1, ensure_ascii=False), encoding='utf-8', errors='backslashreplace')
        self.log('written: ' + ', '.join(f'{v} {k}' for k, v in r['written'].items()))
        for k, v in r['problems'].items():
            self.log(f'{len(v)} x {k}, e.g. {str(v[0])[:220]}')
        self.log(f'references without a target: {sum(self.missing.values())} {dict(self.missing.most_common(8))}')


def methods(found, fate):
    """{which methods: [recovered, not recovered]}: those the project runs on, and those that Unity's own packages bring anyway."""
    out = {'needed by the project:': [0, 0], 'replaced by real packages and releases:': [0, 0]}
    for a, m in found.items():
        row = out['replaced by real packages and releases:' if fate.get(a) in ('package', 'engine', 'original') else 'needed by the project:']
        row[0] += m['recovered']
        row[1] += m['not recovered']
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('game')
    p.add_argument('project')
    p.add_argument('--editor', help='folder of the matching Unity editor (found by itself in the usual places)')
    p.add_argument('--scripts', choices=('auto', 'all', 'libraries'), default='auto', help='auto: the game\'s own code as source, third-party code as DLLs; all: try source for everything; libraries: DLLs only')
    p.add_argument('--manifest', help='a Packages/manifest.json to take package versions from')
    p.add_argument('--paths', help='JSON {"<asset file>/<path id>": "Assets/..."} to choose where assets go')
    p.add_argument('--scenes', help='only these scene numbers, such as 0,3,7-9 (empty: none)')
    p.add_argument('--limit', help=argparse.SUPPRESS)
    p.add_argument('--no-assets', action='store_true', help='only scenes, code and settings')
    p.add_argument('--no-join', action='store_true', help='keep every copy of an asset that several bundles contain')
    p.add_argument('--text', action='store_true', help='write large textures and meshes as text too (twice the size)')
    p.add_argument('--no-separate', action='store_true', help='leave static-batched objects in their merged meshes')
    p.add_argument('--new-prefabs', action='store_true', help='also make prefabs for objects that repeat in the scenes or inside prefabs but have none in the game')
    p.add_argument('--no-outline', action='store_true', help='write copies of prefabs in scenes as plain objects')
    p.add_argument('--no-shaders', action='store_true', help='write shaders as property lists only')
    p.add_argument('--originals', help='releases of third-party libraries (.unitypackage, .zip or folder), comma separated: used instead of the DLL where they are the version in the game')
    p.add_argument('--skip-plugins', help='native plugin files to leave out, comma separated')
    p.add_argument('--jobs', type=int, default=4)
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(errors='backslashreplace')       # such a name must not stop the run when it is shown either
    Recover(p.parse_args()).run()


if __name__ == '__main__':
    main()
