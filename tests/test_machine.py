"""Expressions simplify as they are built: whatever comes out must give the same numbers as the plain arithmetic it stands for."""
import random, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'il2cpp'))
import machine as mc  # noqa: E402
from machine import E, MASK, SIGN, binary, const, real  # noqa: E402

EDGES = [0, 1, 2, 7, 0x7f, 0x80, 0xff, 0x7fff, 0xffff, 0x7fffffff, 0x80000000, 0xffffffff, 1 << 32, (1 << 63) - 1, 1 << 63, (1 << 64) - 1]
PARAMS = {0: 32, 1: 64, 2: 8, 3: 32, 4: 64, 5: 16}


def number(r, w):
    return (r.choice(EDGES) if r.random() < .6 else r.getrandbits(r.randint(1, w))) & MASK[w]


def compared(op, x, y, w):
    s, t = SIGN(x, w), SIGN(y, w)
    return int({'eq': x == y, 'ne': x != y, 'slt': s < t, 'sle': s <= t, 'sgt': s > t, 'sge': s >= t, 'ult': x < y, 'ule': x <= y, 'ugt': x > y, 'uge': x >= y}[op])


def computed(op, x, y, w):
    n, s, t = y & (63 if w == 64 else 31), SIGN(x, w), SIGN(y, w)
    if op in ('sdiv', 'srem'):
        q = abs(s) // abs(t) * (1 if (s < 0) == (t < 0) else -1)
        return (q if op == 'sdiv' else s - t * q) & MASK[w]
    if op in ('udiv', 'urem'):
        return x // y if op == 'udiv' else x % y
    if op in ('rol', 'ror'):
        n = (n if op == 'rol' else -n) % w
        return (x << n | x >> (w - n)) & MASK[w]
    return {'add': x + y, 'sub': x - y, 'mul': x * y, 'and': x & y, 'or': x | y, 'xor': x ^ y, 'shl': x << n, 'shr': x >> n, 'sar': s >> n}[op] & MASK[w]


def value(e, v):
    """What an expression gives for these parameters."""
    e = real(e)
    op, a, w = e.op, e.a, e.w
    if op in ('const', 'param'):
        return a if op == 'const' else v[a]
    if op == 'long':                                                        # a part of a division, with the sum it stands for
        return value(a[3], v)
    if op == 'cmp':
        return compared(a[0], value(a[1], v), value(a[2], v), real(a[1]).w)
    x = [value(y, v) for y in a]
    if op in ('zx', 'tr', 'sx'):
        return (SIGN(x[0], real(a[0]).w) if op == 'sx' else x[0]) & MASK[w]
    if op == 'ins':
        return x[0] & ~MASK[real(a[1]).w] | x[1]
    return {'hi': lambda: x[0] >> 32, 'cat': lambda: x[1] << 32 | x[0], 'not': lambda: 1 - x[0], 'select': lambda: x[1] if x[0] else x[2]}.get(op, lambda: computed(op, *x, w))()


class Simplified(unittest.TestCase):
    def grow(self, r, depth, w):
        """(an expression, the function it stands for) of w bits."""
        if not depth or r.random() < .12:
            if r.random() < .35:
                c = number(r, w)
                return const(c, w), lambda v: c
            k = r.choice([k for k, n in PARAMS.items() if n == w])
            return E('param', k, w), lambda v: v[k]
        q, (x, f) = r.random(), self.grow(r, depth - 1, w)
        if q < .5:
            op, (y, g) = r.choice(('add', 'sub', 'mul', 'and', 'or', 'xor')), (x, f) if r.random() < .15 else self.grow(r, depth - 1, w)
            return binary(op, x, y), lambda v: computed(op, f(v), g(v), w)
        if q < .7:
            op, n = r.choice(('shl', 'shr', 'sar', 'rol', 'ror')), r.choice((1, 8, 16, 31, 32, 63)) % w
            return binary(op, x, const(n, 8)), lambda v: computed(op, f(v), n, w)
        if q < .85:
            n = r.choice([n for n in (8, 16, 32, 64) if n != w])
            y, g = self.grow(r, depth - 1, n)
            if n > w:
                return mc.tr(y, w), lambda v: g(v) & MASK[w]
            return (mc.sx(y, w), lambda v: SIGN(g(v), n) & MASK[w]) if q < .78 else (mc.zx(y, w), g)
        y, g = self.grow(r, depth - 1, w)
        if q < .92:
            op = r.choice(('eq', 'ne', 'slt', 'sge', 'ult', 'ugt', 'ule'))
            return mc.zx(mc.compare(op, x, y), w), lambda v: compared(op, f(v), g(v), w)
        if w == 64:
            (x, f), (y, g) = self.grow(r, depth - 1, 32), self.grow(r, depth - 1, 32)
            return mc.join(x, y), lambda v: g(v) << 32 | f(v)
        return mc.select(mc.compare('slt', x, y), x, y), lambda v: min(f(v), g(v), key=lambda n: SIGN(n, w))

    def test_any_expression(self):
        r = random.Random(3)
        for _ in range(4000):
            e, f = self.grow(r, r.randint(1, 4), r.choice((8, 16, 32, 32, 64, 64)))
            for _ in range(8):
                v = {k: number(r, w) for k, w in PARAMS.items()}
                self.assertEqual(value(e, v), f(v), (real(e), v))

    def test_divisions(self):
        """The product a compiler writes for x / d, with factors that fit and ones that nearly do. What is not a division must stay a product."""
        r, x, found = random.Random(4), E('param', 0, 32), 0
        for _ in range(3000):
            d = r.choice((3, 7, 9, 10, 100, 641, 1000, 65535, 65537, r.randrange(2, 1 << 31), r.randrange(2, 1 << 12)))
            n, near, signed = min(32 + r.randrange(d.bit_length() + 2), 61), r.choice((0, 0, 1, -1)), r.random() < .5
            m = (1 << n) // d + near + 1
            t = binary('mul', (mc.sx if signed else mc.zx)(x, 64), const(m, 64))
            q = mc.tr(binary('sar' if signed else 'shr', t, const(n, 8)), 32)
            e = binary('add', q, binary('shr', q, const(31, 8))) if signed else q
            found += real(e).op in ('sdiv', 'udiv')
            for _ in range(8):
                v = {0: number(r, 32)}
                a = v[0] * m if not signed else SIGN(v[0], 32) * m
                want = (SIGN(a & MASK[64], 64) if signed else a & MASK[64]) >> n & MASK[32]
                self.assertEqual(value(e, v), want + (want >> 31) & MASK[32] if signed else want, (real(e), hex(m), n, v))
        self.assertGreater(found, 300)

    def test_twice_the_upper_half_is_nothing(self):
        for w in 32, 64:
            x = binary('shl', E('param', 0, w), const(w - 1, 8))
            self.assertEqual(value(binary('add', x, x), {0: 5}), 0)

    def test_a_value_that_is_only_found_later(self):
        """Where ways meet, it can turn out afterwards that each brings the same constant."""
        for op, then in ('add', lambda e: binary('add', e, const(3, 32))), ('shl', lambda e: binary('shr', e, const(8, 8))), ('shr', lambda e: const(mc.known_bits(e))):
            late = E('phi', (), 32)
            e = E(op, (E('param', 0, 32), late), 32)
            late.op, late.a = 'same', const(8, 32)
            self.assertEqual(value(then(e), {0: 0x12345678}), {'add': 0x12345683, 'shl': 0x345678, 'shr': 24}[op])

    def test_a_whole_number_in_a_float_register_keeps_its_bits(self):
        for w, numbers in (32, (0, 1, 0x7f800000, 0x7f800001, 0x7fbfffff, 0xffa00000, 0xffffffff)), (64, (0x7ff0000000000001, 0xfff8000000000000, 5)):
            for n in numbers:
                e = mc.as_float(const(n, w))
                self.assertTrue(e.f)
                self.assertEqual(mc.as_int(e).a, n)


if __name__ == '__main__':
    unittest.main()
