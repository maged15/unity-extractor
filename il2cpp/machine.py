"""Machine code as values: basic blocks, data flow between them, and expressions that simplify as they are built."""
import bisect, collections, ctypes, math, os, struct, sys
from pathlib import Path

from shapes import Unknown


class Insn(ctypes.Structure):
    _fields_ = [('id', ctypes.c_uint), ('address', ctypes.c_uint64), ('size', ctypes.c_uint16), ('bytes', ctypes.c_uint8 * 16), ('mnemonic', ctypes.c_char * 32), ('ops', ctypes.c_char * 160), ('detail', ctypes.c_void_p)]


class Insn5(ctypes.Structure):
    _fields_ = [('id', ctypes.c_uint), ('address', ctypes.c_uint64), ('size', ctypes.c_uint16), ('bytes', ctypes.c_uint8 * 24), ('mnemonic', ctypes.c_char * 32), ('ops', ctypes.c_char * 160), ('detail', ctypes.c_void_p)]


class Disassembler:
    """Capstone, as it comes with TypeTreeGeneratorAPI (or from CAPSTONE)."""
    def __init__(self, arch):
        places = [os.environ.get('CAPSTONE')] + [str(p) for d in sys.path for p in Path(d or '.').glob('TypeTreeGeneratorAPI/*capstone*')]
        self.lib = next((ctypes.CDLL(p) for p in places if p and Path(p).exists()), None)
        if self.lib is None:
            raise RuntimeError('the Capstone library was not found (it comes with TypeTreeGeneratorAPI)')
        c, major, minor = self.lib, ctypes.c_int(), ctypes.c_int()
        c.cs_version(ctypes.byref(major), ctypes.byref(minor))
        self.insn = Insn if major.value < 5 else Insn5
        self.handle = ctypes.c_size_t()
        c.cs_disasm.restype = ctypes.c_size_t
        c.cs_disasm.argtypes = [ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint64, ctypes.c_size_t, ctypes.POINTER(ctypes.POINTER(self.insn))]
        c.cs_free.argtypes = [ctypes.POINTER(self.insn), ctypes.c_size_t]
        kind, mode = {'x64': (3, 8), 'x86': (3, 4), 'arm64': (1, 0)}[arch]
        if c.cs_open(kind, mode, ctypes.byref(self.handle)):
            raise RuntimeError('Capstone refused to open')

    def __call__(self, code, address):
        """[(address, size, mnemonic, operands)]"""
        got = ctypes.POINTER(self.insn)()
        n = self.lib.cs_disasm(self.handle, code, len(code), address, 0, ctypes.byref(got))
        out = [(got[i].address, got[i].size, got[i].mnemonic.decode(), got[i].ops.decode()) for i in range(n)]
        if n:
            self.lib.cs_free(got, n)
        return out


# ---- values --------------------------------------------------------------------------------------
class E:
    """A value. w is its width in bits (1 for a condition), f marks a float, t is its type once known."""
    __slots__ = ('op', 'a', 'w', 'f', 't', 'block', 'seq', 'lower')

    def __init__(self, op, a=(), w=64, f=False, t=None):
        self.op, self.a, self.w, self.f, self.t, self.block, self.seq, self.lower = op, a, w, f, t, None, 0, None

    def __repr__(self):
        return f"{self.op}{self.w}{'f' if self.f else ''}({', '.join(repr(x) if isinstance(x, E) and x.op != 'phi' else 'phi' if isinstance(x, E) else str(x)[:40] for x in (self.a if isinstance(self.a, (tuple, list)) else (self.a,)))})"


def real(e):
    while e.op == 'same':
        e = e.a
    if e.op == 'cat':                                             # halves that turned out to be of one value
        lo, hi = real(e.a[0]), real(e.a[1])
        if hi.op == 'hi' and lo.op in ('lo', 'tr') and (real(lo.a[0]) is real(hi.a[0]) or alike(lo.a[0], hi.a[0])):
            e.op, e.a = 'same', real(hi.a[0])
            return e.a
    return e


MASK = {1: 1, 8: 0xff, 16: 0xffff, 32: 0xffffffff, 64: (1 << 64) - 1}
SIGN = lambda v, w: v - (1 << w) if v >> (w - 1) & 1 else v
NOT = {'eq': 'ne', 'ne': 'eq', 'slt': 'sge', 'sge': 'slt', 'sgt': 'sle', 'sle': 'sgt', 'ult': 'uge', 'uge': 'ult', 'ugt': 'ule', 'ule': 'ugt',
       'feq': 'fne', 'fne': 'feq', 'flt': 'fnlt', 'fnlt': 'flt', 'fgt': 'fngt', 'fngt': 'fgt', 'fle': 'fnle', 'fnle': 'fle', 'fge': 'fnge', 'fnge': 'fge', 'ford': 'funo', 'funo': 'ford', 'fueq': 'fone', 'fone': 'fueq'}
ARITHMETIC = {'add', 'sub', 'mul', 'and', 'or', 'xor', 'shl', 'shr', 'sar', 'tr', 'zx', 'sx', 'cmp', 'select', 'neg', 'not'}
SWAP = {'eq': 'eq', 'ne': 'ne', 'slt': 'sgt', 'sgt': 'slt', 'sle': 'sge', 'sge': 'sle', 'ult': 'ugt', 'ugt': 'ult', 'ule': 'uge', 'uge': 'ule'}


def const(v, w=64):
    return E('const', v & MASK[w], w)


def fconst(v, w=32):
    return E('fconst', v, w, True)


def isc(e, v=None):
    return e.op == 'const' and (v is None or e.a == v)


def bits_of(v, w):
    return struct.unpack('<I' if w == 32 else '<Q', struct.pack('<f' if w == 32 else '<d', v))[0]


def as_int(e):
    """The bits of a value as an integer."""
    e = real(e)
    if not e.f:
        return e
    if e.op == 'undef':
        return E('undef', e.a, e.w)
    if e.op == 'fconst':
        return const(bits_of(e.a, e.w), e.w)
    if e.op == 'float':
        return e.a[0]
    return E('bits', (e,), e.w)


class Halves(Unknown):
    """Two halves that are one double: known once something reads them as that."""
    def __init__(self, pair):
        super().__init__('a pair of values read as one number')
        self.pair = pair


def as_float(e):
    e = real(e)
    if e.f:
        return e
    if e.op == 'undef':
        return E('undef', e.a, e.w, True)
    if e.op == 'const':
        v = struct.unpack('<f' if e.w == 32 else '<d', struct.pack('<I' if e.w == 32 else '<Q', e.a))[0]
        if bits_of(v, e.w) == e.a:                                # some that are no numbers do not survive the way: those keep their bits
            return fconst(v, e.w)
    if e.op == 'bits':
        return e.a[0]
    if e.op == 'phi' and isinstance(e.a, dict):
        e.a['float'] = True                                       # whoever made it can see what it was taken for
    if e.op == 'cat' and e.w == 64 and all(real(x).op == 'undef' for x in e.a):
        return E('undef', real(e.a[0]).a, 64, True)
    if e.op == 'cat' and e.w == 64 and all(real(x).op in ('const', 'fconst') for x in e.a):
        lo, hi = (as_int(x).a for x in e.a)
        return as_float(const(hi << 32 | lo))
    if e.op == 'cat' and e.w == 64:
        raise Halves(e)
    if e.t is not None and e.w == 32 and e.op == 'phi':
        pass
    return E('float', (e,), e.w, True)


def zx(e, w):
    e = real(e)
    if e.w >= w:
        return tr(e, w)
    if e.op == 'const':
        return const(e.a, w)
    if e.op == 'zx':
        return E('zx', e.a, w)
    if e.op == 'tr' and largest(e.a[0]) < 1 << e.w:                 # nothing was cut off
        return zx(e.a[0], w)
    return E('zx', (e,), w)


def sx(e, w):
    e = as_int(e)
    if e.w >= w:
        return tr(e, w)
    if e.op == 'const':
        return const(SIGN(e.a, e.w), w)
    if e.op == 'zx' and e.a[0].w < e.w:
        return zx(e.a[0], w)
    if e.op == 'tr' and real(e.a[0]).op in ('srem', 'sdiv', 'sx', 'mul') and all(-1 << e.w - 1 <= v < 1 << e.w - 1 for v in span(e.a[0])):
        return sx(e.a[0], w)
    return E('sx', (e,), w)


def bits(e, at, n, depth=0):
    """n bits of a number put together with shifts and `or`, when they are one of its parts; None otherwise."""
    e = real(e)
    if at == 0 and e.w == n:
        return e
    if e.op == 'const':
        return const(e.a >> at, n)
    if depth > 12 or e.f or at + n > e.w:
        return None
    x = real(e.a[0]) if e.op in ('zx', 'tr', 'shl', 'shr', 'or', 'and', 'cat') else None
    if e.op == 'zx':
        return const(0, n) if at >= x.w else bits(x, at, n, depth + 1) if at + n <= x.w else None
    if e.op == 'tr':
        return bits(x, at, n, depth + 1)
    if e.op in ('shl', 'shr') and real(e.a[1]).op == 'const':
        c = real(e.a[1]).a
        if e.op == 'shr':
            return bits(x, at + c, n, depth + 1) if at + c + n <= x.w else None
        return const(0, n) if at + n <= c else bits(x, at - c, n, depth + 1) if at >= c else None
    if e.op == 'cat':
        return bits(e.a[at // 32], at % 32, n, depth + 1) if at // 32 == (at + n - 1) // 32 else None
    if e.op == 'and':
        y, whole = real(e.a[1]), MASK[n] if n in MASK else (1 << n) - 1
        if y.op != 'const':
            return None
        return const(0, n) if not y.a >> at & whole else bits(x, at, n, depth + 1) if y.a >> at & whole == whole else None
    if e.op == 'or':
        a = bits(x, at, n, depth + 1)
        b = bits(e.a[1], at, n, depth + 1) if a is not None else None
        return b if b is not None and a.op == 'const' and a.a == 0 else a if b is not None and b.op == 'const' and b.a == 0 else None
    return None


def tr(e, w):
    """The low w bits."""
    e = real(e)
    if e.w == w:
        return e
    if e.op in ('or', 'and', 'shr') and w < e.w and not e.f:
        part = bits(e, 0, w)
        if part is not None:
            return part
    if e.w < w:
        return zx(e, w)
    if e.op == 'const':
        return const(e.a, w)
    if e.op == 'undef':
        return E('undef', e.a, w)
    if e.op == 'fconst':
        return tr(as_int(e), w)
    if e.op == 'tr' and e.t is None:
        return tr(e.a[0], w)
    if e.op in ('zx', 'sx'):
        x = real(e.a[0])
        return x if x.w == w else tr(x, w) if x.w > w else zx(x, w) if e.op == 'zx' else sx(x, w)
    if e.op == 'ins':
        return tr(e.a[1], w) if e.a[1].w >= w else E('tr', (e,), w)
    if e.op == 'cat' and w <= 32:
        return tr(e.a[0], w)
    if e.op in ('add', 'sub') and w < 32 and not e.f:
        d = division(e.op, real(e.a[0]), real(e.a[1]), w)
        if d is not None:
            return tr(d, w)
    if e.op in ('add', 'sub', 'mul', 'and', 'or', 'xor') and w == 32 and e.w == 64 and not e.f and e.t is None:
        if e.lower is None:                                       # the low half of a sum needs only the low halves
            x, y = real(e.a[0]), real(e.a[1])
            e.lower = binary(e.op, tr(x, 32), tr(y, 32)) if all(v.t is None or v.op in ('zx', 'sx', 'phi') for v in (x, y)) else E('tr', (e,), 32)
        return e.lower
    if e.op == 'shl' and w == 32 and e.w == 64 and isc(real(e.a[1])) and real(e.a[1]).a < 32:
        return binary('shl', tr(e.a[0], 32), e.a[1])
    if e.op in ('shr', 'sar') and w == 32 and e.w == 64 and isc(real(e.a[1])):
        if e.lower is None:
            e.lower = E('tr', (e,), 32)
        return e.lower
    if e.f and w < e.w:
        return E('lo', (e,), w)
    return E('tr', (e,), w)


def high(e):
    """The upper half of a 64-bit value."""
    e = real(e)
    if e.op == 'const':
        return const(e.a >> 32, 32)
    if e.op == 'fconst':
        return high(as_int(e))
    if e.op == 'zx' and e.a[0].w <= 32:
        return const(0, 32)
    if e.op == 'cat':
        return real(e.a[1])
    return E('hi', (e,), 32) if e.op != 'undef' else E('undef', e.a, 32)


def low(e):
    e = real(e)
    return E('lo', (e,), 32) if e.f and e.op != 'fconst' else tr(e, 32)


def join(lo, hi):
    """Two halves as one value."""
    lo, hi = real(lo), real(hi)
    if hi.op == 'hi' and lo.op in ('lo', 'tr') and real(lo.a[0]) is real(hi.a[0]):
        return real(hi.a[0])
    if hi.op == 'hi' and not real(hi.a[0]).f and not lo.f and alike(tr(hi.a[0], 32), lo):
        return real(hi.a[0])
    if isc(as_c(lo)) and isc(as_c(hi)):
        return const(as_c(hi).a << 32 | as_c(lo).a, 64)
    if isc(as_c(hi), 0) and not lo.f:
        return zx(lo, 64)
    if lo.op == hi.op == 'select' and alike(lo.a[0], hi.a[0]):
        return select(lo.a[0], join(lo.a[1], hi.a[1]), join(lo.a[2], hi.a[2]))
    return E('cat', (lo, hi), 64)


def as_c(e):
    return const(bits_of(e.a, e.w), e.w) if e.op == 'fconst' else e


def insert(old, new):
    old, new = real(old), as_int(new)
    if old.op == 'ins' and old.a[1].w <= new.w:
        old = old.a[0]
    if isc(old, 0):
        return zx(new, old.w)
    return E('ins', (old, new), old.w)


def alike(x, y, depth=0):
    """True when two values are built alike from the same things."""
    x, y = real(x), real(y)
    if x is y:
        return True
    if x.op != y.op or x.w != y.w or x.f != y.f or depth > 12:
        return False
    if x.op in ('const', 'sp', 'param', 'klass', 'undef', 'text', 'local'):
        return x.a == y.a
    if x.op == 'usage':
        return x.a == y.a and x.t == y.t
    if x.op == 'fconst':
        return bits_of(x.a, x.w) == bits_of(y.a, y.w)
    if x.op in ('phi', 'load', 'call', 'new', 'newobj', 'newarr', 'len', 'box', 'boxed', 'as', 'cast', 'helper', 'helped', 'store', 'throw', 'begin', 'make'):
        return False
    return isinstance(x.a, tuple) and len(x.a) == len(y.a) and all(alike(p, q, depth + 1) if isinstance(p, E) and isinstance(q, E) else p == q for p, q in zip(x.a, y.a))


# ---- divisions by a constant ---------------------------------------------------------------------
# Compilers write them as a product with 2^n / d, rounded up, of which they drop n bits. Whether that is x / d depends on how large x can be:
# a division is only named here where the numbers are the same for every x there can be.
def largest(e, depth=0):
    """An upper bound of a value, as a number without a sign."""
    e = real(e)
    if e.op == 'const':
        return e.a
    if e.op == 'zx' and depth < 8:
        return largest(e.a[0], depth + 1)
    if e.op == 'and' and depth < 8:
        return min(largest(e.a[0], depth + 1), largest(e.a[1], depth + 1))
    if e.op in ('shr', 'udiv', 'urem') and depth < 8 and isc(real(e.a[1])) and real(e.a[1]).a:
        x, c = largest(e.a[0], depth + 1), real(e.a[1]).a
        return x >> min(c, e.w) if e.op == 'shr' else x // c if e.op == 'udiv' else min(x, c - 1)
    return (1 << e.w) - 1


def span(e, depth=0):
    """(the least, the most) a value can be, as a number with a sign."""
    e = real(e)
    half = 1 << e.w - 1
    if e.op == 'const':
        return (SIGN(e.a, e.w),) * 2
    if e.op == 'sx' and depth < 8:
        return span(e.a[0], depth + 1)
    if e.op == 'tr' and depth < 8:
        lo, hi = span(e.a[0], depth + 1)
        if -half <= lo and hi < half:
            return lo, hi
    if e.op in ('sdiv', 'srem') and depth < 8 and isc(real(e.a[1])) and 0 < real(e.a[1]).a < half:
        d, (lo, hi) = real(e.a[1]).a, span(e.a[0], depth + 1)
        lo, hi = min(lo, 0), max(hi, 0)
        return (-(-lo // d), hi // d) if e.op == 'sdiv' else (max(lo, 1 - d), min(hi, d - 1))
    if e.op == 'mul' and depth < 8 and isc(real(e.a[1])):
        ends = [v * SIGN(real(e.a[1]).a, e.w) for v in span(e.a[0], depth + 1)]
        if -half <= min(ends) and max(ends) < half:
            return min(ends), max(ends)
    top = largest(e, depth)
    return (0, top) if top < half else (-half, half - 1)


def known_bits(e):
    """An upper bound of a value, as a number of bits."""
    return largest(e).bit_length()


def scaled(e, ext):
    """(a, M) of a 64-bit product of an extended 32-bit value with a constant."""
    e = real(e)
    if e.op == 'mul' and isc(real(e.a[1])) and real(e.a[0]).op == ext and real(e.a[0]).a[0].w == 32:
        return real(real(e.a[0]).a[0]), SIGN(real(e.a[1]).a, 64)
    return None, 0


def factor(e, op):
    """(a, M) of the upper half of a product of two 64-bit numbers, one of them a constant."""
    e = real(e)
    if e.op == op:
        for a, m in (e.a, e.a[::-1]):
            if isc(real(m)):
                return real(a), real(m).a & MASK[64]
    return None, 0


def divisor(m, n, lo, hi):
    """d, when x * m / 2^n, rounded down, is x / d for every x from lo to hi: rounded towards zero, but 1 less where x is negative."""
    if m <= 0:
        return None
    d = (1 << n) // m + 1 if lo < 0 else -(-(1 << n) // m)
    if not 1 < d <= max(hi, -lo):
        return None
    rest = m * d - (1 << n)                                         # x * rest / 2^n is what the product is too large by: it shows first in the largest x just below a multiple of d
    up, down = (v - (v + 1) % d for v in (hi, -lo))
    return d if rest * up < 1 << n and rest * down <= 1 << n and rest * max(hi, -lo) < 2 << n else None


def divided(x, m, n, w):
    """x * m >> n, of numbers without a sign, as a division."""
    d = divisor(m, n, 0, largest(x))
    if d is None or not d & d - 1:
        return None
    x = real(x)
    while True:
        if x.op == 'zx' and real(x.a[0]).w >= 32 and d < 1 << real(x.a[0]).w:
            x = real(x.a[0])
        elif x.op == 'shr' and isc(real(x.a[1])) and d << real(x.a[1]).a < 1 << x.w:             # the zeros at the divisor's end were taken off first
            d, x = d << real(x.a[1]).a, real(x.a[0])
        else:
            x = real(zx(x, max(x.w, 32)))
            small = x.op == 'zx' and real(x.a[0]).w < 32                  # C# makes an int of a byte or a short first
            q = E('sdiv' if small else 'udiv', (x, const(d, x.w)), x.w)
            return zx(q, w) if x.w <= w else tr(q, w)


def signed(e):
    """The value that was widened."""
    e = real(e)
    while e.op == 'sx':
        e = real(e.a[0])
    return e


def floored(e, b, depth=0):
    """(a, m, n), when the low b bits of a value are those of a * m / 2^n, rounded down, whatever a is."""
    e = real(e)
    if e.w < b or e.f or depth > 6:
        return None
    if e.op in ('tr', 'zx', 'sx') and real(e.a[0]).w >= b:
        return floored(e.a[0], b, depth + 1)
    if e.op == 'hi' and not real(e.a[0]).f:
        a, m, n = exact(e.a[0], depth + 1)
        return a, m, n + 32
    if e.op == 'smulh':
        a, m = factor(e, 'smulh')
        return (signed(a), SIGN(m, 64), 64) if a is not None else None
    if e.op in ('shr', 'sar', 'mul') and isc(real(e.a[1])):
        c = real(e.a[1]).a
        if e.op == 'mul':
            m, half = SIGN(c, e.w), 1 << e.w - 1
            return (signed(e.a[0]), m, 0) if all(-half <= v * m < half for v in span(e.a[0])) else None
        if 0 < c < e.w and (e.op == 'sar' or b <= e.w - c):                                       # which shift it was does not show in the lower bits
            a, m, n = b <= e.w - c and floored(e.a[0], b + c, depth + 1) or exact(e.a[0], depth + 1)
            return a, m, n + c
    if e.op in ('add', 'sub'):
        for u, v in ((e.a[0], e.a[1]), (e.a[1], e.a[0]))[:1 if e.op == 'sub' else 2]:              # the constant was too large: the number itself is added, or taken away
            got = floored(u, b, depth + 1) if real(v).op != 'const' else None
            if got and got[2] and alike(signed(v), got[0]):
                a, m, n = got
                return a, m + (1 << n if e.op == 'add' else -1 << n), n
    return None


def exact(e, depth=0):
    """(a, m, n), when a value, as a number with a sign, is a * m / 2^n, rounded down."""
    e = signed(e)
    got = floored(e, e.w, depth)
    if got:
        ends, half = [v * got[1] >> got[2] for v in span(got[0])], 1 << e.w - 1
        if all(-half <= v < half for v in ends):
            return got
    return e, 1, 0


def sign_of(q, mask=False, b=0):
    """v, when a value is 1 where v is negative and 0 elsewhere (or -1 and 0), as far as its low b bits go."""
    q = real(q)
    while q.op in (('tr', 'sx') if mask else ('tr', 'zx', 'sx')) or q.op == 'ins' and 0 < b <= real(q.a[1]).w:
        q = real(q.a[q.op == 'ins'])
    if q.op != ('sar' if mask else 'shr') or not isc(real(q.a[1])):
        return None
    v, n = real(q.a[0]), real(q.a[1]).a
    while not mask and v.op == 'zx' and real(v.a[0]).w > n:
        v = real(v.a[0])
    return v if n == v.w - 1 else None


def divide(op, a, d, w):
    """The low w bits of a signed division, in the width that C# divides in."""
    n = max(32, w, a.w)
    return tr(E(op, (sx(a, n), const(d, n)), n), w)


def division(op, x, y, b):
    """x + y, or x - y, as a signed division by a constant, when the low b bits are those of one."""
    for p, q in (x, y), (y, x):
        v = sign_of(q, op == 'sub', b)
        if v is None:
            continue
        got = floored(p, b)
        if got is None and p.op == 'tr' and b == 32 and real(p.a[0]).op == 'shr' and isc(real(real(p.a[0]).a[1])):
            a, m, n = exact(real(p.a[0]).a[0])                                                    # `shr` instead of `sar` is what compilers write where only fewer bits of the result are used
            got = a, m, n + real(real(p.a[0]).a[1]).a
        if got is None or not got[2]:
            continue
        (a, m, n), (u, k, _) = got, exact(v)
        if k * m <= 0 or not alike(u, a):
            continue
        lo, hi = span(a)
        d = divisor(m, n, lo, hi) if m > 0 else divisor(-m, n, -hi, -lo)
        if d and d < 1 << max(x.w, a.w) - 1:
            return divide('sdiv', a, d if (m > 0) == (op == 'add' or p is x) else -d, x.w)
    return None


def rounding(t, a, k):
    """True when t is 2^k - 1 where a is negative, and 0 elsewhere."""
    t = real(t)
    if k == 1:
        v = sign_of(t)
        return v is not None and v.w == t.w and alike(v, a)
    if t.op not in ('shr', 'and') or not isc(real(t.a[1]), t.w - k if t.op == 'shr' else (1 << k) - 1):
        return False
    v = sign_of(t.a[0], True)
    return v is not None and v.w == t.w and alike(v, a)


def rounded(e, k):
    """a, when a value is a, and 2^k - 1 more where a is negative: a shift by k then rounds towards zero."""
    e = real(e)
    if e.op == 'add':
        return next((real(a) for a, t in (e.a, e.a[::-1]) if rounding(t, a, k)), None)
    if e.op == 'select' and real(e.a[0]).op == 'cmp' and real(real(e.a[0]).a[2]).op == 'const':
        (op, a, c), x, y = real(e.a[0]).a, real(e.a[1]), real(e.a[2])
        if op in ('slt', 'sle'):
            x, y = y, x
        if isc(real(c), 0 if op in ('sge', 'slt') else MASK[e.w]) and op in ('sge', 'slt', 'sgt', 'sle') and alike(a, x) and y.op == 'add' and isc(real(y.a[1]), (1 << k) - 1) and alike(y.a[0], x):
            return x
    return None


def divisible(op, x, y):
    """A comparison that only says whether a number can be divided by a constant: the product with the inverse of an odd one is small just then."""
    e, w, k, add = real(x), x.w, 0, 0
    most = y.a - (op in ('ult', 'uge'))
    if e.op == 'ror' and isc(real(e.a[1])):
        e, k = real(e.a[0]), real(e.a[1]).a
    if e.op == 'add' and isc(real(e.a[1])):
        e, add = real(e.a[0]), real(e.a[1]).a
    if w not in (32, 64) or e.op != 'mul' or not isc(real(e.a[1])) or not real(e.a[1]).a & 1 or most < 0:
        return None
    odd = pow(real(e.a[1]).a, -1, 1 << w)
    d = odd << k
    if not 1 < odd < 1 << w - 1 or d >= 1 << w - 1:
        return None
    ends = ((1 << w - 1) - 1) // odd >> k << k
    kind = 'srem' if add and add == ends and most == 2 * ends >> k else 'urem' if not add and most == MASK[w] // d else None
    return E('cmp', ('eq' if op in ('ult', 'ule') else 'ne', E(kind, (e.a[0], const(d, w)), w), const(0, w)), 1) if kind else None


def placed(e, block, seq):
    """Note where a value was made, and those it is worked out from that have no place yet: only then can it be kept in a variable there."""
    todo = [e]
    while todo:
        e = todo.pop()
        if e.block is None and e.op not in ('const', 'fconst', 'param', 'undef', 'sp', 'phi', 'same'):
            e.block, e.seq = block, seq
            if e.op in ARITHMETIC or e.op in ('sdiv', 'udiv', 'srem', 'urem'):
                todo += [real(x) for x in e.a if isinstance(x, E)]


def halved(e, found=None):
    """True when a value is worked out from the upper half of a product of two 64-bit numbers."""
    found = {} if found is None else found
    e = real(e)
    if id(e) not in found:
        found[id(e)] = False
        found[id(e)] = e.op in ('umulh', 'smulh') or e.op in ARITHMETIC and any(halved(x, found) for x in e.a if isinstance(x, E))
    return found[id(e)]


def completed(e, b):
    """A value with the same low b bits, in which divisions stand for products whose upper bits were left out, as nothing asked for them."""
    e = real(e)
    if not halved(e):
        return e
    op, w, x, y = e.op, e.w, real(e.a[0]) if isinstance(e.a[0], E) else None, real(e.a[1]) if len(e.a) > 1 else None
    c = y.a if y is not None and isc(y) else None
    fit = lambda v: tr(v, w) if v.w > w else zx(v, w)
    if op in ('umulh', 'smulh'):
        a, m = factor(e, op)
        return op == 'umulh' and a is not None and divided(a, m, 64, 64) or e
    if op == 'cmp':
        return compare(e.a[0], completed(y, y.w), completed(e.a[2], real(e.a[2]).w))
    if op == 'select':
        return select(completed(x, 1), completed(y, b), completed(e.a[2], b))
    if op == 'neg':
        return E('neg', (completed(x, b),), w)
    if op == 'not':
        return negate(completed(x, 1))
    if op in ('tr', 'zx', 'sx'):
        return {'tr': tr, 'zx': zx, 'sx': sx}[op](completed(x, min(b, x.w)), w)
    if op in ('add', 'sub'):
        return division(op, x, y, b) or binary(op, completed(x, b), completed(y, b))
    if op == 'mul' and c or op == 'shl' and c is not None:
        zeros = (c & -c).bit_length() - 1 if op == 'mul' else c
        return binary(op, completed(x, b - zeros), y) if zeros < b else const(0, w)
    if op == 'and' and c and c == -(c & -c) & MASK[w] and c & 1 == 0:                               # shifted down and up again
        k = const((c & -c).bit_length() - 1, 8)
        return binary('shl', completed(binary('shr', x, k), max(b - k.a, 1)), k)
    if op == 'and' and c is not None:
        return binary(op, completed(x, max(min(b, c.bit_length()), 1)), y)
    if op in ('shr', 'sar') and c is not None:
        if b + c > w:
            return binary(op, completed(x, w), y)
        while x.op == 'tr':                                                                     # what lies above does not count
            x = real(x.a[0])
        v = binary('shr', x, y)
        return fit(binary('shr', completed(x, b + c), y) if halved(v) else v)
    if op in ('mul', 'and', 'or', 'xor'):
        return binary(op, completed(x, b), completed(y, b))
    return e


def times(e):
    """(x, factor) of a multiple."""
    e = real(e)
    if e.op in ('mul', 'shl') and isc(real(e.a[1])):
        c = real(e.a[1]).a
        x, m = times(e.a[0])
        if e.w == 64 and x.op not in ('udiv', 'sdiv'):                                             # of others the steps say where something lies
            x, m = real(e.a[0]), 1
        k = m * (SIGN(c, e.w) if e.op == 'mul' else 1 << c)
        return x, SIGN(k & MASK[32], 32) if e.w == 32 else k
    return e, 1


def binary(op, x, y):
    x, y = as_int(x), as_int(y)
    w = x.w
    if op == 'sar' and w == 64 and y.op == 'const' and y.a <= 32 and x.op in ('add', 'shl') and x.t is None:      # (long)(int)(x + c) << n, the way compilers write it
        s, c = (x, 0) if x.op == 'shl' else (real(x.a[0]), real(x.a[1]).a if real(x.a[1]).op == 'const' else 1)
        if s.op == 'shl' and s.t is None and isc(real(s.a[1]), 32) and not c & MASK[32]:
            v = sx(binary('add', tr(s.a[0], 32), const(c >> 32, 32)), 64)
            return binary('shl', v, const(32 - y.a, 8)) if y.a < 32 else v
    if y.w != w and op not in ('shl', 'shr', 'sar', 'rol', 'ror'):
        y = tr(y, w) if y.w > w else zx(y, w)
    if x.op == 'const' and y.op == 'const':
        a, b = x.a, y.a
        s, n = SIGN(a, w), b & (w - 1)
        try:
            return const({'add': a + b, 'sub': a - b, 'mul': a * b, 'and': a & b, 'or': a | b, 'xor': a ^ b, 'shl': a << n, 'shr': a >> n, 'sar': s >> n,
                          'rol': a << n | a >> (w - n), 'ror': a >> n | a << (w - n)}[op], w)
        except KeyError:
            pass
    if x.op == 'const' and op in ('add', 'mul', 'and', 'or', 'xor'):
        x, y = y, x
    if x is y or x.op == y.op and x.op in ('param',) and x.a == y.a:
        if op in ('xor', 'sub'):
            return const(0, w)
        if op in ('and', 'or'):
            return x
    if y.op == 'const':
        v = y.a
        if op in ('add', 'sub', 'or', 'xor', 'shl', 'shr', 'sar', 'rol', 'ror') and v == 0:
            return x
        if op in ('shl', 'mul') and w == 32 and x.op in ('shl', 'mul') and isc(real(x.a[1])) and (op == 'mul' or v < 32):       # x * 5 << 1
            p, k = times(E(op, (x, y), w))
            k &= MASK[w]
            return E('mul', (p, const(k, w)), w) if k & (k - 1) or not k else E('shl', (p, const(k.bit_length() - 1, 8)), w) if k > 1 else p
        if op == 'and':
            if v == 0:
                return const(0, w)
            if v == MASK[w]:
                return x
            k = (v & -v).bit_length() - 1
            if k and v == -1 << k & MASK[w] and x.op == 'udiv' and isc(real(x.a[1])) and real(x.a[1]).a << k < 1 << w:          # x / 3 & ~3 is x / 12 * 4
                return binary('shl', E('udiv', (x.a[0], const(real(x.a[1]).a << k, w)), w), const(k, 8))
            if x.op == 'zx' and x.a[0].w in (8, 16, 32) and v == MASK[x.a[0].w]:
                return x
            for n in (8, 16, 32):
                if v == MASK[n] and n < w:
                    return zx(tr(x, n), w)
            if x.op == 'zx' and x.a[0].w == 1 and v & 1:
                return x
        if op == 'mul' and v in (0, 1):
            return x if v else const(0, w)
        if op == 'or' and v == MASK[w]:
            return const(v, w)
        if op == 'xor' and v == 1 and x.op == 'zx' and x.a[0].w == 1:
            return zx(negate(x.a[0]), w)
        if op == 'xor' and v == 1 and x.w == 1:
            return negate(x)
        if op == 'sub':
            return binary('add', x, const(-v, w))
        if op == 'add':
            if x.op == 'sp':
                return E('sp', x.a + SIGN(v, 64))
            if x.op == 'add' and isc(real(x.a[1])):
                return binary('add', x.a[0], const(real(x.a[1]).a + v, w))
        if op in ('shr', 'sar') and x.op == 'shl' and isc(real(x.a[1]), v) and w - v in (8, 16, 32):
            return (zx if op == 'shr' else sx)(tr(x.a[0], w - v), w)
        if op == 'shr' and x.op == 'cat' and v == 32:
            return zx(as_int(x.a[1]), 64)
        if op == 'shr' and w == 64 and v == 32:
            return zx(high(x), 64)
    p = real(x.a[0]) if op == 'shr' and x.op == 'tr' else x
    if op == 'shr' and y.op == 'const' and y.a and (p.op == 'mul' and isc(real(p.a[1])) and largest(p.a[0]) * real(p.a[1]).a <= MASK[w] or x.op == 'umulh'):
        a, m = (p.a[0], real(p.a[1]).a) if p.op == 'mul' else factor(x, 'umulh')
        d = divided(a, m, y.a + (64 if x.op == 'umulh' else 0), w) if a is not None else None
        if d is not None:
            return d
    if op == 'sar' and y.op == 'const' and 0 < y.a < w - 1:
        a = rounded(x, y.a)
        if a is not None:
            return divide('sdiv', a, 1 << y.a, w)
    if op in ('add', 'sub') and w in (32, 64) and x.op != 'const' and y.op != 'const' and (x.t is None or x.t.kind == 'prim' and x.t.value) or op in ('add', 'sub') and w == 32:
        (p, m), (q, n) = times(x), times(y)
        n = -n if op == 'sub' else n
        for u, i, v, j in ((p, m, q, n), (q, n, p, m)):                 # x - x / d * d
            t = real(u.a[0]) if u.op == 'tr' and w == 32 else u           # or its lower half
            if t.op in ('udiv', 'sdiv') and j == 1 and isc(real(t.a[1])) and SIGN(real(t.a[1]).a, t.w) == -i and (alike(t.a[0], v) if t is u else alike(tr(t.a[0], 32), v)):
                return tr(E(t.op[0] + 'rem', t.a, t.w), w)
        if alike(p, q) and p.op not in ('sp', 'const') and (p.t is None or p.w == 32):
            k = m + n
            return binary('shl', p, const(k.bit_length() - 1, 8)) if 0 < k <= MASK[w] and not k & (k - 1) else binary('mul', p, const(k, w))
        if op == 'sub' and y.op == 'and' and isc(real(y.a[1])) and (k := (-real(y.a[1]).a & MASK[w]).bit_length() - 1) > 0 and real(y.a[1]).a == -1 << k & MASK[w]:
            a = rounded(y.a[0], k)
            if a is not None and alike(a, x):
                return divide('srem', x, 1 << k, w)
        if op == 'sub' and x.op == 'and' and isc(real(x.a[1])) and (k := real(x.a[1]).a.bit_length()) and real(x.a[1]).a == (1 << k) - 1:         # (a + t & 7) - t
            a = rounded(x.a[0], k)
            if a is not None and rounding(y, a, k):
                return divide('srem', a, 1 << k, w)
        d = division(op, x, y, w)
        if d is not None:
            return d
        for u, v in ((x, y), (y, x)) if op == 'add' else ():         # ((a - t) / 2 + t): an unsigned division by a constant of one bit more than fits
            if u.op == 'shr' and isc(real(u.a[1]), 1) and real(u.a[0]).op == 'sub' and alike(real(u.a[0]).a[1], v):
                if w == 64:
                    a, m = factor(v, 'umulh')
                else:
                    a, m = scaled(real(v.a[0]).a[0], 'zx') if v.op == 'tr' and real(v.a[0]).op == 'shr' and isc(real(real(v.a[0]).a[1]), 32) else scaled(v.a[0], 'zx') if v.op == 'hi' else (None, 0)
                if a is not None and alike(a, real(u.a[0]).a[0]):
                    return E('long', (a, m + (1 << w), w + 1, E('add', (x, y), w)), w)
    if op == 'shl' and w == 64 and y.op == 'const' and x.op == 'add':        # the upper bits are pushed out: which shift it was does not show
        d = division('add', *map(real, x.a), 64 - y.a)
        if d is not None:
            return binary('shl', d, y)
    if op == 'shr' and x.op == 'long' and y.op == 'const':
        d = divisor(x.a[1], x.a[2] + y.a, 0, largest(x.a[0]))
        if d:
            return E('udiv', (x.a[0], const(d, w)), w)
    if x.op == 'long' or y.op == 'long':
        x, y = (v.a[3] if v.op == 'long' else v for v in (x, y))
    if x.w == 1 or y.w == 1:
        x, y = (zx(v, 8) if v.w == 1 else v for v in (x, y))
        w = x.w
    if op in ('and', 'or') and x.op == 'zx' == y.op and x.a[0].w == 1 == y.a[0].w:
        c = both(op, x.a[0], y.a[0])
        if c is not None:
            return zx(c, w)
    return E(op, (x, y), w)


def both(op, a, b):
    """Two conditions joined, where the pair has a name of its own."""
    if a.op == 'cmp' == b.op and a.a[1] is b.a[1] and a.a[2] is b.a[2]:
        pair = {a.a[0], b.a[0]}
        if op == 'and' and pair == {'fueq', 'ford'}:
            return E('cmp', ('feq', *a.a[1:]), 1)
        if op == 'or' and pair == {'fone', 'funo'}:
            return E('cmp', ('fne', *a.a[1:]), 1)
    return E(op, (a, b), 1)


def negate(c):
    c = real(c)
    if c.op == 'cmp':
        return E('cmp', (NOT[c.a[0]], *c.a[1:]), 1)
    if c.op == 'const':
        return const(1 - c.a, 1)
    if c.op == 'not':
        return c.a[0]
    return E('not', (c,), 1)


def compare(op, x, y):
    x, y = as_int(x), as_int(y)
    if y.w != x.w:
        y = tr(y, x.w) if y.w > x.w else zx(y, x.w)
    w = x.w
    if isc(x) and not isc(y):
        x, y, op = y, x, SWAP[op]
    if isc(x) and isc(y):
        a, b, s, u = x.a, y.a, SIGN(x.a, w), SIGN(y.a, w)
        return const({'eq': a == b, 'ne': a != b, 'slt': s < u, 'sle': s <= u, 'sgt': s > u, 'sge': s >= u, 'ult': a < b, 'ule': a <= b, 'ugt': a > b, 'uge': a >= b}[op], 1)
    if isc(y, 0):
        op = {'ugt': 'ne', 'ule': 'eq'}.get(op, op)
        if op in ('eq', 'ne') and (x.op == 'zx' and x.a[0].w == 1 or x.w == 1):
            c = x.a[0] if x.w > 1 else x
            return c if op == 'ne' else negate(c)
        if op in ('eq', 'ne') and x.op == 'zx':
            return compare(op, x.a[0], const(0, x.a[0].w))
        if op in ('eq', 'ne') and x.op == 'or' and w == 64 and all(real(v).t is not None and not real(v).t.value and real(v).t.kind != 'ptr' for v in x.a):
            p, q = (compare(op, real(v), const(0, 64)) for v in x.a)       # two objects tested at once
            return E('and' if op == 'eq' else 'or', (p, q), 1)
        if op == 'uge':
            return const(1, 1)
        if op == 'ult':
            return const(0, 1)
    if isc(y) and op in ('ult', 'ule', 'ugt', 'uge') and x.op in ('mul', 'add', 'ror'):
        d = divisible(op, x, y)
        if d is not None:
            return d
    if isc(y, 1) and x.op == 'zx' and x.a[0].w == 1 and op in ('eq', 'ne'):
        return x.a[0] if op == 'eq' else negate(x.a[0])
    if x.op == 'zx' and isc(y) and x.a[0].w >= 8 and y.a <= MASK[x.a[0].w] and op in ('eq', 'ne', 'ult', 'ule', 'ugt', 'uge'):
        return compare(op, x.a[0], const(y.a, x.a[0].w))
    if x.op == y.op == 'zx' and x.a[0].w == y.a[0].w >= 8 and op in ('eq', 'ne', 'ult', 'ule', 'ugt', 'uge'):
        return compare(op, x.a[0], y.a[0])
    if op in ('eq', 'ne') and x.op == 'sub' and isc(y, 0):
        return compare(op, x.a[0], x.a[1])
    if x is y:
        return const(op in ('eq', 'sle', 'sge', 'ule', 'uge'), 1)
    if op in ('eq', 'ne') and (x.op == 'sp' and y.op == 'const' or x.op == 'native' and isc(y, 0)):
        return const(op == 'ne', 1)
    return E('cmp', (op, x, y), 1)


def select(c, x, y):
    """x when c holds, else y."""
    c, x, y = real(c), real(x), real(y)
    if x is y:
        return x
    if c.op == 'const':
        return x if c.a else y
    if isc(x, 1) and isc(y, 0) and x.w >= 8:
        return zx(c, x.w)
    if isc(x, 0) and isc(y, 1) and x.w >= 8:
        return zx(negate(c), x.w)
    if x.op == 'zx' == y.op and real(x.a[0]).w == real(y.a[0]).w > 1:
        return zx(select(c, x.a[0], y.a[0]), x.w)
    if x.op == 'zx' and y.op == 'const' and y.a <= MASK[x.a[0].w] and x.a[0].w > 1:
        return zx(select(c, x.a[0], const(y.a, x.a[0].w)), x.w)
    if y.op == 'zx' and x.op == 'const' and x.a <= MASK[y.a[0].w] and y.a[0].w > 1:
        return zx(select(c, const(x.a, y.a[0].w), y.a[0]), y.w)
    if x.f != y.f:
        x, y = (as_float(x), as_float(y)) if (y if x.f else x).op in ('const', 'bits', 'float') else (as_int(x), as_int(y))
    return E('select', (c, x, y), x.w, x.f)


# ---- control flow --------------------------------------------------------------------------------
class Numbered:
    """Hashed by a number counted within its method, not by its place in memory: a set of them is walked in the same order every time."""
    __slots__ = ('serial',)
    last = 0

    def __new__(cls, *_, **__):
        self = object.__new__(cls)
        Numbered.last = self.serial = Numbered.last + 1
        return self

    def __hash__(self):
        return self.serial


class Block(Numbered):
    __slots__ = ('at', 'code', 'next', 'preds', 'end', 'defs', 'waiting', 'done', 'stmts', 'live', 'loop', 'writes', 'index', 'term', 'depth', 'dead', 'up', 'sure', 'casts', 'kind', 'part', 'check', 'within')

    def __init__(self, at):
        self.at, self.code, self.next, self.preds, self.end = at, [], [], [], None
        self.kind = self.part = None                                        # ('try' or 'hand', try block); the try block whose handler this code is
        self.reset()

    def reset(self):
        self.defs, self.waiting, self.done, self.stmts, self.live, self.term, self.dead, self.sure = {}, {}, False, [], set(), None, set(), []
        self.casts = []                                                     # (object, what `as` or a cast made of it) from here on
        self.check, self.within = None, ()                                  # (condition, error): the check at its end; the try blocks its error is raised in

    def __repr__(self):
        return f'<{self.at:x}>'
