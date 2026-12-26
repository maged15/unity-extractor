#!/usr/bin/env python3
"""Compare a rebuilt player's serialized data with the shipped one's, object by object.

Compiling and starting say nothing about data that came back wrong, such as an empty asset or a
lost reference. This reads every object of both players -- engine types through Unity's type trees, MonoBehaviours through trees
generated from each player's own Managed assemblies, [SerializeReference] data likewise -- turns
object references into names that mean the same in both builds (scene objects by hierarchy path,
assets by type + name, Unity built-ins by id), and compares the results as multisets: per scene
file (levelN against levelN, same build index), and over the pool of every non-scene file
(sharedassets*, resources.assets, globalgamemanagers*), since the build is free to place a shared
asset in a different sharedassets file.

Stream offsets into .resS/.resource files are dropped (sizes kept); large arrays are hashed.
Shaders are skipped (tools/shader-rebuild/compare_player.py proves those).

With --bundles it compares the asset bundles under StreamingAssets instead (one pool: vehicles,
ammo clips, localization, fools2025), whose MonoBehaviours carry their own type trees.
--prefix limits the comparison to objects under one hierarchy path or with one name (`/T55A`).

Usage: compare_player_data.py <vanilla game dir> <built game dir> [--only NAMES] [--bundles]
                              [--prefix PATH] [--out report.json]
  NAMES: comma list of `assets` (the non-scene pool) and scene files (`level12`); default all.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import mmap, math, re
import sys
from pathlib import Path

import UnityPy
import newer_unity  # noqa: F401
import unpack
from unpack import data_dir  # noqa: F401
from UnityPy.helpers import TypeTreeHelper
from layouts import ShippedLayouts as TypeTreeGenerator

SKIP_TYPES = {'Shader'}
BUILTIN_FILES = {'unity default resources', 'unity_builtin_extra'}
STREAM_KEYS = {'m_StreamData', 'm_Resource', 'm_ExternalResources'}
HASH_LEN = 64
EXAMPLES = 12

BOOST = TypeTreeHelper.read_typetree_boost


def starts_like_a_bundle(path):
    with open(path, 'rb') as f:
        return f.read(8) == b'UnityFS\0'


def whole(path):
    """Refuse a bundle shorter than its header says: the library reads what is there and reports nothing."""
    with open(path, 'rb') as f:
        r = unpack.Reader(f)
        r.text(), r.get('I'), r.text(), r.text()
        size, = r.get('q')
    if path.stat().st_size < size:
        raise ValueError(f'cut short: {path.stat().st_size} of {size} bytes')


def settings_tree(obj):
    """(tree, bytes left over) of a settings object. Unity adds fields at the end of PlayerSettings within one release
    line, so a few unknown bytes behind the last known field are allowed there; everything before them reads the same."""
    try:
        return obj.read_typetree(), 0
    except ValueError as e:
        read = re.search(r'only read (\d+) bytes', str(e))
        left = obj.byte_size - int(read[1]) if read else 0
        if obj.type.name != 'PlayerSettings' or not 0 < left <= 16:
            raise
        return obj.read_typetree(check_read=False), left


class Side:
    """One player: its files (loaded on demand), a type-tree generator for its assemblies, and
    per-file indexes (GameObject paths, component owners, script classes, canonical names)."""

    def __init__(self, game: Path, bundles: bool = False, version: str = '2022.3.62f2', managed: Path = None):
        self.data = data_dir(game)
        self.env = UnityPy.Environment(path=str(self.data))
        self.generator = TypeTreeGenerator(version)
        if managed or not self.data.name.endswith('_Data'):      # DLLs made from an Il2Cpp build, or a macOS game
            self.generator.load_local_dll_folder(str(managed or self.data / 'Managed'))
        else:
            self.generator.load_local_game(str(game))
        self.env.typetree_generator = self.generator
        self.index: dict[int, dict] = {}      # id(SerializedFile) -> index
        self.names: dict[tuple, tuple] = {}   # (id(sf), path_id) -> canonical name
        self.scripts: dict[tuple, str] = {}
        self.bundle_files, self.own_bundles, self.bundles_left = [], [], []
        if bundles:
            self.load_bundles()
            self.bundle_files = [f for f in self.env.cabs.values() if hasattr(f, 'objects')]

    def load_bundles(self):
        """Addressables' bundles, and the game's own asset bundles, which have any name or none."""
        root = self.data / 'StreamingAssets'
        addressed = sorted((root / 'aa').rglob('*.bundle'))
        listed = set(addressed)
        own = [p for p in sorted(root.rglob('*')) if p not in listed and p.is_file() and starts_like_a_bundle(p)]
        game = {p.name.lower() for d in (self.data, self.data / 'Resources') if d.is_dir() for p in d.iterdir() if p.is_file()}
        for p in addressed + own:
            rel = p.relative_to(root).as_posix()
            before = dict(self.env.cabs)
            try:
                whole(p)
                files = self.env.load_file(str(p)).files
                objects = [o for f in files.values() for o in getattr(f, 'objects', {}).values()]
            except Exception as e:  # noqa: BLE001 -- encrypted or damaged: named, and the others are read
                self.bundles_left.append((rel, f'{type(e).__name__} {str(e)[:120]}'))
                continue
            names = {UnityPy.environment.simplify_name(n) for n in files}
            why = None
            if names & game:                        # a build of its own: its files must not stand in for the game's
                why = 'it has files with the names of files of the game itself'
                drop = names
            else:
                drop = names & before.keys()
                if drop:
                    why = 'another bundle has a file of the same name, and only the first of the two is read'
                elif any(not hasattr(f, 'objects') and not n.lower().endswith(('.ress', '.resource')) for n, f in files.items()):
                    why = 'a file in it is not one Unity\'s format can be read from (damaged or encrypted)'
            for n in drop:                          # the first of a name stays
                self.env.cabs.pop(n, None)
                if n in before:
                    self.env.cabs[n] = before[n]
            if why:
                self.bundles_left.append((rel, why))
            elif p not in listed and any(o.type.name not in ('AssetBundle', 'AssetBundleManifest') for o in objects):
                self.own_bundles.append(rel)

    def file(self, name: str):
        cab = self.env.get_cab(name)
        if cab is None:
            # mapped, not read: files are shared between worker processes and cost no memory of their own
            with open(self.data / name, 'rb') as f:
                self.env.load_file(memoryview(mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)), name=name)
            cab = self.env.get_cab(name)
        return cab

    def unload(self, name: str):
        sf = self.env.get_cab(name)
        if sf is None:
            return
        self.index.pop(id(sf), None)
        self.names = {k: v for k, v in self.names.items() if k[0] != id(sf)}
        self.env.files.pop(name, None)
        self.env.cabs.pop(UnityPy.environment.simplify_name(name), None)

    def external(self, sf, file_id: int):
        """(builtin name, None) or (None, SerializedFile) for a PPtr's m_FileID."""
        if file_id == 0:
            return None, sf
        if not 0 < file_id <= len(sf.externals):
            return f'bad file id {file_id}', None
        path = sf.externals[file_id - 1].path
        base = path.replace('\\', '/').rsplit('/', 1)[-1].lower()
        if base in BUILTIN_FILES:
            return base, None
        cab = self.env.get_cab(base)
        if cab is None:
            real = next((p.name for p in self.data.iterdir() if p.name.lower() == base), None)
            if real is None:
                return base, None
            cab = self.file(real)
        return None, cab

    def read(self, obj):
        """Full type tree as a dict; MonoBehaviours through the generator. Falls back to the
        Python reader (generator-backed reference types) for [SerializeReference] data."""
        try:
            return obj.read_typetree()
        except Exception:
            TypeTreeHelper.read_typetree_boost = None
            try:
                return obj.read_typetree()
            finally:
                TypeTreeHelper.read_typetree_boost = BOOST

    def script_class(self, sf, pptr) -> str:
        fid, pid = pptr['m_FileID'], pptr['m_PathID']
        if pid == 0:
            return '?'
        builtin, target = self.external(sf, fid)
        if target is None:
            return f'{builtin}:{pid}'
        key = (id(target), pid)
        if key not in self.scripts:
            try:
                s = target.objects[pid].read_typetree()
                self.scripts[key] = f"{s['m_Namespace']}.{s['m_ClassName']}".lstrip('.')
            except Exception:
                self.scripts[key] = '?'
        return self.scripts[key]

    def build_index(self, sf) -> dict:
        """GameObject hierarchy paths, component -> GameObject, MonoBehaviour script classes."""
        if id(sf) in self.index:
            return self.index[id(sf)]
        go_name, go_components, father, t_go, owner = {}, {}, {}, {}, {}
        for pid, obj in sf.objects.items():
            t = obj.type.name
            if t == 'GameObject':
                tree = obj.read_typetree()
                go_name[pid] = tree['m_Name']
                comps = [c['component'] if isinstance(c, dict) and 'component' in c else c
                         for c in tree['m_Component']]
                go_components[pid] = [c['m_PathID'] for c in comps]
                for c in comps:
                    owner[c['m_PathID']] = pid
            elif t in ('Transform', 'RectTransform'):
                tree = obj.read_typetree()
                t_go[pid] = tree['m_GameObject']['m_PathID']
                father[pid] = tree['m_Father']['m_PathID']
        go_transform = {go: t for t, go in t_go.items()}
        paths: dict[int, str] = {}

        def path(go: int) -> str:
            if go in paths:
                return paths[go]
            t = go_transform.get(go)
            parent = father.get(t, 0) if t is not None else 0
            parent_go = t_go.get(parent)
            p = (path(parent_go) if parent_go is not None else '') + '/' + go_name.get(go, '?')
            paths[go] = p
            return p

        sys.setrecursionlimit(100000)
        for go in go_name:
            path(go)
        idx = {'paths': paths, 'owner': owner, 'scene': sf.name.lower().startswith('level')}
        self.index[id(sf)] = idx
        return idx

    def script_of(self, sf, obj) -> str:
        try:
            script = obj.parse_monobehaviour_head().m_Script
        except Exception:
            return '?'
        name = self.script_class(sf, {'m_FileID': script.m_FileID, 'm_PathID': script.m_PathID})
        if name.startswith('unity default resources:'):               # one of the engine's own, whose record says what it is
            try:
                s = script.deref_parse_as_object()
                return f'{s.m_Namespace}.{s.m_ClassName}'.lstrip('.')
            except Exception:  # noqa: BLE001 -- the file is not in this build: the number stays its name
                pass
        return name

    def name(self, sf, pid: int) -> tuple:
        """What an object is, in terms that do not depend on file layout or path ids."""
        key = (id(sf), pid)
        if key in self.names:
            return self.names[key]
        obj = sf.objects.get(pid)
        if obj is None:
            n = ('dangling', sf.name, pid)
        else:
            idx = self.build_index(sf)
            scope = 'scene' if idx['scene'] else 'asset'
            t = obj.type.name
            if t == 'GameObject':
                n = (scope, t, idx['paths'].get(pid, '?'))
            elif pid in idx['owner']:
                extra = ''
                if t == 'MonoBehaviour':
                    extra = self.script_of(sf, obj)
                n = (scope, t, idx['paths'].get(idx['owner'][pid], '?'), extra)
            else:
                try:
                    nm = obj.peek_name()
                except Exception:
                    nm = None
                extra = ''
                if t == 'MonoBehaviour':
                    extra = self.script_of(sf, obj)
                n = (scope, t, nm, extra)
        self.names[key] = n
        return n

    def pptr(self, sf, value: dict):
        fid, pid = value['m_FileID'], value['m_PathID']
        if pid == 0:
            return None
        builtin, target = self.external(sf, fid)
        if target is None:
            return ('builtin', builtin, pid)
        return self.name(target, pid)


def ordered(value):
    """Field order left out: a recompiled class may serialize the same fields in another order
    (the decompiler declares auto-property backing fields after plain fields)."""
    if isinstance(value, dict):
        return tuple(sorted((k, ordered(v)) for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return [ordered(v) for v in value]
    return value


def digest(value) -> str:
    return hashlib.sha1(repr(ordered(value)).encode()).hexdigest()[:16]


def canon(side: Side, sf, value, key: str = ''):
    if isinstance(value, dict):
        if set(value) == {'m_FileID', 'm_PathID'}:
            return side.pptr(sf, value)
        out = {}
        for k, v in value.items():
            if k in STREAM_KEYS and isinstance(v, dict):
                out[k] = {kk: vv for kk, vv in v.items() if kk in ('size', 'm_Size')}
            elif k in STREAM_KEYS and isinstance(v, list):
                out[k] = len(v)
            else:
                out[k] = canon(side, sf, v, k)
        return out
    if isinstance(value, (list, tuple)):
        if len(value) > HASH_LEN and all(isinstance(x, (int, float, bool)) for x in value[:8]):
            return ('array', len(value), digest([repr(x) for x in value]))
        return [canon(side, sf, v) for v in value]
    if isinstance(value, (bytes, bytearray)):
        return ('bytes', len(value), hashlib.sha1(value).hexdigest()[:16])
    if isinstance(value, float) and math.isnan(value):
        return 'nan'
    return value


def diff(a, b, path='', out=None, limit=20):
    out = [] if out is None else out
    if len(out) >= limit:
        return out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in list(a) + [k for k in b if k not in a]:
            if k not in a or k not in b:
                out.append((f'{path}.{k}', 'only vanilla' if k in a else 'only build'))
            else:
                diff(a[k], b[k], f'{path}.{k}', out, limit)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append((f'{path}', f'len {len(a)} vs {len(b)}'))
        for i, (x, y) in enumerate(zip(a, b)):
            diff(x, y, f'{path}[{i}]', out, limit)
    elif a != b:
        out.append((path, f'{str(a)[:160]} vs {str(b)[:160]}'))
    return out


def under(ident: tuple, prefix: str) -> bool:
    return any(isinstance(x, str) and (x == prefix or x.startswith(prefix + '/')) for x in ident[2:3])


def collect(side: Side, files: list, stats: collections.Counter, prefix: str | None = None):
    """{(type, identity): [canonical tree, ...]} for every object of these files (names or
    loaded SerializedFiles), optionally only those under `prefix`."""
    groups = collections.defaultdict(list)
    for name in files:
        sf = side.file(name) if isinstance(name, str) else name
        side.build_index(sf)
        for pid, obj in sf.objects.items():
            t = obj.type.name
            if t in SKIP_TYPES:
                continue
            ident = side.name(sf, pid)
            if prefix is not None and not under(ident, prefix):
                continue
            try:
                tree = side.read(obj)
            except Exception:
                # The generator lays out a few classes short (the rest of the object unread):
                # compare the fields it does read, plus the object's size.
                try:
                    tree = {'partial': obj.read_typetree(check_read=False), 'size': obj.byte_size}
                    stats[f'partial {t}'] += 1
                except Exception as e:
                    stats[f'unreadable {t}'] += 1
                    groups[(t, ident)].append({'unreadable': type(e).__name__, 'size': obj.byte_size})
                    continue
            if t == 'MonoBehaviour' and isinstance(tree, dict) and 'm_Script' in tree:
                # the generated layouts misread this PPtr; the header parse names the class
                tree['m_Script'] = side.script_of(sf, obj)
            groups[(t, ident)].append(canon(side, sf, tree))
    return groups


def unmatched(items: list, common: collections.Counter) -> list:
    """The items left once `common` (digest -> count) equal ones are taken out."""
    used, left = collections.Counter(), []
    for x in items:
        d = digest(x)
        if used[d] < common[d]:
            used[d] += 1
        else:
            left.append(x)
    return left


def compare(label: str, van: dict, built: dict, report: dict):
    per_type = collections.defaultdict(collections.Counter)
    examples = collections.defaultdict(list)
    for key in set(van) | set(built):
        t = key[0]
        a, b = van.get(key, []), built.get(key, [])
        common = collections.Counter(digest(x) for x in a) & collections.Counter(digest(x) for x in b)
        per_type[t]['equal'] += sum(common.values())
        left, right = unmatched(a, common), unmatched(b, common)
        search = len(left) * len(right) <= 2500
        for x in left:
            if not right:
                per_type[t]['only vanilla'] += 1
                if len(examples[t]) < EXAMPLES:
                    examples[t].append({'key': repr(key[1])[:300], 'only': 'vanilla'})
                continue
            # pair what is left by fewest differences
            best = min(range(len(right)), key=lambda i: len(diff(x, right[i], limit=50))) if search else 0
            y = right.pop(best)
            per_type[t]['different'] += 1
            if len(examples[t]) < EXAMPLES:
                examples[t].append({'key': repr(key[1])[:300], 'diff': diff(x, y)})
        for _ in right:
            per_type[t]['only build'] += 1
            if len(examples[t]) < EXAMPLES:
                examples[t].append({'key': repr(key[1])[:300], 'only': 'build'})
    report[label] = {'types': {t: dict(c) for t, c in sorted(per_type.items())},
                     'examples': dict(examples)}
    bad = {t: c for t, c in per_type.items() if set(c) - {'equal'}}
    total = sum(sum(c.values()) for c in per_type.values())
    print(f'{label}: {total} objects, {sum(c["equal"] for c in per_type.values())} equal, '
          f'{len(bad)} types with differences', flush=True)
    for t, c in sorted(bad.items()):
        print(f'  {t}: {dict(c)}', flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('vanilla', type=Path)
    ap.add_argument('built', type=Path)
    ap.add_argument('--only')
    ap.add_argument('--bundles', action='store_true')
    ap.add_argument('--prefix')
    ap.add_argument('--out', type=Path)
    args = ap.parse_args()
    import game_settings                             # it imports this module, so only here
    van, built = (Side(g, args.bundles, game_settings.unity_version(data_dir(g))) for g in (args.vanilla, args.built))     # each player's layouts by its own version's rules
    only = set(args.only.split(',')) if args.only else None
    report = {}

    def listing(side: Side):
        return sorted(p.name for p in side.data.iterdir() if p.is_file() and (
            p.suffix == '.assets' or p.name == 'globalgamemanagers'
            or (p.name.startswith('level') and p.suffix == '')))

    if args.bundles:
        sv, sb = collections.Counter(), collections.Counter()
        compare('bundles', collect(van, van.bundle_files, sv, args.prefix),
                collect(built, built.bundle_files, sb, args.prefix), report)
        report['bundles']['unreadable'] = {'vanilla': dict(sv), 'build': dict(sb)}
        if args.out:
            args.out.write_text(json.dumps(report, indent=1, default=str), encoding='utf-8')
        return
    lv, lb = listing(van), listing(built)
    if lv != lb:
        print('file lists differ:', sorted(set(lv) ^ set(lb)), flush=True)
    if only is None or 'assets' in only:
        pool = [f for f in lv if not f.startswith('level')]
        stats_v, stats_b = collections.Counter(), collections.Counter()
        compare('assets', collect(van, pool, stats_v),
                collect(built, [f for f in lb if not f.startswith('level')], stats_b), report)
        report['assets']['unreadable'] = {'vanilla': dict(stats_v), 'build': dict(stats_b)}
    levels = sorted((f for f in lv if f.startswith('level') and f in lb), key=lambda f: int(f[5:]))
    for lvl in levels:
        if only is not None and lvl not in only:
            continue
        stats_v, stats_b = collections.Counter(), collections.Counter()
        compare(lvl, collect(van, [lvl], stats_v), collect(built, [lvl], stats_b), report)
        report[lvl]['unreadable'] = {'vanilla': dict(stats_v), 'build': dict(stats_b)}
        van.unload(lvl)
        built.unload(lvl)
        if args.out:
            args.out.write_text(json.dumps(report, indent=1, default=str), encoding='utf-8')
    if args.out:
        args.out.write_text(json.dumps(report, indent=1, default=str), encoding='utf-8')


if __name__ == '__main__':
    main()
