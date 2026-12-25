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
        return fconst(struct.unpack('<f' if e.w == 32 else '<d', struct.pack('<I' if e.w == 32 else '<Q', e.a))[0], e.w)
    if e.op == 'bits':
        return e.a[0]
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
    return E('zx', (e,), w)


def sx(e, w):
    e = as_int(e)
    if e.w >= w:
        return tr(e, w)
    if e.op == 'const':
        return const(SIGN(e.a, e.w), w)
    if e.op == 'zx' and e.a[0].w < e.w:
        return zx(e.a[0], w)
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
    if e.op in ('add', 'sub', 'mul', 'and', 'or', 'xor') and w == 32 and e.w == 64 and not e.f and e.t is None:
        if e.lower is None:                                       # the low half of a sum needs only the low halves
            x, y = real(e.a[0]), real(e.a[1])
            e.lower = binary(e.op, tr(x, 32), tr(y, 32)) if all(v.t is None or v.op in ('zx', 'sx', 'phi') for v in (x, y)) else E('tr', (e,), 32)
        return e.lower
    if e.op == 'shl' and w == 32 and e.w == 64 and isc(real(e.a[1])) and real(e.a[1]).a < 32:
        return binary('shl', tr(e.a[0], 32), e.a[1])
    if e.op in ('shr', 'sar') and w == 32 and e.w == 64 and isc(real(e.a[1])):
        if e.lower is None:
            e.lower = quotient(e, real(e.a[1]).a) or E('tr', (e,), 32)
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


def scaled(e, ext):
    """(a, M) of a 64-bit product of an extended 32-bit value with a constant."""
    e = real(e)
    if e.op == 'mul' and isc(real(e.a[1])) and real(e.a[0]).op == ext and real(e.a[0]).a[0].w == 32:
        return real(real(e.a[0]).a[0]), SIGN(real(e.a[1]).a, 64)
    return None, 0


def divisor(m, n, bits):
    """d when multiplying by m and shifting by n divides every number of so many bits by d."""
    if m <= 0:
        return None
    d = ((1 << n) + m - 1) // m
    for d in (d, d - 1):
        rest = m * d - (1 << n)
        if d > 1 and (0 <= rest <= 1 << max(n - 32, 0) if bits == 32 else 0 < rest <= 1 << max(n - 31, 0)) and n >= 32:
            return d
    return None


def quotient(e, n):
    """An unsigned division compiled to a multiplication, as the division."""
    a, m = scaled(e.a[0], 'zx')
    if a is None or e.op != 'shr':
        return None
    d = divisor(m & MASK[64], n, 32)
    return E('udiv', (a, const(d, 32)), 32) if d else None


def signed_part(e):
    """(a, M, n) of floor(a * M / 2^n) as 32-bit value, before the correction for negative numbers."""
    e, more = real(e), 0
    if e.op == 'sar' and e.w == 32 and isc(real(e.a[1])):
        more, e = real(e.a[1]).a, real(e.a[0])
    if e.op == 'add' and e.w == 32:                                 # the constant was too large to be a positive one
        for x, y in ((e.a[0], e.a[1]), (e.a[1], e.a[0])):
            a, m, n = signed_part(x) if real(x).op in ('tr', 'hi') else (None, 0, 0)
            if a is not None and n == 32 and alike(a, y):
                return a, m + (1 << 32), n + more
        return None, 0, 0
    if e.op == 'tr' and real(e.a[0]).op in ('shr', 'sar') and isc(real(real(e.a[0]).a[1])):
        n = real(real(e.a[0]).a[1]).a
        a, m = scaled(real(e.a[0]).a[0], 'sx')
        if a is not None and n >= 32 and (real(e.a[0]).op == 'sar' or n == 32 or not more):
            return a, m, n + more
    if e.op == 'hi':
        a, m = scaled(e.a[0], 'sx')
        if a is not None:
            return a, m, 32 + more
    return None, 0, 0


def division(x, y):
    """x + y as a signed division, if that is what they are."""
    for p, q in ((x, y), (y, x)):
        a, m, n = signed_part(p)
        if a is None:
            continue
        q = real(q)
        sign = False
        if q.op == 'shr' and isc(real(q.a[1]), 31):
            sign = alike(q.a[0], a) or alike(q.a[0], p)
        elif q.op == 'tr' and real(q.a[0]).op == 'shr' and isc(real(real(q.a[0]).a[1]), 63):
            sign = alike(scaled(real(q.a[0]).a[0], 'sx')[0] or const(0), a) and scaled(real(q.a[0]).a[0], 'sx')[1] == m
        d = divisor(m, n, 31) if sign and m > 0 else None
        if d:
            return E('sdiv', (a, const(d, 32)), 32)
    return None


def divisor_of_long(m, n, signed, bits=64):
    """d when multiplying by m and dropping n bits divides every number of so many bits by d (for a negative one, once 1 is added)."""
    for d in range((1 << n) // m, (1 << n) // m + 2) if m > 0 else ():
        rest = m * d - (1 << n)
        most = (1 << n - 63) - (signed < 0 and (1 << 63) % d == d - 1) if signed else 1 << n - bits    # by -d the smallest number counts too, one further out
        if 1 < d < 1 << 63 and (signed and 1 or 0) <= rest <= most:
            return d
    return None


def factor(e, op):
    """(a, M) of the upper half of a product of two 64-bit numbers, one of them a constant."""
    e = real(e)
    if e.op == op:
        for a, m in (e.a, e.a[::-1]):
            if isc(real(m)):
                return real(a), real(m).a & MASK[64]
    return None, 0


def long_division(x, y):
    """x + y as a signed division of a 64-bit number by a constant, if that is what they are."""
    for p, q in ((x, y), (y, x)):
        q, n, top = real(q), 64, real(p)
        if q.op != 'shr' or not isc(real(q.a[1]), 63):
            continue
        if top.op == 'sar' and isc(real(top.a[1])):
            n, top = n + real(top.a[1]).a, real(top.a[0])
        a, m = factor(top, 'smulh')
        m = SIGN(m, 64)
        for u, v in (top.a, top.a[::-1]) if a is None and top.op == 'add' else (top.a,) if a is None and top.op == 'sub' else ():
            a, m = factor(u, 'smulh')                                   # the constant was too large: the number itself is added, or taken away
            if a is not None and alike(a, v):
                m = SIGN(m, 64) + (1 << 64 if top.op == 'add' else -1 << 64)
                break
            a = None
        d = divisor_of_long(abs(m), n, m > 0 or -1) if a is not None and any(alike(q.a[0], v) for v in ((a, p, top) if m > 0 else (p, top))) else None
        if d:
            return E('sdiv', (a, const(d if m > 0 else -d, 64)), 64)
    return None


def times(e):
    """(x, factor) of a multiple."""
    e = real(e)
    if e.op == 'mul' and isc(real(e.a[1])):
        return real(e.a[0]), SIGN(real(e.a[1]).a, e.w)
    if e.op == 'shl' and isc(real(e.a[1])):
        return real(e.a[0]), 1 << real(e.a[1]).a
    return e, 1


def known_bits(e):
    """An upper bound of a value, as a number of bits."""
    e = real(e)
    if e.op == 'const':
        return e.a.bit_length()
    if e.op == 'zx':
        return known_bits(e.a[0])
    if e.op == 'and':
        return min(known_bits(e.a[0]), known_bits(e.a[1]))
    if e.op == 'shr' and isc(real(e.a[1])):
        return max(known_bits(e.a[0]) - e.a[1].a, 0)
    return e.w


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
        if op == 'and':
            if v == 0:
                return const(0, w)
            if v == MASK[w]:
                return x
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
                return binary('add', x.a[0], const(x.a[1].a + v, w))
        if op in ('shr', 'sar') and x.op == 'shl' and isc(x.a[1], v) and w - v in (8, 16, 32):
            return (zx if op == 'shr' else sx)(tr(x.a[0], w - v), w)
        if op == 'shr' and x.op == 'cat' and v == 32:
            return zx(as_int(x.a[1]), 64)
        if op == 'shr' and w == 64 and v == 32:
            return zx(high(x), 64)
    if op in ('add', 'sub') and w in (32, 64) and x.op != 'const' and y.op != 'const' and x.t is None or op in ('add', 'sub') and w == 32:
        (p, m), (q, n) = times(x), times(y)
        n = -n if op == 'sub' else n
        if q.op in ('udiv', 'sdiv') and w == 32 and m == 1 and isc(real(q.a[1])) and real(q.a[1]).a == -n and alike(q.a[0], p):
            return E(q.op[0] + 'rem', q.a, w)
        if p.op in ('udiv', 'sdiv') and w == 32 and n == 1 and isc(real(p.a[1])) and real(p.a[1]).a == -m and alike(p.a[0], q):
            return E(p.op[0] + 'rem', p.a, w)
        if alike(p, q) and p.op not in ('sp', 'const') and (p.t is None or p.w == 32):
            return binary('shl', p, const((m + n).bit_length() - 1, 8)) if m + n > 0 and not (m + n) & (m + n - 1) else binary('mul', p, const(m + n, w))
        if op == 'add' and w == 64:
            d = long_division(x, y)
            if d is not None:
                return d
        if op == 'add' and w == 64:
            for u, v in ((x, y), (y, x)):                          # ((a - t) / 2 + t): an unsigned division by a constant of 65 bits
                if u.op == 'shr' and isc(real(u.a[1]), 1) and real(u.a[0]).op == 'sub' and alike(real(u.a[0]).a[1], v):
                    a, m = factor(v, 'umulh')
                    if a is not None and alike(a, real(u.a[0]).a[0]):
                        return E('long', (a, m + (1 << 64), 65, E('add', (x, y), 64)), 64)
        if op == 'add' and w == 32 and x.op == 'tr' == y.op and real(x.a[0]).w == 64 == real(y.a[0]).w:
            for u, v in ((x, y), (y, x)):                          # only the lower half of the result is asked for: which shift it was does not show there
                u, v = real(u.a[0]), real(v.a[0])
                if u.op == 'shr' and isc(real(u.a[1])) and real(u.a[1]).a <= 32:
                    u = E('sar', u.a, 64)
                d = long_division(u, v)
                if d is not None:
                    return tr(d, 32)
        if op == 'add' and w == 32:
            d = division(x, y)
            if d is not None:
                return d
            for u, v in ((x, y), (y, x)):                          # ((a - t) / 2 + t): an unsigned division by a constant of 33 bits
                if u.op == 'shr' and isc(real(u.a[1]), 1) and real(u.a[0]).op == 'sub' and alike(real(u.a[0]).a[1], v):
                    a, m = scaled(real(v.a[0]).a[0], 'zx') if v.op == 'tr' and real(v.a[0]).op == 'shr' and isc(real(real(v.a[0]).a[1]), 32) else scaled(v.a[0], 'zx') if v.op == 'hi' else (None, 0)
                    if a is not None and alike(a, real(u.a[0]).a[0]):
                        return E('long', (a, m + (1 << 32), 33, E('add', (x, y), 32)), 32)
    if op == 'shl' and w == 64 and y.op == 'const' and x.op == 'add':
        for u, v in (x.a, x.a[::-1]):                                  # the upper bits are pushed out: which shift it was does not show
            u = real(u)
            if u.op == 'shr' and isc(real(u.a[1])) and real(u.a[1]).a <= y.a:
                d = long_division(E('sar', u.a, 64), v)
                if d is not None:
                    return binary('shl', d, y)
    if op == 'shr' and x.op == 'umulh' and y.op == 'const':
        a, m = factor(x, 'umulh')
        d = divisor_of_long(m, 64 + y.a, False, min(known_bits(a), 64)) if a is not None else None
        if d and a.op == 'shr' and isc(real(a.a[1])) and d << real(a.a[1]).a < 1 << 63:                # the zeros at the divisor's end were taken off first
            return E('udiv', (a.a[0], const(d << real(a.a[1]).a, 64)), 64)
        if d:
            return E('udiv', (a, const(d, 64)), 64)
    if op == 'shr' and x.op == 'long' and x.w == 64 and y.op == 'const':
        d = divisor_of_long(x.a[1], x.a[2] + y.a, False)
        if d:
            return E('udiv', (x.a[0], const(d, 64)), 64)
    if op == 'shr' and x.op == 'long' and x.w == 32 and y.op == 'const':
        d = divisor(x.a[1], x.a[2] + y.a, 32)
        if d:
            return E('udiv', (x.a[0], const(d, 32)), 32)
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
