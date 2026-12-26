"""Pair old build, new build and project objects by structure, and work out field-level edits.

References are followed in parallel through all three, so "this shipped object is that project asset"
is learned from real links. A reference the project does not have yet is written as a placeholder
naming the new build's object ({fileID: 0, guid: @@file|pid@@, type: 0}) and resolved at the end.
"""
import collections, hashlib, json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_player_data as cpd, game_settings, layouts, project_text as pt, unity_text as ut  # noqa: E401,E402

PLACE = '{{fileID: 0, guid: @@{}|{}@@, type: 0}}'
OWN_MESH = 'own mesh in {}'     # stands for a file in PLACE: what an object of that scene drew from a merged mesh
IGNORED = {'PreloadData', 'AssetBundle', 'AssetBundleManifest', 'MonoScript'}
BUILTIN = {'unity default resources': '0000000000000000e000000000000000', 'unity_builtin_extra': '0000000000000000f000000000000000'}


def is_ref(v):
    return isinstance(v, dict) and len(v) == 2 and 'm_PathID' in v and 'm_FileID' in v


class Build:
    """One shipped version with cached trees, layouts and object identities."""
    codeless = False        # no code of the game could be had: only data with its own layout is read in full

    def __init__(self, game, reftypes=None, bundles=False, version=None, managed=None):
        version = version or game_settings.unity_version(cpd.data_dir(Path(game)))
        self.side = cpd.Side(Path(game), bundles, version, managed)
        layouts.use_reference_types(reftypes, self.side.generator, self.side.bundle_files)
        self.tags = ut.read_tags(self.side.file('globalgamemanagers').objects.values())
        self.layout, self.idents = {}, {}
        moved = Path(reftypes).with_name('moved-classes.json') if reftypes else None                   # old name -> new name, see update.py
        self.moved = json.loads(moved.read_text(encoding='utf-8')) if moved and moved.exists() else {}

    def cls(self, sf, obj):
        if obj.type.name != 'MonoBehaviour':
            return obj.type.name
        c = self.side.script_of(sf, obj)
        return self.moved.get(c, c)

    def tree(self, sf, pid):
        obj = sf.objects[pid]
        return ut.to_editor(obj.type.name, self.side.read(obj), self.tags)

    def node(self, sf, pid):
        obj = sf.objects[pid]
        base = ut.editor_layout(obj.type.value)
        if obj.type.name != 'MonoBehaviour':
            return base
        if not obj.parse_monobehaviour_head().m_Script.m_PathID:
            return base                      # script missing in the shipped game: only the common fields exist
        c = self.side.script_of(sf, obj)
        if c not in self.layout:
            try:
                src = obj.serialized_type.node if getattr(obj.serialized_type, 'node', None) else obj.generate_monobehaviour_node()
            except Exception:  # noqa: BLE001
                if not self.codeless:
                    raise
                return base
            have = {k.name for k in base.children}
            s = ut.script_layout(src)
            self.layout[c] = ut.Node(base.type, base.name, base.version, base.children + [k for k in s.children if k.name not in have])
        return self.layout[c]

    def target(self, sf, ref):
        """(None, SerializedFile, pid) | (builtin file, None, pid) | None for a null reference."""
        if not ref['m_PathID']:
            return None
        b, t = self.side.external(sf, ref['m_FileID'])
        return (b, t, ref['m_PathID'])

    def ident(self, sf, pid):
        key = (id(sf), pid)
        if key not in self.idents:
            obj = sf.objects.get(pid)
            if obj is None:
                self.idents[key] = ('missing', pid)
            else:
                try:
                    name = obj.read_typetree()['m_ParsedForm']['m_Name'] if obj.type.name == 'Shader' else obj.peek_name() or ''
                except Exception:
                    name = ''
                self.idents[key] = (obj.type.name, name, self.cls(sf, obj) if obj.type.name == 'MonoBehaviour' else '')
        return self.idents[key]


class Hierarchy:
    def __init__(self, build, sf, only=None):
        self.build, self.sf = build, sf
        self.go, self.father, self.kids, self.t_go, self.roots, self.rest = {}, {}, {}, {}, [], []
        owned = set()
        for pid, obj in sf.objects.items():
            t = obj.type.name
            if t == 'GameObject':
                tree = obj.read_typetree()
                comps = [c['component'] if 'component' in c else c for c in tree['m_Component']]
                self.go[pid] = (tree['m_Name'], [c['m_PathID'] for c in comps])
                owned.update(self.go[pid][1])
            elif t in ('Transform', 'RectTransform'):
                tree = obj.read_typetree()
                self.t_go[pid] = tree['m_GameObject']['m_PathID']
                self.father[pid] = tree['m_Father']['m_PathID']
                self.kids[pid] = [c['m_PathID'] for c in tree['m_Children']]
        self.transform = {g: t for t, g in self.t_go.items()}
        self.roots = [g for g in self.go if self.father.get(self.transform.get(g), 0) == 0]
        self.rest = [p for p, o in sf.objects.items() if p not in self.go and p not in owned and p not in self.t_go
                     and o.type.name not in IGNORED]

    def children(self, g):
        return [self.t_go[t] for t in self.kids.get(self.transform.get(g), []) if t in self.t_go]

    def walk(self, g):
        """All objects of a tree, top down: every game object, then its components, then its children."""
        out, stack = [], [g]
        while stack:
            g = stack.pop()
            out += [g] + [c for c in self.go[g][1] if c in self.sf.objects]
            stack += reversed(self.children(g))
        return out


def nth(items):
    seen, out = collections.Counter(), {}
    for key, v in items:
        out[(key, seen[key])] = v
        seen[key] += 1
    return out


def pair_objects(a, b):
    """{new pid: old pid} for two Hierarchies, top down: same parent, same name, same position."""
    out, stack = {}, []

    def match(xs, ys):
        old = nth(xs)
        for key, y in nth(ys).items():
            if key in old:
                yield old[key], y
    stack += list(match([(a.go[g][0], g) for g in a.roots], [(b.go[g][0], g) for g in b.roots]))
    while stack:
        x, y = stack.pop()
        out[y] = x
        comp = lambda h, g: [(h.build.cls(h.sf, h.sf.objects[c]).replace('RectTransform', 'Transform'), c)
                             for c in h.go[g][1] if c in h.sf.objects]
        for p, q in match(comp(a, x), comp(b, y)):
            if a.sf.objects[p].type == b.sf.objects[q].type:
                out[q] = p
        stack += list(match([(a.go[c][0], c) for c in a.children(x)], [(b.go[c][0], c) for c in b.children(y)]))
    out.update(pair_rest(a, b))
    return out


def digest(h, pid):
    """Content of an asset with every reference replaced by the identity of its target, and no stream offsets."""
    def key(v):
        t = h.build.target(h.sf, v)
        return None if t is None else ('builtin', t[0], t[2]) if t[1] is None else h.build.ident(*t[1:])
    try:
        tree = h.build.tree(h.sf, pid)
    except ValueError:
        return ('raw', bytes(h.sf.objects[pid].get_raw_data()))
    for k in ('m_StreamData', 'm_Resource'):
        if isinstance(tree.get(k), dict):
            tree = {**tree, k: tree[k].get('size', tree[k].get('m_Size'))}
    return hashlib.blake2b(repr(settle(tree, key)).encode('utf-8', 'surrogateescape'), digest_size=16).digest()


def pair_rest(a, b):
    """Assets outside the hierarchy: by type and name; several of one name by content first, then by order."""
    groups = collections.defaultdict(lambda: ([], []))
    for h, side in ((a, 0), (b, 1)):
        for p in h.rest:
            groups[h.build.ident(h.sf, p)][side].append(p)
    for xs, ys in groups.values():
        if not xs or not ys:
            continue
        if len(xs) > 1 or len(ys) > 1:
            size = lambda h, l: [h.sf.objects[p].byte_size for p in l]
            if size(a, xs) != size(b, ys) or any(bytes(a.sf.objects[p].get_raw_data()) != bytes(b.sf.objects[q].get_raw_data()) for p, q in zip(xs, ys)):
                have = collections.defaultdict(list)
                for p in xs:
                    have[digest(a, p)].append(p)
                left = []
                for q in ys:
                    same = have.get(digest(b, q))
                    if same:
                        yield q, same.pop(0)
                    else:
                        left.append(q)
                rest = {p for l in have.values() for p in l}
                xs, ys = [p for p in xs if p in rest], left
        for p, q in zip(xs, ys):
            yield q, p


class Learner:
    """Collects old->project and new->old links while trees are walked side by side."""

    def __init__(self, old, new):
        self.old, self.new, self.home = old, new, None      # home: GUID of the file whose own objects are being linked
        self.project = collections.defaultdict(collections.Counter)   # (old file, pid) -> project refs seen
        self.partner = collections.defaultdict(collections.Counter)   # (new file, pid) -> (old file, pid)

    def project_side(self, sf, v, y):
        if is_ref(v):
            t = self.old.target(sf, v)
            if t and t[1] is not None and isinstance(y, dict) and 'guid' not in y and self.home and t[1] is sf and str(y.get('fileID', '0')) != '0':
                self.project[(t[1].name, t[2])][(int(y['fileID']), self.home, 2)] += 1
            elif t and t[1] is not None and isinstance(y, dict) and 'guid' in y:
                self.project[(t[1].name, t[2])][(int(y['fileID']), y['guid'], int(y['type']))] += 1
        elif isinstance(v, dict):
            if isinstance(y, dict):
                for k, x in v.items():
                    if isinstance(x, (dict, list, tuple)) and k in y:
                        self.project_side(sf, x, y[k])
        elif isinstance(v, (list, tuple)) and v and isinstance(v[0], (dict, list, tuple)):
            if isinstance(y, dict):
                if isinstance(v, tuple) and set(y) == {'first', 'second'}:
                    self.project_side(sf, v[0], y['first']), self.project_side(sf, v[1], y['second'])
                else:
                    for pair in v:
                        if isinstance(pair, (list, tuple)) and len(pair) == 2 and str(pair[0]) in y:
                            self.project_side(sf, pair[1], y[str(pair[0])])
            elif isinstance(y, list) and len(y) == len(v):
                named = {k: x for q in y if isinstance(q, dict) and len(q) == 1 for k, x in q.items()}
                for p, q in zip(v, y):
                    if isinstance(p, (tuple, list)) and len(p) == 2 and isinstance(p[0], str) and p[0] in named:
                        self.project_side(sf, p[1], named[p[0]])      # material properties: "- _MainTex: {...}"
                    elif isinstance(p, tuple) and isinstance(q, dict) and set(q) == {'first', 'second'}:
                        self.project_side(sf, p[0], q['first']), self.project_side(sf, p[1], q['second'])
                    else:
                        self.project_side(sf, p, q)
        elif isinstance(v, tuple) and len(v) == 2 and isinstance(y, dict) and set(y) == {'first', 'second'}:
            self.project_side(sf, v[1], y['second'])

    def build_side(self, osf, a, nsf, b):
        if is_ref(a) and is_ref(b):
            x, y = self.old.target(osf, a), self.new.target(nsf, b)
            if x and y and x[1] is not None and y[1] is not None and self.old.ident(*x[1:]) == self.new.ident(*y[1:]):
                self.partner[(y[1].name, y[2])][(x[1].name, x[2])] += 1
        elif isinstance(a, dict) and isinstance(b, dict):
            for k, x in a.items():
                if isinstance(x, (dict, list, tuple)) and k in b:
                    self.build_side(osf, x, nsf, b[k])
        elif isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and len(a) == len(b) and a \
                and isinstance(a[-1], (dict, list, tuple)):
            for x, y in zip(a, b):
                self.build_side(osf, x, nsf, y)


def refs_in(v):
    if is_ref(v):
        yield v
    elif isinstance(v, dict):
        for x in v.values():
            if isinstance(x, (dict, list, tuple)):
                yield from refs_in(x)
    elif isinstance(v, (list, tuple)) and v and isinstance(v[-1], (dict, list, tuple)):
        for x in v:
            yield from refs_in(x)


def settle(value, resolve):
    """A comparable copy of a field: references replaced by what they resolve to."""
    if is_ref(value):
        return resolve(value)
    if isinstance(value, dict):
        return {k: settle(v, resolve) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        if value and not isinstance(value[-1], (dict, list, tuple, str)):
            return list(value)
        return [settle(v, resolve) for v in value]
    return value


def edit(doc, ops):
    """Apply {'set': {name: text}, 'del': [names]} to one object document."""
    head, fields = pt.fields(doc)
    gone, new = set(ops.get('del', ())), dict(ops.get('set', {}))
    out = [head[0] + '\n', head[1] + '\n']
    for name, block in fields:
        if name in new:
            out.append(new.pop(name))
        elif name not in gone:
            out.append(block)
    out += new.values()
    return ''.join(out).encode('utf-8', 'surrogateescape')
