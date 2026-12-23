"""One object that cannot be read costs only itself, on invented objects."""
import sys, types, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import broken  # noqa: E402


def thing(sf, pid, kind, tree=None, go=0):
    def read():
        if tree is None:
            raise ValueError('Expected to read 8 bytes')
        return tree
    head = types.SimpleNamespace(m_GameObject=types.SimpleNamespace(m_PathID=go))
    o = types.SimpleNamespace(assets_file=sf, path_id=pid, type=types.SimpleNamespace(name=kind), read_typetree=read, plain_tree=read, parse_monobehaviour_head=lambda: head)
    sf.objects[pid] = o
    return o


def transform(go, father, kids):
    return {'m_GameObject': broken.ptr(go), 'm_Father': broken.ptr(father), 'm_Children': [broken.ptr(k) for k in kids]}


class Broken(unittest.TestCase):
    def setUp(self):
        broken.bad.clear(), broken.pending.clear(), broken._around.clear()
        self.sf = types.SimpleNamespace(name='invented.assets', objects={})

    def test_an_unreadable_object_is_named_once_and_answers_with_the_default(self):
        o = thing(self.sf, 4, 'Material')
        self.assertEqual((broken.tree(o, 'none'), broken.tree(o), broken.tree(None, 1)), ('none', None, 1))
        self.assertEqual([line for _, line in broken.take()], ['Material 4 in invented.assets: ValueError Expected to read 8 bytes'])
        self.assertEqual(broken.take(), [])

    def test_the_hierarchy_stands_in_for_a_game_object_and_a_transform(self):
        go = thing(self.sf, 1, 'GameObject')
        thing(self.sf, 5, 'BoxCollider', {'m_GameObject': broken.ptr(1)})
        thing(self.sf, 6, 'MonoBehaviour', go=1)
        thing(self.sf, 7, 'Transform', transform(1, 0, [9]))
        got = broken.stand_in(go)
        self.assertEqual([c['component']['m_PathID'] for c in got['m_Component']], [7, 5, 6])             # the transform comes first

        broken._around.clear()
        thing(self.sf, 2, 'GameObject', {'m_Component': [{'component': broken.ptr(8)}]})
        lost = thing(self.sf, 8, 'Transform')
        thing(self.sf, 7, 'Transform', transform(1, 0, [8]))
        thing(self.sf, 9, 'Transform', transform(3, 8, []))
        got = broken.stand_in(lost)
        self.assertEqual((got['m_GameObject']['m_PathID'], got['m_Father']['m_PathID'], [c['m_PathID'] for c in got['m_Children']]), (2, 7, [9]))

    def test_a_component_that_was_not_written_is_not_listed(self):
        text = 'GameObject:\n  m_Component:\n  - component: {fileID: 7}\n  - component: {fileID: 70}\n  m_Name: a\n'
        self.assertEqual(broken.unlisted(text, [7]), 'GameObject:\n  m_Component:\n  - component: {fileID: 70}\n  m_Name: a\n')


if __name__ == '__main__':
    unittest.main()
