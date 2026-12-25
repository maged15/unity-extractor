"""Il2Cpp checks that need no game: exception tables made up byte by byte, and which code a try block covers."""
import collections, struct, sys, unittest
from types import SimpleNamespace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'il2cpp'))
import attributes  # noqa: E402
import guards  # noqa: E402
import il  # noqa: E402
import lift  # noqa: E402
import metadata  # noqa: E402
import native  # noqa: E402
import program  # noqa: E402
import x64  # noqa: E402
import machine as mc  # noqa: E402
from machine import E, Block, binary, const, zx  # noqa: E402
from program import prim  # noqa: E402
from shapes import BYTES, Shapes, Type, Unknown  # noqa: E402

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
        g = guards.of(l, Runner({self.start: [], **dict(parts)}), self.start)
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


class Copies(unittest.TestCase):
    """Code that depends on the way to it is taken once for each way: how Microsoft's compiler leaves a finally block."""
    def lifter(self, ways):
        rows = {n: Block(n) for n in ways}
        for n, to in ways.items():
            rows[n].next = [rows[k] for k in to]
        x = object.__new__(x64.X64)
        x.trys, x.quiet = [], set()
        x.arrange(rows[1])
        return x, rows

    def ways(self, first, end):
        """The places passed on every way from a block to one place."""
        out, todo = set(), [(first, (first.at,))]
        while todo:
            b, path = todo.pop()
            if b.at == end:
                out.add(path)
            todo += [(n, (*path, n.at)) for n in b.next]
        return out

    def test_every_way_gets_its_own_copy(self):
        x, b = self.lifter({1: [2, 3], 2: [4], 3: [4], 4: [5, 6], 5: [7], 6: [7], 7: []})
        before = self.ways(b[1], 7)
        self.assertTrue(x.separate(b[4], [[b[2]], [b[3]]], b[5]))
        self.assertIsNot(b[2].next[0], b[3].next[0])
        self.assertEqual({q.at for q in (b[2].next[0], b[3].next[0])}, {4})
        self.assertIsNot(b[2].next[0].next[0], b[3].next[0].next[0])
        self.assertIs(b[2].next[0].next[1], b[3].next[0].next[1])                # not needed twice
        self.assertEqual(self.ways(b[1], 7), before)

    def test_a_try_block_inside_is_copied_as_a_whole(self):
        x, b = self.lifter({1: [2, 3], 2: [4], 3: [4], 4: [5], 5: [6, 7], 6: [8], 7: [8], 8: []})
        t = guards.Try([7])
        t.begin, t.hand, t.first, t.body, b[5].kind = b[5], b[7], b[6], {b[6]}, ('try', t)
        x.trys = [t]
        self.assertTrue(x.separate(b[4], [[b[2]], [b[3]]], b[8]))
        other = next(u for u in x.trys if u is not t)
        self.assertIsNot(other.begin, t.begin)
        self.assertEqual((other.begin.kind, other.begin.next), (('try', other), [other.first, other.hand]))
        self.assertTrue(other.first in other.body and not other.body & t.body)
        self.assertIs(b[3].next[0].next[0], other.begin)

    def test_the_try_block_around_it_covers_the_copies(self):
        x, b = self.lifter({1: [2, 8], 2: [3, 4], 3: [5], 4: [5], 5: [6], 6: [7], 7: [], 8: [7]})
        t = guards.Try([8])
        t.begin, t.hand, t.first, t.body, b[1].kind = b[1], b[8], b[2], {b[2], b[3], b[4], b[5], b[6]}, ('try', t)
        x.trys = [t]
        self.assertTrue(x.separate(b[5], [[b[3]], [b[4]]], b[6]))
        self.assertEqual(sorted(q.at for q in t.body), [2, 3, 4, 5, 5, 6, 6])

    def test_code_inside_the_try_block_that_would_be_copied_is_refused(self):
        x, b = self.lifter({1: [2], 2: [3, 9], 3: [4, 5], 4: [6], 5: [6], 6: [7], 7: [2, 8], 8: [], 9: [8]})
        t = guards.Try([9])
        t.begin, t.hand, t.first, t.body, b[2].kind = b[2], b[9], b[3], {b[3], b[4], b[5], b[6]}, ('try', t)
        x.trys = [t]
        self.assertFalse(x.separate(b[6], [[b[4]], [b[5]]], b[2]))


class Borders(unittest.TestCase):
    """Extern methods: what the runtime is asked for, and in which form the answer comes."""
    ASK = 0x5000

    def border(self, code, windows=False, size=8, types=()):
        l = Library(windows)
        l.put(BASE, 'lib'.encode('utf-16-le') if windows else b'lib')
        l.put(BASE + 0x20, b'Function')
        runner = SimpleNamespace(code=lambda a: self.lines(code), thunk=lambda a: a, natives=({self.ASK}, {}), role={})
        kinds = [SimpleNamespace(byref=False, kind='prim', name=n, attrs=a, of=None, index=-1) for n, a in types]
        method = SimpleNamespace(parameterCount=len(types), parameterStart=0, returns=len(types), flags=0x2010)
        kinds.append(SimpleNamespace(byref=False, kind='prim', name='bool', attrs=0, of=None, index=-1))
        meta = SimpleNamespace(methods=[method], params=[SimpleNamespace(type=j) for j in range(len(types))])
        program = SimpleNamespace(m=meta, l=l, w=8, code_of={0: 0}, type=lambda j: kinds[j], code=None, takes=lambda k: kinds[:-1])
        shapes = SimpleNamespace(simple=lambda t: t.name if t.name in ('int', 'long', 'bool') else None, struct=lambda t: False)
        return native.Border(SimpleNamespace(p=program, s=shapes, r=runner))

    def lines(self, text):
        rows = []
        for k, line in enumerate(text.strip().splitlines()):
            op, _, args = line.strip().partition(' ')
            at = 0x1000 + 8 * k
            rows.append((at, 8, op, args.replace('LIB', f'[rip + {BASE - at - 8:#x}]').replace('NAME', f'[rip + {BASE + 0x20 - at - 8:#x}]')))
        return rows

    LINUX = """push rbx
        sub rsp, 0x30
        mov rax, qword ptr [rip + 0x100]
        test rax, rax
        jne 0x2000
        lea rax, LIB
        mov qword ptr [rsp], rax
        mov qword ptr [rsp + 8], 3
        lea rax, NAME
        mov qword ptr [rsp + 0x10], rax
        mov qword ptr [rsp + 0x18], 8
        movabs rax, 0x200000001
        mov qword ptr [rsp + 0x20], rax
        mov dword ptr [rsp + 0x28], SIZE
        mov byte ptr [rsp + 0x2c], 0
        mov rax, rsp
        mov rdi, rax
        call 0x5000
        call rax
        """
    WINDOWS = """mov r11, rsp
        push rdi
        sub rsp, 0x60
        mov r10, qword ptr [rip + 0x100]
        test r10, r10
        jne 0x2000
        mov qword ptr [r11 - 0x30], 3
        lea rax, LIB
        mov qword ptr [r11 - 0x38], rax
        lea rcx, [r11 - 0x38]
        mov qword ptr [r11 - 0x20], 8
        lea rax, NAME
        mov qword ptr [r11 - 0x28], rax
        mov dword ptr [rsp + 0x50], 1
        mov dword ptr [rsp + 0x54], 2
        mov dword ptr [rsp + 0x58], SIZE
        mov byte ptr [rsp + 0x5c], r10b
        call 0x5000
        call rax
        """

    def test_both_compilers_tell_the_same(self):
        for code, windows in (self.LINUX, False), (self.WINDOWS, True):
            got = self.border(code.replace('SIZE', '8'), windows).asked(0)
            self.assertEqual((got.library, got.name, got.form, got.chars, got.size, got.exact), ('lib', 'Function', 1, 2, 8, False))

    def test_a_value_that_is_not_known_is_not_made_up(self):
        self.assertIsNone(self.border(self.LINUX.replace('movabs rax, 0x200000001', 'mov rax, qword ptr [rbx]').replace('SIZE', '8')).asked(0))

    def test_the_size_of_a_yes_or_no(self):
        for tail, n in (('test al, al\nsetne al', 1), ('mov ebx, eax\ncall 0x6000\ntest ebx, ebx', 4), ('mov ebx, eax\ncall 0x6000\ncmp bl, 0', 1), ('mov eax, ecx\ntest eax, eax', None)):
            self.assertEqual(self.border('').result(self.lines('call rax\n' + tail)), n, tail)

    def test_a_declaration(self):
        code = self.LINUX.replace('SIZE', '0xc') + 'test al, al\nsetne al'
        got, flags, specs = self.border(code, types=[('long', 0), ('bool', 0x2000)]).extern(0)
        self.assertEqual((got.name, flags, specs), ('Function', 0x200, {0: b'\x03', 2: b'\x03'}))

    def test_arguments_of_another_size_are_refused(self):
        with self.assertRaisesRegex(Unknown, 'another size'):
            self.border(self.LINUX.replace('SIZE', '0x10') + 'test al, al', types=[('long', 0), ('int', 0)]).extern(0)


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


def lines(text, at=0x1000):
    """Instructions as the disassembler gives them, eight bytes each."""
    rows = []
    for k, line in enumerate(text.strip().splitlines()):
        op, _, args = line.strip().partition(' ')
        rows.append((at + 8 * k, 8, op, args))
    return rows


class Beginnings(unittest.TestCase):
    """Where a try block begins that starts with setting up its own bookkeeping."""
    def starts(self, text, states=((0x1000, 0), (0x1040, -1))):
        g = object.__new__(guards.Microsoft)
        g.tries, g.parts, g.starts = [guards.Try([0], 0, 0)], {}, []
        g.at, g.states = [a for a, _ in states], [s for _, s in states]
        g.later(lines(text))
        return g.starts

    def test_constants_on_the_stack_come_before_it(self):
        self.assertEqual(self.starts('mov dword ptr [rsp + 0x48], 0\nmov qword ptr [rsp + 0x20], 0xfffffffffffffffe\nmov rbx, qword ptr [rdi + 0x10]'), [0x1010])

    def test_what_can_fail_does_not(self):
        self.assertEqual(self.starts('mov dword ptr [rdi + 0x48], 0\nret '), [0x1000])
        self.assertEqual(self.starts('mov dword ptr [rsp + 0x48], eax\nret '), [0x1000])

    def test_a_loop_back_to_it_keeps_it_inside(self):
        self.assertEqual(self.starts('mov dword ptr [rsp + 0x48], 0\ncall 0x5000\njmp 0x1000'), [0x1000])


class Helpers(unittest.TestCase):
    """Functions of the runtime that are known by what they do."""
    UNBOX = '''push rbx
        mov eax, dword ptr [rdx + 0xf8]
        mov r9, r8
        sub eax, 0x10
        mov r8d, eax
        lea rbx, [rax + r9]
        test rcx, rcx
        jne 0x1068
        mov rcx, r9
        call 0x7000
        mov byte ptr [rbx], 0
        pop rbx
        ret 
        lea rdx, [rcx + 0x10]
        mov rcx, r9
        call 0x7100
        mov byte ptr [rbx], 1
        ret '''
    BOX = '''movsxd rdi, dword ptr [rbx + 0xf8]
        call 0x6000
        lea r8, [rdi - 0x10]
        ret '''

    def runtime(self, box):
        r = object.__new__(lift.Runtime)
        rows = lines(box, 0x9000)
        r.p = SimpleNamespace(l=SimpleNamespace(arch='x64', windows=True, bytes=lambda a, n: a))
        r.role, r.thunk, r.dis = {0x9000: 'box'}, lambda a: a, lambda data, a: rows
        return r

    def test_where_a_class_keeps_its_size(self):
        self.assertEqual(self.runtime(self.BOX).size_at, 0xf8)
        self.assertIsNone(self.runtime(self.BOX.replace('- 0x10', '- 8')).size_at)

    def test_unboxing_to_a_nullable_value(self):
        code = {c[0]: c for c in lines(self.UNBOX)}
        self.assertTrue(self.runtime(self.BOX).unboxes(code, set(code)))
        for old, new in (('[rbx], 1', '[rbx], 0'), ('[rdx + 0xf8]', '[rdx + 0xf0]'), ('test rcx, rcx', 'test rdx, rdx'), ('[rbx], 1', '[rcx], 1')):
            code = {c[0]: c for c in lines(self.UNBOX.replace(old, new))}
            self.assertFalse(self.runtime(self.BOX).unboxes(code, set(code)), new)

    def test_the_copy_of_the_c_library(self):
        text = 'mov rax, rcx\nlea r10, [rip - 0x1008]\ncmp r8, 0xf\nja 0x2000'
        r = self.runtime(self.BOX)
        self.assertTrue(r.copies(0x1000, {c[0]: c for c in lines(text)}))
        self.assertFalse(r.copies(0x1000, {c[0]: c for c in lines(text.replace('0xf', '0x1f'))}))


class Layout(unittest.TestCase):
    """Where the fields of generic classes lie: the compilers do not agree about the room a parent leaves."""
    def offsets(self, windows):
        parent, child = Type('def', 'Parent', 0), Type('inst', 'Child', 1, (Type('prim', 'int'),))
        types = [SimpleNamespace(fieldStart=0, fieldCount=2, container=-1), SimpleNamespace(fieldStart=2, fieldCount=2, container=0)]
        kinds = [SimpleNamespace(attrs=0, size=n) for n in (8, 1, 1, 4)]
        x = object.__new__(Shapes)
        x.w = 8
        x.m = SimpleNamespace(types=types, fields=[SimpleNamespace(type=k) for k in range(4)])
        x.p = SimpleNamespace(type=lambda k: kinds[k], offsets=lambda i: {0: 0x10, 1: 0x18}, l=SimpleNamespace(windows=windows))
        x.put, x.parent, x.measure = lambda t, args: t, lambda t: parent if t is child else None, lambda t: (t.size, t.size)
        return [o for o, _, _ in x.fields(child)]

    def test_microsoft_starts_behind_the_whole_parent(self):
        self.assertEqual(self.offsets(True), [0x10, 0x18, 0x20, 0x24])

    def test_others_fill_the_room_it_leaves(self):
        self.assertEqual(self.offsets(False), [0x10, 0x18, 0x19, 0x1c])


class Folded(unittest.TestCase):
    """Constructors that the compiler wrote into the method that calls them."""
    NAME, TEXT = ((5, 'Thing'),), Type('prim', 'string')

    def lifter(self, between=(), field=None):
        """Thing(Other o) { name = o.name; } and a method that does the same to a new Thing."""
        me, other = E('param', 0, 64, False, Type('def', 'Thing', 0)), E('param', 1, 64, False, Type('def', 'Other', 1))
        read = E('load', ('obj', other, None, ((7, 'Other'),)), 64, False, self.TEXT)
        write = E('store', ('obj', me, None, self.NAME, read), 0, False, self.TEXT)
        new, given = E('new', (), 64, False, me.t), E('param', 3, 64, False, other.t)
        mine = E('load', ('obj', given, None, ((field or 7, 'Other'),)), 64, False, self.TEXT)
        put = E('store', ('obj', new, None, self.NAME, mine), 0, False, self.TEXT)
        b = Block(0)
        b.index, b.term, b.stmts = 0, ('return', None), [new, mine, *between, put]
        for i, q in enumerate(b.stmts):
            q.block, q.seq = b, i
        x = object.__new__(x64.X64)
        x.contents, x.blocks = lambda k: [write], [b]
        x.r = SimpleNamespace(flow={9: {id(read): 0, id(write): 1}}, looked={9: {0, 1}})
        x.m = SimpleNamespace(methods={9: SimpleNamespace(parameterCount=1)})
        x.s = SimpleNamespace(struct=lambda t: False)
        x.types = [me.t]
        return x.matched(new, 9), given, put

    def test_it_is_found_by_what_it_does(self):
        got, given, put = self.lifter()
        self.assertIs(got[0][0], given)
        self.assertEqual(got[1], [put])

    def test_something_else_in_between(self):
        self.assertIsNone(self.lifter([E('call', (4, None, (), (), False), 64)])[0])

    def test_another_field(self):
        self.assertIsNone(self.lifter(field=8)[0])


class Bits(unittest.TestCase):
    """Single bits that are set, cleared or turned over."""
    def changed(self, op, value, bit):
        x = object.__new__(x64.X64)
        x.value = lambda a, n=0: const(value, 32) if a == 'eax' else const(bit, 8)
        x.reg, x.flag, out = lambda r: const(bit, 32), lambda *a: None, []
        x.assign = lambda d, v: out.append(v)
        x.bit_changed(op, 'eax', 'ecx')
        return out[0].a

    def test_all_three(self):
        self.assertEqual([self.changed(op, 0b1010, 1) for op in ('or', 'and', 'xor')], [0b1010, 0b1000, 0b1000])
        self.assertEqual([self.changed(op, 0b1010, 34) for op in ('or', 'and', 'xor')], [0b1110, 0b1010, 0b1110])

    def test_a_bit_of_memory_is_refused(self):
        x = object.__new__(x64.X64)
        x.value = lambda a, n=0: const(0, 32)
        with self.assertRaises(Unknown):
            x.bit_changed('or', 'dword ptr [rax]', 'ecx')


class Constants(unittest.TestCase):
    """Strings among the constants: older versions note their length in characters."""
    TEXTS = 'year', '\u5e74', '\ub144\ub3c4', '\U0001f600!', 'end'

    def read(self, length, version=27):
        data, rows = b'', []
        for text in self.TEXTS:
            rows.append(SimpleNamespace(type=0, data=len(data)))
            data += struct.pack('<i', length(text)) + text.encode()
        rows.append(SimpleNamespace(type=1, data=len(data)))
        x = object.__new__(program.Program)
        x.m = SimpleNamespace(version=version, data=data + bytes(4), at={'defaultValueData': (0, len(data) + 4)}, field_defaults=dict(enumerate(rows)), param_defaults={})
        x.type = lambda i: SimpleNamespace(kind='prim', name=('string', 'int')[i])
        return tuple(x.default(v)[1].decode('utf-16-le') for v in rows[:-1])

    def test_length_in_characters(self):
        self.assertEqual(self.read(lambda t: len(t.encode('utf-16-le')) // 2), self.TEXTS)

    def test_length_in_bytes(self):
        self.assertEqual(self.read(lambda t: len(t.encode())), self.TEXTS)


class Attributes(unittest.TestCase):
    """Attribute values that a build keeps as code."""
    KINDS = {'float': Type('prim', 'float'), 'int': Type('prim', 'int'), 'string': Type('prim', 'string'), 'bool': Type('prim', 'bool'), 'type': Type('def', 'System.Type', 5), 'list': Type('array', of=Type('prim', 'string'))}

    def values(self):
        x = object.__new__(attributes.Values)
        x.p = SimpleNamespace(enum_type=lambda i: Type('prim', 'int') if i == 9 else None, find={'System.Type': 5})
        x.m = SimpleNamespace(methods=[], string=lambda n: n)
        return x

    def value(self, v, kind, lists=None):
        return self.values().value(v, kind, lists or {})[1]

    def test_numbers(self):
        self.assertEqual(self.value(const(0x40a00000, 32), self.KINDS['float']), 5.0)
        self.assertEqual(self.value(const(0xffffffff, 32), self.KINDS['int']), -1)
        self.assertEqual(self.value(const(0xffffffff, 32), Type('def', 'Kind', 9)), -1)
        self.assertIs(self.value(const(1, 8), self.KINDS['bool']), True)
        with self.assertRaises(Unknown):
            self.value(E('param', 3, 32), self.KINDS['int'])

    def test_types_and_texts(self):
        t = Type('def', 'Thing', 1)
        self.assertIs(self.value(E('helper', (0x1000, (E('usage', ('type', t), 64),)), 64), self.KINDS['type']), t)
        self.assertEqual(self.value(E('text', 'Label', 64), self.KINDS['string']), 'Label')
        self.assertIsNone(self.value(const(0), self.KINDS['string']))
        with self.assertRaises(Unknown):
            self.value(E('helper', (0x1000, (const(0),)), 64), self.KINDS['type'])

    def test_lists(self):
        e = E('newarr', (const(3, 32),), 64)
        rows = {id(e): [(const(0, 32), E('text', 'a', 64)), (const(2, 32), E('text', 'c', 64))]}
        self.assertEqual([v for _, v in self.value(e, self.KINDS['list'], rows)], ['a', None, 'c'])

    def test_which_way_a_version_keeps_them(self):
        x = object.__new__(metadata.Metadata)
        x.data = bytes(400)
        for version, way in (27, 'attrtypes'), (29, 'attrdata'):
            x.version = version
            for has in metadata.LAYOUTS:
                self.assertEqual(x.fits(has) == 'attributes are kept another way in this version', way not in has)


class Names(unittest.TestCase):
    """Which of the methods with the same code a call can have meant."""
    def lifter(self, sees={0, 1}, friends=()):
        d = lambda declaring, flags, name: SimpleNamespace(declaring=declaring, flags=flags, name=name)
        images = [SimpleNamespace(i=i, assembly=i, name=f'{i}.dll') for i in range(3)]
        x = object.__new__(x64.X64)
        methods = {0: d(0, 6, 'Caller'), 1: d(1, 6, 'Open'), 2: d(1, 3, 'Internal'), 3: d(2, 6, 'InInternalType'), 4: d(3, 6, 'Unreferenced'), 5: d(1, 6, 'I.Through'), 6: d(0, 1, 'Own')}
        x.m = SimpleNamespace(methods=methods, types=[SimpleNamespace(flags=v) for v in (1, 1, 0, 1)], image_of={0: images[0], 1: images[1], 2: images[1], 3: images[2]}, string=str)
        x.p = SimpleNamespace(outer={}, sees=lambda i: sees, friends=lambda image: set(friends))
        x.d, x.me, x.s = methods[0], Type('def', 'Caller', 0), SimpleNamespace(parent=lambda t: None)
        return x

    def test_only_what_the_source_could_name(self):
        x = self.lifter()
        self.assertEqual([x.nameless(k) for k in range(1, 7)], [False, True, True, True, True, False])

    def test_a_friend_sees_internal_names(self):
        x = self.lifter(friends={'0'})
        self.assertEqual([x.nameless(k) for k in (2, 3)], [False, False])

    def test_places_that_hold_nothing(self):
        x = self.lifter()
        regs = {('r', 'rcx'): const(0), ('r', 'rdx'): E('undef', (), 64)}
        x.read = regs.__getitem__
        x.signature = lambda k: (None, [prim_bool] * k, None)
        x.conv = SimpleNamespace(arguments=lambda ts, back: ([[(0, 8, ('r', r))] for r in ('rcx', 'rdx')[:len(ts)]], None))
        self.assertEqual((x.unset(0), x.unset(1)), (0, 1))     # nothing passed: the description is there; one argument: it is not

    def test_a_description_for_each_way(self):
        x = self.lifter()
        uses = [E('usage', ('method', (k, None)), 64) for k in (1, 2)]
        self.assertEqual(x.described(E('phi', {'args': [(None, u) for u in uses]}, 64)), {1, 2})


class Returned(unittest.TestCase):
    """A struct that a getter copies out of its object field by field."""
    def test_it_is_one_value(self):
        pair = Type('def', 'Pair', 0, value=True)
        stores = [E('store', ('local', 0, pair, ((n, pair),), E('param', 0, 64)), 0) for n in (1, 2)]
        out = E('load', ('local', 0, pair, ()), 64, False, pair)
        b = SimpleNamespace(stmts=stores, term=('return', out))
        got = il.Recovery.result(SimpleNamespace(blocks=[b]))
        self.assertEqual((got.op, [p for p, _ in got.a[1]]), ('make', [((1, pair),), ((2, pair),)]))
        b.stmts = [stores[0], stores[0]]                                                     # written twice: not a plain copy
        self.assertIsNone(il.Recovery.result(SimpleNamespace(blocks=[b])))


class Checked(unittest.TestCase):
    """What an object is known to be after a check of its class."""
    def setUp(self):
        self.object, self.base, self.more = program.prim('object'), Type('def', 'Base', 0), Type('def', 'More', 1)
        self.x = x = object.__new__(x64.X64)
        x.equal = lambda a, b: a is b
        x.s = SimpleNamespace(derives=lambda t, u: (t.name, u.name) == ('More', 'Base'))
        x.m = SimpleNamespace(types=[SimpleNamespace(flags=0), SimpleNamespace(flags=0)])
        self.value = E('held', (), 64, False, self.base)

    def flag(self, *ways):
        """A flag that each way sets: (number, whether the check was passed on it)."""
        phi = E('phi', {'at': (3, 'rax'), 'args': [(known, const(n, 64)) for n, known in ways]}, 64)
        phi.block = SimpleNamespace(waiting={})
        self.x.facts = lambda q: [(self.value, self.more)] if q else []
        return self.x.flagged(E('cmp', ('ne', E('tr', (phi,), 8), const(0, 8)), 1), self.value)

    def test_a_flag_tells_the_class(self):
        self.assertEqual(self.flag((1, True), (0, False)), self.more)

    def test_a_flag_set_without_the_check_tells_nothing(self):
        self.assertIsNone(self.flag((1, True), (1, False)))

    def test_registers_filled_before_a_check(self):
        b, made = Block(0), E('as', (self.value,), 64, False, self.more)
        b.up, b.casts, self.x.b = b, [(self.value, made)], b
        self.assertIs(self.x.narrowed(self.value), made)
        b.casts = [(self.value, E('as', (self.value,), 64, False, self.object))]      # says less than is known
        self.assertIs(self.x.narrowed(self.value), self.value)


prim_bool = program.prim('bool')


class SmallNumbers(unittest.TestCase):
    """One operand times al, and a place on the stack that holds something wider than the struct that had it."""
    def test_a_byte_times_a_byte_is_in_ax(self):
        for op, first, expected in (('do_mul', 200, 200 * 3), ('do_imul', 0xfe, (-2 * 3) & 0xffff)):
            x = object.__new__(x64.X64)
            x.b, x.seq = Block(0), 0
            x.b.defs = {'rax': const(0x550000 | first, 64), 'rcx': const(3, 64), 'rdx': const(7, 64), 'flags': None}
            put = {}
            x.put = put.__setitem__
            getattr(x, op)('cl')
            self.assertEqual({r: v.a for r, v in put.items()}, {'ax': expected})

    def lifter(self):
        x = object.__new__(lift.Lifter)
        byte = prim('byte')
        x.s = SimpleNamespace(measure=lambda t: (8, 4), leaves=lambda t: [(0, 1, (('f', t),), byte), (4, 4, (('hid', t),), prim('int'))])
        x.out, x.left = [], []
        x.emit, x.join_stores, x.typed = x.out.append, lambda: None, lambda v, t: v
        x.leave_home = x.left.append
        return x

    def test_a_wider_number_is_another_use_of_the_place(self):
        x = self.lifter()
        x.home_store((16, None, 0), 16, const(5002, 32), 4)
        self.assertEqual(x.left, [16])

    def test_what_fits_the_field_is_written_to_it(self):
        x = self.lifter()
        x.home_store((16, None, 0), 16, zx(E('load', ('obj', None, None, ()), 8), 32), 4)
        x.home_store((16, None, 0), 16, const(200, 32), 4)
        self.assertEqual((x.left, len(x.out)), ([], 2))

    def test_padding_that_a_copy_leaves_empty_is_no_other_use(self):
        x = self.lifter()
        x.home_store((16, None, 0), 16, E('cat', (zx(E('load', ('obj', None, None, ()), 8), 32), E('load', ('obj', None, None, ('hid',)), 32)), 64), 8)
        self.assertEqual((x.left, len(x.out)), ([], 2))

    def test_a_copy_may_carry_what_lay_behind_the_last_field(self):
        x = self.lifter()
        x.s.leaves = lambda t: [(0, 4, (('f', t),), prim('int'))]
        x.home_store((16, None, 0), 16, E('cat', (E('load', ('obj', None, None, ()), 32), E('load', ('obj', None, None, ('p',)), 32)), 64), 8)
        self.assertEqual((x.left, len(x.out)), ([], 1))

    def test_bytes_left_beside_a_field_that_was_set_are_no_other_use(self):
        x = self.lifter()
        old, new = E('load', ('obj', None, None, ()), 32), E('load', ('obj', None, None, ('b',)), 8)
        x.home_store((16, None, 0), 16, binary('or', binary('and', old, const(0xffffff00, 32)), zx(new, 32)), 4)
        self.assertEqual((x.left, len(x.out)), ([], 1))

    def test_bytes_put_together_beyond_the_field_are_another_use(self):
        x = self.lifter()
        parts = [zx(E('load', ('obj', None, None, (n,)), 8), 32) for n in 'fgh']
        x.home_store((16, None, 0), 16, binary('or', parts[0], binary('or', binary('shl', parts[1], const(8, 8)), binary('shl', parts[2], const(16, 8)))), 4)
        self.assertEqual(x.left, [16])

    def test_a_place_is_used_again_only_behind_the_point_where_it_was(self):
        """The blocks of another way may come later in the order, and there the struct still lives."""
        x = object.__new__(lift.Lifter)
        a, reused, other, after = (Block(n) for n in range(4))
        a.next, reused.next, other.next = [reused, other], [after], []
        x.step_no = 0
        for x.b, expected in ((a, False), (other, False), (after, True)):
            self.assertEqual(x.follows((reused, 2)), expected)
        x.b = reused
        self.assertFalse(x.follows((reused, 2)))
        x.step_no = 2
        self.assertTrue(x.follows((reused, 2)))


class Ending(unittest.TestCase):
    def method(self, last):
        x = object.__new__(lift.Lifter)
        head, body, out = (Block(n) for n in range(3))
        head.next, body.next = [body], [head, out]
        head.term, body.term, out.term = ('jump', body), last(head, out), ('return', None)
        x.blocks, x.reached = [head, body, out], {0, 1, 2}
        for n, b in enumerate(x.blocks):
            b.index = n
        return x

    def test_a_loop_that_lost_its_way_out_is_refused(self):
        with self.assertRaises(Unknown):
            self.method(lambda head, out: ('jump', head)).still_ends()

    def test_a_loop_with_its_way_out_is_fine(self):
        self.method(lambda head, out: ('if', const(1, 1), head, out)).still_ends()


class HiddenBesideOpen(unittest.TestCase):
    def test_open_fields_go_with_the_hidden_one_beside_them(self):
        """A value made for the hidden field alone would be written over the other fields of the struct."""
        w = object.__new__(il.Writer)
        w.reach = lambda f: f != 'hid'
        w.x = SimpleNamespace(build=lambda t, rows: rows, type_of_path=lambda t, p: None)
        rows = [((('g', 'S'), ('f', 'F')), 1), ((('g', 'S'), ('hid', 'F')), 2), ((('w', 'S'),), 3)]
        self.assertEqual(w.gathered(None, rows), [((('g', 'S'),), [((('f', 'F'),), 1), ((('hid', 'F'),), 2)]), ((('w', 'S'),), 3)])


class HandlersInHandlers(unittest.TestCase):
    """A catch block stands behind what C++ calls the handler; the try block around it covers code only reached from there."""
    def enclosed(self):
        code = {0: ('nop', ''), 10: ('call', '0x100'), 11: ('jmp', ''), 20: ('nop', ''), 30: ('call', '0x200'), 40: ('call', '0x300'), 50: ('ret', ''), 60: ('ret', '')}
        ways = {0: [10], 10: [50], 20: [30], 30: [40], 40: [], 50: [], 60: []}
        inner, outer = guards.Try([20]), guards.Try([60])
        chains = {10: (inner,), 30: (), 40: (outer,)}
        blocks = {at: Block(at) for at in ways}
        for at, b in blocks.items():
            b.code, b.end = [(c, 1, *code[c]) for c in sorted(code) if at <= c < at + 10], ('ret',) if not ways[at] else ('jump', ways[at][0])
            b.next = [blocks[k] for k in ways[at]]
        x = object.__new__(x64.X64)
        x.trys = []
        x.guard = SimpleNamespace(tries=[inner, outer], parts={0: None}, chain=lambda pc: chains.get(pc), begins=lambda c, a, i: a)
        x.r = SimpleNamespace(name=lambda a: {0x200: '__cxa_end_catch'}.get(a), what=lambda a: {0x300: 'raise'}.get(a))
        x.only_throws = lambda b: b.at == 40
        x.enclose(lambda: blocks, blocks, set(blocks), 0)
        return x, blocks, inner, outer

    def test_the_outer_one_is_built_around_the_rethrow(self):
        """The raise is a way out of its own, which the outer handler has to get; ending a catch raises nothing."""
        x, blocks, inner, outer = self.enclosed()
        self.assertEqual(x.trys, [inner, outer])
        self.assertIn(blocks[40], outer.body)


class CheckedBeforeTheTryBlock(unittest.TestCase):
    """The compiler checks a reference ahead of the try block and jumps into its handler when it is null."""
    def writer(self, effect=()):
        a, begin, first, hand = (Block(n) for n in range(4))
        a.term, begin.term, begin.kind, first.term, hand.term = ('jump', begin), ('try', first, hand), ('try', None), ('return', None), ('return', None)
        first.stmts = list(effect)
        w = object.__new__(il.Writer)
        w.blocks = [a, begin, first, hand]
        w.x = SimpleNamespace(targets=lambda q: lift.Lifter.targets(None, q))
        t = SimpleNamespace(body={first})
        a.within = (t,)
        return w, a, first

    def test_it_is_written_at_the_start_of_the_try_block(self):
        w, a, first = self.writer()
        self.assertIs(w.under(a), first)

    def test_without_try_blocks_it_stays(self):
        w, a, first = self.writer()
        a.within = ()
        self.assertIs(w.under(a), a)

    def test_it_stays_where_other_code_comes_first(self):
        w, a, first = self.writer()
        a.term = ('if', const(1, 1), w.blocks[1], w.blocks[3])
        self.assertIs(w.under(a), a)

    def test_it_is_refused_where_the_try_block_cannot_take_it(self):
        """The first block of the try block is a loop, which would check again each time round."""
        w, a, first = self.writer()
        w.blocks[3].term = ('jump', first)
        with self.assertRaises(Unknown):
            w.under(a)



class SameOrder(unittest.TestCase):
    """The same machine code gives the same result, wherever its blocks happen to lie in memory."""
    def test_a_set_of_blocks_is_walked_in_the_order_they_were_made(self):
        import guards, machine
        orders = set()
        for n in range(40):
            keep = [bytearray(33 + 7 * n * (i % 5)) for i in range(50)]             # moves what comes after it
            machine.Numbered.last = 0
            made = []
            for i in range(60):
                made.append((guards.Try([]), machine.Block(i))[1])
                keep.append([i] * (n % 7))
            orders.add(tuple(b.at for b in set(made[::-1])))
        self.assertEqual(len(orders), 1)


if __name__ == '__main__':
    unittest.main()


class Addresses(unittest.TestCase):
    """The address of a struct is also that of its first field: what is meant says the type that is wanted."""
    STRING = program.prim('string')
    INNER = Type('def', 'Inner', 1, value=True)
    OUTER = Type('def', 'Outer', 2, value=True)

    def lifter(self):
        rows = {1: [(0, 10, program.prim('int')), (8, 11, self.STRING)], 2: [(0, 20, self.INNER), (16, 21, program.prim('long'))]}

        class Fake(Shapes):
            def fields(self, t):
                return rows.get(t.index, [])

            def measure(self, t):
                return ({1: 16, 2: 24}.get(t.index) or BYTES.get(self.simple(t)) or 8), 8

        x = lift.Lifter.__new__(lift.Lifter)
        x.s = Fake(SimpleNamespace(enum_type=lambda i: None, w=8, m=None))
        x.p = SimpleNamespace(w=8)
        return x

    def test_the_first_field_is_not_the_struct(self):
        x = self.lifter()
        for v in (E('local', (0,), 64, False, self.OUTER.ref()), E('param', 0, 64, False, self.OUTER.ref())):
            got = x.pointed(v, program.prim('int').ref())
            self.assertEqual((got.op, [f for f, _ in got.a[3]]), ('addr', [20, 10]))
        got = x.pointed(E('unbox', (E('param', 0, 64), self.OUTER), 64), self.INNER.ref())
        self.assertEqual((got.op, [f for f, _ in got.a[3]]), ('addr', [20]))

    def test_the_wanted_type_is_taken_as_it_is(self):
        x = self.lifter()
        for t in (self.OUTER, self.STRING):
            v = E('local', (0,), 64, False, t.ref())
            self.assertIs(x.pointed(v, t.ref()), v)
        v = E('local', (0,), 64, False, self.STRING.ref())
        self.assertIs(x.pointed(v, program.prim('object').ref()), v)

    def test_no_field_of_the_type_is_refused(self):
        with self.assertRaises(Unknown):
            self.lifter().pointed(E('local', (0,), 64, False, self.OUTER.ref()), program.prim('float').ref())


class Raising(unittest.TestCase):
    """A way that ends in an error is left out only when an instruction of IL raises that error itself."""
    NAMES = {0x100: None, 0x200: 'System.NullReferenceException', 0x300: 'System.OverflowException', 0x400: None, 0x500: 'System.NullReferenceException'}
    ROLES = {0x400: 'raise'}

    def checks(self, *calls):
        x = x64.X64.__new__(x64.X64)
        x.r = SimpleNamespace(what=self.ROLES.get, thrower=lambda a: False, ends_here=lambda a: True, error=self.NAMES.get, fails=lambda a: None if a == 0x500 else self.NAMES.get(a))
        x.candidates = lambda a: []
        x.guard = True
        x.handed = lambda b, pc: False
        code = [(0x10 + 5 * i, 5, 'call', hex(a)) for i, a in enumerate(calls)]
        return x.checks(SimpleNamespace(end=('stop',), code=code, next=[]))

    def test_the_runtime_checks_of_il(self):
        self.assertTrue(self.checks(0x200))
        self.assertTrue(self.checks(0x200, 0x400))

    def test_passing_on_an_exception_stays(self):
        self.assertFalse(self.checks(0x100))                           # the function that raises what it is handed
        self.assertFalse(self.checks(0x400))
        self.assertFalse(self.checks(0x100, 0x400))

    def test_an_error_no_instruction_raises_stays(self):
        self.assertFalse(self.checks(0x300))
        self.assertFalse(self.checks(0x300, 0x400))

    def test_a_part_of_the_method_that_ends_in_the_error_stays(self):
        self.assertFalse(self.checks(0x500))

    def test_only_what_does_nothing_but_raise_is_taken_for_its_error(self):
        call = lambda to: (5, 'call', hex(to))
        write, test, jump = (3, 'mov', 'dword ptr [rcx], eax'), (3, 'test', 'eax, eax'), (2, 'je', '0x90')
        code = {0x100: [call(0x900)],                                  # a null reference, and nothing else
                0x200: [call(0x700), call(0x900)],                     # a finally block: a method of the game, then the error
                0x300: [write, call(0x900)], 0x400: [test, jump, call(0x900)],
                0x500: [call(0x800), call(0x900)],                     # a helper nobody knows comes first
                0x600: [write, test, jump, call(0x800), call(0xa00)],  # the runtime's own: it names the error
                0xb00: [call(0x200)], 0xc00: [call(0x600)], 0xd00: [call(0xe00), call(0x900)],
                0xf00: [(5, 'jmp', '0x600'), call(0x700)]}             # what is behind the jump belongs to the next function
        listing = {}
        for a, rows in code.items():
            at, listing[a] = a, []
            for row in rows:
                listing[a].append((at, *row))
                at += row[0]
        r = object.__new__(lift.Runtime)
        r.p = SimpleNamespace(at_code={0x700: [(1, None)]})
        r.what = {0x900: 'null', 0xa00: 'raise', 0xe00: 'init'}.get
        r.code = lambda a: listing.get(a, [])
        r.ends_here = lambda a: False
        r.endings = {0x600}
        r.names_error = lambda c: 'System.InvalidCastException' if c and c[0][0] == 0x600 else None
        self.assertEqual({a: r.fails(a) for a in code}, {
            **dict.fromkeys(code), 0x100: 'System.NullReferenceException', **dict.fromkeys((0x600, 0xc00, 0xf00), 'System.InvalidCastException')})

    def test_the_check_of_a_new_delegate(self):
        x = x64.X64.__new__(x64.X64)
        library = Library()
        library.put(0x1000, x64.NULL_TARGET + b'\0')
        x.p = SimpleNamespace(l=library)
        x.r = SimpleNamespace(what=self.ROLES.get, thrower=lambda a: False, ends_here=lambda a: True, error=lambda a: 'System.ArgumentException' if a == 0x300 else None)
        x.r.fails = x.r.error
        x.candidates = lambda a: []
        code = [(0x10, 7, 'lea', 'rsi, [rip + 0xfe9]'), (0x17, 5, 'call', '0x300'), (0x1c, 5, 'call', '0x400')]
        self.assertTrue(x.checks(SimpleNamespace(end=('stop',), code=code, next=[])))
        self.assertFalse(x.checks(SimpleNamespace(end=('stop',), code=code[1:], next=[])))


class Lost(unittest.TestCase):
    """A call that passes an exception on has to be a way out of the result as well."""
    def lifter(self, term, code, trys=(1,)):
        x = lift.Lifter.__new__(lift.Lifter)
        x.r = SimpleNamespace(what=lambda a: None, ends_here=lambda a: a == 0x100, error=lambda a: None, thrower=lambda a: False)
        x.candidates, x.only_throws, x.trys, x.conv = lambda a: [], lambda b: False, list(trys), SimpleNamespace(ints=('rcx', 'rdx'))
        x.blocks = [SimpleNamespace(index=0, at=0x10, term=term, code=code)]
        x.reached = {0}
        return x

    def test_it_is_still_there(self):
        self.lifter(('throw', None), [(0x10, 5, 'call', '0x100')]).nothing_lost()

    def test_it_was_lost(self):
        with self.assertRaises(Unknown):
            self.lifter(('return', None), [(0x10, 5, 'call', '0x100')]).nothing_lost()

    def test_nothing_waits_without_a_try_block(self):
        code = [(0x10, 2, 'xor', 'edx, edx'), (0x12, 5, 'call', '0x100')]
        self.lifter(('return', None), code, ()).nothing_lost()
        with self.assertRaises(Unknown):
            self.lifter(('return', None), code).nothing_lost()


class Checks(unittest.TestCase):
    """A check that was made on another value than the object it is about."""
    def checked(self, c, error):
        b = SimpleNamespace(index=0, check=(c, error), stmts=[], term=('return', None), within=())
        w = il.Writer.__new__(il.Writer)
        w.blocks, w.x = [b], SimpleNamespace(phis=[], targets=lambda b: [])
        w.demands()
        return [q.a[1] for q in b.stmts if q.op == 'check']

    def test_null_asked_with_a_number(self):
        # s = k == 0 ? null : "x", then s.Length: the compiler asks whether k is zero, and the length is not read
        c = E('cmp', ('ne', E('param', 0, 32), const(0, 32)), 1)
        self.assertEqual(self.checked(c, il.NULL), [il.NULL])

    def test_an_index_against_a_known_length(self):
        c = E('cmp', ('ult', E('param', 0, 32), const(4, 32)), 1)
        self.assertEqual(self.checked(c, il.RANGE), [il.RANGE])


class Handlers(unittest.TestCase):
    """What the way into a handler makes and the handler reads has to be written."""
    def test_a_block_that_reads_for_the_handler_stays(self):
        class Node:
            def __init__(self, index):
                self.index, self.stmts, self.term = index, [], ('return', None)
        blocks = [Node(i) for i in range(6)]
        begin, first, done, hand, read, use = blocks
        t = Node(6)
        t.begin, t.hand, t.first, t.body = begin, hand, first, [first]
        begin.term, first.term = ('try', first, hand), ('jump', done)
        hand.term, read.term, use.term = ('jump', read), ('jump', use), ('jump', done)
        caught, load = E('caught', (t,), 64), E('load', ('statics', None, None, ()), 64)
        hand.stmts, read.stmts = [caught], [load]
        w = il.Writer.__new__(il.Writer)
        w.blocks, w.finals, w.phis, w.need, w.uses = blocks, {}, {}, {id(load): load}, collections.Counter()
        w.x = SimpleNamespace(trys=[t], targets=lambda b: [q for q in b.term[1:] if isinstance(q, Node)])
        w.enclose()
        self.assertEqual(w.hidden, {hand.index})
        self.assertEqual(w.handlers[t][0][2], read)


class Lent(unittest.TestCase):
    """A variable passed by reference in a try block, which a raising call does not give back."""
    def wanted(self, hand, after=()):
        class Node:
            def __init__(self, term=True):
                self.term = term
        first, second = Node(), Node()
        x = x64.X64.__new__(x64.X64)
        x.wanted, x.changed = set(), False
        x.lent = [(SimpleNamespace(hand=first), -48, 8)]
        x.seen = {first: list(hand), second: list(after)}
        x.targets = lambda b: [second] if b is first else []
        x.not_read_back()
        return x.wanted

    def test_read_after_the_handler(self):
        self.assertEqual(self.wanted([], [(False, -48, 8)]), {-48})

    def test_written_before_it_is_read(self):
        self.assertEqual(self.wanted([(True, -48, 8)], [(False, -48, 8)]), set())

    def test_half_written(self):
        self.assertEqual(self.wanted([(True, -48, 4)], [(False, -44, 4)]), {-48})

    def test_another_place(self):
        self.assertEqual(self.wanted([(False, -40, 8)]), set())


class Vacated(unittest.TestCase):
    """A place on the stack that held a variable and now holds something else."""
    def spilled(self, vacated, here=None):
        x, t = x64.X64.__new__(x64.X64), SimpleNamespace(index=1)
        x.s = SimpleNamespace(struct=lambda t: True, measure=lambda t: (16, 8), leaves=lambda t: [])
        x.homes, x.housed, x.vacated, x.vars = {-48: t}, {-48: (t, 0)}, vacated, [t]
        x.homeless, x.wanted, x.trys, x.lent = set(), set(), [], []
        x.b, x.step_no = here or Block(1), 0
        x.b.index = 1
        return x.spill(-48, t)

    def test_the_variable_itself(self):
        self.assertEqual(self.spilled({}), 0)

    def test_a_use_on_another_way_does_not_count(self):
        self.assertEqual(self.spilled({-48: [(Block(5), 0)]}), 0)

    def test_not_once_it_has_another_use(self):
        b = Block(5)
        self.assertEqual(self.spilled({-48: [(b, 0)]}, b), 1)


class Accessors(unittest.TestCase):
    """A public accessor stands in for a hidden field only when it is that field."""
    VIRTUAL, FINAL, NEWSLOT = 0x40, 0x20, 0x100

    def recovery(self, returns='int', conversion=None, flags=0, heir=None, sealed=0, stored=1):
        types = {1: prim('int'), 2: prim(returns)}
        method = lambda flags, declaring: SimpleNamespace(flags=flags, declaring=declaring, returns=2, name=7, parameterCount=1, parameterStart=0)
        methods = [method(flags, 0), method(heir or 0, 1)]
        r = il.Recovery.__new__(il.Recovery)
        r.p = SimpleNamespace(type=lambda i: types.get(i, Type('def', 'C', 0) if i == 0 else None))
        r.m = SimpleNamespace(methods=methods, fields=[SimpleNamespace(type=1)], params=[SimpleNamespace(type=2)], string=lambda n: 'Value',
                              types=[SimpleNamespace(flags=sealed, parent=-1, methodStart=0, methodCount=1),
                                     SimpleNamespace(flags=0, parent=0, methodStart=1, methodCount=1 if heir is not None else 0)])
        r.s, r.heirs = Shapes.__new__(Shapes), None
        r.s.p = SimpleNamespace(w=8)
        this = E('param', 0, 64)
        load = E('load', ('obj', this, None, ((0, Type('def', 'C', 0)),)), 32)
        if conversion:
            load = E('zx', (E('tr', (load,), conversion),), 32)
        keep = E('store', ('obj', this, None, ((0, Type('def', 'C', 0)),), E('param', stored, 32)), 0)
        r.lift = lambda k: SimpleNamespace(blocks=[SimpleNamespace(stmts=[keep] if k == 'set' else [], term=('return', load))], reached={0})
        return r

    def test_the_field_itself(self):
        self.assertTrue(self.recovery().returns_field(0, 0))

    def test_another_type(self):
        self.assertFalse(self.recovery(returns='byte').returns_field(0, 0))

    def test_part_of_the_bits(self):
        self.assertFalse(self.recovery(conversion=16).returns_field(0, 0))

    def test_overridden(self):
        v = self.VIRTUAL
        self.assertFalse(self.recovery(flags=v | self.NEWSLOT, heir=v).returns_field(0, 0))
        self.assertTrue(self.recovery(flags=v | self.NEWSLOT, heir=v | self.NEWSLOT).returns_field(0, 0))
        self.assertTrue(self.recovery(flags=v | self.NEWSLOT).returns_field(0, 0))
        self.assertTrue(self.recovery(flags=v | self.FINAL, heir=v).returns_field(0, 0))

    def test_a_setter_keeps_its_argument(self):
        for stored, expected in ((1, True), (0, False)):
            r = self.recovery(stored=stored)
            lift_ = r.lift
            r.lift = lambda k: lift_('set')
            self.assertEqual(r.sets_field(0, 0), expected)
