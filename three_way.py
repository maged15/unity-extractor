"""Update mode for projects made by this tool: a three-way merge.

Both builds are recovered from scratch, the old one as `base`, the new one as `theirs`. What the developers changed is the
difference between the two; what you changed is the difference between `base` and your project. A file only one side touched
is taken from that side. A scene, prefab or asset both sides touched is merged object by object and field by field, code and
other text line by line. Where both changed the same thing yours stays, and the shipped version is kept beside it in
<work folder>/conflicts and listed in update-report.json.

Path ids of a build move when objects are added, so the objects of changed scenes and prefabs are paired first (same place in
the hierarchy) and every reference in a file of yours is moved along."""
import collections, difflib, filecmp, json, re, shutil
from pathlib import Path

import changes, project_text as pt, unity_text as ut
import project_files as pf

PLACES = ('Assets', 'Packages', 'ProjectSettings')
GUID = re.compile(rb'^guid: ([0-9a-f]{32})', re.M)
REF = re.compile(rb'\{fileID: (-?\d+)(?:, guid: ([0-9a-f]{32}), type: (\d))?\}')
ANCHOR = re.compile(rb'^(--- !u!\d+ &)(-?\d+)', re.M)
LISTS = ('m_Children', 'm_Component', 'm_Roots')
ENGINE = {b'0' * 32, b'0000000000000000e000000000000000', b'0000000000000000f000000000000000'}
TEXT = {'.cs', '.txt', '.json', '.xml', '.shader', '.hlsl', '.cginc', '.compute', '.asmdef', '.rsp', '.csv', '.md', '.uss', '.uxml', '.meta', '.yaml', '.html'}


CODE = {'.cs', '.shader', '.hlsl', '.cginc', '.compute'}
GONE = object()                                                        # no such key, which is not the same as null


def programs(shader):
    """The folder with a rebuilt shader's programs. Unity does not look into it, so nothing in it has a GUID."""
    return shader.removesuffix('.shader') + '_programs~/'


def tree(root):
    """{path: (size, file)} of everything in a project that belongs to it, folders' .meta files included."""
    out = {}
    for place in PLACES:
        for p in (root / place).rglob('*'):
            if p.is_file():
                out[p.relative_to(root).as_posix()] = p
    return out


def same(a, b):
    return a is not None and b is not None and a.stat().st_size == b.stat().st_size and filecmp.cmp(a, b, shallow=False)


def older_layout(root, ours):
    """A project from an earlier version of this tool calls the second file of a name name_1.ext; today it is 1/name.ext.
    Renames such files in a recovery of ours (`root`) to what the project (its GUIDs: `ours`) has, and returns how many.
    Only a file whose old GUID is in the project is renamed: a numbered folder can also be the game's own."""
    moves, guids, paths = {}, {}, {}
    for meta in list(root.glob('Assets/**/*.meta')):
        rel = meta.relative_to(root).as_posix()[:-5]
        old = pf.older_name(rel)
        m = GUID.search(meta.read_bytes())
        if old is None or not m or not (root / rel).is_file() or (root / old).exists() or m[1].decode() != pf.guid_for(rel) or pf.guid_for(old).encode() not in ours:
            continue
        moves[rel], moves[rel + '.meta'] = old, old + '.meta'
        guids[m[1]] = pf.guid_for(old).encode()
        paths[rel] = old
    for rel, old in list(paths.items()):                              # a shader's programs go with it
        if rel.endswith('.shader') and (root / programs(rel)).is_dir():
            for p in (root / programs(rel)).rglob('*'):
                if p.is_file():
                    f = p.relative_to(root).as_posix()
                    moves[f] = programs(old) + f[len(programs(rel)):]
    for rel, old in moves.items():
        (root / old).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).rename(root / old)
    for folder in sorted({p for rel in moves for p in (root / rel).parents if root / 'Assets' in p.parents}, key=lambda p: -len(p.parts)):
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
            Path(f'{folder}.meta').unlink(missing_ok=True)
    if not guids:
        return 0
    swap = re.compile(b'|'.join(guids))
    table = root / 'AddressableAssets.tsv'
    for p in [*(f for place in PLACES for f in (root / place).rglob('*') if f.is_file()), *([table] if table.exists() else [])]:
        with open(p, 'rb') as f:
            if p.suffix not in ('.meta', '.tsv', '.json', '.shader') and f.read(5) != b'%YAML':
                continue
        data = p.read_bytes()
        new = swap.sub(lambda m: guids[m[0]], data)
        if p == table:
            for rel, old in paths.items():
                new = re.sub(rb'(?m)^' + re.escape(rel.encode()) + rb'\t', old.encode() + b'\t', new)
        if p.suffix == '.shader':
            for rel, old in paths.items():
                if rel.endswith('.shader') and p.relative_to(root).as_posix() == old:
                    new = new.replace(f'"{Path(programs(rel)).name}/'.encode(), f'"{Path(programs(old)).name}/'.encode())
        if new != data:
            p.write_bytes(new)
    return len(paths)


def merge_lines(base, ours, theirs, code=False):
    """(merged lines, number of places both sides changed differently); such a place keeps `ours`. In code, two additions at one
    place count as that too, `using` lines aside: both may declare the same thing, or the order may matter."""
    together = lambda x, y: not code or all(not line.strip() or re.match(r'\s*using [\w.]+;\s*$', line) for line in x + y)
    hunks = sorted((i1, i2, side, other[j1:j2]) for side, other in enumerate((ours, theirs))
                   for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, base, other, False).get_opcodes() if tag != 'equal')
    groups, out, at, clashes = [], [], 0, 0
    for h in hunks:                                                   # hunks that overlap or start at the same place are decided together
        if groups and (h[0] < groups[-1][1] or h[0] == groups[-1][0]):
            groups[-1][1] = max(groups[-1][1], h[1])
            groups[-1][2].append(h)
        else:
            groups.append([h[0], h[1], [h]])
    for start, end, parts in groups:
        sides = []
        for side in (0, 1):
            got, i = [], start
            for i1, i2, s, new in parts:
                if s == side:
                    got += base[i:i1] + new
                    i = i2
            sides.append(got + base[i:end])
        x, y = sides
        touched = {h[2] for h in parts}
        if touched == {0, 1} and x != y:
            if start == end and not set(x) & set(y) and together(x, y):                   # both only added something here
                x = x + y
            else:
                clashes += 1
        out += base[at:start] + (x if 0 in touched else y)
        at = end
    return out + base[at:], clashes


def merge_items(name, base, ours, theirs):
    """A list of objects each of which can be there only once: theirs, without what you took out, with what you put in."""
    b, o, t = ([line for line in v.splitlines() if line.lstrip().startswith('- ')] for v in (base, ours, theirs))
    got = [x for x in t if x not in b or x in o] + [x for x in o if x not in b and x not in t]
    return f'  {name}:\n' + ''.join(x + '\n' for x in got) if got else f'  {name}: []\n'


def value(block):
    """What a field says, whatever way it was written."""
    try:
        return pt.parse(block)
    except Exception:  # noqa: BLE001
        return block


# ---- pairing the objects of two versions of a file --------------------------------------------------
def local(v):
    return int(v.get('fileID', 0)) if isinstance(v, dict) else 0


class Shape:
    """The hierarchy a scene or prefab file describes."""
    def __init__(self, asset):
        self.kids, self.name, self.parts, self.rest, self.at = collections.defaultdict(list), {}, collections.defaultdict(list), [], {}
        trees = {f: (asset.tree(f), b' stripped' in asset.docs[f].split(b'\n', 1)[0]) for f in asset.order}
        owned, body, father = set(), {}, {}
        for f, (t, stripped) in trees.items():
            k = asset.kind[f]
            if stripped:
                self.parts[local(t.get('m_PrefabInstance'))].append((f, ('part', k, str(t.get('m_CorrespondingSourceObject')))))
                owned.add(f)
            elif k in (4, 224):
                body[local(t['m_GameObject'])] = f
                father[f] = local(t.get('m_Father'))
                self.at[local(t['m_GameObject'])] = str(t.get('m_LocalPosition'))
        holder = {t: g for g, t in body.items()}
        for f, (t, stripped) in trees.items():
            if stripped:
                holder[f] = f                                          # a child can hang below an object of an instance
        for f, (t, stripped) in trees.items():
            k = asset.kind[f]
            if stripped:
                continue
            if k == 1:
                self.name[f] = ('object', str(t.get('m_Name')))
                self.kids[holder.get(father.get(body.get(f), 0), 0)].append(f)
                owned.add(f)
                for c in t.get('m_Component') or ():
                    c = local(c.get('component', c)) if isinstance(c, dict) else 0
                    if c in trees:
                        s = trees[c][0].get('m_Script')
                        self.parts[f].append((c, (asset.kind[c], str(s))))
                        owned.add(c)
            elif k == 1001:
                m = t.get('m_Modification') or {}
                words = {str(x.get('propertyPath')): str(x.get('value')) for x in m.get('m_Modifications') or () if isinstance(x, dict)}
                self.name[f] = ('instance', str(t.get('m_SourcePrefab')), words.get('m_Name', ''))
                self.at[f] = str([words.get(f'm_LocalPosition.{a}') for a in 'xyz'])
                self.kids[holder.get(local(m.get('m_TransformParent')), 0)].append(f)
                owned.add(f)
        self.rest = [(f, (asset.kind[f], str(trees[f][0].get('m_Name', '')))) for f in asset.order if f not in owned]


def pair(a, b, translate=lambda s: s):
    """{object id in a: object id in b} for two Shapes. `translate` brings names that hold references into b's terms."""
    out = {}

    def nth(xs, ys, name_a, name_b, place_a=None, place_b=None):
        left, right = collections.defaultdict(list), collections.defaultdict(list)
        for x in xs:
            left[name_a(x)].append(x)
        for y in ys:
            right[name_b(y)].append(y)
        for k, l in left.items():
            r = right.get(k, [])
            if place_a and len(l) != len(r):                            # one came or went: go by the position first
                spots = collections.defaultdict(list)
                for y in r:
                    spots[place_b(y)].append(y)
                for x in list(l):
                    if spots.get(place_a(x)):
                        y = spots[place_a(x)].pop(0)
                        l.remove(x)
                        r.remove(y)
                        yield x, y
            yield from zip(l, r)
    stack = [(0, 0)]
    key = lambda n: tuple(translate(x) if isinstance(x, str) else x for x in n)
    while stack:
        x, y = stack.pop()
        for p, q in nth(a.parts[x], b.parts[y], lambda v: key(v[1]), lambda v: v[1]):
            out[p[0]] = q[0]
            if p[1][0] == 'part':
                stack.append((p[0], q[0]))
        for p, q in nth(a.kids[x], b.kids[y], lambda v: key(a.name[v]), lambda v: b.name[v], a.at.get, b.at.get):
            out[p] = q
            stack.append((p, q))
    for p, q in nth(a.rest, b.rest, lambda v: v[1], lambda v: v[1]):
        out[p[0]] = q[0]
    return out


# ---- the merge --------------------------------------------------------------------------------------
class ThreeWay:
    def __init__(self, base, theirs, project, work, log=print):
        self.base, self.theirs, self.project, self.work, self.log = base, theirs, project, work, log
        self.out, self.clash = work / 'staged', work / 'conflicts'
        self.stats, self.notes, self.removed, self.ids = collections.Counter(), collections.defaultdict(list), [], {}
        self.o = tree(project)
        mine = {m[1] for r, p in self.o.items() if r.endswith('.meta') for m in [GUID.search(p.read_bytes())] if m}
        for root in (base, theirs):
            n = older_layout(root, mine)
            if n:
                log(f'{n} files of the {"old" if root == base else "new"} build named as in your project (name_1 instead of a folder 1)')
        self.b, self.t = tree(base), tree(theirs)
        guid = lambda files: {m[1]: r[:-5] for r, p in files.items() if r.endswith('.meta') for m in [GUID.search(p.read_bytes())] if m}
        self.gb, self.gt, self.go = guid(self.b), guid(self.t), guid(self.o)
        at_b, at_t = ({r: g for g, r in d.items()} for d in (self.gb, self.gt))
        self.guid = {g: at_t[r] for r, g in at_b.items() if r in at_t and at_t[r] != g}         # the same file under another GUID
        self.moved = {}                                                                        # where you moved a file to
        for g, r in self.gb.items():
            if g in self.go and self.go[g] != r:
                self.moved[r], self.moved[r + '.meta'] = self.go[g], self.go[g] + '.meta'
        for r in [r for r in self.moved if r.endswith('.shader')]:                             # its programs went along
            old, new = programs(r), programs(self.moved[r])
            self.moved.update({f: new + f[len(old):] for f in self.b.keys() | self.t.keys() if f.startswith(old)})

    # ---- references ------------------------------------------------------------------------------
    def id_map(self, g):
        """{object id in base: in theirs} of the file with GUID g, for scenes and prefabs the developers changed."""
        if g not in self.ids:
            rel, self.ids[g] = self.gb.get(g), {}
            if rel and rel.endswith(('.prefab', '.unity')) and rel in self.t and rel in self.b and not same(self.b[rel], self.t[rel]):
                a, b = pt.Asset(self.b[rel]), pt.Asset(self.t[rel])
                m = pair(Shape(a), Shape(b), lambda s: self.moved_text(s))
                gone = set(a.order) - m.keys()
                free = ut.next_id(*a.order, *b.order)                 # what the developers removed must not turn into something else
                for n, f in enumerate(sorted(gone)):
                    m[f] = free + n
                self.ids[g] = m
        return self.ids[g]

    def moved_text(self, s):
        """A reference written as text by Shape, in the terms of the new build."""
        m = re.search(r"'fileID': '?(-?\d+)'?, 'guid': '([0-9a-f]{32})'", s)
        if not m:
            return s
        g = m[2].encode()
        n = self.id_map(g).get(int(m[1]), int(m[1]))
        return s.replace(m[1], str(n), 1).replace(m[2], self.guid.get(g, g).decode())

    def translate(self, data, home):
        """Text of a file from the old build's terms into the new one's. `home`: the GUID of the file itself."""
        own = self.id_map(home) if home else {}

        def ref(m):
            f, g = int(m[1]), m[2]
            if g is None:
                return b'{fileID: %d}' % own[f] if own.get(f, f) != f else m[0]
            n = self.id_map(g).get(f, f)
            h = self.guid.get(g, g)
            return m[0] if n == f and h == g else b'{fileID: %d, guid: %s, type: %s}' % (n, h, m[3])
        data = REF.sub(ref, data)
        return ANCHOR.sub(lambda m: m[1] + b'%d' % own.get(int(m[2]), int(m[2])), data) if any(k != v for k, v in own.items()) else data

    # ---- one file --------------------------------------------------------------------------------
    def put(self, rel, data):
        p = self.out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, Path):
            shutil.copyfile(data, p)
        else:
            p.write_bytes(data)

    def conflict(self, rel, what):
        self.notes['both changed, yours kept'].append(f'{rel}: {what}')
        if rel in self.t and not (self.clash / rel).exists():
            (self.clash / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.t[rel], self.clash / rel)

    def merge_text(self, rel, base, ours, theirs):
        nl = b'\r\n' if b'\r\n' in ours else b'\n'
        rows = [x.decode('utf-8', 'surrogateescape').replace('\r\n', '\n').splitlines(True) for x in (base, ours, theirs)]
        out, n = merge_lines(*rows, code=Path(rel).suffix.lower() in CODE)
        if n:
            self.conflict(rel, f'{n} places')
        return ''.join(out).replace('\n', nl.decode()).encode('utf-8', 'surrogateescape')

    def merge_objects(self, rel, base, ours, theirs):
        b, o, t = (self.asset(x) for x in (base, ours, theirs))
        order, docs = [], {}
        used = set(b.order) | set(t.order)
        fresh = [f for f in o.order if f not in b.docs]
        rename, nxt = {}, ut.next_id(*b.order, *o.order, *t.order)
        for f in fresh:
            if f in used:                                                # your new object has the number of one of theirs
                rename[f] = nxt
                nxt += 1
        if rename:
            fix = lambda d: REF.sub(lambda m: b'{fileID: %d}' % rename[int(m[1])] if m[2] is None and int(m[1]) in rename else m[0], d)
            o.docs = {rename.get(f, f): ANCHOR.sub(lambda m: m[1] + b'%d' % rename.get(int(m[2]), int(m[2])), fix(d)) for f, d in o.docs.items()}
            o.order = [rename.get(f, f) for f in o.order]
        for f in t.order:
            if f not in b.docs:
                docs[f] = t.docs[f]
            elif f not in o.docs:                                        # you removed it
                self.stats['objects you removed'] += 1
                continue
            else:
                docs[f] = self.merge_fields(rel, f, b.docs[f], o.docs[f], t.docs[f])
            order.append(f)
        for f in o.order:
            if f not in b.docs:
                docs[f] = o.docs[f]
                order.append(f)
                self.stats['objects you added'] += 1
            elif f not in t.docs and o.docs[f] != b.docs[f]:
                self.notes['you changed an object the developers removed'].append(f'{rel}: {pt.fields(o.docs[f])[0][1]} {f}')
        out = t.head + b''.join(docs[f] if docs[f].endswith(b'\n') else docs[f] + b'\n' for f in order)
        lost = {int(m[1]) for m in REF.finditer(out) if m[2] is None} - set(order) - {0}
        before = {int(m[1]) for x in (ours, theirs) for m in REF.finditer(x) if m[2] is None and int(m[1]) not in (o.docs if x is ours else t.docs)}
        if lost - before:                                                # entries of lists that named something now gone
            drop = lost - before
            out = re.sub(rb'^ +- (?:component: )?\{fileID: (-?\d+)\}\n', lambda m: b'' if int(m[1]) in drop else m[0], out, flags=re.M)
            out = REF.sub(lambda m: b'{fileID: 0}' if m[2] is None and int(m[1]) in drop else m[0], out)
        return out

    @staticmethod
    def asset(data):
        a = pt.Asset.__new__(pt.Asset)
        marks = list(pt.HEAD.finditer(data))
        a.head = data[:marks[0].start()] if marks else data
        a.order, a.docs, a.kind = [], {}, {}
        for m, nxt in zip(marks, marks[1:] + [None]):
            f = int(m[2])
            a.order.append(f)
            a.kind[f] = int(m[1])
            a.docs[f] = data[m.start():nxt.start() if nxt else len(data)]
        return a

    def merge_fields(self, rel, fid, base, ours, theirs):
        if ours == base or ours == theirs:
            return theirs
        if theirs == base:
            return ours
        (_, b), (_, o), (head, t) = (pt.fields(x) for x in (base, ours, theirs))
        db, do, dt = dict(b), dict(o), dict(t)
        eq = lambda x, y: x == y or x is not None and y is not None and value(x) == value(y)
        out = []
        for name in list(dt) + [n for n in do if n not in dt]:
            x, y, z = db.get(name), do.get(name), dt.get(name)
            if eq(y, x):
                out.append(z)
            elif eq(z, x) or eq(z, y):
                out.append(y)
            elif name in LISTS and None not in (x, y, z):
                out.append(merge_items(name, x, y, z))
            else:                                                        # where the two clash yours stays, the rest of the field is merged
                got, n = ([y or ''], 1) if None in (x, y, z) else merge_lines(*(v.splitlines(True) for v in (x, y, z)))
                if n:
                    self.conflict(rel, f'{head[1].rstrip(":")} {fid}, {name}')
                out.append(''.join(got))
        return ('\n'.join(head) + '\n' + ''.join(x for x in out if x)).encode('utf-8', 'surrogateescape')

    def merge_json(self, rel, *files):
        try:
            b, o, t = (json.loads(x) for x in files)
        except ValueError:
            return self.merge_text(rel, *files)

        def join(x, y, z, path):
            if y == x or y == z:
                return z
            if z == x:
                return y
            if all(isinstance(v, dict) for v in (y, z)):
                x = x if isinstance(x, dict) else {}
                got = {k: join(x.get(k, GONE), y.get(k, GONE), z.get(k, GONE), f'{path}.{k}') for k in [*z, *(k for k in y if k not in z)]}
                return {k: v for k, v in got.items() if v is not GONE}
            self.conflict(rel, path[1:])
            return y
        return (json.dumps(join(b, o, t, ''), indent=2, ensure_ascii=False) + '\n').encode()

    def both(self, rel):
        """A file you and the developers changed."""
        base, ours, theirs = self.b[rel].read_bytes(), self.o[self.moved.get(rel, rel)].read_bytes(), self.t[rel].read_bytes()
        suffix = Path(rel).suffix.lower()
        if suffix == '.shader' and rel in self.moved:                     # renamed: its programs' folder has the new name too
            old, new = (f'"{Path(programs(x)).name}/'.encode() for x in (rel, self.moved[rel]))
            base, theirs = base.replace(old, new), theirs.replace(old, new)
        yaml = all(x.startswith(b'%YAML') for x in (base, ours, theirs))
        g = next((g for g, r in self.gb.items() if r == rel), None) if yaml else None
        if yaml:
            unix = [x.replace(b'\r\n', b'\n') for x in (base, ours, theirs)]
            return self.merge_objects(rel, self.translate(unix[0], g), self.translate(unix[1], g), unix[2])
        if suffix == '.json':
            return self.merge_json(rel, base, ours, theirs)
        if suffix in TEXT:
            return self.merge_text(rel, base, ours, theirs)
        self.conflict(rel, 'not a text file')
        return None

    # ---- the whole project -----------------------------------------------------------------------
    def run(self):
        for folder in (self.out, self.clash):
            if folder.exists():
                shutil.rmtree(folder)                                     # made by an earlier run of this step
        self.out.mkdir(parents=True)
        deleted, mine, count = [], [], collections.Counter()
        folder = lambda rel: rel.endswith('.meta') and rel[:-5] not in self.b and rel[:-5] not in self.t and rel[:-5] not in self.o
        for rel in sorted(self.b.keys() | self.t.keys()):
            b, t = self.b.get(rel), self.t.get(rel)
            at = self.moved.get(rel, rel)
            o = self.o.get(at)
            if b is None:                                                 # new in the new build
                if o is None:
                    self.put(at, t)
                    count['new files'] += not rel.endswith('.meta')
                elif not same(o, t):
                    self.conflict(rel, 'you have a file of the same name')
                continue
            if o is None:                                                 # you deleted it
                if t is not None and not folder(rel):
                    deleted.append(rel)
                continue
            touched = not same(b, o)
            if t is None:
                if touched and not rel.endswith('.meta'):
                    self.notes['no longer shipped, but changed by you: kept'].append(at)
                    mine.append((rel, at, o))
                elif not folder(rel) and not (rel.endswith('.meta') and self.o.get(at[:-5]) is not None and not same(self.b.get(rel[:-5]), self.o.get(at[:-5]))):
                    self.removed.append(at)
                continue
            if same(b, t):
                if touched and not rel.endswith('.meta'):
                    mine.append((rel, at, o))
                continue
            if not touched:
                self.put(at, t)
                count['changed files'] += not rel.endswith('.meta')
                continue
            if same(o, t):
                continue
            data = self.both(rel)
            if data is not None:
                self.put(at, data)
                count['merged files'] += 1
        known = self.b.keys() | set(self.moved.values())
        mine += [(None, rel, p) for rel, p in self.o.items() if rel not in known and not rel.endswith('.meta')]
        for rel, at, p in mine:                                           # your own files, whose targets may have other numbers now
            with open(p, 'rb') as f:
                if f.read(5) != b'%YAML':
                    continue
            data = p.read_bytes()
            new = self.translate(data, next((g for g, r in self.gb.items() if r == rel), None) if rel else None)
            if new != data:
                self.put(at, new)
                count['your files, references renewed'] += 1
        self.count = count
        self.keep_used(deleted)
        problems = self.check()
        report = {'files': {k: v for k, v in count.items() if k != 'removed files'}, 'removed files': self.removed, 'objects': dict(self.stats), 'to look at': dict(self.notes), 'broken links': problems}
        (self.work / 'update-report.json').write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding='utf-8')
        count['removed files'] = sum(not r.endswith('.meta') for r in self.removed)
        self.log(', '.join(f'{v} {k}' for k, v in count.items() if v) or 'nothing to change')
        for k, v in self.notes.items():
            self.log(f'{len(v)} x {k}, e.g. {v[0]}')
        for k, v in problems.items():
            self.log(f'{len(v)} {k}: {v[:3]}')
        return not problems

    def refs_of(self, path):
        with open(path, 'rb') as f:
            if f.read(5) != b'%YAML':
                return set()
        return {(int(m[1]), m[2]) for m in REF.finditer(path.read_bytes())}

    def keep_used(self, deleted):
        """Files that are gone on one side but still needed by what the other side has now."""
        gone = {GUID.search((self.o[r + '.meta']).read_bytes())[1]: r for r in self.removed if not r.endswith('.meta') and r + '.meta' in self.o}
        need = {GUID.search(self.t[r + '.meta'].read_bytes())[1]: r for r in deleted if not r.endswith('.meta') and r + '.meta' in self.t}
        self.live = {}                                                   # {file of yours that stays: what it refers to}
        if gone:
            names = set(self.removed)
            todo = [(rel, p) for rel, p in self.o.items()                  # everything of yours that stays as it is
                    if not (rel in names or rel.endswith('.meta') or (self.out / rel).exists() or rel in self.b and same(self.b[rel], p))]
            todo += [(rel, p) for p in self.out.rglob('*') if p.is_file() and p.suffix != '.meta'      # and what is merged
                     and not same(self.t.get(rel := p.relative_to(self.out).as_posix()), p)]
            while todo:
                rel, p = todo.pop()
                self.live[rel] = self.refs_of(p)
                for _, g in self.live[rel]:
                    if g in gone:                                        # it needs what it refers to in turn
                        r = gone.pop(g)
                        self.removed = [x for x in self.removed if x not in (r, r + '.meta')]
                        self.notes['no longer shipped, but used by a file of yours: kept'].append(r)
                        todo.append((r, self.o[r]))
        used = self.included({programs(r) for r in self.o if r.endswith('.shader')} if any('_programs~/' in r for r in self.removed) else ())
        self.removed = [r for r in self.removed if r not in used]
        todo = [p for p in self.out.rglob('*') if p.is_file() and p.suffix != '.meta'] if need else []
        while todo:
            for _, g in self.refs_of(todo.pop()):
                if g in need:
                    r = need.pop(g)
                    for x in (r, r + '.meta'):
                        self.put(x, self.t[x])
                    todo.append(self.out / r)
                    self.notes['deleted by you, but needed by the new build: put back'].append(r)
        self.notes['deleted by you: left out'] += sorted(need.values())
        if not self.notes['deleted by you: left out']:
            del self.notes['deleted by you: left out']

    def included(self, folders):
        """The programs in these folders that the shaders include as they are after the merge."""
        out = set()
        for f in folders:
            rel = f.removesuffix('_programs~/') + '.shader'
            p = self.out / rel if (self.out / rel).exists() else self.o.get(rel)
            if p and rel not in self.removed:
                out.update((Path(rel).parent / x).as_posix() for x in re.findall(r'#include "([^"]*_programs~/[^"]+)"', p.read_text(encoding='utf-8', errors='replace')))
        return out

    def check(self):
        """Every reference of the staged files leads to a file, and to an object where that file is staged too."""
        gone, bad = set(self.removed), collections.defaultdict(list)
        have = {g: r for g, r in self.go.items() if r not in gone}
        for p in self.out.rglob('*.meta'):
            g, rel = GUID.search(p.read_bytes())[1], p.relative_to(self.out).as_posix()[:-5]
            if have.get(g, rel) != rel:
                bad['GUIDs used twice'].append((rel, have[g]))
            have[g] = rel
        for rel, p in self.o.items():                                     # a file under a new GUID gives the old one up
            if rel.endswith('.meta') and (self.out / rel).exists():
                g = GUID.search(p.read_bytes())
                if g and GUID.search((self.out / rel).read_bytes())[1] != g[1] and have.get(g[1]) == rel[:-5]:
                    del have[g[1]]
        ids = {}

        def objects(rel):
            if rel not in ids:
                p = self.out / rel if (self.out / rel).exists() else self.o.get(rel)
                with open(p, 'rb') if p and p.is_file() else open(self.work / 'update-report.json', 'ab+') as f:
                    text = f.read(5) == b'%YAML'
                ids[rel] = {int(m[2]) for m in ANCHOR.finditer(p.read_bytes())} if text else None
            return ids[rel]
        taken = {g: r for g, r in self.go.items() if r in gone and g not in have}
        for rel, refs in self.live.items():
            bad['files of yours that would lose what they use'] += [(rel, taken[g]) for _, g in refs if g in taken]
        if not bad['files of yours that would lose what they use']:
            del bad['files of yours that would lose what they use']
        for r in sorted(self.included({programs(p.relative_to(self.out).as_posix()) for p in self.out.rglob('*.shader')})):
            if not (self.out / r).exists() and (r not in self.o or r in gone):
                bad['shader programs missing'].append(r)
        for p in sorted(self.out.rglob('*')):
            if not p.is_file() or p.suffix == '.meta':
                continue
            rel = p.relative_to(self.out).as_posix()
            if not self.refs_of(p):
                continue
            old = {x for d in (self.o.get(rel), self.t.get(rel)) if d for x in self.refs_of(d)}
            for f, g in self.refs_of(p):
                if g is None:
                    if f and f not in objects(rel) and (f, g) not in old:
                        bad['links to no object'].append((rel, f))
                elif g not in ENGINE:
                    if g not in have:
                        if (f, g) not in old:
                            bad['links to no file'].append((rel, g.decode()))
                    elif have[g].endswith(('.prefab', '.unity')) and objects(have[g]) is not None and f not in objects(have[g]) and f not in (100100000, 102900000) and not self.inside_instance(have[g]):
                        bad['links to no object'].append((rel, f, have[g]))
        return dict(bad)

    def inside_instance(self, rel):
        """Whether a prefab holds instances of others, whose objects have no text of their own."""
        p = self.out / rel if (self.out / rel).exists() else self.o.get(rel)
        return b'--- !u!1001 ' in p.read_bytes()

    def apply(self, backup):
        if backup.exists() and any(backup.iterdir()):
            raise SystemExit(f'{backup} is not empty')
        files = [p.relative_to(self.out) for p in sorted(self.out.rglob('*')) if p.is_file()]
        size = sum((self.out / r).stat().st_size for r in files)
        if size * 2 > shutil.disk_usage(self.project).free:
            raise SystemExit('not enough free space')
        old = [r for r in files if (self.project / r).exists()]
        with changes.Changes(self.project, backup) as put:
            for r in self.removed:
                put.take_out(r)
            for r in files:
                put.write(r, self.out / r)
            for name in ('recovery-report.json',):
                if (self.theirs / name).exists():
                    put.write(name, self.theirs / name)
            changes.to_disk([self.project / r for r in files])
            wrong = [str(r) for r in files if not filecmp.cmp(self.out / r, self.project / r, shallow=False)]
            if wrong:
                raise SystemExit(f'{len(wrong)} files read back differently, e.g. {wrong[0]}')
        self.log(f'{len(files) - len(old)} files added, {len(old)} replaced, {len(self.removed)} taken out; the old ones are in {backup}')
