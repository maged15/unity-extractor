#!/usr/bin/env python3
"""Find the project file behind every shared object of the game version the project was made from.

Starts from links the scenes proved and from the paths stored in the bundles, then follows references
in parallel through shipped data and project YAML. Prefabs are paired object by object. Every link
comes from structure; a name is only used at the end, and only when it is unique on both sides.
Usage: link_assets.py <old game> <reftypes> <ExportedProject> <run dir>
"""
import collections, pickle, re, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pairing import IGNORED, Build, Hierarchy, Learner, nth, pt  # noqa: E402
from binary_asset import BinaryAsset, is_binary  # noqa: E402

YAML = {'.prefab', '.mat', '.asset', '.controller', '.overrideController', '.anim', '.mask', '.playable', '.physicMaterial',
        '.terrainlayer', '.renderTexture', '.flare', '.spriteatlas', '.lighting', '.cubemap', '.guiskin', '.fontsettings'}
NATIVE = YAML - {'.prefab'}
GUID = re.compile(rb'^guid: ([0-9a-f]{32})', re.M)


def project_index(project, cache):
    if cache.exists():
        return pickle.load(open(cache, 'rb'))
    out = {}
    for m in (project / 'Assets').rglob('*.meta'):
        g = GUID.search(m.read_bytes())
        if g:
            out[g[1].decode()] = m.relative_to(project).as_posix()[:-5]
    for top in ('Packages', 'Library/PackageCache'):
        for m in (project / top).rglob('*.meta'):
            rel = m.relative_to(project)
            if not any(p.endswith('~') or p.startswith('.') for p in rel.parts):
                g = GUID.search(m.read_bytes())
                if g:
                    out.setdefault(g[1].decode(), rel.as_posix()[:-5])
    pickle.dump(out, open(cache, 'wb'))
    return out


TYPE_EXT = {'GameObject': {'.prefab'}, 'Material': {'.mat'}, 'Texture2D': {'.png', '.asset', '.exr', '.tga', '.jpg'}, 'Shader': {'.shader'},
            'ComputeShader': {'.compute'}, 'AudioClip': {'.ogg', '.wav', '.mp3'}, 'AnimationClip': {'.anim'}, 'AnimatorController': {'.controller'},
            'TextAsset': {'.txt', '.bytes', '.json', '.xml', '.csv'}, 'Font': {'.ttf', '.otf', '.fontsettings'}, 'TerrainLayer': {'.terrainlayer'},
            'AvatarMask': {'.mask'}, 'AnimatorOverrideController': {'.overrideController'}, 'PhysicMaterial': {'.physicMaterial'}}


def fits(kind, rel):
    """Whether a project file can hold an object of this type: right extension and, for .asset, right folder."""
    ext = Path(rel).suffix
    if ext not in TYPE_EXT.get(kind, {'.asset'}):
        return False
    folder = Path(rel).parent.name
    return ext != '.asset' or folder == kind or folder not in ASSET_FOLDERS


ASSET_FOLDERS = {'Mesh', 'MonoBehaviour', 'Texture2D', 'TerrainData', 'Avatar', 'Sprite', 'Cubemap', 'LightingSettings', 'Texture2DArray', 'Texture3D'}


def bundle_folder(rel):
    m = re.match(r'Assets/AssetBundles/([^/]+)/', rel)
    return m[1] if m else ''


def prefab_tree(asset):
    """Root file id, {go: (name, [component ids])}, {go: [child gos]} of a project prefab, by text scan."""
    go, tr, father = {}, {}, {}
    for fid in asset.order:
        k = asset.kind[fid]
        if k == 1:
            t = asset.tree(fid)
            go[fid] = (t['m_Name'], [int(c['component']['fileID']) for c in t['m_Component']])
        elif k in (4, 224):
            t = asset.tree(fid)
            tr[fid] = (int(t['m_GameObject']['fileID']), [int(c['fileID']) for c in t['m_Children']] if t['m_Children'] else [])
            father[fid] = int(t['m_Father']['fileID'])
    of = {g: f for f, (g, _) in tr.items()}
    kids = {g: [tr[c][0] for c in tr[of[g]][1] if c in tr] for g in go if g in of}
    roots = [tr[f][0] for f, p in father.items() if p not in tr]
    return roots, go, kids


def load(path):
    return BinaryAsset(path) if path.suffix == '.asset' and is_binary(path) else pt.Asset(path)


class Linker:
    def __init__(self, old, project, index):
        self.old, self.project, self.index = old, project, index
        self.learn = Learner(old, old)
        self.links, self.hier, self.done = {}, {}, set()
        self.assets, self.trouble = {}, collections.Counter()
        self.examples = collections.defaultdict(list)

    def note(self, what, item):
        self.trouble[what] += 1
        if len(self.examples[what]) < 6:
            self.examples[what].append(item)

    def add(self, key, ref):
        if ref[2] == 2 and self.index.get(ref[1], '').endswith('.prefab'):
            ref = (ref[0], ref[1], 3)          # prefab references are written both ways; Unity's own form is 3
        have = self.links.setdefault(key, ref)
        if have != ref:
            self.note('two project files for one object', (key, have, ref))
        return have is ref

    def hierarchy(self, sf):
        if sf.name not in self.hier:
            self.hier[sf.name] = Hierarchy(self.old, sf)
        return self.hier[sf.name]

    def file_of(self, name):
        return self.old.side.env.get_cab(name) or self.old.side.file(name)

    def top(self, sf, pid):
        """GameObject at the root of the prefab this object belongs to, else None."""
        h, o = self.hierarchy(sf), sf.objects[pid]
        if o.type.name == 'GameObject':
            g = pid
        elif pid in h.t_go:
            g = h.t_go[pid]
        else:
            g = self.owner(h).get(pid)
        while g:
            f = h.father.get(h.transform.get(g), 0)
            if not f or f not in h.t_go:
                return g
            g = h.t_go[f]

    @staticmethod
    def owner(h):
        if not hasattr(h, 'owner'):
            h.owner = {c: g for g, (_, cs) in h.go.items() for c in cs}
        return h.owner

    def follow(self, sf, pid, asset, fid):
        doc = asset.docs[fid]
        body = doc.replace(b'm_Script: {', b'', 1)
        if b'guid: ' in body or b'm_Script' in doc:
            try:
                tree = self.old.tree(sf, pid)
            except ValueError as e:
                return self.note('shipped object not readable', (str(e)[:120], getattr(asset, 'path', '')))
            self.learn.project_side(sf, tree, asset.tree(fid))

    def prefab(self, sf, root, rel, guid):
        asset, h = pt.Asset(self.project / rel), self.hierarchy(sf)
        roots, go, kids = prefab_tree(asset)
        roots = [r for r in roots if go[r][0] == h.go[root][0]] or roots
        if len(roots) != 1:
            return self.note('prefab without a single root', (rel, len(roots)))
        stack = [(root, roots[0])]
        while stack:
            g, f = stack.pop()
            if h.go[g][0] != go[f][0]:
                self.note('prefab object name differs', (rel, h.go[g][0], go[f][0]))
                continue
            self.add((sf.name, g), (f, guid, 3))
            self.follow(sf, g, asset, f)
            a, b = [c for c in h.go[g][1] if c in sf.objects], [c for c in go[f][1] if c in asset.kind]
            if [sf.objects[c].type.value for c in a] != [asset.kind[c] for c in b]:
                self.note('prefab components differ', (rel, h.go[g][0], len(a), len(b)))
                a, b = zip(*[(x, y) for x, y in zip(a, b) if sf.objects[x].type.value == asset.kind[y]] or [((), ())]) if a and b else ((), ())
            for c, d in zip(a, b):
                self.add((sf.name, c), (d, guid, 3))
                self.follow(sf, c, asset, d)
            x, y = h.children(g), kids.get(f, [])
            if len(x) != len(y):
                self.note('prefab children differ', (rel, h.go[g][0], len(x), len(y)))
                m = nth([(go[c][0], c) for c in y])
                stack += [(v, m[k]) for k, v in nth([(h.go[c][0], c) for c in x]).items() if k in m]
            else:
                stack += zip(x, y)

    def visit(self, key, ref):
        name, pid = key
        fid, guid, kind = ref
        rel = self.index.get(guid)
        if rel is None:
            return self.note('project has no file with this GUID', (key, ref))
        suffix = Path(rel).suffix
        if suffix not in YAML:
            return
        sf = self.file_of(name)
        if pid not in sf.objects:
            return self.note('link to a missing object', (key, ref))
        if suffix == '.prefab':
            root = self.top(sf, pid)
            if root is None:
                return self.note('no prefab root', (key, rel))
            if (guid, root) not in self.done:
                self.done.add((guid, root))
                self.prefab(sf, root, rel, guid)
        elif (guid, fid) not in self.done:
            self.done.add((guid, fid))
            if guid not in self.assets:
                self.assets[guid] = load(self.project / rel)
            if suffix == '.controller':
                self.motions(sf, pid, self.assets[guid])
            elif fid in self.assets[guid].docs:
                self.learn.home = guid
                self.follow(sf, pid, self.assets[guid], fid)
                self.learn.home = None
            else:
                self.note('file id missing in project file', (rel, fid))
            if len(self.assets[guid].order) == 1:
                del self.assets[guid]

    def motions(self, sf, pid, asset):
        """Clips and masks of an animator controller, matched by the name of the state or layer using them."""
        t = self.old.tree(sf, pid)
        c, tos = t['m_Controller'], dict(t['m_TOS'])
        ours, theirs = collections.defaultdict(list), collections.defaultdict(list)
        for m in c['m_StateMachineArray']:
            for s in m['data']['m_StateConstantArray']:
                s = s['data']
                n = s['m_BlendTreeConstantArray'][0]['data']['m_NodeArray'] if s['m_BlendTreeConstantArray'] else []
                if len(n) == 1 and n[0]['data']['m_ClipID'] != 0xffffffff:
                    ours[tos.get(s['m_NameID'])].append(t['m_AnimationClips'][n[0]['data']['m_ClipID']])
        for f in asset.order:
            if asset.kind[f] == 1102:
                s = asset.tree(f)
                m = s.get('m_Motion') or {}
                if m.get('guid'):
                    theirs[s['m_Name']].append((int(m['fileID']), m['guid'], int(m['type'])))
        for name, a in ours.items():
            b = theirs.get(name, ())
            if len({x['m_PathID'] for x in a}) == len(set(b)) == 1:
                x = self.old.target(sf, a[0])
                if x and x[1] is not None:
                    self.add((x[1].name, x[2]), b[0])

    def main_object(self, sf, pid, guid):
        """Link an asset that a path or name identifies to the main object of its project file."""
        rel, t = self.index[guid], sf.objects[pid].type
        if Path(rel).suffix in YAML:
            asset = load(self.project / rel)
            same = [f for f in asset.order if asset.kind[f] == t.value]
            if len(same) != 1:
                self.note('several objects of this type in the file', (rel, t.name, len(same)))
                return 0
            ref = (same[0], guid, 2)
        else:
            ref = ({28: 2800000, 48: 4800000, 72: 7200000, 83: 8300000, 128: 12800000, 49: 4900000, 213: 21300000}.get(t.value, t.value * 100000), guid, 3)
        self.add((sf.name, pid), ref)
        return 1

    def by_name(self):
        used = {r[1] for r in self.links.values()}
        free, want = collections.defaultdict(list), collections.defaultdict(list)
        for g, rel in self.index.items():
            if g not in used and rel.startswith('Assets/'):
                free[(Path(rel).stem, bundle_folder(rel))].append(g)
        names = [p.name for p in self.old.side.data.iterdir() if p.suffix == '.assets'] + [f.name for f in self.old.side.bundle_files]
        for n in names:
            sf = self.file_of(n)
            h = self.hierarchy(sf)
            where = self.folders().get(sf.name, '')
            for pid in [g for g in h.roots] + h.rest:
                if (sf.name, pid) not in self.links:
                    name = self.old.ident(sf, pid)[1]
                    if name:
                        want[(name, sf.objects[pid].type.name, where)].append((sf, pid))
        n = 0
        for (name, t, where), items in want.items():
            hits = [g for g in free.get((name, where), ()) if fits(t, self.index[g])]
            if len(items) == len(hits) == 1:
                sf, pid = items[0]
                if t == 'GameObject':
                    self.prefab(sf, pid, self.index[hits[0]], hits[0])
                    self.done.add((hits[0], pid))
                    n += 1
                else:
                    n += self.main_object(sf, pid, hits[0])
        return n

    def folders(self):
        """Project bundle folder of each bundle file, from the links found so far."""
        c = collections.defaultdict(collections.Counter)
        for (f, _), r in self.links.items():
            if f.upper().startswith('CAB-'):
                c[f][bundle_folder(self.index.get(r[1], ''))] += 1
        return {f: x.most_common(1)[0][0] for f, x in c.items()}

    def run(self):
        seen = self.__dict__.setdefault('seen', set())
        while True:
            for key, refs in list(self.learn.project.items()):
                if key not in self.links:
                    self.add(key, refs.most_common(1)[0][0])
                if len(refs) > 1:
                    self.note('references disagree', (key, dict(refs)))
                    del self.learn.project[key]
            todo = [k for k in self.links if k not in seen]
            if not todo:
                return
            for k in todo:
                seen.add(k)
                self.visit(k, self.links[k])


def main():
    old_game, reftypes, project, run = sys.argv[1], sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])
    t0 = time.time()
    index = project_index(project, run / 'project-index.pkl')
    print(f'{len(index)} project files indexed, {time.time() - t0:.0f}s', flush=True)
    old = Build(old_game, reftypes, bundles=True)
    link = Linker(old, project, index)
    for p in sorted((run / 'patches').glob('*.pkl')):
        for key, refs in pickle.load(open(p, 'rb'))['project'].items():
            if not key[0].startswith('level'):
                link.learn.project[key].update(refs)
    print(f'{len(link.learn.project)} links from scenes, {time.time() - t0:.0f}s', flush=True)
    by_path = {v.lower(): k for k, v in index.items()}
    named = 0
    for sf in old.side.bundle_files:
        for o in sf.objects.values():
            if o.type.name != 'AssetBundle':
                continue
            tree = o.read_typetree()
            for path, info in tree['m_Container']:
                pid = info['asset']['m_PathID']
                if info['asset']['m_FileID'] or pid not in sf.objects:
                    continue
                tail = path.lower().split('assets/', 1)[-1]
                hit = next((by_path[c] for c in (f"assets/assetbundles/{tree['m_AssetBundleName'].split('.')[0]}/{tail}", 'assets/' + tail) if c in by_path), None)
                if hit and Path(index[hit]).suffix == '.prefab' and sf.objects[pid].type.name == 'GameObject':
                    link.prefab(sf, pid, index[hit], hit)
                    link.done.add((hit, pid))
                    named += 1
                elif hit:
                    named += link.main_object(sf, pid, hit)
                else:
                    link.note('bundle path not in project', (tree['m_AssetBundleName'], path))
    print(f'{named} prefabs from bundle paths, {time.time() - t0:.0f}s', flush=True)
    ggm = old.side.file('globalgamemanagers')
    loaded = 0
    for o in ggm.objects.values():
        if o.type.name == 'ResourceManager':
            stems = collections.defaultdict(list)
            for g, rel in index.items():
                if '/Resources/' in rel or rel.startswith('Assets/Resources/'):
                    stems[rel.lower().split('resources/', 1)[1].rsplit('.', 1)[0]].append(g)
            for path, ptr in o.read_typetree()['m_Container']:
                t = old.target(ggm, ptr)
                if t is None or t[1] is None or t[2] not in t[1].objects or (t[1].name, t[2]) in link.links:
                    continue
                kind = t[1].objects[t[2]].type.name
                hits = [g for g in stems.get(path.lower(), ()) if fits(kind, index[g])]
                if len(hits) != 1:
                    link.note('Resources path without one project file', (path, kind, len(hits)))
                elif kind == 'GameObject':
                    link.prefab(t[1], t[2], index[hits[0]], hits[0])
                    link.done.add((hits[0], t[2]))
                    loaded += 1
                else:
                    loaded += link.main_object(t[1], t[2], hits[0])
    print(f'{loaded} assets from the Resources table, {time.time() - t0:.0f}s', flush=True)
    link.run()
    print(f'{len(link.links)} objects linked by structure, {time.time() - t0:.0f}s', flush=True)
    for turn in range(3):
        n = link.by_name()
        link.run()
        print(f'{n} more by a name that is unique on both sides', flush=True)
        if not n:
            break
    print(f'{len(link.links)} objects linked after following references, {time.time() - t0:.0f}s', flush=True)
    pickle.dump({'links': link.links, 'trouble': dict(link.trouble), 'examples': dict(link.examples)}, open(run / 'links.pkl', 'wb'))
    total, got = collections.Counter(), collections.Counter()
    names = [p.name for p in old.side.data.iterdir() if p.suffix == '.assets'] + [f.name for f in old.side.bundle_files]
    for n in names:
        sf = link.file_of(n)
        for pid, o in sf.objects.items():
            if o.type.name not in IGNORED:
                total[o.type.name] += 1
                got[o.type.name] += (sf.name, pid) in link.links
    print(f'shared objects {sum(total.values())}, linked {sum(got.values())}')
    print('not linked:', {t: total[t] - got[t] for t, _ in total.most_common() if total[t] != got[t]})
    for k, v in link.trouble.most_common():
        print(v, k, str(link.examples[k][:3])[:330])
    print(f'done {time.time() - t0:.0f}s', flush=True)


if __name__ == '__main__':
    main()
