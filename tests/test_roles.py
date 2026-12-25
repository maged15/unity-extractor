"""Which helper of the Il2Cpp runtime is which: machine code made up byte by byte, no game needed."""
import collections, struct, sys, unittest
from types import SimpleNamespace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'il2cpp'))
import lift  # noqa: E402
import machine  # noqa: E402
import roles  # noqa: E402

try:
    DIS = machine.Disassembler('x64')
except RuntimeError:
    DIS = None

# invented addresses: methods' code, helpers, slots, a table of addresses, a constructor
CODE, HELPER, OTHER, NEW = 0x10000, 0x20000, 0x20100, 0x20200
TEXT, CLASS, STRING, GOT, CTOR = 0x30000, 0x30008, 0x30010, 0x40000, 0x50000
RAX, RCX, RDX, RBX, RSI, RDI = 0, 1, 2, 3, 6, 7


def rip(head, to):
    """An instruction whose last four bytes are the way to `to`, counted from behind it."""
    return lambda at: bytes(head) + struct.pack('<i', to - at - len(head) - 4)


def lea(r, to): return rip((0x48, 0x8d, 0x05 | r << 3), to)
def load(r, to): return rip((0x48, 0x8b, 0x05 | r << 3), to)
def call(to): return rip((0xe8,), to)
def jmp(to): return rip((0xe9,), to)
def move(d, s): return lambda at: bytes((0x48, 0x89, 0xc0 | s << 3 | d))
def deref(d, s): return lambda at: bytes((0x48, 0x8b, d << 3 | s))
def clear(r): return lambda at: bytes((0x31, 0xc0 | r << 3 | r))
def test(r): return lambda at: bytes((0x48, 0x85, 0xc0 | r << 3 | r))
def je(n): return lambda at: bytes((0x74, n))
def ret(at): return b'\xc3'


def assemble(at, rows):
    out = b''
    for row in rows:
        out += row(at + len(out))
    return out


def runtime(methods, windows=True, fixed=None, helpers=(), imports=None, known=()):
    """A runtime for a library whose methods are these lists of instructions; one more method is a constructor."""
    memory = {}
    for n, rows in enumerate(methods):
        memory[CODE + 0x100 * n] = assemble(CODE + 0x100 * n, rows)
    memory[CTOR] = b'\xc3'
    methods_at = list(memory)
    for a, rows in dict(helpers).items():
        memory[a] = assemble(a, rows)

    def raw(a, n):
        for at, data in memory.items():
            if at <= a < at + len(data):
                return data[a - at:a - at + n]
        raise KeyError(a)

    at_code = {a: [(1, None)] for a in methods_at}
    at_code[CTOR] = [(0, None)]
    r = object.__new__(lift.Runtime)
    r.p = SimpleNamespace(l=SimpleNamespace(arch='x64', windows=windows, bytes=raw, pieces={}, fixed=fixed or {}, imports=imports or {}), at_code=at_code, code_of={0: CTOR},
                          end_of=lambda a: a + len(memory[a]),
                           usages={TEXT: 5 << 29 | 3, CLASS: 1 << 29 | 3, STRING: 5 << 29 | 5},
                          m=SimpleNamespace(string=lambda s: s, methods=[SimpleNamespace(name='.ctor', declaring=0)], types=[SimpleNamespace(bits=0)]))
    r.dis, r.cache, r.role, r.at = DIS, {}, dict(known), dict(ready=0xe0)
    roles.votes(r)
    return r.role


@unittest.skipIf(DIS is None, 'no Capstone library')
class Metadata(unittest.TestCase):
    """The helper that looks up what a slot stands for is the one that is handed the slot's address."""
    def role(self, rows, n=3, **kw):
        return runtime([rows + [ret]] * n, **kw).get(HELPER)

    def test_the_address_is_taken_on_the_spot(self):
        self.assertEqual(self.role([lea(RCX, TEXT), call(HELPER)]), 'metadata')
        self.assertEqual(self.role([lea(RDI, TEXT), call(HELPER)], windows=False), 'metadata')

    def test_the_address_is_read_from_a_table(self):
        self.assertEqual(self.role([load(RDI, GOT), call(HELPER)], windows=False, fixed={GOT: TEXT}), 'metadata')

    def test_the_address_was_loaded_earlier(self):
        self.assertEqual(self.role([lea(RBX, TEXT), test(RSI), move(RCX, RBX), call(OTHER), move(RCX, RBX), call(HELPER)]), 'metadata')

    def test_a_tail_call(self):
        self.assertEqual(self.role([lea(RCX, TEXT), jmp(HELPER)]), 'metadata')

    def test_the_result_is_used(self):
        self.assertEqual(self.role([lea(RCX, TEXT), call(HELPER), move(RCX, RAX), call(OTHER)]), 'metadata')

    def test_a_rare_one_beside_a_frequent_one(self):
        got = runtime([[lea(RCX, TEXT), call(OTHER)] * 6 + [ret]] * 9 + [[lea(RCX, STRING), call(HELPER), ret]] * 3)
        self.assertEqual((got.get(HELPER), got.get(OTHER)), ('metadata', 'metadata'))

    def test_what_the_slot_holds_is_another_thing(self):
        self.assertIsNone(self.role([load(RCX, CLASS), call(HELPER)]))
        self.assertIsNone(self.role([load(RAX, GOT), deref(RDI, RAX), call(HELPER)], windows=False, fixed={GOT: CLASS}))

    def test_the_address_is_gone(self):
        self.assertIsNone(self.role([lea(RCX, TEXT), clear(RCX), call(HELPER)]))
        self.assertIsNone(self.role([lea(RCX, TEXT), call(OTHER), call(HELPER)]))
        self.assertIsNone(self.role([lea(RDI, TEXT), call(OTHER), call(HELPER)], windows=False))
        self.assertIsNone(self.role([lea(RBX, TEXT), ret, move(RCX, RBX), call(HELPER)]))

    def test_ways_that_meet_have_to_agree(self):
        skip = lambda n: lambda at: bytes((0x75, n))
        self.assertIsNone(self.role([test(RSI), je(7), lea(RCX, TEXT), clear(RDX), call(HELPER)]))              # rcx is a parameter on one way
        self.assertIsNone(self.role([lea(RCX, TEXT), test(RSI), je(3), move(RCX, RBX), clear(RDX), call(HELPER)]))
        self.assertIsNone(self.role([lea(RCX, TEXT), call(HELPER), move(RCX, RBX), test(RSI), skip(0xf3)]))      # and around a loop
        self.assertEqual(self.role([lea(RCX, TEXT), test(RSI), je(3), move(RBX, RSI), clear(RDX), call(HELPER)]), 'metadata')
        self.assertEqual(self.role([lea(RCX, TEXT), test(RSI), je(7), lea(RCX, TEXT), clear(RDX), call(HELPER)]), 'metadata')

    def test_it_is_handed_other_things_too(self):
        self.assertIsNone(runtime([[lea(RCX, TEXT), call(HELPER), ret]] * 3 + [[move(RCX, RBX), call(HELPER), ret]]).get(HELPER))

    def test_too_few(self):
        self.assertIsNone(self.role([lea(RCX, TEXT), call(HELPER)], n=2))

    def test_a_method_is_none(self):
        self.assertIsNone(runtime([[lea(RCX, TEXT), call(CTOR), ret]] * 3).get(CTOR))


@unittest.skipIf(DIS is None, 'no Capstone library')
class Objects(unittest.TestCase):
    """What makes an object is told the class by a slot, and a constructor is run on what it returns."""
    def made(self, rows, **kw):
        return runtime([rows + [ret]] * 3, **kw).get(NEW)

    def test_the_result_goes_to_the_constructor(self):
        self.assertEqual(self.made([load(RCX, CLASS), call(NEW), move(RBX, RAX), load(RDX, STRING), call(OTHER), move(RCX, RBX), call(CTOR)]), 'new')
        self.assertEqual(self.made([load(RAX, GOT), deref(RDI, RAX), call(NEW), move(RDI, RAX), call(CTOR)], windows=False, fixed={GOT: CLASS}), 'new')

    def test_a_base_constructor_behind_a_lookup(self):
        got = runtime([[lea(RCX, CLASS), call(HELPER), move(RCX, RSI), call(CTOR), ret]] * 9 + [[load(RCX, CLASS), call(NEW), move(RCX, RAX), call(CTOR), ret]] * 3)
        self.assertEqual((got.get(HELPER), got.get(NEW)), ('metadata', 'new'))

    def test_no_constructor_is_run_on_the_result(self):
        self.assertIsNone(self.made([load(RCX, CLASS), call(NEW), move(RCX, RSI), call(CTOR)]))

    def test_it_is_not_told_a_class(self):
        self.assertIsNone(self.made([call(NEW), move(RCX, RAX), call(CTOR)]))
        self.assertIsNone(self.made([load(RCX, STRING), call(NEW), move(RCX, RAX), call(CTOR)]))


@unittest.skipIf(DIS is None, 'no Capstone library')
class Nothing(unittest.TestCase):
    def test_what_a_test_for_nothing_jumps_to(self):
        got = runtime([[test(RCX), je(1), ret, call(HELPER)]] * 3)
        self.assertEqual(got.get(HELPER), 'null')


@unittest.skipIf(DIS is None, 'no Capstone library')
class Shapes(unittest.TestCase):
    """Helpers that are told by their own code."""
    def role(self, *rows, **kw):
        return runtime([[call(HELPER), ret]], helpers={HELPER: list(rows), **kw.pop('more', {})}, **kw).get(HELPER)

    def test_the_c_library_by_name(self):
        for name, role in (('memset', 'fill'), ('memcpy', 'copy'), ('memmove', 'copy')):
            self.assertEqual(self.role(rip((0xff, 0x25), GOT), imports={GOT: name}, windows=False), role)
        self.assertIsNone(self.role(rip((0xff, 0x25), GOT), imports={GOT: 'memchr'}, windows=False))
        self.assertIsNone(self.role(move(RDI, RSI), rip((0xff, 0x25), GOT), imports={GOT: 'memcpy'}, windows=False))      # other arguments, another meaning

    def test_the_note_for_the_collector(self):
        more = {OTHER: [rip((0xff, 0x25), GOT)]}
        for rows in ([jmp(OTHER)], [move(RDI, RSI), jmp(OTHER)]):
            self.assertEqual(self.role(*rows, more=more, imports={GOT: 'GC_end_stubborn_change'}, windows=False), 'barrier')
        for rows in ([call(OTHER), ret], [deref(RDI, RSI), jmp(OTHER)]):
            self.assertIsNone(self.role(*rows, more=more, imports={GOT: 'GC_end_stubborn_change'}, windows=False))

    def ready(self, offset):
        return lambda at: b'\x83\xb9' + struct.pack('<i', offset) + b'\0'                  # cmp dword ptr [rcx + offset], 0

    def jz(self, to): return rip((0x0f, 0x84), to)

    def test_a_class_is_seen_to_unless_it_was(self):
        self.assertEqual(self.role(self.ready(0xe0), self.jz(OTHER), ret, known={OTHER: 'init'}), 'init')
        self.assertIsNone(self.role(self.ready(0xe4), self.jz(OTHER), ret, known={OTHER: 'init'}))
        self.assertIsNone(self.role(self.ready(0xe0), self.jz(OTHER), ret, known={OTHER: 'raise'}))
        self.assertIsNone(self.role(self.ready(0xe0), self.jz(OTHER), clear(RAX), ret, known={OTHER: 'init'}))

    def test_the_newer_memset(self):
        def raw(*b): return lambda at: bytes(b)
        rows = [move(RAX, RCX), raw(0x4c, 0x8b, 0xc9), rip((0x4c, 0x8d, 0x15), 0), raw(0x0f, 0xb6, 0xd2), raw(0x49, 0xbb, 1, 1, 1, 1, 1, 1, 1, 1),
                raw(0x4c, 0x0f, 0xaf, 0xda), raw(0x66, 0x49, 0x0f, 0x6e, 0xc3), raw(0x49, 0x83, 0xf8, 0x0f), raw(0x77, 0), ret]
        self.assertEqual(self.role(*rows), 'fill')
        self.assertIsNone(self.role(*rows[:7], raw(0x49, 0x83, 0xf8, 0x1f), *rows[8:]))


class Arm(unittest.TestCase):
    """There the address is put together from a page and the rest, as before."""
    def test_looking_up(self):
        rows = [(0, 4, 'adrp', 'x0, #0x30000'), (4, 4, 'add', 'x0, x0, #8'), (8, 4, 'bl', '#0x20000')]
        r = object.__new__(lift.Runtime)
        r.p = SimpleNamespace(l=SimpleNamespace(arch='arm64', windows=False), at_code={n: [(1, None)] for n in range(0x10000, 0x10003)}, code_of={},
                              usages={CLASS: 0}, m=SimpleNamespace(methods=[]))
        r.code, r.thunk, r.role, r.at = lambda a: rows, lambda a: a, {}, {}
        roles.votes(r)
        self.assertEqual(r.role, {HELPER: 'metadata'})


if __name__ == '__main__':
    unittest.main()
