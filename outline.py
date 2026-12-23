"""Prefab outlining: copies of a prefab inside scenes become instances of it again.

A build flattens every prefab instance into plain objects. This finds them back: same objects, same
components, same children, the prefab's name, and few differing values. What differs is written as
the instance's overrides, so nothing about the scene changes. A copy whose differences cannot be
expressed as overrides stays as plain objects.

A prefab that contains a copy of another shipped prefab holds an instance of it in the same way.

On request, objects that repeat without a shipped prefab get a new one, made from their first copy.
"""
import collections, hashlib, re

import unity_text as ut

STRUCTURE = {'m_Component', 'm_Father', 'm_Children', 'm_GameObject', 'm_Script', 'm_RootOrder', 'm_LocalEulerAnglesHint'}
POSE = ('m_LocalPosition', 'm_LocalRotation')
COPY = re.compile(r'(\s*\(\d+\)|\s*\(Clone\)|\s+\d+)+$')
PER_OBJECT = 8              # more overrides than this per object: not worth calling it a copy
FEW_CANDIDATES = 12


class Unlike(Exception):
    pass


def components(tree):
    return [(c['component'] if 'component' in c else c)['m_PathID'] for c in tree['m_Component']]


class Tree:
    """Objects of one file as a hierarchy, with a signature per object."""

    def __init__(self, r, sf):
        self.go, self.name, self.tr, self.of = {}, {}, {}, {}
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
            text = '|'.join(self.kind(r, sf, c) for c in self.go[g]) + '>' + ','.join(self.shape[c] for c in kids)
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
        s = o.parse_monobehaviour_head().m_Script
        t = r.b.target(sf, {'m_FileID': s.m_FileID, 'm_PathID': s.m_PathID})
        return f'{t[1].name if t and t[1] else ""}:{s.m_PathID}'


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
        self.tr, self.go, self.name, todo = {}, {}, {}, [top]
        while todo:
            p = todo.pop()
            g, kids, _ = tree.tr[p]
            self.tr[p], self.go[g], self.name[g] = (g, kids, 0), tree.go[g], tree.name[g]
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
        return pid


def sources(r):
    """shape -> prefabs with that shape."""
    out = collections.defaultdict(list)
    for sf in r.shared:
        tree = Tree(r, sf)
        for p in tree.roots:
            at = r.at.get((sf.name, tree.tr[p][0]))
            if at and r.files[at[1]].kind == 'prefab':
                out[tree.shape[p]].append(Source(sf, at[1], p, tree))
    return out


def has_reference(node, memo={}):
    k = id(node)
    if k not in memo:
        memo[k] = node, node.type.startswith('PPtr<') or node.type == 'ManagedReferencesRegistry' or any(has_reference(c) for c in node.children)
    return memo[k][1]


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
    __slots__ = ('source', 'root', 'parent', 'pairs', 'changes', 'id')


def compare(r, sf, tree, top, s, read):
    """A Copy when the objects under `top` are the prefab `s` with some values changed."""
    pairs, todo = {}, [(top, s.root)]
    while todo:
        p, q = todo.pop()
        (g, kids, _), (h, others, _) = tree.tr[p], s.tree.tr[q]
        pairs[g] = h
        pairs.update(zip(tree.go[g], s.tree.go[h]))
        todo += zip(kids, others)
    limit, changes = PER_OBJECT * len(pairs) + 8, []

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
            if u and u[1] is sf:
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
        a, b, node = read(p), s.read(r, q), r.b.node(sf, p)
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
    out = Copy()
    out.source, out.root, out.parent, out.pairs, out.changes = s, top, tree.tr[top][2], pairs, changes
    out.id = int.from_bytes(hashlib.md5(f'instance/{sf.name}/{top}'.encode()).digest()[:8], 'little') >> 2 or 1
    return out


def best_copy(r, sf, tree, p, read, fits=lambda s: True):
    """The Copy of a shipped prefab that the objects under p are, with the fewest changes, or None."""
    candidates = [s for s in r.prefabs.get(tree.shape[p], ()) if fits(s)]
    name = COPY.sub('', tree.name[tree.tr[p][0]])
    named = [s for s in candidates if COPY.sub('', s.name) == name]
    if not named and tree.size[p] >= 3:
        named = [s for s in candidates if s.below == tree.below[p]]
    best = None
    for s in named[:FEW_CANDIDATES]:
        before = collections.Counter(r.missing)
        try:
            c = compare(r, sf, tree, p, s, read)
        except Unlike as e:
            r.stats[f'prefab copies left as objects: {str(e).split(" only")[0] if " only" in str(e) else e}'] += 1
            continue
        finally:
            r.missing = before
        if best is None or len(c.changes) < len(best.changes):
            best = c
    return best


def find(r, sf, read):
    """(hierarchy, copies) of one scene."""
    tree, copies, inside = Tree(r, sf), [], set()
    for p in tree.order:
        if tree.tr[p][2] in inside:
            inside.add(p)
            continue
        best = best_copy(r, sf, tree, p, read)
        if best:
            copies.append(best)
            inside.add(p)
    return tree, copies


def nest(r):
    """Finds shipped prefabs inside other ones, the smallest first, because an object's id in a prefab follows from its id in the prefab within."""
    todo = sorted((s for x in r.prefabs.values() for s in x if s.sf is not None and s.size > 1), key=lambda s: (s.size, s.sf.name, s.root))
    n = 0
    for outer in todo:
        tree, sf, stack, found = outer.tree, outer.sf, list(reversed(outer.tree.tr[outer.root][1])), []
        while stack:
            p = stack.pop()
            c = tree.shape[p] in r.prefabs and best_copy(r, sf, tree, p, lambda q: outer.read(r, q), lambda s: s.guid != outer.guid)
            if c:
                found.append(c)
            else:
                stack += reversed(tree.tr[p][1])
        if not found:
            continue
        f = r.files[outer.guid]
        f.copies = found
        for c in found:
            for p, q in c.pairs.items():
                if (sf.name, p) in r.at:
                    r.at[(sf.name, p)] = (object_id(c, c.source.file_id(r, q)), outer.guid, 3)
        gone = {p for c in found for p in c.pairs}
        f.objects = [x for x in f.objects if x[1] not in gone]
        n += len(found)
    for s in todo:
        s.cache.clear()
    if n:
        r.log(f'{n} prefabs found inside other prefabs')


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
    out += ['    m_RemovedComponents: []', '    m_RemovedGameObjects: []', '    m_AddedGameObjects: []', '    m_AddedComponents: []',
            f'  m_SourcePrefab: {{fileID: 100100000, guid: {guid}, type: 3}}']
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


def groups(r, i):
    """group -> how often it occurs in a scene, how large it is, and whether it can be seen."""
    sf, out, inside = r.b.side.file(f'level{i}'), {}, set()
    tree = Tree(r, sf)
    for p in tree.order:
        if tree.tr[p][2] in inside or shipped(r, tree, p):
            inside.add(p)
            continue
        x = out.setdefault(group(tree, p), [0, tree.size[p], any(sf.objects[c].type.name.endswith('Renderer') for c in tree.go[tree.tr[p][0]] if c in sf.objects)])
        x[0] += 1
    r.b.side.unload(f'level{i}')
    return out


def uses(r, job):
    """group -> [count, first transform], counting only the outermost copies, as they will be written."""
    i, wanted = job
    sf, out, inside = r.b.side.file(f'level{i}'), {}, set()
    tree = Tree(r, sf)
    for p in tree.order:
        if tree.tr[p][2] in inside:
            inside.add(p)
        elif shipped(r, tree, p):
            inside.add(p)
        elif group(tree, p) in wanted:
            inside.add(p)
            out.setdefault(group(tree, p), [0, p])[0] += 1
    r.b.side.unload(f'level{i}')
    return i, out


def make(r, job):
    """[(group, transform, hierarchy, values, prefab text)] of the new prefabs whose first copy is in scene i."""
    i, tops = job
    sf, out = r.b.side.file(f'level{i}'), []
    tree = Tree(r, sf)
    for g, p in tops:
        part, values, docs = Part(tree, p), {}, []
        own = {q for h, c in part.go.items() for q in (h, *c) if q in sf.objects}
        outer = r.refs(sf, '')

        def ref(v):
            if 'raw' in v:
                return v
            t = r.b.target(sf, v)
            if t and t[1] is sf:                              # another object of that scene cannot be part of a prefab
                return {'raw': '{fileID: %d}' % (t[2] if t[2] in own else 0)}
            return {'raw': outer(v)}
        for q in sorted(own, key=lambda q: (sf.objects[q].type.name != 'GameObject', q)):
            o = sf.objects[q]
            v = resolved(r.plain(sf, q), ref)
            if q == part.tr[p][0]:
                v['m_Name'] = base(tree, p)
            elif q == p:
                v['m_LocalPosition'], v['m_Father'] = dict.fromkeys('xyz', 0.0), {'raw': '{fileID: 0}'}
            values[q] = v
            docs.append(ut.document(o.type.value, q, r.b.node(sf, q), v, lambda x, node=None: x['raw']))
        out.append((g, p, part, tree.below[p], values, ut.HEADER + ''.join(docs)))
    r.b.side.unload(f'level{i}')
    return out


def resolved(v, ref):
    if isinstance(v, dict):
        return ref(v) if 'raw' in v or 'm_PathID' in v and 'm_FileID' in v else {k: resolved(x, ref) for k, x in v.items()}
    if isinstance(v, (list, tuple)) and v and isinstance(v[-1], (dict, list, tuple)):
        return type(v)(resolved(x, ref) for x in v)
    return v


def invent(r, File, pf):
    """New prefabs for what repeats in the scenes: three copies of several objects, or five of one visible object."""
    total, first = {}, {}
    for found in r.map(groups, r.picked()):
        for g, (n, size, seen) in found.items():
            total.setdefault(g, [0, size, seen])[0] += n
    wanted = {g for g, (n, size, seen) in total.items() if n >= 3 and size > 1 or n >= 5 and seen}
    for _ in range(2):                                        # parts of a larger repeated group are not used on their own
        count, first = collections.Counter(), {}
        for i, found in r.map(uses, [(i, wanted) for i in r.picked()]):
            for g, (n, p) in found.items():
                count[g] += n
                first[g] = min(first.get(g, (i, p)), (i, p))
        wanted = {g for g in wanted if count[g] >= 3}
    by_scene = collections.defaultdict(list)
    for g in sorted(wanted, key=repr):
        by_scene[first[g][0]].append((g, first[g][1]))
    n = 0
    for made in r.map(make, [(i, tops) for i, tops in by_scene.items()]):
        for g, p, part, below, values, text in made:
            rel = r.free(f'Assets/Prefab/Repeated/{pf.file_name(g[2]) or "Object"}.prefab')
            f = File(rel, pf.guid_for(rel), 'made', part.tr[p][0], '')
            f.recipe = text
            r.files[f.guid] = f
            r.prefabs[g[0]].append(Made(f.guid, p, part, below, values))
            n += 1
    r.log(f'{n} new prefabs for objects that repeat in the scenes')
