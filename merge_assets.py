#!/usr/bin/env python3
"""Turn everything that changed in the shared assets into staged project files.

  - an existing asset gets only the fields the developers changed, inside its own file, so its GUID,
    file ids and every repair made since the export stay;
  - a new asset becomes a native Unity file holding the shipped data unaltered (textures and meshes
    keep their exact bytes: nothing is decompressed, re-encoded or recompressed);
  - the placeholders in the staged scene edits are resolved, and the scenes written.
Nothing is written into the project: results go to <out>, laid out like the project.
Usage: merge_assets.py <old game> <new game> <reftypes> <ExportedProject> <run dir> <out dir> [--no-scenes] [--paths overrides.json]
overrides.json picks the project path of new assets: {"<file or CAB name>/<path id>": "Assets/..."}
"""
import collections, hashlib, json, pickle, re, sys, time, zlib
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pairing import BUILTIN, IGNORED, OWN_MESH, PLACE, Build, Hierarchy, edit, game_settings, pair_objects, pt, settle, ut  # noqa: E402
from link_assets import YAML  # noqa: E402
from binary_asset import is_binary  # noqa: E402
import broken, catalog, editor_forms as ef  # noqa: E401,E402
import project_files as pf, raw_files, words  # noqa: E401,E402
from UnityPy.helpers.ResourceReader import get_resource_data  # noqa: E402

PART = {1, 4, 224}
FOLDER_EXT = {'Material': '.mat', 'PhysicMaterial': '.physicMaterial', 'TerrainLayer': '.terrainlayer', 'RenderTexture': '.renderTexture',
              'AvatarMask': '.mask', 'AnimationClip': '.anim', 'AnimatorController': '.controller', 'AnimatorOverrideController': '.overrideController', 'Flare': '.flare', 'Cubemap': '.asset'}
NEEDS_CONVERSION = {'Shader', 'ComputeShader', 'AudioClip', 'Font',
                    'TextAsset', 'VideoClip', 'Avatar'}


def stream(build, sf, sd):
    if not sd['path'].startswith('archive:'):
        with open(build.side.data / Path(sd['path']).name, 'rb') as f:
            f.seek(sd['offset'])
            return f.read(sd['size'])
    return bytes(get_resource_data(sd['path'], sf, sd['offset'], sd['size']))


def inline(build, sf, t, tree):
    """Move data kept in resource files into the asset itself, byte for byte."""
    sd = tree.get('m_StreamData')
    if isinstance(sd, dict) and sd.get('path'):
        data = stream(build, sf, sd)
        tree = {**tree, 'm_StreamData': {**sd, 'offset': 0, 'size': 0, 'path': ''}}
        if t == 'Mesh':
            tree['m_VertexData'] = {**tree['m_VertexData'], 'm_DataSize': data}
        else:
            tree['image data'] = data
    return tree


class Merge:
    def __init__(self, old, new, project, run, out):
        self.old, self.new, self.project, self.run, self.out = old, new, project, run, out
        d = pickle.load(open(run / 'links.pkl', 'rb'))
        self.links = d['links']
        self.index = pickle.load(open(run / 'project-index.pkl', 'rb'))
        self.taken = {v.lower() for v in self.index.values()}
        self.pairs, self.back, self.made = {}, {}, {}
        self.files = collections.defaultdict(lambda: {'set': {}, 'add': [], 'del': [], 'whole': []})
        self.copies, self.planned, self.native = set(), {}, {}
        self.fresh, self.stats, self.todo, self.missing = {}, collections.Counter(), collections.defaultdict(list), collections.Counter()
        self.scripts, self.paths, self.own, self.own_at = {}, {}, None, {}

    # ---- pairing -------------------------------------------------------------------------------
    def pair(self):
        def put(a, b, m):
            for q, p in m.items():
                self.pairs.setdefault((b.name, q), (a.name, p))
        learned = collections.defaultdict(collections.Counter)
        for f in sorted((self.run / 'patches').glob('*.pkl')):
            for k, v in pickle.load(open(f, 'rb'))['partner'].items():
                if not k[0].startswith('level'):
                    learned[k].update({x: c for x, c in v.items() if not x[0].startswith('level')})
        self.learned = {k: v.most_common(1)[0][0] for k, v in learned.items() if v}
        names = {p.name for p in self.old.side.data.iterdir() if p.suffix == '.assets'}
        both = sorted(n for n in names if (self.new.side.data / n).exists())
        work = [(self.old.side.file(n), self.new.side.file(n)) for n in both]
        title = lambda sf: re.sub(r'_[0-9a-f]{32}(?=\.bundle$)', '', Path(str(sf.parent.name)).name)
        a, b = ({title(f): f for f in s.side.bundle_files} for s in (self.old, self.new))
        work += [(a[k], b[k]) for k in sorted(a) if k in b]
        self.stats['bundles only in old'], self.stats['bundles only in new'] = len(a.keys() - b), len(b.keys() - a)
        self.shared = [y for _, y in work] + [self.new.side.file(p.name) for p in sorted(self.new.side.data.iterdir())
                                             if p.suffix == '.assets' and p.name not in names] + [b[k] for k in sorted(b) if k not in a]
        self.hnew, hold, self.shared_old = {}, {}, []
        for x, y in work:
            hold[x.name], self.hnew[y.name] = Hierarchy(self.old, x), Hierarchy(self.new, y)
            h = self.hnew[y.name]
            rest = set(h.rest)
            m = pair_objects(hold[x.name], h)
            used = {self.learned[(y.name, q)] for q in rest if (y.name, q) in self.learned}
            put(x, y, {q: p for q, p in m.items() if q not in rest or (y.name, q) not in self.learned and (x.name, p) not in used})
        for sf in self.shared:
            if sf.name not in self.hnew:
                self.hnew[sf.name] = Hierarchy(self.new, sf)
        self.pairs.update(self.learned)
        self.back = {v: k for k, v in self.pairs.items()}
        # assets that moved between bundles or files: same type, name and class, unique on both sides
        left_old, left_new = collections.defaultdict(list), collections.defaultdict(list)
        for h, left, seen in [(h, left_old, self.back) for h in hold.values()] + [(h, left_new, self.pairs) for h in self.hnew.values()]:
            for p in h.rest:
                if (h.sf.name, p) not in seen:
                    left[h.build.ident(h.sf, p)].append((h.sf.name, p))
        for k, v in left_new.items():
            if len(v) == 1 and len(left_old.get(k, ())) == 1 and k[1]:
                self.pairs[v[0]] = left_old[k][0]
                self.back[left_old[k][0]] = v[0]
                self.stats['moved between files'] += 1
        self.hold = hold

    # ---- references ----------------------------------------------------------------------------
    def script(self, sf, pid):
        """Project reference of a MonoScript: the .cs file's GUID, or the DLL plus Unity's hashed class id."""
        o = sf.objects[pid].read_typetree()
        key = (o['m_AssemblyName'], o['m_Namespace'], o['m_ClassName'])
        if key not in self.scripts:
            if not hasattr(self, 'by_class'):
                import unity_fileid
                self.fileid, self.by_class, self.dll = unity_fileid.file_id, collections.defaultdict(list), {}
                ns = re.compile(r'^\s*namespace\s+([\w.]+)', re.M)
                for g, rel in self.index.items():
                    if not (self.project / rel).exists():
                        continue
                    if rel.endswith('.cs'):
                        head = (self.project / rel).read_text(encoding='utf-8', errors='replace')
                        n = ns.search(head)
                        self.by_class[(n[1] if n else '', Path(rel).stem)].append(g)
                    elif rel.endswith('.dll'):
                        self.dll[Path(rel).name] = g
            hit = self.by_class.get(key[1:], [])
            asm = key[0] if key[0].endswith('.dll') else key[0] + '.dll'
            self.scripts[key] = '{fileID: 11500000, guid: %s, type: 3}' % hit[0] if len(hit) == 1 else \
                '{fileID: %d, guid: %s, type: 3}' % (self.fileid(*key[1:]), self.dll[asm]) if asm in self.dll else None
        return self.scripts[key]

    def resolve(self, name, pid, home=None):
        """Project text for a reference to object `pid` of new-build file `name`; home = GUID of the file being written."""
        key = (name, pid)
        o = self.pairs.get(key)
        link = self.links.get(o) if o else self.own_at.get(key)
        if link is None:
            link = self.made.get(key)
        if link is None:
            sf = self.new.side.env.get_cab(name) or self.new.side.file(name)
            obj = sf.objects.get(pid)
            if obj is None:
                self.missing['object not shipped'] += 1
                return '{fileID: 0}'
            if obj.type.name == 'MonoScript':
                t = self.script(sf, pid)
                if t:
                    return t
            self.missing[(obj.type.name, *self.new.ident(sf, pid)[1:], 'changed-old-unlinked' if o else 'new')] += 1
            return PLACE.format(name, pid)
        return '{fileID: %d}' % link[0] if link[1] == home else '{fileID: %d, guid: %s, type: %d}' % link

    def ref_text(self, sf, home):
        def f(v, node=None):
            t = self.new.target(sf, v)
            if t is None:
                return '{fileID: 0}'
            if t[1] is None:
                return '{fileID: %d, guid: %s, type: 0}' % (t[2], BUILTIN[t[0]])
            return self.resolve(t[1].name, t[2], home)
        return f

    # ---- new assets ----------------------------------------------------------------------------
    def place(self, sf, pid, ext, bundle=None, name=''):
        """Project path of a new root asset: the one the game records for it, else type folder + name."""
        k, t = (sf.name, pid), sf.objects[pid].type.name
        chosen = self.paths.get(f'{sf.name}/{pid}'.lower())
        if chosen:
            if chosen.lower() in self.taken:
                raise SystemExit(f'path override {chosen} is already used by another asset')
            self.taken.add(chosen.lower())
            return chosen
        name = name or self.new.ident(sf, pid)[1] or ''
        if k in self.given:
            rel = pf.with_capitals(self.given[k], name) + ext
        else:
            rel = f'Assets/{f"AssetBundles/{bundle}/" if bundle else ""}{t}/{pf.file_name(name) or t}{ext}'
        return self.free(rel)

    def free(self, rel):
        rel = first = pf.spelled(rel, self.folders)
        n = 0
        while rel.lower() in self.taken:
            n += 1
            rel = pf.numbered(first, n)
        self.taken.add(rel.lower())
        return rel

    def guid(self, k, rel):
        """The GUID the developers gave a new asset when the game's catalog has it, else one made from its path."""
        g = self.rows.get(k, {}).get('guid')
        return g if g and not any(g in x for x in (self.index, self.fresh, self.planned)) else pf.guid_for(rel)

    def content(self, sf, pid):
        """Digest of an asset's complete data, references included as what they point at."""
        obj = sf.objects[pid]
        tree = inline(self.new, sf, obj.type.name, self.new.tree(sf, pid))

        def key(v):
            t = self.new.target(sf, v)
            return None if t is None else (t[0], t[2]) if t[1] is None else self.new.ident(t[1], t[2])
        return hashlib.blake2b(repr(settle(tree, key)).encode('utf-8', 'surrogateescape'), digest_size=16).digest()

    def twin(self, sf, pid, seen):
        """An identical asset that already has a file: one of the project's, or a new one written before."""
        t = sf.objects[pid].type.name
        if t not in ('Mesh', 'Texture2D', 'Cubemap', 'Texture2DArray', 'Texture3D', 'Material', 'PhysicMaterial', 'TerrainLayer'):
            return None
        me = self.new.ident(sf, pid)
        if not hasattr(self, 'same_name'):
            self.same_name = collections.defaultdict(list)
            for other in self.shared:
                for q in self.hnew[other.name].rest:
                    if (other.name, q) in self.pairs and self.pairs[(other.name, q)] in self.links:
                        self.same_name[self.new.ident(other, q)].append((other, q))
        for other, q in self.same_name.get(me, ()):
            if other.objects[q].byte_size == sf.objects[pid].byte_size and self.content(other, q) == self.content(sf, pid):
                return self.links[self.pairs[(other.name, q)]]
        return seen.setdefault((me, self.content(sf, pid)), (sf.name, pid))

    def own_meshes(self):
        """Objects of merged meshes that need one of their own, in a project where they have them (see patch_scenes.own_meshes): what
        it is made from. Those of new scenes count too."""
        found = [pickle.load(open(f, 'rb')) for f in sorted((self.run / 'patches').glob('*.pkl'))]
        flags = [d['apart'] for d in found if d['apart'] is not None]
        if not (any(flags) if flags else not any(Path(rel).name.startswith('Combined Mesh') for rel in self.index.values())):
            return
        rows, self.still = [x for d in found for x in d['cut']], {k for d in found for k in d['still']}
        before = {line.split(':', 1)[1] for line in (self.run / 'scenes-old.txt').read_text(encoding='utf-8').splitlines()}
        listed = next(o for o in self.new.side.file('globalgamemanagers').objects.values() if o.type.name == 'BuildSettings').read_typetree()['scenes']
        try:
            import separate
        except (ImportError, KeyError):                                      # nothing was cut out then either
            return
        for i, s in enumerate(listed):
            if s not in before:
                rows += separate.scene(SimpleNamespace(b=self.new), i)
        self.still |= {x[4] for x in rows if x[5] and x[4]}
        r = self.own = SimpleNamespace(b=self.new, shared=self.shared, version=game_settings.unity_version(self.new.side.data), a=SimpleNamespace(text=False), files={}, w=pf.Writer(self.out),
                                       log=print, stats=self.stats, free=self.free, refs=self.ref_text, map=lambda f, items: [f(r, x) for x in items],
                                       same={k for k, o in self.pairs.items() if o not in self.links})        # those have no file to refer to
        separate.decide(r, rows)

    def write_own(self):
        if not self.own:
            return
        import separate
        r = self.own
        separate.place(r, lambda rel, guid, *_: SimpleNamespace(rel=rel, guid=guid))
        for f in r.files.values():
            separate.write(r, f)
        for folder in r.w.folders:                                           # what the project has already keeps its GUID
            if (self.project / f'{folder}.meta').exists():
                (self.out / f'{folder}.meta').unlink(missing_ok=True)
        for (level, p), c in r.batched.items():
            if c[0] in ('mesh', 'rebuilt'):
                self.own_at[(OWN_MESH.format(f'level{level}'), p)] = r.rebuilt_at[c[1]] if c[0] == 'rebuilt' else self.links.get(self.pairs.get(c[1:])) or self.made[c[1:]]

    def merged(self, sf, q):
        """A merged mesh that nothing in the project draws from."""
        return self.own and sf.objects[q].type.name == 'Mesh' and (sf.name, q) not in self.still and self.new.ident(sf, q)[1].startswith('Combined Mesh')

    def assign(self):
        seen = {}
        """Give every new object its file, GUID and file id before anything is written."""
        folder = {}
        for f, rel in ((k[0], self.index.get(v[1], '')) for k, v in self.links.items() if k[0].upper().startswith('CAB-')):
            m = re.match(r'Assets/AssetBundles/([^/]+)/', rel)
            if m:
                folder.setdefault(f, collections.Counter())[m[1]] += 1
        folder = {f: c.most_common(1)[0][0] for f, c in folder.items()}
        newfolder = {}
        for (nf, _), (of, _) in self.pairs.items():
            if of in folder:
                newfolder.setdefault(nf, collections.Counter())[folder[of]] += 1
        newfolder = {f: c.most_common(1)[0][0] for f, c in newfolder.items()}
        rows, unread = catalog.shipped(self.new.side.data)
        for f, why in unread:
            print(f'{f}: {why}. The addresses and original GUIDs of new assets are lost')
        given, bare, self.rows = catalog.recorded(self.new, rows)
        self.given = {k: rel for k, rel in given.items() if k in bare}          # what Resources.Load asks for
        for k, rel in given.items():
            if k not in bare and '.' in rel.rsplit('/', 1)[-1]:                 # a project that keeps its bundles apart gets them there
                self.given[k] = pf.without_extension(f"Assets/AssetBundles/{newfolder.get(k[0], 'new')}/{rel[7:]}" if folder else rel)
        self.folders = pf.spellings(self.index.values())
        self.inner = {(sf.name, p) for sf in self.shared for q, o in sf.objects.items() if o.type.name == 'AnimatorController'
                      for p in self.behaviours(self.new, sf, self.new.tree(sf, q))}
        for sf in self.shared:
            h, bundle = self.hnew[sf.name], newfolder.get(sf.name) if sf.name.upper().startswith('CAB-') else None
            top = {}

            def root(g):
                while True:
                    f = h.father.get(h.transform.get(g), 0)
                    if not f or f not in h.t_go:
                        return g
                    g = h.t_go[f]
            for g, (_, comps) in h.go.items():
                r = root(g)
                for q in [g] + [c for c in comps if c in sf.objects]:
                    if (sf.name, q) in self.pairs:
                        continue
                    o = self.pairs.get((sf.name, r))
                    if o:
                        home = self.links.get(o)
                        if home is None:
                            self.missing[('prefab not linked', h.go[r][0])] += 1
                            continue
                        guid = home[1]
                    else:
                        if r not in top:
                            rel = self.place(sf, r, '.prefab', bundle)
                            top[r] = self.guid((sf.name, r), rel)
                            self.fresh[top[r]] = rel
                        guid = top[r]
                    fid = int.from_bytes(hashlib.md5(f'{guid}/{sf.name}/{q}'.encode()).digest()[:8], 'little') >> 2 | 1 << 40
                    self.made[(sf.name, q)] = (fid, guid, 3)
            for q in sorted(h.rest, key=lambda q: {'MonoBehaviour': 0, 'Sprite': 2}.get(sf.objects[q].type.name, 1)):      # of several with one path, the main one first
                t = sf.objects[q].type.name
                if (sf.name, q) in self.pairs or (sf.name, q) in self.inner or self.merged(sf, q) or sf.objects[q].type.value < 20 or t in ('ResourceManager', 'AssetBundleManifest'):
                    continue
                if t in NEEDS_CONVERSION:
                    name = self.new.ident(sf, q)[1] or (self.new.tree(sf, q).get('m_ParsedForm') or {}).get('m_Name', '')
                    self.todo[t].append((sf.name, q, name))
                    ext, fid = {'Shader': ('.shader', 4800000), 'ComputeShader': ('.compute', 7200000), 'AudioClip': ('.ogg', 8300000), 'TextAsset': ('.txt', 4900000), 'Font': ('.ttf', 12800000), 'VideoClip': ('.mp4', 32900000)}.get(t, (None, 0))
                    if t in raw_files.EXTENSION:
                        ext = raw_files.EXTENSION[t](self.new, sf, q)
                    if ext and name:                                   # its file comes from another tool: fix path and GUID now
                        rel = self.place(sf, q, ext, None, name)
                        guid = self.guid((sf.name, q), rel)
                        self.made[(sf.name, q)] = (fid, guid, 3)
                        self.copies.add((sf.name, q))
                        self.planned[guid] = rel
                    continue
                if t.endswith('Settings') or t.endswith('Manager'):
                    continue
                if t in ('AnimationClip', 'AnimatorController'):
                    try:
                        self.new_docs(sf, q, 0, '')
                    except ValueError as e:
                        self.todo[f'{t}: {e}'].append((sf.name, q, self.new.ident(sf, q)[1]))
                        continue
                twin = self.twin(sf, q, seen)
                if twin and twin != (sf.name, q) and (sf.name, q) not in bare:          # one that Resources.Load asks for keeps a file of its own
                    self.made[(sf.name, q)] = twin if len(twin) == 3 else self.made[twin]
                    self.copies.add((sf.name, q))
                    self.stats['duplicates joined'] += 1
                    continue
                rel = self.place(sf, q, FOLDER_EXT.get(t, '.asset'), bundle)
                guid = self.guid((sf.name, q), rel)
                self.fresh[guid] = rel
                self.made[(sf.name, q)] = (sf.objects[q].type.value * 100000, guid, 2)

    def clip_names(self):
        """Names of the paths, properties and parameters the clips of the new build are bound to."""
        if not hasattr(self, 'paths_of'):
            self.paths_of, self.words, self.field_names = ef.PathNames(), {}, {}
            self.loops = {b: ef.looping_placeholders(b, fs) for b, fs in ((self.new, self.shared), (self.old, self.shared_old))}
            for h in self.hnew.values():
                self.paths_of.add(h)
            ef.learn_names(self.paths_of, self.words, self.shared, lambda: words.code_strings(sorted((self.new.side.data / 'Managed').glob('*.dll'))),
                           ef.scene_files(self.new.side))
        return self.paths_of

    def new_docs(self, sf, q, fid, guid):
        """[(file id, text)] of a new object."""
        return self.docs_of(self.new, sf, q, fid, guid, self.ref_text(sf, guid) if guid else lambda v, n=None: '{fileID: 0}')

    @staticmethod
    def behaviours(build, sf, tree):
        """{object: file id} of the scripts on a controller's states and layers, which live inside its file."""
        return {v['m_PathID']: 11400002 + 2 * i for i, v in enumerate(tree.get('m_StateMachineBehaviours') or ()) if not v['m_FileID'] and v['m_PathID'] in sf.objects}

    def docs_of(self, build, sf, q, fid, guid, ref):
        obj = sf.objects[q]
        t = obj.type.name
        tree = inline(build, sf, t, build.tree(sf, q))
        if t == 'AnimatorController':
            own = self.behaviours(build, sf, tree)
            inner = lambda v, n=None: '{fileID: %d}' % own[v['m_PathID']] if not v['m_FileID'] and v['m_PathID'] in own else ref(v, n)
            return ef.controller_docs(tree, guid, inner, self.clip_names(), lambda why: self.todo['controller simplified'].append((sf.name, q, why))) + \
                [d for p, f in own.items() for d in self.docs_of(build, sf, p, f, guid, inner)]
        if t == 'AnimationClip':
            names = self.clip_names()
            return ef.clip_docs(fid, build.node(sf, q), ef.with_loop(tree, (sf.name, q) in self.loops[build]), ref, names, lambda why: self.todo['animation incomplete'].append((sf.name, q, why)),
                                lambda v: self.words if v is None else ef.script_fields(build, sf, v, self.field_names))
        text = ut.document(obj.type.value, fid, build.node(sf, q), tree, ref)
        return [(fid, ef.sprite_key(text, tree) if t == 'Sprite' else text)]

    # ---- edits ---------------------------------------------------------------------------------
    def change(self, sf, q, obj, o, osf):
        """Queue the fields of one asset object that differ between the builds."""
        t = obj.type.name
        try:
            ta, tb = self.old.tree(osf, o[1]), self.new.tree(sf, q)
        except ValueError as e:
            if bytes(osf.objects[o[1]].get_raw_data()) == bytes(obj.get_raw_data()):
                self.stats['unchanged'] += 1
            else:
                self.todo['not readable, bytes differ'].append((t, self.new.ident(sf, q)[1], sf.name, q, str(e)[:120]))
            return

        def ka(v, osf=osf):
            x = self.old.target(osf, v)
            return None if x is None else ('builtin', x[0], x[2]) if x[1] is None else ('obj', x[1].name, x[2])

        def kb(v, sf=sf):
            x = self.new.target(sf, v)
            if x is None:
                return None
            if x[1] is None:
                return ('builtin', x[0], x[2])
            p = self.pairs.get((x[1].name, x[2]))
            return ('obj', *p) if p else ('new', x[1].name, x[2])
        # clips and controllers are stored in a form the editor's layout does not know
        names = tb if t in ('AnimationClip', 'AnimatorController') else {c.name: c for c in self.new.node(sf, q).children}
        skip = {'m_StreamData'} | ({'m_Script'} if t == 'MonoBehaviour' else set())          # a TextAsset keeps its text in a field of that name
        diff = [n for n in names if n in tb and n not in skip and (n not in ta or settle(ta[n], ka) != settle(tb[n], kb))]
        gone = [n for n in ta if n not in tb] if t == 'MonoBehaviour' else []
        sa, sb = ta.get('m_StreamData'), tb.get('m_StreamData')
        if t == 'AudioClip' and 'm_Resource' in diff:
            x, y = ({'path': v['m_Resource']['m_Source'], 'offset': v['m_Resource']['m_Offset'], 'size': v['m_Resource']['m_Size']} for v in (ta, tb))
            if stream(self.old, osf, x) == stream(self.new, sf, y):
                diff.remove('m_Resource')
        if isinstance(sa, dict) and isinstance(sb, dict) and (sa.get('path') or sb.get('path')) and \
                (stream(self.old, osf, sa) if sa['path'] else b'') != (stream(self.new, sf, sb) if sb['path'] else b''):
            diff.append('m_VertexData' if t == 'Mesh' else 'image data')
        if not diff and not gone:
            self.stats['unchanged'] += 1
            return
        link = self.links.get(o)
        rel = self.index.get(link[1], '') if link else ''
        if not link:
            self.todo['changed, project file unknown'].append((t, self.new.ident(sf, q)[1], o, diff[:4]))
        elif t == 'Texture2D' and Path(rel).suffix in ('.png', '.tga', '.jpg', '.exr') and link[0] == 2800000:
            self.native[link[1]] = (sf.name, q, rel)
        elif Path(rel).suffix not in YAML:
            self.todo['changed, imported file'].append((t, rel, sf.name, q, diff[:6]))
        elif t in ('AnimationClip', 'AnimatorController'):              # a build holds them in another form: written again as a whole
            same = lambda key: lambda v, n=None: '{fileID: %d}' % zlib.crc32(repr(key(v)).encode())
            try:
                if self.docs_of(self.old, osf, o[1], *link[:2], same(ka)) == self.docs_of(self.new, sf, q, *link[:2], same(kb)):
                    self.stats['unchanged'] += 1
                    return
                self.files[link[1]]['whole'].append((t, link[0], self.new_docs(sf, q, *link[:2])))
                self.stats['animations written again'] += 1
            except ValueError as e:
                self.todo[f'{t}: {e}'].append((sf.name, q, self.new.ident(sf, q)[1]))
        else:
            tb = inline(self.new, sf, t, tb)
            ref = self.ref_text(sf, link[1])
            self.files[link[1]]['set'][link[0]] = {'set': {n: ut.field_text(names[n], tb[n], ref) for n in diff}, 'del': gone}
            self.stats['edited objects'] += 1

    def embedded(self):
        """Materials and other assets stored inside scene files: the project keeps the old ones as files of their own."""
        self.scene_guid = {rel: g for g, rel in self.index.items() if rel.endswith('.unity')}
        self.inside = collections.defaultdict(list)
        for f in sorted((self.run / 'patches').glob('*.pkl'), key=lambda p: int(p.stem[5:])):
            d = pickle.load(open(f, 'rb'))
            if not d['embedded']:
                continue
            level, was = f.stem, d.get('was', f.stem)                 # a scene can have another number in the new build
            osf, nsf = self.old.side.file(was), self.new.side.file(level)
            nxt = max(d.get('next', 1), ut.next_id(*d['fresh'].values(), *osf.objects, *nsf.objects))
            for n, o in d['pairs'].items():
                if (was, o) in d['project']:
                    self.pairs[(level, n)] = (was, o)
                    self.links[(was, o)] = max(d['project'][(was, o)].items(), key=lambda x: x[1])[0]
            for n, o in d['embedded']:
                if o is None:
                    self.made[(level, n)] = (nxt, self.scene_guid[d['scene']], 3)
                    self.inside[level].append(n)
                    nxt += 1
            for n, o in d['embedded']:
                if o is not None:
                    obj = nsf.objects[n]
                    if (was, o) not in self.links:
                        self.todo['changed inside a scene, no project file known'].append((obj.type.name, self.new.ident(nsf, n)[1], level, n, o))
                        continue
                    self.change(nsf, n, obj, (was, o), osf)
                    self.stats['scene ' + obj.type.name + ' compared'] += 1
            texts = {}
            for n in self.inside[level]:
                fid, guid, _ = self.made[(level, n)]
                texts[fid] = ''.join(t for _, t in self.new_docs(nsf, n, fid, guid))
                self.stats['new objects inside scenes'] += 1
            self.inside[level] = texts
            self.old.side.unload(was), self.new.side.unload(level)

    def compare(self):
        for sf in self.shared:
            t0, before = time.time(), collections.Counter(self.stats)
            for q, obj in sf.objects.items():
                t = obj.type.name
                if t in IGNORED or (sf.name, q) in self.inner or self.merged(sf, q):
                    continue
                o = self.pairs.get((sf.name, q))
                if o is None:
                    m = self.made.get((sf.name, q))
                    if m and (sf.name, q) not in self.copies:
                        self.files[m[1]]['add'] += self.new_docs(sf, q, m[0], m[1])
                        self.stats['new objects'] += 1
                    continue
                osf = self.old.side.env.get_cab(o[0]) or self.old.side.file(o[0])
                if o[1] not in osf.objects:
                    continue
                self.change(sf, q, obj, o, osf)
            d = {k: v - before[k] for k, v in self.stats.items() if v != before[k]}
            if time.time() - t0 > 5:
                print(f'  {sf.name}: {d} {time.time() - t0:.0f}s', flush=True)
        for h in self.hold.values():
            for g, (_, comps) in h.go.items():
                for p in [g] + comps:
                    k = (h.sf.name, p)
                    if k not in self.back and k in self.links and Path(self.index.get(self.links[k][1], '')).suffix == '.prefab':
                        self.files[self.links[k][1]]['del'].append(self.links[k][0])
                        self.stats['removed prefab objects'] += 1

    # ---- output --------------------------------------------------------------------------------
    def write(self):
        for guid, ops in self.files.items():
            rel = self.fresh.get(guid) or self.index[guid]
            path = self.out / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if guid in self.fresh:
                docs = sorted(ops['add'], key=lambda d: not d[1].startswith('--- !u!1 ')) if rel.endswith('.prefab') else ops['add']
                path.write_text(ut.HEADER + ''.join(d for _, d in docs), encoding='utf-8', newline='\n')
                imp = 'PrefabImporter:\n  externalObjects: {}\n' if rel.endswith('.prefab') else \
                    f'NativeFormatImporter:\n  externalObjects: {{}}\n  mainObjectFileID: {docs[0][0]}\n'
                Path(str(path) + '.meta').write_text(f'fileFormatVersion: 2\nguid: {guid}\n{imp}  userData: \n  assetBundleName: \n  assetBundleVariant: \n', encoding='utf-8', newline='\n')
                self.stats['new files'] += 1
                continue
            if rel.endswith('.asset') and is_binary(self.project / rel):
                path.write_text(ut.HEADER + ''.join(self.whole(guid)), encoding='utf-8', newline='\n')
                self.stats['binary files rewritten'] += 1
                continue
            asset = pt.Asset(self.project / rel)
            for fid, op in ops['set'].items():
                if fid in asset.docs:
                    asset.docs[fid] = edit(asset.docs[fid], op)
                else:
                    self.missing[('file id not in project file', rel, fid)] += 1
            gone = set(ops['del'])
            for t, fid, docs in ops['whole']:
                parts = {91, 114, 206, 1101, 1102, 1107, 1109}
                old = [f for f in asset.order if f == fid or t == 'AnimatorController' and asset.kind[f] in parts]
                asset.docs[old[0]] = ''.join(d for _, d in docs).encode('utf-8', 'surrogateescape')
                gone.update(old[1:])
            asset.order = [f for f in asset.order if f not in gone]
            tail = b''
            if asset.order and not asset.docs[asset.order[-1]].endswith(b'\n'):
                tail = b'\n'
            path.write_bytes(asset.bytes() + tail + ''.join(d for _, d in ops['add']).encode('utf-8', 'surrogateescape'))
            self.stats['edited files'] += 1

    def textures(self):
        """Changed textures the project holds as re-encoded images: native files with the shipped bytes, same GUID.

        install_staged.py turns the references to them into type 2."""
        replaced = []
        for guid, (name, q, rel) in self.native.items():
            sf = self.new.side.env.get_cab(name) or self.new.side.file(name)
            to = Path(rel).with_suffix('.asset')
            if (self.project / to).exists() or to.as_posix().lower() in self.taken:
                to = to.with_name(to.stem + '_texture.asset')
            self.taken.add(to.as_posix().lower())
            path = self.out / to
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(ut.HEADER + self.new_docs(sf, q, 2800000, guid)[0][1], encoding='utf-8', newline='\n')
            Path(f'{path}.meta').write_text(f'fileFormatVersion: 2\nguid: {guid}\nNativeFormatImporter:\n  externalObjects: {{}}\n  mainObjectFileID: 2800000\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n', encoding='utf-8', newline='\n')
            replaced.append({'guid': guid, 'old': rel, 'new': to.as_posix()})
            self.stats['textures made native'] += 1
        (self.run / 'replaced-files.json').write_text(json.dumps(replaced, indent=1), encoding='utf-8')

    def whole(self, guid):
        """Every object of a binary project file again, as text, from the new build and with its file ids."""
        if not hasattr(self, 'by_guid'):
            self.by_guid = collections.defaultdict(dict)
            for new, old in self.pairs.items():
                if old in self.links:
                    self.by_guid[self.links[old][1]][self.links[old][0]] = new
            for new, (fid, g, _) in self.made.items():
                self.by_guid[g][fid] = new
        for fid, (name, pid) in sorted(self.by_guid[guid].items(), key=lambda x: x[0] % 100000 != 0):
            sf = self.new.side.env.get_cab(name) or self.new.side.file(name)
            obj = sf.objects[pid]
            yield ut.document(obj.type.value, fid, self.new.node(sf, pid), inline(self.new, sf, obj.type.name, self.new.tree(sf, pid)), self.ref_text(sf, guid))

    def scenes(self):
        """Resolve the placeholders of the staged scene edits and write the scenes."""
        place = re.compile(r'\{fileID: 0, guid: @@(.*?)\|(-?\d+)@@, type: 0\}')
        for f in sorted((self.run / 'patches').glob('*.pkl'), key=lambda p: int(p.stem[5:])):
            d = pickle.load(open(f, 'rb'))
            inside = self.inside.get(f.stem) or {}
            if not (d['edits'] or d['added'] or d['removed'] or inside):
                self.stats['scenes unchanged'] += 1
                continue
            home = self.scene_guid[d['scene']]
            done = lambda s: place.sub(lambda m: self.resolve(m[1], int(m[2]), home), s)
            asset = pt.Asset(self.project / d['scene'])
            for fid, op in d['edits'].items():
                asset.docs[fid] = edit(asset.docs[fid], {'set': {k: done(v) for k, v in op['set'].items()}, 'del': op['del']})
            gone = set(d['removed'])
            asset.order = [x for x in asset.order if x not in gone]
            path = self.out / d['scene']
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(asset.bytes() + ''.join([done(v) for v in d['added'].values()] + list(inside.values())).encode('utf-8', 'surrogateescape'))
            self.stats['scenes written'] += 1


def main():
    old_game, new_game, reftypes, project, run, out = sys.argv[1:7]
    t0 = time.time()
    m = Merge(Build(old_game, reftypes, True), Build(new_game, reftypes, True), Path(project), Path(run), Path(out))
    say = lambda s: print(f'[{time.time() - t0:.0f}s] {s}', flush=True)
    if '--paths' in sys.argv:
        m.paths = pf.chosen_paths(sys.argv[sys.argv.index('--paths') + 1])
    m.pair()
    say(f'{len(m.pairs)} objects paired; {dict(m.stats)}')
    m.own_meshes()
    m.assign()
    m.write_own()
    say(f'{len(m.made)} new objects in {len(m.fresh)} new files')
    m.compare()
    say(f'{dict(m.stats)}')
    m.embedded()
    say(f'{dict(m.stats)}')
    m.write()
    m.textures()
    say(f'{dict(m.stats)}')
    if '--no-scenes' not in sys.argv:
        m.scenes()
    say(f'{dict(m.stats)}')
    print('references without a project file:', sum(m.missing.values()))
    for k, v in m.missing.most_common(40):
        print(' ', v, k)
    for k, v in m.todo.items():
        print('still to convert:', k, len(v), v[:5])
    for _, line in broken.take():
        print('not readable:', line)
    pickle.dump({'pairs': m.pairs, 'made': m.made, 'fresh': m.fresh, 'planned': m.planned, 'todo': dict(m.todo), 'missing': dict(m.missing), 'stats': dict(m.stats),
                 'own': (m.own.batched, m.own.rebuilt_at, m.own.unmerged - m.still) if m.own else ({}, [], set())},
                open(Path(run) / 'merge.pkl', 'wb'))


if __name__ == '__main__':
    main()
