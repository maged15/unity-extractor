"""Prefab outlining: copies of a prefab inside scenes become instances of it again.

A build flattens every prefab instance into plain objects. This finds them back: the prefab's name,
mostly the same components and children, and few differing values. What differs is written as the
instance's overrides, added and removed objects and components, so nothing about the scene changes.
A copy whose differences cannot be expressed that way stays as plain objects.

A prefab that contains a copy of another shipped prefab holds an instance of it in the same way, and
one whose root is such a copy becomes a variant of it.

On request, objects that repeat without a shipped prefab get a new one, made from their first copy.
"""
import collections, functools, hashlib, re

import broken
import unity_text as ut

STRUCTURE = {'m_Component', 'm_Father', 'm_Children', 'm_GameObject', 'm_Script', 'm_RootOrder', 'm_LocalEulerAnglesHint'}
POSE = ('m_LocalPosition', 'm_LocalRotation')
COPY = re.compile(r'(\s*\(\d+\)|\s*\(Clone\)|\s+\d+)+$')
PER_OBJECT = 8              # more overrides than this per object: not worth calling it a copy
FEW_CANDIDATES = 12
WORD = re.compile(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+|[^\W\d_a-zA-Z]+')
REFERENCE = re.compile(r'\{fileID: -?\d+, guid: \w+, type: \d\}')
ADDING = (2022, 2)          # the first version whose instances list what was added or removed
UNREADABLE = 'an object cannot be read'


class Unlike(Exception):
    pass


def components(tree):
    return [(c['component'] if 'component' in c else c)['m_PathID'] for c in tree['m_Component']]


class Tree:
    """Objects of one file as a hierarchy, with a signature per object."""

    def __init__(self, r, sf):
        self.go, self.name, self.tr, self.of, self.kinds = {}, {}, {}, {}, {}
        for p, o in sf.objects.items():
            t = o.type.name
            if t == 'GameObject':
                v = o.read_typetree()
                self.go[p], self.name[p] = components(v), v['m_Name']
            elif t in ('Transform', 'RectTransform'):
                v = o.read_typetree()
                self.tr[p] = v['m_GameObject']['m_PathID'], [c['m_PathID'] for c in v['m_Children']], v['m_Father']['m_PathID']
        self.tr = {p: (g, [c for c in k if c in self.tr], f) for p, (g, k, f) in self.tr.items() if g in self.go}
        self.of = {g: p for p, (g, _, _) in self.tr.items()}
        self.roots = [p for p in self.tr if self.tr[p][2] not in self.tr]
        self.order, todo = [], list(reversed(self.roots))
        while todo:
            p = todo.pop()
            self.order.append(p)
            todo += [c for c in reversed(self.tr[p][1]) if c in self.tr]
        self.shape, self.below, self.size = {}, {}, {}
        for p in reversed(self.order):
            g, kids, _ = self.tr[p]
            kids = [c for c in kids if c in self.shape]
            self.kinds[g] = [self.kind(r, sf, c) for c in self.go[g]]
            text = '|'.join(self.kinds[g]) + '>' + ','.join(self.shape[c] for c in kids)
            self.shape[p] = hashlib.md5(text.encode('utf-8', 'surrogateescape')).hexdigest()[:20]
            self.below[p] = hashlib.md5(repr([(self.name[self.tr[c][0]], self.below[c]) for c in kids]).encode('utf-8', 'surrogateescape')).hexdigest()[:20]
            self.size[p] = 1 + sum(self.size[c] for c in kids)

    @staticmethod
    def kind(r, sf, pid):
        o = sf.objects.get(pid)
        if o is None:
            return '?'
        if o.type.name != 'MonoBehaviour':
            return o.type.name
        try:
            s = o.parse_monobehaviour_head().m_Script
        except Exception as e:  # noqa: BLE001 -- like no other component, so no copy is made of it
            broken.note(o, e)
            return '?'
        t = r.b.target(sf, {'m_FileID': s.m_FileID, 'm_PathID': s.m_PathID})
        if not (t and t[1] and s.m_PathID in t[1].objects):
            return f'{t[1].name if t and t[1] else ""}:{s.m_PathID}'
        known = r.__dict__.setdefault('script_classes', {})        # each bundle has its own copy of a script: the class counts
        k = t[1].name, t[2]
        if k not in known:
            x = broken.tree(t[1].objects[t[2]])
            if x is None:
                return '?'
            known[k] = '/'.join((x['m_AssemblyName'].removesuffix('.dll'), x['m_Namespace'], x['m_ClassName']))
        return known[k]


class Source:
    __slots__ = ('sf', 'guid', 'root', 'name', 'tree', 'below', 'size', 'cache')

    def __init__(self, sf, guid, root, tree):
        self.sf, self.guid, self.root, self.tree = sf, guid, root, tree
        self.name, self.below, self.size, self.cache = tree.name[tree.tr[root][0]], tree.below[root], tree.size[root], {}

    def read(self, r, pid):
        if pid not in self.cache:
            self.cache[pid] = r.plain(self.sf, pid)
        return self.cache[pid]

    def has(self, pid):
        return pid in self.sf.objects

    def file_id(self, r, pid):
        return r.at[(self.sf.name, pid)][0]


class Part:
    """A subtree of a scene: the hierarchy a new prefab is made of."""

    def __init__(self, tree, top):
        self.tr, self.go, self.name, self.kinds, self.shape, todo = {}, {}, {}, {}, {}, [top]
        while todo:
            p = todo.pop()
            g, kids, _ = tree.tr[p]
            self.tr[p], self.go[g], self.name[g], self.kinds[g] = (g, kids, 0), tree.go[g], tree.name[g], tree.kinds[g]
            self.shape[p] = tree.shape[p]
            todo += kids


class Made(Source):
    """A prefab that the game does not ship. Its values are kept here, with references already as text."""
    __slots__ = ()

    def __init__(self, guid, root, part, below, cache):
        self.sf, self.guid, self.root, self.tree, self.below, self.size, self.cache = None, guid, root, part, below, len(part.tr), cache
        self.name = part.name[part.tr[root][0]]

    def has(self, pid):
        return pid in self.cache

    def file_id(self, r, pid):
        return own_id(pid)


def own_id(pid):
    return pid if not 0 < pid < 4 else pid + (1 << 40)          # Unity keeps the first ids of a prefab for itself


def sources(r):
    """shape -> prefabs with that shape. A prefab the game holds several times counts once, as the copy it is written from."""
    out = collections.defaultdict(list)
    for sf in r.shared:
        tree = Tree(r, sf)
        for p in tree.roots:
            at = r.at.get((sf.name, tree.tr[p][0]))
            if at and r.files[at[1]].kind == 'prefab' and r.files[at[1]].source == sf.name:
                out[tree.shape[p]].append(Source(sf, at[1], p, tree))
    return out


@functools.lru_cache(maxsize=None)
def has_reference(node):
    """Whether the layout of this value holds a reference anywhere below it."""
    return node.type.startswith('PPtr<') or node.type == 'ManagedReferencesRegistry' or any(has_reference(c) for c in node.children)


def alike(a, b, same):
    """Equal, with references compared by what they lead to."""
    if isinstance(a, dict) and isinstance(b, dict):
        if a.keys() == b.keys() == {'m_FileID', 'm_PathID'}:
            return same(a, b)
        return a.keys() == b.keys() and all(alike(v, b[k], same) for k, v in a.items())
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(alike(x, y, same) for x, y in zip(a, b))
    return repr(a) == repr(b)


def differences(node, path, a, b, same, out):
    """Collects (path, node, value of a) wherever a differs from b."""
    if node.type.startswith('PPtr<'):
        if not same(a, b):
            out.append((path, node, a))
        return
    if a == b and not has_reference(node) and repr(a) == repr(b):          # 0.0 == -0.0, but they are not the same number
        return
    el = node.array
    if node.type == 'string' or (el is not None and el.type == 'char'):
        if a != b:
            out.append((path, node, a))
    elif node.type in ut.INTS or node.type in ut.FLOATS:
        if ut.number(node.type, a) != ut.number(node.type, b):
            out.append((path, node, a))
    elif node.type in ('ManagedReferencesRegistry', 'TypelessData', 'Gradient', 'map', 'GUID', 'Hash128') or node.type.startswith('managedReference'):
        if not alike(a, b, same):
            raise Unlike(f'{node.type} differs')
    elif el is not None:
        if isinstance(a, dict) or isinstance(b, dict):
            raise Unlike('keyed list')
        if len(a) != len(b):
            out.append((f'{path}.Array.size', None, len(a)))
        for i, x in enumerate(a):
            if i < len(b):
                differences(el, f'{path}.Array.data[{i}]', x, b[i], same, out)
            else:
                every(el, f'{path}.Array.data[{i}]', x, out)
    else:
        for c in node.children:
            if (c.name in a) != (c.name in b):
                raise Unlike(f'{c.name} only on one side')
            if c.name in a:
                differences(c, f'{path}.{c.name}' if path else c.name, a[c.name], b[c.name], same, out)


def every(node, path, a, out):
    """All values of a list element the prefab does not have."""
    el = node.array
    if node.type.startswith('PPtr<') or node.type == 'string' or (el is not None and el.type == 'char') or node.type in ut.INTS or node.type in ut.FLOATS:
        out.append((path, node, a))
    elif node.type in ('ManagedReferencesRegistry', 'TypelessData', 'Gradient', 'map', 'GUID', 'Hash128') or isinstance(a, tuple):
        raise Unlike(f'{node.type} added')
    elif el is not None:
        out.append((f'{path}.Array.size', None, len(a)))
        for i, x in enumerate(a):
            every(el, f'{path}.Array.data[{i}]', x, out)
    else:
        for c in node.children:
            if c.name in a:
                every(c, f'{path}.{c.name}', a[c.name], out)


class Copy:
    __slots__ = ('source', 'root', 'parent', 'pairs', 'changes', 'id', 'removed', 'removed_objects', 'added_objects', 'added')

    def cost(self):
        return len(self.changes) + 4 * (len(self.removed) + len(self.removed_objects) + len(self.added_objects) + len(self.added))


def in_order(a, b, score):
    """The pairs (i, j), both rising, with the highest total score."""
    best = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) - 1, -1, -1):
        for j in range(len(b) - 1, -1, -1):
            n = score(a[i], b[j])
            best[i][j] = max(best[i + 1][j], best[i][j + 1], n + best[i + 1][j + 1] if n else 0)
    out, i, j = [], 0, 0
    while i < len(a) and j < len(b):
        n = score(a[i], b[j])
        if n and best[i][j] == n + best[i + 1][j + 1]:
            out.append((i, j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return out


def match(tree, top, s, out):
    """pairs: object of the scene -> object of the prefab. Fills in what one side has and the other has not."""
    pairs, todo = {}, [(top, s.root)]
    out.removed, out.removed_objects, out.added_objects, out.added = [], [], [], []
    while todo:
        p, q = todo.pop()
        (g, kids, _), (h, others, _) = tree.tr[p], s.tree.tr[q]
        pairs[g] = h
        mine, theirs = tree.go[g], s.tree.go[h]
        if tree.kinds[g] == s.tree.kinds[h]:
            pairs.update(zip(mine, theirs))
        else:
            a, b = tree.kinds[g], s.tree.kinds[h]
            if not a or not b or a[0] != b[0]:
                raise Unlike('different kind of transform')
            found = in_order(a, b, lambda x, y: int(x == y))
            pairs.update((mine[i], theirs[j]) for i, j in found)
            new, gone = set(range(len(a))) - {i for i, _ in found}, set(range(len(b))) - {j for _, j in found}
            if {a[i] for i in new} & {b[j] for j in gone}:
                raise Unlike('components in another order')
            out.added += [(h, i, mine[i]) for i in sorted(new)]
            out.removed += [theirs[j] for j in sorted(gone)]
        if len(kids) == len(others) and all(tree.shape[c] == s.tree.shape[d] for c, d in zip(kids, others)):
            todo += zip(kids, others)
            continue
        a, b = [tree.name[tree.tr[c][0]] for c in kids], [s.tree.name[s.tree.tr[d][0]] for d in others]
        found = in_order(range(len(kids)), range(len(others)), lambda i, j: 3 + (tree.shape[kids[i]] == s.tree.shape[others[j]]) if a[i] == b[j] else 0)
        todo += [(kids[i], others[j]) for i, j in found]
        new, gone = set(range(len(kids))) - {i for i, _ in found}, set(range(len(others))) - {j for _, j in found}
        if {a[i] for i in new} & {b[j] for j in gone}:
            raise Unlike('children in another order')
        out.added_objects += [(q, i, kids[i]) for i in sorted(new)]
        out.removed_objects += [s.tree.tr[others[j]][0] for j in sorted(gone)]
    return pairs


def items(tree, p):
    """How many GameObjects and components there are under p."""
    g, kids, _ = tree.tr[p]
    return 1 + len(tree.go[g]) + sum(items(tree, c) for c in kids if c in tree.tr)


def compare(r, sf, tree, top, s, read, loose=False):
    """A Copy when the objects under `top` are the prefab `s` with some values changed, and with `loose` also
    with objects or components added or removed."""
    out = Copy()
    if not loose and tree.shape[top] != s.tree.shape[s.root]:
        raise Unlike('other objects')
    pairs = match(tree, top, s, out)
    if loose:
        total = items(s.tree, s.root)
        if total < 3 or len(pairs) * 2 < total:               # too little of the prefab is left to call it a copy
            raise Unlike('too different')
    limit, changes = PER_OBJECT * len(pairs) + 8, []
    added = [p for _, _, p in out.added] + [q for _, _, t in out.added_objects for q in (tree.tr[t][0], *tree.go[tree.tr[t][0]])]
    gone = [*out.removed, *(q for g in out.removed_objects for q in (g, *s.tree.go.get(g, ())))]
    if not all(readable(r, sf, p) for p in (*pairs, *added) if p in sf.objects) or \
            s.sf is not None and not all(readable(r, s.sf, q) for q in gone if q in s.sf.objects):     # an instance cannot say that one of its objects is missing, nor remove it
        raise Unlike(UNREADABLE)

    def key(home, v):
        t = r.b.target(home, v)
        if t is None:
            return None
        if t[1] is None:
            return t[0], t[2]
        k = t[1].name, t[2]
        return r.at.get(k, k)[:2]

    def same(a, b):
        if 'raw' in b:
            if 'raw' in a:
                return a == b
            u = r.b.target(sf, a)
            if u and u[1] is sf and near(u[2]):
                return u[2] in pairs and b['raw'] == '{fileID: %d}' % pairs[u[2]]
            return b['raw'] == text(a)
        if 'raw' in a:
            t = r.b.target(s.sf, b)
            at = r.at.get((t[1].name, t[2])) if t and t[1] else None
            return bool(at) and a['raw'] == '{fileID: %d, guid: %s, type: %d}' % at
        t = r.b.target(s.sf, b)
        u = r.b.target(sf, a)
        if t is None or u is None:
            return t is u
        if u[1] is sf and near(u[2]):                           # another object of the scene: must be the matching one of this copy
            return t[1] is s.sf and pairs.get(u[2]) == t[2]
        if t[1] is s.sf and t[2] in inside:
            return False
        return key(sf, a) == key(s.sf, b)
    inside, text = set(pairs.values()), r.refs(sf, '')
    home = r.at.get((sf.name, tree.tr[top][0]), (0, None))[1]           # None in a scene
    near = lambda p: r.at.get((sf.name, p), (0, None))[1] == home       # asset files hold many prefabs, and other assets
    for p, q in pairs.items():
        if p not in sf.objects or not s.has(q):
            if (p in sf.objects) != s.has(q):
                raise Unlike('missing component')
            continue
        try:
            a, b, node = read(p), s.read(r, q), r.b.node(sf, p)
        except Exception:  # noqa: BLE001 -- whatever is wrong with one object, the rest of the game still comes back; it is reported when written
            raise Unlike(UNREADABLE) from None
        found = []
        for c in node.children:
            if c.name in STRUCTURE:
                continue
            if c.name == 'm_StaticEditorFlags':                   # builds drop the flags; only objects put back together have them
                if a.get(c.name, 0) != b.get(c.name, 0):
                    found.append((c.name, c, a.get(c.name, 0)))
                continue
            if (c.name in a) != (c.name in b):
                raise Unlike(f'{c.name} only on one side')
            if c.name not in a:
                continue
            if p in (top, tree.tr[top][0]) and c.name in (*POSE, 'm_Name'):       # always written for the root, as the editor does
                every(c, c.name, a[c.name], found)
            else:
                differences(c, c.name, a[c.name], b[c.name], same, found)
        changes += [(q, *x) for x in found]
        if len(changes) > limit:
            raise Unlike('too different')
    out.source, out.root, out.parent, out.pairs, out.changes = s, top, tree.tr[top][2], pairs, changes
    out.id = int.from_bytes(hashlib.md5(f'instance/{sf.name}/{top}'.encode()).digest()[:8], 'little') >> 2 or 1
    return out


def readable(r, sf, pid):
    if (sf.name, pid) in broken.bad:
        return False
    try:
        r.plain(sf, pid)
    except Exception:  # noqa: BLE001 -- it is named when it is written
        return False
    return True


def adds(r):
    return tuple(int(x) for x in re.findall(r'\d+', r.version)[:2]) >= ADDING


def try_copy(r, sf, tree, p, s, read, loose=False, count=True, lost=None):
    """compare(), with a refusal counted unless it was only a question about a variant. A prefab refused only because
    an object cannot be read is added to `lost`."""
    before = collections.Counter(r.missing)
    try:
        return compare(r, sf, tree, p, s, read, loose)
    except Unlike as e:
        if lost is not None and str(e) == UNREADABLE:
            lost.append(s)
        if count:
            r.stats[f'prefab copies left as objects: {str(e).split(" only")[0] if " only" in str(e) else e}'] += 1
    finally:
        r.missing = before


def by_name(r):
    """name -> prefabs; made again when prefabs were added."""
    n = sum(map(len, r.prefabs.values()))
    if getattr(r, 'prefab_names', (None,))[0] != n:
        out = collections.defaultdict(list)
        for s in sorted((s for x in r.prefabs.values() for s in x), key=lambda s: (s.name, s.guid, s.root)):
            out[COPY.sub('', s.name)].append(s)
        r.prefab_names = n, out
    return r.prefab_names[1]


def best_copy(r, sf, tree, p, read, fits=lambda s: True):
    """The Copy of a prefab that the objects under p are, with the fewest changes, or None."""
    candidates = [s for s in r.prefabs.get(tree.shape[p], ()) if fits(s)]
    name = COPY.sub('', tree.name[tree.tr[p][0]])
    named = [s for s in candidates if COPY.sub('', s.name) == name]
    if not named and tree.size[p] >= 3:
        named = [s for s in candidates if s.below == tree.below[p]]
    lost = []
    found = [c for c in (try_copy(r, sf, tree, p, s, read, lost=lost) for s in named[:FEW_CANDIDATES]) if c]
    if not found and adds(r):
        other = [s for s in by_name(r).get(name, ()) if fits(s) and s.tree.shape[s.root] != tree.shape[p]]
        found = [c for c in (try_copy(r, sf, tree, p, s, read, True, lost=lost) for s in other[:FEW_CANDIDATES]) if c]
    if not found:                               # an unreadable GameObject has a name that nothing is called
        lost += [s for s in candidates if tree.name[tree.tr[p][0]].startswith(broken.STAND_IN) or s.name.startswith(broken.STAND_IN)]
        unlinked(r, sf, lost)
    return min(found, key=Copy.cost, default=None)


def unlinked(r, sf, lost):
    """The report says which instances an unreadable object cost."""
    for s in lost[:1]:
        r.notes['prefab copies written as plain objects'].append(f'{sf.name}: of prefab "{s.name}", because an object of the copy or of the prefab cannot be read')


def words(name):
    return [w.lower() for w in WORD.findall(name)]


def named_after(name, origin):
    """True when `name` is `origin` with words added, such as "Tank Desert" after "Tank"."""
    a, b = words(name), words(origin)
    return 0 < len(b) < len(a) and any(a[i:i + len(b)] == b for i in range(len(a) - len(b) + 1))


def origins(r):
    """Shipped prefabs, to find what a variant could come from: by the words of their names and by their first child."""
    by_words, by_child = collections.defaultdict(list), collections.defaultdict(list)
    for s in (s for x in r.prefabs.values() for s in x if s.sf is not None):
        if items(s.tree, s.root) >= 3:                        # an empty object has nothing to share
            by_words[tuple(words(s.name))].append(s)
            if s.size >= 3:
                by_child[next(inner_names(s.tree, s.root))].append(s)
    return by_words, by_child


def variant(r, outer, index, fits):
    """The Copy of another shipped prefab that all of `outer` is, or None. A build does not say which of two alike
    prefabs came first, so there must be a sign: the other one's name with words added, or all of the other one's
    objects, under their names, with more beside them."""
    sf, tree, p = outer.sf, outer.tree, outer.root
    read, found, by_words, by_child = lambda q: outer.read(r, q), [], *index
    name, own, size = words(outer.name), collections.Counter(inner_names(tree, p)), items(tree, p)
    named = {s for n in range(1, len(name)) for i in range(len(name) - n + 1) for s in by_words.get(tuple(name[i:i + n]), ())}
    holding = {s for child in own for s in by_child.get(child, ())
               if s.size < outer.size and items(s.tree, s.root) < size and not named_after(s.name, outer.name) and not collections.Counter(inner_names(s.tree, s.root)) - own}
    lost = []
    for s in sorted(named | holding, key=lambda s: (s.name, s.guid, s.root)):
        same = s.tree.shape[s.root] == tree.shape[p]
        if not fits(s) or s.size > 2 * outer.size or not same and not adds(r):
            continue
        c = try_copy(r, sf, tree, p, s, read, not same, False, lost)
        if c and (s in named or not (c.removed or c.removed_objects or any(x[1] == 'm_Name' and x[0] != s.tree.tr[s.root][0] for x in c.changes))):
            found.append(c)
    if not found:
        unlinked(r, sf, lost)
    # the fewest changes, then the nearest name: that is what makes a chain of variants
    return min(found, key=lambda c: (c.source not in named, c.cost(), -len(words(c.source.name)), c.source.name, c.source.guid), default=None)


def inner_names(tree, p):
    for c in tree.tr[p][1]:
        if c in tree.tr:
            yield tree.name[tree.tr[c][0]]
            yield from inner_names(tree, c)


def find(r, sf, read):
    """(hierarchy, copies) of one scene. Objects added to a copy can be copies themselves."""
    tree, copies, inside = Tree(r, sf), [], set()
    for p in tree.order:
        g, _, up = tree.tr[p]
        if g in inside:
            continue
        best = best_copy(r, sf, tree, p, read)
        if best:
            copies.append(best)
            inside.update(best.pairs)
    return tree, copies


def reaches(uses, a, b):
    todo, seen = [a], set()
    while todo:
        x = todo.pop()
        if x == b:
            return True
        if x not in seen:
            seen.add(x)
            todo += uses.get(x, ())
    return False


def nest(r, claimed=None):
    """Finds prefabs inside other ones and variants. An object's id in a prefab follows from its id in the prefab
    within, so ids are given from the innermost outwards. No prefab may end up inside itself.
    `claimed` holds, after new prefabs were made, what shipped prefabs were found in before: new ones only go elsewhere."""
    todo = sorted((s for x in r.prefabs.values() for s in x if s.sf is not None), key=lambda s: (s.size, s.sf.name, s.root))
    if claimed is None:
        r.unnested = {s.guid: list(r.files[s.guid].objects) for s in todo}, {}
    uses, copies, variants, index = {}, {}, set(), origins(r)
    for outer in todo:
        tree, sf, found = outer.tree, outer.sf, []
        read, taken = lambda q: outer.read(r, q), set()

        def fits(s):
            return s.guid != outer.guid and not reaches(uses, s.guid, outer.guid)

        def free(p):
            g, kids, _ = tree.tr[p]
            return (sf.name, g) not in claimed and all(free(c) for c in kids if c in tree.tr)
        c = variant(r, outer, index, fits)
        if c:
            variants.add(outer.guid)
            found.append(c)
            taken.update(c.pairs)
            uses.setdefault(outer.guid, set()).add(c.source.guid)
        stack = [outer.root]
        while stack:
            p = stack.pop()
            g = tree.tr[p][0]
            c = None
            if p != outer.root and g not in taken:
                c = best_copy(r, sf, tree, p, read, lambda s: s.sf is not None and fits(s))
                if not c and claimed is not None and free(p):
                    c = best_copy(r, sf, tree, p, read, lambda s: s.sf is None)
            if c:
                found.append(c)
                taken.update(c.pairs)
                uses.setdefault(outer.guid, set()).add(c.source.guid)
            stack += reversed(tree.tr[p][1])
        if found:
            copies[outer.guid] = sf, found
    done, moved = set(), {}

    def give(guid):
        if guid in done or guid not in copies:
            return
        done.add(guid)
        sf, found = copies[guid]
        for c in found:
            give(c.source.guid)
            for p, q in c.pairs.items():
                if (sf.name, p) in r.at:
                    old = r.unnested[1].setdefault((sf.name, p), r.at[(sf.name, p)])
                    r.at[(sf.name, p)] = moved[old] = (object_id(c, c.source.file_id(r, q)), guid, 3)
        f = r.files[guid]
        f.copies = found
        gone = {p for c in found for p in c.pairs}
        f.objects = [x for x in f.objects if x[1] not in gone]
    for guid in list(copies):
        give(guid)
    for k, v in list(r.at.items()):                          # references to the other copies of a prefab follow
        if v in moved:
            r.unnested[1].setdefault(k, v)
            r.at[k] = moved[v]
    for s in todo:
        s.cache.clear()
    n = sum(len(x) for _, x in copies.values()) - len(variants)
    if copies:
        r.log(f'{n} prefabs found inside other prefabs, {len(variants)} prefabs are variants of another')
        r.stats['prefab variants'] = len(variants)


def object_id(copy, fid):
    return (copy.id ^ fid) & 0x7FFFFFFFFFFFFFFF


def instance(r, copy, parent, ref):
    """The PrefabInstance document."""
    guid = copy.source.guid
    out = [f'--- !u!1001 &{copy.id}', 'PrefabInstance:', '  m_ObjectHideFlags: 0', '  serializedVersion: 2', '  m_Modification:', '    serializedVersion: 3',
           f'    m_TransformParent: {{fileID: {parent}}}', '    m_Modifications:']
    for q, path, node, v in copy.changes:
        fid = copy.source.file_id(r, q)
        value, to = '', '{fileID: 0}'
        if node is None:
            value = str(v)
        elif node.type.startswith('PPtr<'):
            to = ref(v, node)
        elif node.type in ut.INTS or node.type in ut.FLOATS:
            value = ut.number(node.type, v)
        else:
            value = ut.text(v)
        out += [f'    - target: {{fileID: {fid}, guid: {guid}, type: 3}}', f'      propertyPath: {path}', f'      value: {value}', f'      objectReference: {to}']
    at = lambda q: f'{{fileID: {copy.source.file_id(r, q)}, guid: {guid}, type: 3}}'
    here = lambda p: ref({'m_FileID': 0, 'm_PathID': p})               # this also asks for the stand-in of a copy added to a copy
    for key, gone in (('m_RemovedComponents', copy.removed), ('m_RemovedGameObjects', copy.removed_objects)):
        out += [f'    {key}:' + ('' if gone else ' []')] + [f'    - {at(q)}' for q in gone]
    for key, new in (('m_AddedGameObjects', copy.added_objects), ('m_AddedComponents', copy.added)):
        out.append(f'    {key}:' + ('' if new else ' []'))
        for q, i, p in new:
            out += [f'    - targetCorrespondingSourceObject: {at(q)}', f'      insertIndex: {i}', f'      addedObject: {here(p)}']
    out += [f'  m_SourcePrefab: {{fileID: 100100000, guid: {guid}, type: 3}}']
    return '\n'.join(out) + '\n'


def stripped(r, sf, copy, pid, script):
    """The stand-in for an object of an instance that something else in the scene refers to."""
    o, fid = sf.objects[pid], copy.source.file_id(r, copy.pairs[pid])
    out = [f'--- !u!{o.type.value} &{object_id(copy, fid)} stripped', f'{o.type.name}:', f'  m_CorrespondingSourceObject: {{fileID: {fid}, guid: {copy.source.guid}, type: 3}}',
           f'  m_PrefabInstance: {{fileID: {copy.id}}}', '  m_PrefabAsset: {fileID: 0}']
    if o.type.name == 'MonoBehaviour':
        out += ['  m_GameObject: {fileID: 0}', '  m_Enabled: 1', '  m_EditorHideFlags: 0', f'  m_Script: {script}', '  m_Name: ', '  m_EditorClassIdentifier: ']
    return '\n'.join(out) + '\n'


# ---- new prefabs ---------------------------------------------------------------------------------
def base(tree, p):
    return COPY.sub('', tree.name[tree.tr[p][0]])


def group(tree, p):
    return tree.shape[p], tree.below[p], base(tree, p)


def shipped(r, tree, p):
    return any(COPY.sub('', s.name) == base(tree, p) for s in r.prefabs.get(tree.shape[p], ()))


def file_of(r, where):
    """A scene by its number, a shared file by its name."""
    if isinstance(where, int):
        return r.b.side.file(f'level{where}')
    return next(sf for sf in r.shared if sf.name == where)


def close(r, where):
    if isinstance(where, int):
        r.b.side.unload(f'level{where}')


def holding(tree, sf, claimed):
    """The transforms with something under them, or on them, that already belongs to an instance."""
    out = set()
    for p in reversed(tree.order):
        g, kids, _ = tree.tr[p]
        if (sf.name, g) in claimed or any(c in out for c in kids):
            out.add(p)
    return out


def scan(r, where, take):
    """Calls take(sf, tree, p) for every object that could be a copy of a new prefab; true from it: nothing below counts.
    In a prefab, the root does not count, nor what already is (part of) an instance."""
    sf, inside = file_of(r, where), set()
    tree = Tree(r, sf)
    used = () if isinstance(where, int) else holding(tree, sf, r.claimed)
    for p in tree.order:
        up = tree.tr[p][2]
        if up in inside:
            inside.add(p)
        elif not isinstance(where, int) and (up not in tree.tr or p in used):
            continue
        elif shipped(r, tree, p) or take(sf, tree, p):
            inside.add(p)
    close(r, where)


def groups(r, where):
    """group -> how often it occurs in a scene or in prefabs, how large it is, and whether it can be seen."""
    out = {}

    def take(sf, tree, p):
        x = out.setdefault(group(tree, p), [0, tree.size[p], any(sf.objects[c].type.name.endswith('Renderer') for c in tree.go[tree.tr[p][0]] if c in sf.objects)])
        x[0] += 1
    scan(r, where, take)
    return out


def uses(r, job):
    """group -> [count, first transform], counting only the outermost copies, as they will be written."""
    where, wanted = job
    out = {}

    def take(sf, tree, p):
        if group(tree, p) in wanted:
            out.setdefault(group(tree, p), [0, p])[0] += 1
            return True
    scan(r, where, take)
    return where, out


def make(r, job):
    """[(group, transform, hierarchy, values, prefab text)] of the new prefabs whose first copy is in this scene or file."""
    where, tops = job
    sf, out = file_of(r, where), []
    tree = Tree(r, sf)
    for g, p in tops:
        part, values, docs = Part(tree, p), {}, []
        own = {q for h, c in part.go.items() for q in (h, *c) if q in sf.objects}
        outer = r.refs(sf, '')
        home = r.at.get((sf.name, tree.tr[p][0]), (0, None))[1]        # None in a scene

        def ref(v):
            if 'raw' in v:
                return v
            t = r.b.target(sf, v)
            if t and t[1] is sf and r.at.get((sf.name, t[2]), (0, None))[1] == home:      # another object of the scene or prefab cannot be part of this one
                return {'raw': '{fileID: %d}' % (t[2] if t[2] in own else 0)}
            return {'raw': outer(v)}
        if not all(readable(r, sf, q) for q in own):                        # no new prefab of a copy that is not whole
            continue
        for q in sorted(own, key=lambda q: (sf.objects[q].type.name != 'GameObject', q)):
            o = sf.objects[q]
            v = resolved(r.plain(sf, q), ref)
            if q == part.tr[p][0]:
                v['m_Name'] = base(tree, p)
            elif q == p:
                v['m_LocalPosition'], v['m_Father'] = dict.fromkeys('xyz', 0.0), {'raw': '{fileID: 0}'}
            values[q] = v
            docs.append(ut.document(o.type.value, own_id(q), r.b.node(sf, q), v, lambda x, node=None: local_id(x['raw'], own)))
        out.append((g, p, part, tree.below[p], values, ut.HEADER + ''.join(docs)))
    close(r, where)
    return out


def local_id(text, own):
    """A reference inside a new prefab, to the id its target has there."""
    m = re.fullmatch(r'\{fileID: (\d+)\}', text)
    return '{fileID: %d}' % own_id(int(m[1])) if m and int(m[1]) in own else text


def resolved(v, ref):
    if isinstance(v, dict):
        return ref(v) if 'raw' in v or 'm_PathID' in v and 'm_FileID' in v else {k: resolved(x, ref) for k, x in v.items()}
    if isinstance(v, (list, tuple)) and v and isinstance(v[-1], (dict, list, tuple)):
        return type(v)(resolved(x, ref) for x in v)
    return v


def renumbered(v, new):
    """Replaces references to objects that were given other ids."""
    if isinstance(v, str):
        return REFERENCE.sub(lambda m: new.get(m[0], m[0]), v)
    if isinstance(v, dict):
        return {k: renumbered(x, new) for k, x in v.items()}
    if isinstance(v, (list, tuple)) and v and isinstance(v[-1], (dict, list, tuple)):
        return type(v)(renumbered(x, new) for x in v)
    return v


def invent(r, File, pf):
    """New prefabs for what repeats and has none, in the scenes and inside shipped prefabs: three copies of several
    objects, or five of one visible object."""
    total, first = {}, {}
    r.claimed = {(s.sf.name, p) for x in r.prefabs.values() for s in x if s.sf is not None for c in r.files[s.guid].copies for p in c.pairs}
    places = [*r.picked(), *sorted({s.sf.name for x in r.prefabs.values() for s in x if s.sf is not None})]
    for found in r.map(groups, places):
        for g, (n, size, seen) in found.items():
            total.setdefault(g, [0, size, seen])[0] += n
    wanted = {g for g, (n, size, seen) in total.items() if n >= 3 and size > 1 or n >= 5 and seen}
    order = lambda where: (not isinstance(where, int), where)     # a first copy in a scene comes before one in a prefab
    for _ in range(2):                                        # parts of a larger repeated group are not used on their own
        count, first = collections.Counter(), {}
        for where, found in r.map(uses, [(i, wanted) for i in places]):
            for g, (n, p) in found.items():
                count[g] += n
                first[g] = min(first.get(g, (order(where), p)), (order(where), p))
        wanted = {g for g in wanted if count[g] >= 3}
    by_place = collections.defaultdict(list)
    for g in sorted(wanted, key=repr):
        (_, where), p = first[g]
        by_place[where].append((g, p))
    n = 0
    for made in r.map(make, list(by_place.items())):
        for g, p, part, below, values, text in made:
            rel = r.free(f'Assets/Prefab/Repeated/{pf.file_name(g[2]) or "Object"}.prefab')
            f = File(rel, pf.guid_for(rel), 'made', part.tr[p][0], '')
            f.recipe = text
            r.files[f.guid] = f
            r.prefabs[g[0]].append(Made(f.guid, p, part, below, values))
            n += 1
    r.log(f'{n} new prefabs for objects that repeat')
    if n:
        nest_again(r)


def nest_again(r):
    """New prefabs can be inside shipped ones: instances are put there, and ids that change are changed everywhere."""
    before, (objects, at) = dict(r.at), r.unnested
    r.at.update(at)
    for guid, x in objects.items():
        r.files[guid].objects, r.files[guid].copies = list(x), []
    stats = collections.Counter(r.stats)
    nest(r, r.claimed)
    r.stats = stats                                           # refusals were counted the first time
    text = '{fileID: %d, guid: %s, type: %d}'
    new = {text % v: text % r.at[k] for k, v in before.items() if r.at[k] != v}
    if new:
        for s in (s for x in r.prefabs.values() for s in x if s.sf is None):
            s.cache.update({q: renumbered(v, new) for q, v in s.cache.items()})
            r.files[s.guid].recipe = renumbered(r.files[s.guid].recipe, new)
