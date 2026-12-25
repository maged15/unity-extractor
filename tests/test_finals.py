"""Il2Cpp checks that need no game: which handlers are finally blocks, on made-up blocks."""
import struct, sys, unittest
from types import SimpleNamespace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'il2cpp'))
import finals  # noqa: E402
import guards  # noqa: E402
import il  # noqa: E402
import lift  # noqa: E402
from machine import E, Block, alike, const, fconst  # noqa: E402


class Finally(unittest.TestCase):
    def method(self, count):
        """Block 0 guards block 1; block 2 is the handler. The rest is up to each test."""
        b = {n: Block(n) for n in range(count)}
        for n, q in b.items():
            q.index, q.writes = n, set()
        t = guards.Try([])
        t.begin, t.first, t.hand, t.body = b[0], b[1], b[2], {b[1]}
        t.begin.kind, t.hand.kind = ('try', t), ('hand', t)
        b[0].term = ('try', b[1], b[2])
        self.caught = E('caught', (t,))
        b[2].stmts = [self.caught]
        w = object.__new__(il.Writer)
        w.blocks, w.rewritten = list(b.values()), False
        w.m = SimpleNamespace(methods=[SimpleNamespace(flags=0x10), SimpleNamespace(flags=0x10)])
        w.x = SimpleNamespace(trys=[t], blocks=list(b.values()), reached=set(b), rethrows=set(), d=SimpleNamespace(flags=0x10),
                              targets=lambda q: lift.Lifter.targets(None, q))
        return w, t, b

    def call(self, b, k=0):
        e = E('call', (k, None, (), (), False), 0)
        e.block = b
        b.stmts.append(e)
        return e

    def pass_on(self, w, b, v, own=True):
        e = E('throw', (v,), 0)
        b.stmts.append(e)
        b.term = ('throw', v)
        if own:
            w.x.rethrows.add(e)

    def copied(self, again=0, own=True):
        """The block runs on the way out, and a copy of it in the handler."""
        w, t, b = self.method(4)
        self.call(b[1], 1)
        b[1].term = ('jump', b[3])
        self.call(b[3], again)
        b[3].term = ('return', None)
        b[2].term = ('jump', b[2])
        self.call(b[2])
        self.pass_on(w, b[2], self.caught, own)
        return w, t, b

    def test_a_copy_on_the_way_out_is_the_finally_block(self):
        w, t, b = self.copied()
        got = finals.Finals(w).run()
        self.assertEqual(got, {t: {b[2]}})
        self.assertEqual(b[2].term, ('endfinally',))
        self.assertEqual([q.op for q in b[2].stmts], ['caught', 'call'])
        self.assertEqual(b[3].stmts, [])                               # what follows the copy was split off
        self.assertEqual(b[3].term[0], 'jump')
        self.assertEqual(b[3].term[1].term, ('return', None))

    def test_a_way_out_that_does_something_else_is_left(self):
        w, t, b = self.copied(again=1)
        self.assertEqual(finals.Finals(w).run(), {})

    def test_a_way_out_that_never_gets_anywhere_is_left(self):
        for size in (1, 2, 60):                                        # blocks that lead round and round
            w, t, b = self.copied()
            ring = [Block(4 + i) for i in range(size)]
            for i, q in enumerate(ring):
                q.index, q.writes, q.term = 4 + i, set(), ('jump', ring[(i + 1) % size])
            b[3].term = ('jump', ring[0])
            w.blocks += ring
            w.x.blocks += ring if w.x.blocks is not w.blocks else []
            w.x.reached |= set(ring)
            self.assertEqual(finals.Finals(w).run(), {})

    def test_a_long_way_out_is_followed(self):
        w, t, b = self.copied()
        row = [Block(4 + i) for i in range(300)]
        for i, q in enumerate(row):
            q.index, q.writes, q.term = 4 + i, set(), ('jump', row[i + 1]) if i < 299 else ('return', None)
        b[3].term = ('jump', row[0])
        w.blocks += row
        w.x.blocks += row if w.x.blocks is not w.blocks else []
        w.x.reached |= set(row)
        self.assertEqual(finals.Finals(w).run(), {t: {b[2]}})

    def test_floats_are_compared_by_their_bits(self):
        payload = lambda n: struct.unpack('<d', struct.pack('<Q', 0x7ff8 << 48 | n))[0]
        for w in (32, 64):
            for x, y, one in ((0.0, 0.0, True), (0.0, -0.0, False), (1.5, 1.5, True), (payload(1 << 40), payload(1 << 40), True), (payload(1 << 40), payload(1 << 41), False)):
                self.assertEqual(finals.Finally.same(None, fconst(x, w), fconst(y, w), {}, {}, {}), one, (x, y, w))
                self.assertEqual(alike(fconst(x, w), fconst(y, w)), one, (x, y, w))

    def test_a_variable_whose_address_is_handed_on_is_read(self):
        for handed in (True, False):
            w, t, b = self.method(3)
            put = E('store', ('local', 5, None, (), const(1)), 0)
            put.block = b[2]
            b[2].stmts.append(put)
            e = self.call(b[2])
            e.a = (0, None, (), (E('local', (5 if handed else 4,), 64),), False)
            self.pass_on(w, b[2], self.caught)
            f = finals.Finally(w, t)
            f.body = {b[2]}
            f.forgotten({})
            self.assertEqual(f.dead, set() if handed else {put})

    def test_a_throw_of_the_source_is_left(self):
        w, t, b = self.copied(own=False)
        self.assertEqual(finals.Finals(w).run(), {})

    def test_a_catch_block_asks_for_the_type(self):
        """`catch (Exception ex) { saved = ex; }` and later `throw saved;` in the source."""
        w, t, b = self.method(6)
        self.call(b[1])
        b[1].term = ('jump', b[4])
        b[2].term = ('if', E('is', (self.caught,), 1), b[3], b[5])
        b[3].term = ('jump', b[4])
        saved = E('phi', {'args': [(b[1], const(0, 64)), (b[3], self.caught)]}, 64)
        saved.block = b[4]
        b[4].term = ('if', E('cmp', ('ne', saved, const(0, 64)), 1), b[5], b[5])
        self.pass_on(w, b[5], saved)
        self.assertEqual(finals.Finals(w).run(), {})
        self.assertEqual(b[1].term, ('jump', b[4]))

    def test_shared_code_with_a_test_of_the_exception(self):
        w, t, b = self.method(6)
        self.call(b[1], 1)
        b[1].term = b[2].term = ('jump', b[3])
        saved = E('phi', {'args': [(b[1], const(0, 64)), (b[2], self.caught)]}, 64)
        saved.block = b[3]
        self.call(b[3])
        b[3].term = ('if', E('cmp', ('ne', saved, const(0, 64)), 1), b[4], b[5])
        self.pass_on(w, b[4], saved)
        b[5].term = ('return', None)
        got = finals.Finals(w).run()
        self.assertEqual(got, {t: {b[2], b[3], b[4]}})
        self.assertEqual(b[1].term, ('jump', b[5]))                    # the way out goes on behind the finally block
        self.assertEqual((b[3].term, b[4].term), (('jump', b[4]), ('endfinally',)))

    def merge(self, b, *rows):
        v = E('phi', {'args': [(q, x) for q, x in rows]}, 64)
        v.block = b
        return v

    def test_a_value_the_block_reads_that_differs_by_the_way_there(self):
        """`x = 1; try { ...; x = 2; } finally { x += 100; }` with the block shared by both ways."""
        w, t, b = self.method(6)
        self.call(b[1], 1)
        b[1].term = b[2].term = ('jump', b[3])
        saved = self.merge(b[3], (b[1], const(0, 64)), (b[2], self.caught))
        x = self.merge(b[3], (b[1], const(2, 64)), (b[2], const(1, 64)))
        self.call(b[3]).a = (0, None, (), (E('add', (x, const(100, 64)), 64),), False)
        b[3].term = ('if', E('cmp', ('ne', saved, const(0, 64)), 1), b[4], b[5])
        self.pass_on(w, b[4], saved)
        b[5].term = ('return', None)
        self.assertEqual(finals.Finals(w).run(), {})
        self.assertEqual(b[1].term, ('jump', b[3]))

    def test_ways_that_meet_before_the_block_keep_apart_behind_it(self):
        """`continue` and the end of a loop body: which way it was is asked after the finally block."""
        w, t, b = self.method(11)
        self.call(b[1], 1)
        b[1].term = ('if', E('param', 1, 1), b[6], b[7])
        b[6].term = b[7].term = ('jump', b[3])
        b[3].term = b[2].term = ('jump', b[4])
        which = self.merge(b[3], (b[6], const(5, 64)), (b[7], const(7, 64)))
        saved = self.merge(b[4], (b[2], self.caught), (b[3], const(0, 64)))
        after = self.merge(b[4], (b[2], const(0, 64)), (b[3], which))
        self.call(b[4])
        b[4].term = ('if', E('cmp', ('ne', saved, const(0, 64)), 1), b[5], b[8])
        self.pass_on(w, b[5], saved)
        b[8].term = ('if', E('cmp', ('eq', after, const(5, 64)), 1), b[9], b[10])
        b[9].term = b[10].term = ('return', None)
        self.assertEqual(list(finals.Finals(w).run()), [t])
        self.assertIs(after.block, b[8])
        self.assertEqual(after.a['args'], [(b[3], which)])

    def test_a_handler_that_only_passes_on_is_dropped(self):
        w, t, b = self.method(4)
        self.call(b[1])
        b[1].term = ('jump', b[3])
        b[3].term = ('return', None)
        self.pass_on(w, b[2], self.caught)
        self.assertEqual(finals.Finals(w).run(), {t: None})
        self.assertEqual(b[0].term, ('jump', b[1]))


if __name__ == '__main__':
    unittest.main()
