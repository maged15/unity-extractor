"""Il2Cpp checks that need no game: exception tables made up byte by byte, and which code a try block covers."""
import struct, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'il2cpp'))
import guards  # noqa: E402
import il  # noqa: E402
from machine import E, Block, binary, const  # noqa: E402
from shapes import Unknown  # noqa: E402

BASE = 0x10000


class Library:
    """A library that consists of nothing but the bytes put into it."""
    wide, base = True, BASE

    def __init__(self, windows=False):
        self.windows, self.memory, self.handlers, self.frames = windows, {}, {}, None

    def put(self, at, data):
        self.memory.update(enumerate(data, at))
        return at + len(data)

    def bytes(self, at, n):
        try:
            return bytes(self.memory[at + k] for k in range(n))
        except KeyError:
            raise KeyError(at) from None


class Runner:
    def __init__(self, code=(), names=()):
        self.parts, self.names = dict(code), dict(names)

    def code(self, a):
        return self.parts[a]

    def name(self, a):
        return self.names.get(a)


def small(n):
    """Microsoft's packed numbers."""
    for size, (mark, bits) in enumerate(((0, 1), (1, 2), (3, 3), (7, 4))):
        if n < 1 << 7 * (size + 1):
            return (n << bits | mark).to_bytes(size + 1, 'little')
    return b'\x0f' + struct.pack('<I', n)


def leb(n):
    out = b''
    while True:
        n, b = n >> 7, n & 0x7f
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


class Numbers(unittest.TestCase):
    def test_packed_numbers(self):
        l = Library()
        for n in (0, 1, 127, 128, 16383, 16384, 2097151, 2097152, 268435455, 268435456, 0xffffffff):
            l.put(0, small(n) + bytes(8))
            d = guards.Data(l, 0)
            self.assertEqual((d.small(), d.a), (n, len(small(n))))

    def test_signed_leb(self):
        l = Library()
        for raw, n in ((b'\x02', 2), (b'\x7e', -2), (b'\xff\x00', 127), (b'\x80\x7f', -128)):
            l.put(0, raw)
            self.assertEqual(guards.Data(l, 0).leb(True), n)


class Windows(unittest.TestCase):
    """An outer try block (states 0 to 2) with an inner one (state 1) from 0x1010 to 0x1020."""
    start, outer, inner, kind = BASE + 0x1000, BASE + 0x2000, BASE + 0x2100, struct.pack('<i', 0x4000)

    def check(self, l):
        parts = {a: [(a, 1, 'push', 'rbp'), (a + 1, 1, 'ret', '')] for a in (self.outer, self.inner)}
        g = guards.of(l, Runner(parts), self.start)
        outer, inner = g.tries
        self.assertIs(inner.up, outer)
        self.assertIsNone(outer.up)
        at = lambda n: g.chain(self.start + n)
        self.assertEqual([at(0), at(8), at(0x10), at(0x1f), at(0x20), at(0x30)], [(), (outer,), (inner, outer), (inner, outer), (outer,), ()])
        self.assertEqual((g.chain(self.inner), g.chain(self.outer)), ((outer,), ()))      # what a handler raises is not its own business any more
        self.assertEqual(inner.spot, 0x48)
        return outer, inner

    states = ((8, 0), (0x10, 1), (0x20, 0), (0x30, -1))

    def test_newer_tables(self):
        l = Library(True)
        table, places, tries, rows = BASE + 0x3000, BASE + 0x3100, BASE + 0x3200, (BASE + 0x3300, BASE + 0x3400)
        l.handlers[self.start] = None, table
        l.put(table, bytes([16]) + struct.pack('<ii', tries - BASE, places - BASE))
        at, raw = 0, small(len(self.states))
        for n, s in self.states:
            raw += small(n - at) + small(s + 1)
            at = n
        l.put(places, raw)
        raw = small(2)
        for (low, high), row in zip(((0, 0), (1, 1)), rows):
            raw += small(low) + small(2 if low == 0 else high) + small(3) + struct.pack('<i', row - BASE)
        l.put(tries, raw)
        l.put(rows[0], small(1) + bytes([0x14 | 3]) + small(8) + self.kind + small(0x40) + struct.pack('<i', self.outer - BASE) + small(0x30))
        l.put(rows[1], small(1) + bytes([0x24 | 3]) + small(8) + self.kind + small(0x48) + struct.pack('<i', self.inner - BASE) + small(0x20) + small(0x28))
        outer, inner = self.check(l)
        self.assertEqual((outer.back, inner.back), ([self.start + 0x30], [self.start + 0x20, self.start + 0x28]))

    def test_older_tables(self):
        l = Library(True)
        table, places, tries, rows = BASE + 0x3000, BASE + 0x3100, BASE + 0x3200, (BASE + 0x3300, BASE + 0x3400)
        l.handlers[self.start] = None, table
        l.put(table, struct.pack('<7I', 0x19930522, 3, 0, 2, tries - BASE, len(self.states), places - BASE))
        l.put(places, b''.join(struct.pack('<Ii', self.start + n - BASE, s) for n, s in self.states))
        l.put(tries, struct.pack('<iiiiI', 0, 2, 3, 1, rows[0] - BASE) + struct.pack('<iiiiI', 1, 1, 3, 1, rows[1] - BASE))
        l.put(rows[0], struct.pack('<IIiII', 8, 0x4000, 0x40, self.outer - BASE, 0x38))
        l.put(rows[1], struct.pack('<IIiII', 8, 0x4000, 0x48, self.inner - BASE, 0x38))
        self.check(l)

    def test_tables_in_parts_are_refused(self):
        l = Library(True)
        l.handlers[self.start] = None, BASE + 0x3000
        l.put(BASE + 0x3000, b'\x02' + bytes(16))
        with self.assertRaises(Unknown):
            guards.of(l, Runner(), self.start)


class Linux(unittest.TestCase):
    """Two functions; the second has two calls whose exceptions arrive at different places and meet at one handler."""
    head, frame, table, first, start = 0x8000, 0x8100, 0x9000, 0x1000, 0x1100
    begin, final = 0x5000, 0x5100

    def library(self, typed=True):
        l = Library()
        kind = b'\1zPLR\0' + leb(1) + b'\x78' + leb(16) + leb(11) + b'\x1b' + struct.pack('<i', 0x100) + b'\x1b\x1b'
        at = l.put(self.frame, struct.pack('<II', len(kind) + 4, 0) + kind)
        rows = []
        for start, notes in ((self.first, 0), (self.start, self.table)):
            rows.append((start, at))
            body = struct.pack('<I', at + 4 - self.frame) + struct.pack('<iI', start - (at + 8), 0x80) + leb(4)
            body += struct.pack('<i', notes - (at + 4 + len(body)) if notes else 0)
            at = l.put(at, struct.pack('<I', len(body)) + body)
        l.put(self.head, b'\1\x1b\3\x3b' + struct.pack('<iI', self.frame - self.head - 4, len(rows)) + b''.join(struct.pack('<ii', a - self.head, f - self.head) for a, f in rows))
        l.frames = guards.Frames(l, self.head)
        calls = b''.join(leb(x) for row in ((0, 8, 0, 0), (8, 5, 0x40, 1), (0x10, 5, 0x50, 1), (0x18, 5, 0x60, 0)) for x in row)
        actions = b'\1\0' + bytes(2)
        tail = b'\1' + leb(len(calls)) + calls + actions + struct.pack('<i', 0x40 if typed else 0)
        l.put(self.table, b'\xff\x9b' + leb(len(tail)) + tail)
        return l

    code = [(0x1140, 2, 'jmp', '0x1152'), (0x1150, 2, 'mov', 'ecx, edx'), (0x1152, 3, 'cmp', 'edx, 1'), (0x1155, 2, 'jne', '0x1170'), (0x1157, 3, 'mov', 'rdi, rax'),
            (0x115a, 5, 'call', '0x5000'), (0x115f, 1, 'ret', ''), (0x1170, 5, 'call', '0x5200')]

    def test_where_functions_end(self):
        l = self.library()
        self.assertEqual(l.frames.around(self.first + 5), (self.first, self.first + 0x80, None))
        self.assertEqual(l.frames.around(self.start), (self.start, self.start + 0x80, self.table))
        self.assertIsNone(l.frames.around(self.first + 0x90))

    def test_landing_places_that_meet_are_one_try_block(self):
        g = guards.of(self.library(), Runner(names={self.begin: guards.CATCH}), self.start)
        g.arrive(self.code, {c[0]: i for i, c in enumerate(self.code)})
        t, = g.tries
        self.assertEqual(t.entries, [0x1140, 0x1150])
        self.assertEqual(g.decided, {0x1155: 0x1157})
        self.assertEqual([g.chain(self.start + n) for n in (0, 8, 0x10, 0x18, 0x30)], [(), (t,), (t,), (), None])

    def test_code_that_must_not_raise_is_no_try_block(self):
        self.assertIsNone(guards.of(self.library(typed=False), Runner(names={self.begin: guards.CATCH}), self.start))

    def test_an_unknown_call_on_the_way_is_refused(self):
        g = guards.of(self.library(), Runner(), self.start)
        with self.assertRaises(Unknown):
            g.arrive(self.code, {c[0]: i for i, c in enumerate(self.code)})


class Regions(unittest.TestCase):
    def blocks(self, ways):
        rows = {n: Block(n) for n in ways}
        for n, to in ways.items():
            rows[n].next = [rows[k] for k in to]
        return rows

    def test_a_try_block_has_one_way_in(self):
        b = self.blocks({1: [2, 3], 2: [4], 3: [4], 4: [5], 5: [], 9: [5]})
        t = guards.Try([9])
        t.entries_at = [b[9]]
        d, body = guards.region(t, {b[2], b[3]}, b[1], list(b.values()), {}, [])
        self.assertEqual((d, body), (b[1], {b[1], b[2], b[3]}))

    def test_a_loop_stays_inside(self):
        b = self.blocks({1: [2], 2: [3, 4], 3: [2], 4: [], 9: [4]})
        t = guards.Try([9])
        t.entries_at = [b[9]]
        d, body = guards.region(t, {b[2]}, b[1], list(b.values()), {}, [])
        self.assertEqual((d, body), (b[2], {b[2], b[3]}))

    def test_code_known_to_be_outside_is_refused(self):
        b = self.blocks({1: [2, 3], 2: [4], 3: [4], 4: [], 9: [4]})
        t = guards.Try([9])
        t.entries_at = [b[9]]
        with self.assertRaises(Unknown):
            guards.region(t, {b[2], b[3]}, b[1], list(b.values()), {b[1]: ()}, [])


class Presence(unittest.TestCase):
    """Values are only used where they are there on every way."""
    def body(self, value):
        """1 leads to 2 and 3, both to 4; the value belongs to 2 and is used in 4."""
        b = {n: Block(n) for n in (1, 2, 3, 4)}
        b[1].term, b[2].term, b[3].term = ('if', const(1, 1), b[2], b[3]), ('jump', b[4]), ('jump', b[4])
        for n, q in b.items():
            q.index = n
        b[4].term = ('return', value)
        value.block = b[2]
        m = object.__new__(il.Writer)
        m.blocks, m.need, m.phis, m.home = list(b.values()), {id(value): value}, {}, {}
        m.x = type('Lifted', (), {'targets': staticmethod(lambda n: [q for q in n.term if isinstance(q, Block)])})
        return m, b

    def test_what_can_be_worked_out_again_is(self):
        v = binary('mul', E('param', 0, 32), E('param', 1, 32))
        m, b = self.body(v)
        keep = {2: [v]}
        m.present(keep)
        self.assertEqual(keep, {2: []})

    def test_it_is_shared_where_it_is_always_there(self):
        v = binary('mul', E('param', 0, 32), E('param', 1, 32))
        m, b = self.body(v)
        v.block = b[1]
        keep = {1: [v]}
        m.present(keep)
        self.assertEqual(keep, {1: [v]})

    def test_the_result_of_a_call_is_not_made_up(self):
        v = E('call', (0, None, (), (), False), 32)
        m, b = self.body(v)
        b[2].stmts.append(v)
        m.home[id(v)] = 0
        with self.assertRaises(Unknown):
            m.present({})


class Generic(unittest.TestCase):
    """Generic methods whose code was made for one set of types at a time."""
    def recovery(self, *versions, sizes=(4, 12, 16)):
        """versions: (body or None, solid, numbers in it)."""
        r = object.__new__(il.Recovery)
        rows = [(0x1000 * i, (f'type {i}',), ()) for i, _ in enumerate(versions)]
        r.p = type('Program', (), {'code_of': {}, 'shared': {7: rows}})
        r.s = type('Shapes', (), {'struct': staticmethod(lambda t: True), 'measure': staticmethod(lambda t: (sizes[int(t[-1])], 4))})

        def version(asm, k, i):
            body, solid, numbers = versions[i]
            r.last = type('Lifted', (), {'solid': solid, 'numbers': set(numbers)})
            if body is None:
                raise Unknown('unclear')
            return body
        r.version = version
        return r

    def body(self, r):
        return r.body(type('Assembly', (), {})(), 7)

    def test_code_for_all_types_is_taken_as_it_is(self):
        self.assertEqual(self.body(self.recovery(('a', (), ()), ('b', {1}, ()))), 'a')

    def test_two_types_that_agree(self):
        self.assertEqual(self.body(self.recovery(('a', {1}, {4}), (None, {2}, ()), ('a', {3}, {4}))), 'a')

    def test_types_that_differ_are_refused(self):
        with self.assertRaisesRegex(Unknown, 'type to type'):
            self.body(self.recovery(('a', {1}, ()), ('b', {2}, ())))

    def test_one_type_alone_must_not_show_its_size(self):
        self.assertEqual(self.body(self.recovery(('a', {1}, {3, 8}))), 'a')
        with self.assertRaisesRegex(Unknown, 'type to type'):
            self.body(self.recovery(('a', {1}, {3, 4})))

    def test_the_first_reason_is_given(self):
        with self.assertRaisesRegex(Unknown, 'unclear'):
            self.body(self.recovery((None, {1}, ()), (None, {2}, ())))


if __name__ == '__main__':
    unittest.main()
