"""Divisions of 64-bit numbers by a constant, which compilers write as a multiplication."""
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'il2cpp'))
import machine as mc  # noqa: E402
from machine import E, binary, const, real  # noqa: E402

MASK = (1 << 64) - 1


def as_signed(x):
    return x - (1 << 64) if x >> 63 else x


def magic(d):
    """(M, s) for a signed division, as in Hacker's Delight."""
    s = 0
    while True:
        m = (1 << 64 + s) // abs(d) + 1
        if 0 < m * abs(d) - (1 << 64 + s) <= (1 << s + 1) - (d < 0 and (1 << 63) % -d == -d - 1):
            return (m if d > 0 else -m), s
        s += 1


class LongDivision(unittest.TestCase):
    def signed(self, d, by_quotient=True):
        x, (m, s) = E('param', 0, 64), magic(d)
        t = E('smulh', (x, const(m & MASK, 64)), 64)
        if not -(1 << 63) <= m < 1 << 63:
            t = binary('add' if m > 0 else 'sub', t, x)
        q = binary('sar', t, const(s, 8)) if s else t
        return real(binary('add', q, binary('shr', q if by_quotient or d < 0 else x, const(63, 8))))

    def test_signed(self):
        for d in (3, 5, 6, 7, 10, 48, 80, 100, 641, 1000003, 86400 * 10 ** 7, -3, -7, -48, -100, -1000):
            for way in (True, False):
                e = self.signed(d, way)
                self.assertEqual((e.op, as_signed(real(e.a[1]).a & MASK) if e.op == 'sdiv' else e), ('sdiv', d))

    def test_unsigned(self):
        x = E('param', 0, 64)
        for d in (3, 5, 6, 10, 12, 1000003):
            s = next((s for s in range(64) if 0 <= -(-(1 << 64 + s) // d) * d - (1 << 64 + s) <= 1 << s and -(-(1 << 64 + s) // d) >> 64 == 0), 0)
            if s:
                e = real(binary('shr', E('umulh', (x, const(-(-(1 << 64 + s) // d), 64)), 64), const(s, 8)))
                self.assertEqual((e.op, real(e.a[1]).a), ('udiv', d))

    def test_only_what_holds_for_every_number(self):
        rng, edges = random.Random(3), [0, 1, 2, (1 << 63) - 1, 1 << 63, (1 << 63) + 1, MASK, MASK - 1]
        found = 0
        for _ in range(6000):
            s = rng.randrange(0, 40)
            m = max(1, (1 << 64 + s) // rng.choice((rng.randrange(2, 300), rng.randrange(2, 1 << 40))) + rng.randrange(-1, 3))
            for kind in (1, -1, 0):
                d = mc.divisor(m, 64 + s, *((-(1 << 63), (1 << 63) - 1) if kind == 1 else (1 - (1 << 63), 1 << 63) if kind else (0, MASK)))
                if d is None:
                    continue
                found += 1
                for x in edges + [d * k + j & MASK for k in (1, (1 << 63) // d, MASK // d) for j in (-1, 0, 1)]:
                    if kind:
                        v = as_signed(x)
                        got = v * kind * m >> 64 + s
                        self.assertEqual(got + (got < 0), abs(v) // d * (1 if v * kind >= 0 else -1), (m, s, d, v))
                    else:
                        self.assertEqual(x * m >> 64 + s, x // d, (m, s, d, x))
        self.assertGreater(found, 300)

    def test_fewer_bits(self):
        x, m = E('param', 0, 64), 0x28f5c28f5c28f5c3                     # n / 100, as (n >> 2) / 25: right for 62 bits, wrong for 64
        e = real(binary('shr', E('umulh', (binary('shr', x, const(2, 8)), const(m, 64)), 64), const(2, 8)))
        self.assertEqual((e.op, real(e.a[1]).a), ('udiv', 100))
        self.assertNotEqual(real(binary('shr', E('umulh', (x, const(m, 64)), 64), const(2, 8))).op, 'udiv')
        rng = random.Random(4)
        for n in [MASK, MASK - 1, 99, 100, 101] + [rng.getrandbits(64) for _ in range(2000)]:
            self.assertEqual((n >> 2) * m >> 66, n // 100)

    def test_another_factor_stays(self):
        x = E('param', 0, 64)
        t = E('smulh', (x, const(0x6666666666660000, 64)), 64)
        self.assertNotEqual(real(binary('add', t, binary('shr', t, const(63, 8)))).op, 'sdiv')
        t = E('umulh', (x, const(0x6666666666660000, 64)), 64)
        self.assertNotEqual(real(binary('shr', t, const(3, 8))).op, 'udiv')


if __name__ == '__main__':
    unittest.main()
