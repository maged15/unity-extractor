"""Prefabs inside prefabs and variants, on invented hierarchies."""
import collections, sys, types, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import outline  # noqa: E402


class Node:
    def __init__(self, name, type='int', children=()):
        self.name, self.type, self.children, self.array = name, type, list(children), None


FIELDS = {'GameObject': [Node('m_Name', 'string')], 'Transform': [], 'Light': [Node('range')], 'Collider': [Node('size')]}


class Obj:
    def __init__(self, type, tree):
        self.type, self.tree = types.SimpleNamespace(name=type, value=1), tree

    def read_typetree(self):
        return self.tree


class Game:
    """Just enough of a recovery: one shared file that holds every prefab."""

    def __init__(self, version='2022.3.0f1'):
        self.version, self.sf = version, types.SimpleNamespace(name='resources.assets', objects={})
        self.files, self.at, self.prefabs, self.missing, self.stats = {}, {}, collections.defaultdict(list), collections.Counter(), collections.Counter()
        self.b = types.SimpleNamespace(target=lambda sf, v: None, node=lambda sf, p: Node('Base', children=FIELDS[sf.objects[p].type.name]))
        self.last, self.roots, self.shared = 100, {}, [self.sf]
        self.notes = collections.defaultdict(list)

    def add(self, type, tree):
        self.last += 1
        self.sf.objects[self.last] = Obj(type, tree)
        return self.last

    def make(self, name, parts=(), kids=(), father=0):
        """(transform, ids of all its objects)"""
        go = self.add('GameObject', {'m_Name': name, 'm_Component': []})
        tr = self.add('Transform', {'m_GameObject': {'m_PathID': go}, 'm_Children': [], 'm_Father': {'m_PathID': father}})
        own = [go, tr] + [self.add(t, {k.name: v for k in FIELDS[t]}) for t, v in parts]
        self.sf.objects[go].tree['m_Component'] = [{'component': {'m_PathID': p}} for p in own[1:]]
        for kid in kids:
            child, more = self.make(*kid, father=tr)
            self.sf.objects[tr].tree['m_Children'].append({'m_PathID': child})
            own += more
        return tr, own

    def prefab(self, guid, name, parts=(), kids=()):
        tr, own = self.make(name, parts, kids)
        self.roots[guid] = tr
        self.files[guid] = types.SimpleNamespace(guid=guid, kind='prefab', source=self.sf.name, objects=[(self.sf.name, p, p) for p in own], copies=[])
        self.at.update({(self.sf.name, p): (p, guid, 3) for p in own})

    def nest(self):
        self.prefabs = outline.sources(self)
        outline.nest(self)
        return {g: sorted(c.source.guid for c in f.copies) for g, f in self.files.items() if f.copies}

    def plain(self, sf, pid):
        return sf.objects[pid].tree

    def refs(self, sf, home):
        return lambda v, node=None: '{fileID: 0}'

    def log(self, text):
        pass


WHEEL = ('Wheel', [('Light', 3)])
CART = [('Light', 1)], [('Left', [('Collider', 1)]), ('Right', [('Collider', 2)])]


class Names(unittest.TestCase):
    def test_a_name_with_words_added_points_back_to_its_origin(self):
        for name, origin in (('Cart Red', 'Cart'), ('Big_Cart', 'Cart'), ('CartRed', 'Cart'), ('Cart Red Big', 'Cart Red'), ('Cart2', 'Cart')):
            self.assertTrue(outline.named_after(name, origin), name)
        for name, origin in (('Cart', 'Cart'), ('Cart', 'Cart Red'), ('Cartridge', 'Cart'), ('Red Big Cart', 'Big Red')):
            self.assertFalse(outline.named_after(name, origin), name)

    def test_the_longest_common_order(self):
        self.assertEqual(outline.in_order('abcd', 'axcd', lambda a, b: int(a == b)), [(0, 0), (2, 2), (3, 3)])
        self.assertEqual(outline.in_order('', 'ab', lambda a, b: 1), [])

    def test_the_first_ids_of_a_prefab_are_unity_s_own(self):
        self.assertEqual(outline.local_id('{fileID: 2}', {2}), '{fileID: %d}' % (2 + (1 << 40)))
        for kept in ('{fileID: 0}', '{fileID: 9}', '{fileID: 2, guid: ab, type: 3}'):
            self.assertEqual(outline.local_id(kept, {2, 9}), kept)

    def test_only_whole_references_are_renumbered(self):
        new = {'{fileID: 1, guid: ab, type: 3}': '{fileID: 7, guid: ab, type: 3}'}
        value = {'a': [{'raw': '{fileID: 1, guid: ab, type: 3}'}], 'b': '{fileID: 11, guid: ab, type: 3}', 'c': b'\x01'}
        self.assertEqual(outline.renumbered(value, new), {'a': [{'raw': '{fileID: 7, guid: ab, type: 3}'}], 'b': value['b'], 'c': b'\x01'})


class Kinds(unittest.TestCase):
    def test_copies_of_one_script_in_two_files_are_the_same_component(self):
        def file(name, targets):
            script = types.SimpleNamespace(m_Script=types.SimpleNamespace(m_FileID=1, m_PathID=targets))
            behaviour = types.SimpleNamespace(type=types.SimpleNamespace(name='MonoBehaviour'), parse_monobehaviour_head=lambda: script)
            code = Obj('MonoScript', {'m_AssemblyName': 'Code.dll', 'm_Namespace': 'Game', 'm_ClassName': 'Radar'})
            return types.SimpleNamespace(name=name, objects={5: behaviour, targets: code})
        one, two = file('one', 7), file('two', 9)
        r = types.SimpleNamespace(b=types.SimpleNamespace(target=lambda sf, v: (0, sf, v['m_PathID'])))
        self.assertEqual(outline.Tree.kind(r, one, 5), outline.Tree.kind(r, two, 5))


class Variants(unittest.TestCase):
    def test_variants_and_variants_of_variants(self):
        g = Game()
        g.prefab('a', 'Cart', *CART)
        g.prefab('b', 'Cart Red', [('Light', 2)], CART[1])
        g.prefab('c', 'Cart Red Big', [('Light', 2), ('Collider', 4)], CART[1])
        self.assertEqual(g.nest(), {'b': ['a'], 'c': ['b']})
        self.assertEqual(g.files['b'].objects, [])

    def test_objects_and_components_added_and_removed(self):
        g = Game()
        g.prefab('a', 'Cart', *CART)
        g.prefab('b', 'Cart Armed', [], [CART[1][0], ('Gun', [('Light', 5)])])
        g.nest()
        c, = g.files['b'].copies
        self.assertEqual((len(c.removed), len(c.removed_objects), [x[1] for x in c.added_objects], c.added), (1, 1, [1], []))
        kept = {g.sf.objects[p].tree.get('m_Name') for _, p, _ in g.files['b'].objects}
        self.assertIn('Gun', kept)

    def test_removing_is_enough_and_the_smaller_one_is_the_variant(self):
        g = Game()
        g.prefab('a', 'Cart', *CART)
        g.prefab('b', 'Cart Half', CART[0], CART[1][:1])
        self.assertEqual(g.nest(), {'b': ['a']})

    def test_more_beside_all_of_another_is_a_variant_without_a_name(self):
        g = Game()
        g.prefab('a', 'Cart', CART[0], CART[1])
        g.prefab('b', 'Wagon', CART[0], CART[1] + [('Hitch', [])])
        self.assertEqual(g.nest(), {'b': ['a']})

    def test_alike_prefabs_are_not_derived_from_one_another(self):
        g = Game()
        g.prefab('a', 'Cart', *CART)
        g.prefab('b', 'Wagon', *CART)
        g.prefab('c', 'Cart', *CART)
        self.assertEqual(g.nest(), {})

    def test_a_second_copy_of_a_prefab_follows_the_first(self):
        g = Game()
        g.prefab('a', 'Cart', *CART)
        g.prefab('b', 'Cart Red', [('Light', 2)], CART[1])
        other = types.SimpleNamespace(name='bundle', objects=dict(g.sf.objects))
        g.shared.append(other)
        g.at.update({('bundle', p): v for (_, p), v in list(g.at.items())})
        self.assertEqual(g.nest(), {'b': ['a']})
        for (name, p), v in g.at.items():
            self.assertEqual(v, g.at[('resources.assets', p)])

    def test_an_object_that_cannot_be_read_only_costs_its_own_copy(self):
        g = Game()
        for guid, name in (('a', 'Cart'), ('b', 'Cart Red'), ('c', 'Wagon'), ('d', 'Wagon Red')):
            g.prefab(guid, name, *CART)
        broken, plain = next(p for p, o in g.sf.objects.items() if p in dict.fromkeys(q for _, q, _ in g.files['b'].objects) and o.type.name == 'Collider'), g.plain

        def read(sf, pid):
            if pid == broken:
                raise ValueError('Expected to read 88 bytes')
            return plain(sf, pid)
        g.plain = read
        self.assertEqual(g.nest(), {'d': ['c']})
        self.assertEqual(g.notes['prefab copies written as plain objects'][0],
                         'resources.assets: of prefab "Cart", because an object of the copy or of the prefab cannot be read')

    def test_a_removed_object_of_the_prefab_has_to_be_readable(self):
        g = Game()
        g.prefab('a', 'Cart', *CART)
        g.prefab('b', 'Cart Bare', CART[0], CART[1][:1])
        self.assertEqual(g.nest(), {'b': ['a']})
        g = Game()
        g.prefab('a', 'Cart', *CART)
        g.prefab('b', 'Cart Bare', CART[0], CART[1][:1])
        right = next(p for p, o in g.sf.objects.items() if o.type.name == 'Collider' and o.tree['size'] == 2)
        plain = g.plain

        def read(sf, pid):
            if pid == right:
                raise ValueError('Expected to read 88 bytes')
            return plain(sf, pid)
        g.plain = read
        self.assertEqual(g.nest(), {})
        self.assertTrue(g.notes['prefab copies written as plain objects'])

    def test_older_versions_cannot_list_what_was_added(self):
        g = Game('2021.3.1f1')
        g.prefab('a', 'Cart', *CART)
        g.prefab('b', 'Cart Armed', CART[0], CART[1] + [('Gun', [])])
        self.assertEqual(g.nest(), {})

    def test_an_added_object_can_be_a_prefab_itself(self):
        g = Game()
        g.prefab('a', 'Cart', *CART)
        g.prefab('w', *WHEEL)
        g.prefab('b', 'Cart Spare', CART[0], CART[1] + [WHEEL])
        self.assertEqual(g.nest(), {'b': ['a', 'w']})

    def test_no_prefab_ends_up_inside_itself(self):
        g = Game()
        g.prefab('a', 'Cart', *CART)
        g.prefab('b', 'Cart Load', CART[0], CART[1] + [('Cart Load', CART[0], CART[1])])
        for guid, copies in g.nest().items():
            self.assertNotIn(guid, copies)

    def test_the_document_lists_what_differs_in_structure(self):
        g = Game()
        g.prefab('a', 'Cart', *CART)
        g.prefab('b', 'Cart Armed', [], [CART[1][0], ('Gun', [('Light', 5)])])
        g.nest()
        c, = g.files['b'].copies
        text = outline.instance(g, c, 0, lambda v, node=None: '{fileID: %d}' % v['m_PathID'])
        self.assertIn('m_RemovedComponents:\n    - {fileID: ', text)
        self.assertIn('m_RemovedGameObjects:\n    - {fileID: ', text)
        self.assertIn('insertIndex: 1\n      addedObject: {fileID: %d}' % c.added_objects[0][2], text)
        self.assertIn('m_AddedComponents: []', text)


if __name__ == '__main__':
    unittest.main()
