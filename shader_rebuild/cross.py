"""OpenGL and Metal programs of a build, back to HLSL.

Unity makes both from the Direct3D program with one tool, so both are plain C-like text in a narrow
style. This reads that text with its types and writes the same statements as HLSL: resources keep
their Unity names, matrices come back as matrices, and inputs and outputs get their semantics.

Anything outside that style raises Unsupported; the shader then keeps its properties only.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field, replace

import bits

TOKEN = re.compile(r'\s+|//[^\n]*|/\*.*?\*/|(?P<num>0[xX][0-9a-fA-F]+[uU]?|(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?[uUfFhH]?)|(?P<id>[A-Za-z_][\w]*(?:::[A-Za-z_]\w*)*)|(?P<op>\[\[|\]\]|<<=|>>=|\+\+|--|&&|\|\||<<|>>|[-+*/%&|^<>=!]=|[-+*/%&|^<>=!~?:;,.(){}\[\]])', re.S)
BINARY = [('||',), ('&&',), ('|',), ('^',), ('&',), ('==', '!='), ('<', '>', '<=', '>='), ('<<', '>>'), ('+', '-'), ('*', '/', '%')]
SKIP = {'highp', 'mediump', 'lowp', 'precise', 'const', 'invariant', 'readonly', 'writeonly', 'coherent', 'restrict', 'smooth', 'constant', 'device', 'thread', 'UNITY_UNIFORM', 'volatile'}
RENAMED = {'fract': 'frac', 'mix': 'lerp', 'inversesqrt': 'rsqrt', 'roundEven': 'round', 'rint': 'round', 'fma': 'mad', 'dFdx': 'ddx', 'dFdy': 'ddy', 'dfdx': 'ddx', 'dfdy': 'ddy', 'dFdxCoarse': 'ddx_coarse', 'dFdyCoarse': 'ddy_coarse',
           'dFdxFine': 'ddx_fine', 'dFdyFine': 'ddy_fine', 'bitCount': 'countbits', 'popcount': 'countbits', 'bitfieldReverse': 'reversebits', 'reverse_bits': 'reversebits', 'findMSB': 'firstbithigh', 'findLSB': 'firstbitlow',
           'fmod': 'fmod', 'isnan': 'isnan', 'isinf': 'isinf', 'atan2': 'atan2'}
SAME = {'abs', 'acos', 'asin', 'atan', 'ceil', 'clamp', 'cos', 'cosh', 'cross', 'exp', 'exp2', 'floor', 'log', 'log2', 'max', 'min', 'normalize', 'pow', 'reflect', 'round', 'rsqrt', 'saturate', 'sign', 'sin', 'sinh', 'sqrt', 'tan', 'tanh', 'trunc', 'step', 'smoothstep', 'ldexp'}
COMPARED = {'lessThan': '<', 'greaterThan': '>', 'lessThanEqual': '<=', 'greaterThanEqual': '>=', 'equal': '==', 'notEqual': '!='}
BITS = {'floatBitsToInt': ('asint', 'int'), 'floatBitsToUint': ('asuint', 'uint'), 'intBitsToFloat': ('asfloat', 'float'), 'uintBitsToFloat': ('asfloat', 'float')}
HELPERS = {
    'gl_insert': 'uint gl_insert(uint base, uint v, int at, int n) { uint m = n >= 32 ? 0xffffffffu : ((1u << n) - 1u) << at; return n == 0 ? base : (base & ~m) | ((v << at) & m); }\nint gl_insert(int base, int v, int at, int n) { return asint(gl_insert(asuint(base), asuint(v), at, n)); }',
    'gl_extract': 'uint gl_extract(uint v, int at, int n) { return n == 0 ? 0u : (v << (32 - n - at)) >> (32 - n); }\nint gl_extract(int v, int at, int n) { return n == 0 ? 0 : (v << (32 - n - at)) >> (32 - n); }',
    'gl_field': 'uint gl_field(uint w, uint o, uint v) { w &= 31u; o &= 31u; return w == 0u ? 0u : w + o < 32u ? (v << (32u - w - o)) >> (32u - w) : v >> o; }\nint gl_field(uint w, uint o, int v) { w &= 31u; o &= 31u; return w == 0u ? 0 : w + o < 32u ? (v << (32u - w - o)) >> (32u - w) : v >> o; }',
    'gl_pack_half': 'uint gl_pack_half(float2 v) { return f32tof16(v.x) | f32tof16(v.y) << 16; }',
    'gl_unpack_half': 'float2 gl_unpack_half(uint v) { return float2(f16tof32(v), f16tof32(v >> 16)); }',
    'gl_wide': 'uint64_t gl_long(double x) { uint l, h; asuint(x, l, h); return (uint64_t)h << 32 | l; }\ndouble gl_double(uint64_t x) { return asdouble((uint)x, (uint)(x >> 32)); }\ndouble gl_double(int64_t x) { return gl_double((uint64_t)x); }',
    'gl_mul_high': 'uint gl_mul_high(uint a, uint b) { uint l = (a & 0xffffu) * (b & 0xffffu), m = (a >> 16) * (b & 0xffffu) + (l >> 16), n = (a & 0xffffu) * (b >> 16) + (m & 0xffffu); return (a >> 16) * (b >> 16) + (m >> 16) + (n >> 16); }\nint gl_mul_high(int a, int b) { return asint(gl_mul_high(asuint(a), asuint(b))) - (a < 0 ? b : 0) - (b < 0 ? a : 0); }',
    'gl_mod': '\n'.join(f'{t} gl_mod({t} a, {t} b) {{ return a - b * floor(a / b); }}' for t in ('float', 'float2', 'float3', 'float4')),
    'gl_column': 'float4 gl_column(float4x4 m, uint i) { return float4(m[0][i], m[1][i], m[2][i], m[3][i]); }',
}
SAMPLER = re.compile(r'(?P<k>[iu]?)(?P<w>sampler|image|texture|depth)(?P<d>1D|2D|3D|Cube|Buffer|2d|3d|cube)(?P<ms>MS|_ms)?(?P<a>Array|_array)?(?P<s>Shadow)?$')
COORDS = {'1D': 1, '2D': 2, '3D': 3, 'Cube': 3, 'Buffer': 1}
AXES = 'xyzw'


class Unsupported(Exception):
    pass


@dataclass
class T:
    base: str                       # float int uint bool, or a struct, texture ... name
    n: int = 1
    dims: tuple = ()
    kind: str = 'num'               # num, struct, tex, sampler, void
    info: dict = field(default_factory=dict)
    low: str = field(default='', compare=False)         # `min16float` and kin: what is declared and converted to
    thin: bool = field(default=False, compare=False)    # HLSL computes it at reduced precision, though the program does not ask for it

    @property
    def text(self):
        return (self.low or self.base) + (str(self.n) if self.n > 1 else '')


@dataclass
class E:
    text: str
    t: T
    atom: bool = True
    special: tuple = ()

    @property
    def p(self):
        return self.text if self.atom else f'({self.text})'


def num(base, n=1):
    return T(base, n)


# What each language calls reduced precision, and the HLSL type that compiles to it again.
QUALIFIED = {('mediump', 'float'): 'min16float', ('mediump', 'int'): 'min16int', ('mediump', 'uint'): 'min16uint',
             ('lowp', 'float'): 'min10float', ('lowp', 'int'): 'min16int', ('lowp', 'uint'): 'min16uint'}
NARROW = {'half': 'min16float', 'short': 'min16int', 'ushort': 'min16uint'}


def half_holds(text):
    """Whether a literal is the same number at 16 bits."""
    try:
        v = float(text.rstrip('u'))
        return struct.unpack('<e', struct.pack('<e', v))[0] == v
    except (ValueError, OverflowError):
        return False


def inherited(to, args):
    """A GLSL constructor has the precision of what goes into it: the HLSL one must say so, or it converts up."""
    named = [a for a in args if not LITERAL.fullmatch(a.text)]
    low = QUALIFIED.get(('mediump', to.base))
    if low and named and all(a.t.low for a in named) and all(half_holds(a.text) for a in args if a not in named):
        return replace(to, low=low)
    return to


def constant(e):
    """Whether an operand is made of literals that keep their value at 16 bits."""
    m = re.fullmatch(r'(?:(?:float|int|uint)[234])?\((.*)\)', e.text)
    return all(LITERAL.fullmatch(x) and half_holds(x) for x in (m[1].split(', ') if m else [e.text]))


def matched(a, b):
    """Two operands and the precision of their operation. A constant takes the other side's: `float3(..)` is full."""
    low = a.t.low or b.t.low
    if not low or not all(x.t.low or constant(x) for x in (a, b)):
        return a, b, ''
    a, b = (x if x.t.low or not x.text[0].isalpha() else E(f'min16{x.text}', replace(x.t, low=low), x.atom) for x in (a, b))
    return a, b, low


def joined(args):
    """The precision of what is computed from `args`: reduced if all of them are, or are literals that fit."""
    low = next((a.t.low for a in args if a.t.low), '')
    if low and all(a.t.low or constant(a) for a in args):
        return {'low': low, 'thin': False}
    narrow = [a.t.low or a.t.thin for a in args]
    return {'low': '', 'thin': any(narrow) and all(n or LITERAL.fullmatch(a.text) for n, a in zip(narrow, args))}


def widened(e):
    """`e` said to be read at full precision. The mark goes again (`kept_bits`) unless the bits are asked for: `asuint` takes
    no 16 bit floats."""
    return E(f'gl_full{e.t.n}({e.text})', num('float', e.t.n)) if (e.t.low or e.t.thin) and e.t.base == 'float' and e.t.kind == 'num' else e


def signs(x):
    """`sign` of a float: an integer in HLSL, which `asuint` would take for the bits."""
    return E(f'gl_full{x.t.n}(sign({x.text}))', num('float', x.t.n))


def chosen(c, a, b):
    """A selection. Each value may be read for its bits alone, so both say when they are wider than HLSL takes them for."""
    how = joined([a, b])
    if not how['low']:
        a, b, how = widened(a), widened(b), {}
    return E(f'{c.p} ? {a.p} : {b.p}', replace(num(a.t.base, max(a.t.n, b.t.n)), **how), False)


def said(e):
    """The text of an integer with its type, for a function that there is for both kinds."""
    return f'({e.t.base}){e.p}' if e.t.low or LITERAL.fullmatch(e.text) else e.text


FULL = re.compile(r'gl_full([1234])\(')


def without_marks(text):
    """The marks of `widened` become a conversion inside `asuint` and nothing elsewhere."""
    while m := FULL.search(text):
        end = bits.closing(text, m.end() - 1)
        inner = text[m.end():end]
        whole = re.match(r'\w*\(', inner)
        plain = re.fullmatch(r'[\w.]+', inner) or whole and bits.closing(inner, whole.end() - 1) == len(inner) - 1
        if text[:m.start()].endswith('asuint('):
            inner = f'({num("float", int(m[1])).text}){inner if plain else f"({inner})"}'
        elif not plain and not re.match(r'.*(= |[(,] ?)$', text[:m.start()].rsplit('\n', 1)[-1]):
            inner = f'({inner})'
        text = text[:m.start()] + inner + text[end + 1:]
    return text


LITERAL = re.compile(r'-?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?u?')
BY_BITS = re.compile(r'asfloat\(0x([0-9a-f]{8})u\)')


def real(value):
    """A literal that must be written by its bits, because a compiler would not keep them (a denormal, -0.0), or None."""
    if abs(value) > 1.2e-38 or value == 0.0 and str(value) != '-0.0':
        return None
    word, = struct.unpack('<I', struct.pack('<f', value))
    return E(f'asfloat(0x{word:08x}u)', num('float')) if word and not word & 0x7f800000 else None





def lowered(t, words):
    """`t` with the precision that a GLSL declaration's qualifiers give it."""
    for word in words:
        low = QUALIFIED.get((word, t.info['base'] if t.kind == 'tex' else t.base))
        if low:
            return replace(t, info={**t.info, 'low': low}) if t.kind == 'tex' else replace(t, low=low) if t.kind == 'num' else t
    return t


def number_type(word):
    """T of a scalar, vector or matrix type name in either language, or None."""
    m = re.fullmatch(r'(b|i|u|d)?vec([234])', word)
    if m:
        return num({None: 'float', 'b': 'bool', 'i': 'int', 'u': 'uint'}.get(m[1], 'float'), int(m[2]))
    m = re.fullmatch(r'(float|int|uint|bool|half|short|ushort)([234])?', word)
    if m:
        t = num({'short': 'int', 'ushort': 'uint'}.get(m[1], m[1]), int(m[2] or 1))
        return replace(t, low=NARROW[m[1]]) if m[1] in NARROW else t
    return None


def sampled_twice(hlsl):
    """Whether a block samples a texture twice in the same way. A compiler keeps one of two such calls unless their sampler
    states differ, and OpenGL code names no sampler states: the recovered program takes the texture's own for both."""
    seen = {}                                                   # the right side of a sampling statement -> the names it reads
    for line in hlsl.split('\n'):
        m = re.fullmatch(r'\s*(\w+)(?:\.[xyzw]+)? = (.*);', line)
        if not m:
            seen.clear()                                        # the end of a block, or a statement that is not followed
            continue
        call = re.search(r'\.(Sample|Gather)\w*\(', m[2])
        if call and m[2] in seen:
            return True
        seen = {k: v for k, v in seen.items() if m[1] not in v}
        if call:
            read = set(re.findall(r'(?<![\w.])[A-Za-z_]\w*', m[2]))
            if m[1] not in read:
                seen[m[2]] = read
    return False


# ---- preprocessor -------------------------------------------------------------------------------
def section(text, name):
    """The part of an OpenGL program between `#ifdef NAME` and its `#endif`, or None."""
    out, depth = [], 0
    for line in text.split('\n'):
        s = line.strip()
        if not depth:
            depth = int(s == f'#ifdef {name}')
            continue
        depth += s.startswith('#if') - s.startswith('#endif')
        if not depth:
            return '\n'.join(out)
        out.append(line)
    return None


def preprocess(text, defines):
    defines = {'HLSLCC_ENABLE_UNIFORM_BUFFERS': '1', 'UNITY_SUPPORTS_UNIFORM_LOCATION': '1', 'GL_FRAGMENT_PRECISION_HIGH': '1', '__METAL_VERSION__': '240', **defines}
    macros, out, on = {}, [], [True]

    def known(n):
        return n in defines or n in macros or re.match(r'GL_(ARB|EXT|OES)_', n) is not None

    def true(e):
        e = re.sub(r'defined\s*\(?\s*(\w+)\s*\)?', lambda m: str(int(known(m[1]))), e.split('//')[0])
        e = re.sub(r'[A-Za-z_]\w*', lambda m: defines.get(m[0], '0'), e).replace('&&', ' and ').replace('||', ' or ')
        e = re.sub(r'!(?!=)', ' not ', e)
        if not re.fullmatch(r'[\d\s()<>=!+*/%-]*(?:(?:and|or|not)[\d\s()<>=!+*/%-]*)*', e):
            raise Unsupported(f'preprocessor condition {e}')
        return bool(eval(e, {'__builtins__': {}}))  # noqa: S307 -- digits and operators only, checked above
    taken = [True]
    for line in text.split('\n'):
        s = line.strip()
        if s.startswith('#'):
            w, _, rest = s[1:].strip().partition(' ')
            rest = rest.strip()
            if w in ('if', 'ifdef', 'ifndef'):
                v = on[-1] and (true(rest) if w == 'if' else known(rest) == (w == 'ifdef'))
                on.append(v)
                taken.append(v or not on[-2])
            elif w in ('else', 'elif'):
                v = not taken[-1] and on[-2] and (w == 'else' or true(rest))
                on[-1], taken[-1] = v, taken[-1] or v
            elif w == 'endif':
                on.pop()
                taken.pop()
            elif w == 'define' and on[-1]:
                m = re.match(r'(\w+)(?:\(([^)]*)\))?\s*(.*)', rest)
                if m[2] is not None:
                    macros[m[1]] = ([a.strip() for a in m[2].split(',')], m[3])
                else:
                    defines.setdefault(m[1], m[3])
            continue
        if not on[-1]:
            continue
        for k, (args, body) in macros.items():
            if k in line:
                line = re.sub(r'\b%s\(([^()]*)\)' % k, lambda m: re.sub(r'\b(\w+)\b', lambda w: dict(zip(args, (x.strip() for x in m[1].split(',')))).get(w[1], w[1]), body), line)
        for k, v in defines.items():
            if v and k in line and k not in v:
                line = re.sub(r'\b%s\b' % k, lambda m: v, line)
        out.append(line)
    return '\n'.join(out)


def tokens(text):
    out, at = [], 0
    while at < len(text):
        m = TOKEN.match(text, at)
        if not m:
            raise Unsupported(f'character {text[at]!r}')
        if m.lastgroup:
            out.append(m[0])
        at = m.end()
    return out


@dataclass
class Resource:
    name: str
    kind: str                       # tex, sampler, buffer, raw, uniform, block
    text: str
    rw: bool = False


@dataclass
class Port:
    name: str                       # variable in the program
    semantic: str
    t: T
    how: str = ''                   # nointerpolation, centroid ...
    order: int = 0


class Program:
    """One stage's text, translated. `hlsl(entry)` gives the file."""

    inherits = False
    counts_signed = False
    widened = False                     # whether a value the program computes at reduced precision comes back at full
    early = False                       # a pixel hidden by the depth buffer does not run at all: what it would write to buffers stays out

    def __init__(self, text, stage, defines=None):
        self.stage = stage
        self.tok = tokens(preprocess(text, defines or {}))
        self.at = 0
        self.structs, self.scope, self.functions = {}, [{}], {}
        self.resources, self.inputs, self.outputs = {}, [], []
        self.lines, self.globals, self.helpers = [], [], set()
        self.depth, self.compare, self.sampled = 0, set(), set()
        self.used, self.group = set(), None
        self.builtin = {}
        self.input_shape, self.output_shape, self.instances, self.max_vertices = None, None, 1, None
        self.tess, self.points, self.patches, self.builtins, self.incoming, self.reach, self.agreed = {}, 0, [], set(), set(), 0, []

    # ---- tokens
    def peek(self, k=0):
        return self.tok[self.at + k] if self.at + k < len(self.tok) else ''

    def next(self):
        self.at += 1
        return self.tok[self.at - 1] if self.at <= len(self.tok) else ''

    def take(self, x):
        if self.peek() == x:
            self.at += 1
            return True
        return False

    def need(self, x):
        got = self.next()
        if got != x:
            raise Unsupported(f'{got!r} where {x!r} was expected, before {" ".join(self.tok[self.at:self.at + 8])}')

    def look(self, name):
        for s in reversed(self.scope):
            if name in s:
                return s[name]
        return None

    def skip_group(self, a, b):
        depth = 0
        while True:
            t = self.next()
            depth += (t == a) - (t == b)
            if not depth:
                return
            if not t:
                raise Unsupported('unbalanced brackets')

    # ---- types
    def type_of(self, word):
        t = number_type(word)
        if t:
            return t
        if word in self.structs:
            return T(word, 1, (), 'struct')
        if word == 'void':
            return T('void', 1, (), 'void')
        if word in ('sampler', 'samplerState'):
            return T('SamplerState', 1, (), 'sampler')
        m = SAMPLER.match(word)
        if m:
            d = {'2d': '2D', '3d': '3D', 'cube': 'Cube'}.get(m['d'], m['d'])
            return T(word, 1, (), 'tex', dict(dim=d, array=bool(m['a']), ms=bool(m['ms']), shadow=bool(m['s']) or m['w'] == 'depth', image=m['w'] == 'image', base={'i': 'int', 'u': 'uint'}.get(m['k'], 'float')))
        return None

    def dims(self):
        out = []
        while self.take('['):
            if self.take(']'):
                out.append(0)
                continue
            e = self.expression()
            self.need(']')
            try:
                out.append(int(re.sub(r'[uU]$', '', e.text), 0))
            except ValueError:
                raise Unsupported(f'array size {e.text}') from None
        return tuple(out)

    def field(self, name, t):
        """HLSL declaration of a member or variable, matrices put back together."""
        m = re.fullmatch(r'hlslcc_mtx(\d)x(\d)(\w+)', name)
        if m:
            rows, cols = int(m[1]), int(m[2])
            count = t.dims[0] // cols if t.dims else 1
            return f'{t.low or t.base}{rows}x{cols} {m[3]}' + (f'[{count}]' if count > 1 else ''), m[3]
        return f'{t.text} {name}' + ''.join(f'[{d}]' for d in t.dims), name

    # ---- expressions
    def expression(self):
        e = self.binary(0)
        if self.take('?'):
            a = self.expression()
            self.need(':')
            b = self.expression()
            return chosen(e, a, b)
        return e

    def binary(self, level):
        if level == len(BINARY):
            return self.unary()
        a = self.binary(level + 1)
        while self.peek() in BINARY[level]:
            op = self.next()
            b = self.binary(level + 1)
            n = max(a.t.n, b.t.n)
            base = 'bool' if op in ('==', '!=', '<', '>', '<=', '>=', '&&', '||') else a.t.base
            a, b, low = matched(a, b) if self.inherits else (a, b, '')
            how = {} if base == 'bool' else joined([a, b])
            a = E(f'{a.p} {op} {b.p}', replace(num(base, n), low='' if base == 'bool' else low, thin=not low and bool(how.get('low') or how.get('thin'))), False)
        return a

    def unary(self):
        op = self.peek()
        if op in ('-', '+', '!', '~'):
            self.next()
            e = self.unary()
            word = BY_BITS.fullmatch(e.text)
            if word and op == '-':                                      # the sign is one of the bits
                return E(f'asfloat(0x{int(word[1], 16) ^ 0x80000000:08x}u)', e.t)
            return E(f'{op}{e.p}', num('bool', e.t.n) if op == '!' else replace(num(e.t.base, e.t.n), low=e.t.low, thin=e.t.thin), False)
        if op in ('++', '--'):
            self.next()
            e = self.unary()
            return E(f'{op}{e.p}', e.t, False)
        if op == '(' and self.peek(2) == ')' and number_type(self.peek(1)):          # a cast, Metal
            self.next()
            t = number_type(self.next())
            self.next()
            e = self.unary()
            return E(f'({t.text}){e.p}', t, False)
        return self.postfix(self.primary())

    def args(self, close=')'):
        out = []
        if self.take(close):
            return out
        while True:
            out.append(self.expression())
            if self.take(close):
                return out
            self.need(',')

    def primary(self):
        t = self.next()
        if t == '(':
            e = self.expression()
            self.need(')')
            return E(e.text, e.t, e.atom, e.special) if e.atom else E(f'({e.text})', e.t)
        if t == '{':
            items = self.args('}')
            return E('{' + ', '.join(i.text for i in items) + '}', items[0].t if items else num('float'))
        if t and (t[0].isdigit() or t[0] == '.'):
            low = t.lower()
            if low.startswith('0x'):
                if low.endswith('u'):
                    return E(low, num('uint'))
                v = int(low, 16)                        # HLSL reads a hexadecimal literal as unsigned: Metal's `0x3<i` must not
                return E(str(v), num('int')) if v < 1 << 31 else E(f'int({low})', num('int'))
            if low.endswith('u'):
                return E(low, num('uint'))
            if re.search(r'[.e]', low) or low[-1] in 'fh':
                low = low.rstrip('fh')
                return real(float(low)) or E(low if re.search(r'[.e]', low) else low + '.0', num('float'))
            return E(low, num('int'))
        if not re.match(r'[A-Za-z_]', t):
            raise Unsupported(f'{t!r} in an expression, before {" ".join(self.tok[self.at:self.at + 8])}')
        if t in ('true', 'false'):
            return E(t, num('bool'))
        if t == 'as_type':
            self.need('<')
            to = number_type(self.next())
            self.need('>')
            self.need('(')
            e, = self.args()
            if to == num('half', 2) and e.t.base == 'uint' or to == num('uint') and e.t == num('half', 2):
                h = 'gl_unpack_half' if to.n == 2 else 'gl_pack_half'
                self.helpers.add(h)
                return E(f'{h}({e.text})', to)
            if to is None or to.n != e.t.n:
                raise Unsupported('as_type between sizes')
            return e if to.base == e.t.base else E(f'as{to.base}({e.text})', num(to.base, e.t.n))
        if self.peek() == '(':
            self.next()
            to = number_type(t)
            return self.built(to, self.args()) if to else self.call(t, self.args())
        v = self.look(t)
        if v is None:
            if '::' in t:
                return E(t, T(t, 1, (), 'void'))
            raise Unsupported(f'unknown name {t}')
        self.used.add(t)
        return v

    def built(self, to, args):
        to = inherited(to, args) if self.inherits else to
        if len(args) == 1:
            a = args[0]
            if a.t.base == to.base and a.t.n == to.n and (self.inherits or a.t.low == to.low):    # Metal's `int(short)` widens
                return a
            return E(f'({to.text}){a.p}', to, False)
        have = 0
        for i, a in enumerate(args):
            have += a.t.n
        if have > to.n:                                    # GLSL lets the last argument be longer
            last = args[-1]
            keep = to.n - (have - last.t.n)
            args = [*args[:-1], E(f'{last.p}.{AXES[:keep]}', num(last.t.base, keep))]
        elif have < to.n:
            raise Unsupported('constructor with too few values')
        return E(f'{to.text}({", ".join(a.text for a in args)})', to)

    def postfix(self, e):
        while True:
            t = self.peek()
            if t == '[':
                self.next()
                i = self.expression()
                self.need(']')
                e = self.index(e, i)
            elif t == '.':
                self.next()
                e = self.member(e, self.next())
            elif t in ('++', '--'):
                self.next()
                e = E(f'{e.p}{t}', e.t)
            else:
                return e

    def index(self, e, i):
        if e.special and e.special[0] == 'matrix':
            _, rows, cols, count = e.special
            if re.fullmatch(r'\d+|0x[0-9a-f]+', i.text):
                k = int(i.text, 0)
                m = e.text + (f'[{k // cols}]' if count > 1 else '')
                pick = f'{m}.' + ''.join(f'_m{r}{k % cols}' for r in range(rows))
                return E(pick if rows == 4 else f'float4({pick}, {", ".join(["0.0"] * (4 - rows))})', num('float', 4))
            if rows != 4 or cols != 4:
                raise Unsupported('computed column of a small matrix')
            self.helpers.add('gl_column')
            m = f'{e.text}[uint({i.text}) / 4u]' if count > 1 else e.text
            return E(f'gl_column({m}, uint({i.text}) % 4u)', num('float', 4))
        if e.special and e.special[0] == 'raw':
            return E(f'{e.text}.Load(int({i.text}) * 4)', num('uint'), True, ('rawitem', e.text, f'int({i.text}) * 4'))
        if e.t.dims:
            return E(f'{e.text}[{i.text}]', T(e.t.base, e.t.n, e.t.dims[1:], e.t.kind, e.t.info), True, ('at',))
        if e.t.n > 1:
            return E(f'{e.p}[{i.text}]', replace(num(e.t.base), low=e.t.low, thin=e.t.thin))
        raise Unsupported(f'index into {e.text}')

    def member(self, e, name):
        if name == 'length' and e.t.dims and self.peek() == '(':
            self.need('(')
            self.need(')')
            if e.t.dims[0]:
                return E(str(e.t.dims[0]), num('int'))
            return E(f'int({self.count_helper(e.text)})', num('int'))
        if e.t.kind == 'struct':
            f = self.structs[e.t.base].get(name)
            if f is None:
                raise Unsupported(f'field {name} of {e.t.base}')
            if e.special and e.special[0] == 'flat':
                return self.special_member(e, name, f)
            text = self.field(name, f)[1]
            return self.value(f'{e.text}.{text}' if e.text else text, name, f)
        if e.t.kind == 'tex':
            self.need('(')
            return self.method(e, name, self.args())
        if e.t.kind == 'num' and not e.t.dims and re.fullmatch('[xyzw]{1,4}|[rgba]{1,4}', name):
            return E(f'{e.p}.{name}', replace(num(e.t.base, len(name)), low=e.t.low, thin=e.t.thin))
        raise Unsupported(f'.{name} of {e.text}')

    def value(self, text, name, t):
        m = re.fullmatch(r'hlslcc_mtx(\d)x(\d)(\w+)', name)
        if m:
            cols = int(m[2])
            return E(text, t, True, ('matrix', int(m[1]), cols, (t.dims[0] // cols if t.dims else 1)))
        return E(text, t)

    def special_member(self, e, name, f):
        raise Unsupported('member')

    # ---- calls
    def call(self, name, a):
        if name in self.functions:
            return E(f'{name}({", ".join(x.text for x in a)})', self.functions[name])
        if name in COMPARED:
            return E(f'({a[0].p} {COMPARED[name]} {a[1].p})', num('bool', a[0].t.n))
        if name in BITS:
            to, base = BITS[name]
            # `asfloat` takes no 16 bit integers, and `asuint` no 16 bit floats
            wide = f'({num("float" if a[0].t.base == "float" else "int", a[0].t.n).text}){a[0].p}' if a[0].t.low or a[0].t.thin else a[0].text
            return E(f'{to}({wide})', num(base, a[0].t.n))
        if name in ('dot', 'length', 'distance'):
            return E(f'{name}({", ".join(x.text for x in a)})', replace(num(a[0].t.base), **joined(a)))
        if name in ('any', 'all'):
            return E(f'{name}({a[0].text})', num('bool'))
        if name in ('not', 'select'):
            return E(f'!{a[0].p}', a[0].t, False) if name == 'not' else chosen(a[2], a[1], a[0])
        if name == 'mix' and a[2].t.base == 'bool':
            return chosen(a[2], a[1], a[0])
        if name == 'atan' and len(a) == 2:
            return E(f'atan2({a[0].text}, {a[1].text})', replace(a[0].t, **joined(a)))
        if name == 'mod':
            self.helpers.add('gl_mod')
            x, y = (E(f'({num("float", a[0].t.n).text}){e.p}', num('float', a[0].t.n), False) if e.t.low or e.t.n != a[0].t.n else e for e in a)
            return E(f'gl_mod({x.text}, {y.text})', num('float', a[0].t.n))
        if name in ('packHalf2x16', 'unpackHalf2x16'):
            h = 'gl_pack_half' if name[0] == 'p' else 'gl_unpack_half'
            self.helpers.add(h)
            return E(f'{h}({a[0].text})', num('uint') if name[0] == 'p' else num('float', 2))
        if name in ('bitfieldInsert', 'bitFieldInsert', 'bitfieldExtract', 'extract_bits', 'insert_bits') and a[0].t.n == 1:
            h = 'gl_insert' if 'nsert' in name else 'gl_extract'
            self.helpers.add(h)
            return E(f'{h}({", ".join([said(a[0]), *(x.text for x in a[1:])])})', num(a[0].t.base))
        if name in RENAMED or name in SAME:
            n = max(x.t.n for x in a)
            base = 'bool' if name in ('isnan', 'isinf') else a[0].t.base
            if name == 'sign' and base == 'float':
                return signs(a[0])
            if RENAMED.get(name) in ('firstbithigh', 'firstbitlow', 'countbits'):       # unsigned in HLSL, also of an `int`
                base = 'int' if self.counts_signed else base
                e = E(f'{RENAMED[name]}({a[0].text})', num('uint', n))
                return e if base == 'uint' else E(f'({num(base, n).text}){e.text}', num(base, n), False)
            return E(f'{RENAMED.get(name, name)}({", ".join(x.text for x in a)})', replace(num(base, n), **({} if base == 'bool' else joined(a))))
        got = self.dialect_call(name, a)
        if got is None:
            raise Unsupported(f'function {name}')
        return got

    def dialect_call(self, name, a):
        return None

    def method(self, e, name, a):
        raise Unsupported(f'method {name}')

    # ---- texture calls shared by both languages
    def cut(self, e, a, b):
        return E(f'{e.p}.{AXES[a:b]}', replace(num(e.t.base, b - a), low=e.t.low)) if e.t.n != b - a else e

    def sampler_for(self, tex, compare=False):
        name = f'sampler{tex}'
        (self.compare if compare else self.sampled).add(tex)
        return name

    def tex_call(self, how, e, sampler, uv, extra=(), n=4, method=None):
        args = [x for x in (sampler, uv.text, *(x.text for x in extra)) if x]
        got = num(e.t.info.get('base', 'float'), 1 if e.t.info.get('single') and not how.startswith('Gather') else n)
        return E(f'{e.text}.{method or how}({", ".join(args)})', replace(got, low=e.t.info.get('low') or ''))

    def size_helper(self, e, lod):
        i = e.t.info
        shape = ('Texture2DMS' if i['ms'] else 'Texture' + i['dim']) + ('Array' if i['array'] else '')
        kind = f'RW{"Buffer" if i["dim"] == "Buffer" else shape}<{self.item(i)}>' if i['image'] else 'Buffer<float4>' if i['dim'] == 'Buffer' else f'{shape}<{i.get("low") or i["base"]}{"" if i.get("single") else 4}>'
        n = (2 if i['dim'] == 'Cube' else COORDS[i['dim']]) + i['array']
        v = ', '.join('whde'[k] for k in range(n))
        levels = not (i['ms'] or i['image'] or i['dim'] == 'Buffer')
        body = f't.GetDimensions({"l, " if levels else ""}{v}{", s" if levels or i["ms"] else ""});'
        name = 'gl_size'
        self.helpers.add((name, kind, f'{num("int", n).text} {name}({kind} t, uint l) {{ uint {v}, s; {body} return {num("int", n).text}({v}); }}'))
        if levels:
            self.helpers.add(('gl_levels', kind, f'int gl_levels({kind} t) {{ uint {v}, s; t.GetDimensions(0, {v}, s); return s; }}'))
        return E(f'{name}({e.text}, uint({lod}))', num('int', n))

    def count_helper(self, name):
        """How many elements a buffer holds. For a raw buffer HLSLcc writes the length of its array of words where the
        source asked for the size, so the size query is what gives the shipped result again."""
        kind = self.resources[name].text.rsplit(' ', 1)[0]
        raw = 'ByteAddress' in kind
        self.helpers.add(('gl_count', kind, f'uint gl_count({kind} t) {{ uint n{"" if raw else ", s"}; t.GetDimensions(n{"" if raw else ", s"}); return n; }}'))
        return f'gl_count({name})'

    def item(self, info):
        return info.get('item') or info['base'] + '4'

    # ---- statements
    def out(self, text):
        self.lines.append('\t' * self.depth + text)

    def block(self):
        self.need('{')
        self.scope.append({})
        self.out('{')
        self.depth += 1
        while not self.take('}'):
            self.statement()
        self.depth -= 1
        self.out('}')
        self.scope.pop()

    def body_of(self):
        if self.peek() == '{':
            return self.block()
        self.depth += 1
        self.statement()
        self.depth -= 1

    def statement(self):
        t = self.peek()
        if t == '{':
            return self.block()
        if t == ';':
            self.next()
            return None
        if t in ('if', 'while', 'switch'):
            self.next()
            self.need('(')
            e = self.expression()
            self.need(')')
            if e.text in ('true', 'false') and t == 'if':
                # Only the side taken: Unity's compilers miscompile a loop whose body is `if (true) { .. continue; } else break;`.
                for side in ('true', 'false'):
                    if side == 'false' and not self.take('else'):
                        break
                    keep = len(self.lines)
                    self.body_of()
                    if side != e.text:
                        del self.lines[keep:]
                return None
            self.out(f'{t} ({e.text})')
            if t == 'switch':
                return self.switch()
            self.body_of()
            if t == 'if' and self.take('else'):
                self.out('else')
                self.body_of()
            return None
        if t == 'do':
            self.next()
            self.out('do')
            self.body_of()
            self.need('while')
            self.need('(')
            e = self.expression()
            self.need(')')
            self.need(';')
            return self.out(f'while ({e.text});')
        if t == 'for':
            self.next()
            self.need('(')
            self.scope.append({})
            first = self.simple(';')
            self.need(';')
            cond = '' if self.peek() == ';' else self.expression().text
            self.need(';')
            step = [] if self.peek() == ')' else [self.assignment()]
            while self.take(','):
                step.append(self.assignment())
            self.need(')')
            self.out(f'for ({first}; {cond}; {", ".join(step)})')
            self.body_of()
            self.scope.pop()
            return None
        if t in ('break', 'continue', 'discard'):
            self.next()
            self.need(';')
            return self.out(f'{t};')
        if t == 'return':
            self.next()
            if self.take(';'):
                return self.out(self.returned(None))
            e = self.expression()
            self.need(';')
            return self.out(self.returned(e))
        text = self.simple(';')
        self.need(';')
        if text:
            self.out(text + ';')
        return None

    def returned(self, e):
        return 'return;' if e is None else f'return {e.text};'

    def switch(self):
        self.need('{')
        self.out('{')
        self.scope.append({})
        while not self.take('}'):
            if self.take('case'):
                e = self.expression()
                self.need(':')
                self.out(f'case {e.text}:')
            elif self.take('default'):
                self.need(':')
                self.out('default:')
            else:
                self.depth += 1
                self.statement()
                self.depth -= 1
        self.scope.pop()
        self.out('}')

    def declares(self):
        k = 0
        while self.peek(k) in SKIP:
            k += 1
        return self.type_of(self.peek(k)) is not None and re.match(r'[A-Za-z_]', self.peek(k + 1)) is not None

    def simple(self, end):
        """A declaration or an expression statement, as text without the semicolon."""
        if self.peek() == end:
            return ''
        if not self.declares():
            return self.assignment()
        words = []
        while self.peek() in SKIP:
            words.append(self.next())
        constant = 'const' in words
        t = lowered(self.type_of(self.next()), words)
        out = []
        while True:
            name = self.next()
            u = replace(t, dims=self.dims())
            if self.stage_struct(name, u):
                return ''
            decl = name + ''.join(f'[{d}]' for d in u.dims)
            if self.take('='):
                if u.dims and self.type_of(self.peek()) is not None:             # int[4](1, 2, 3, 4)
                    while self.next() != '(':
                        pass
                    decl += ' = {' + ', '.join(x.text for x in self.args()) + '}'
                else:
                    decl += f' = {self.converted(self.expression(), u).text}'
            self.scope[-1][name] = E(name, u)
            out.append(decl)
            if not self.take(','):
                break
        return f'{"const " if constant and "=" in out[0] else ""}{t.text} ' + ', '.join(out)

    def assignment(self):
        e = self.expression()
        op = self.peek()
        if op == '=' or op in ('+=', '-=', '*=', '/=', '%=', '&=', '|=', '^=', '<<=', '>>='):
            self.next()
            v = self.expression()
            if op == '=':
                v = self.converted(v, e.t)
            return self.assigned(e, op, v)
        return e.text

    def assigned(self, e, op, v):
        if e.special and e.special[0] == 'rawitem':
            if op != '=':
                v = E(f'{e.text} {op[:-1]} {v.p}', e.t, False)
            return f'{e.special[1]}.Store({e.special[2]}, {v.text})'
        return f'{e.text} {op} {v.text}'

    def converted(self, e, to):
        """Metal turns integers into floats by itself; said aloud, so that no one takes them for bits."""
        if to.base == 'float' and e.t.base in ('int', 'uint', 'bool') and e.t.kind == 'num' and not to.dims:
            return E(f'({num("float", e.t.n).text}){e.p}', num('float', e.t.n), False)
        return widened(e) if to.base == 'float' and to.kind == 'num' and not to.low and not to.dims else e

    def stage_struct(self, name, t):
        return False

    # ---- writing the file
    def helper_lines(self):
        return [HELPERS[h] for h in sorted(x for x in self.helpers if isinstance(x, str))] + [h[2] for h in sorted(x for x in self.helpers if not isinstance(x, str))]


ENTRY = {'vertex': 'vert', 'hull': 'hull', 'domain': 'domain', 'geometry': 'geom', 'fragment': 'frag', 'compute': 'main'}
CORNERS = {'points': ('point', 1), 'lines': ('line', 2), 'triangles': ('triangle', 3), 'lines_adjacency': ('lineadj', 4), 'triangles_adjacency': ('triangleadj', 6)}
STREAMS = {'points': 'PointStream', 'line_strip': 'LineStream', 'triangle_strip': 'TriangleStream'}
SYSTEM = {'gl_Position': 'SV_Position', 'gl_FragDepth': 'SV_Depth', 'gl_VertexID': 'SV_VertexID', 'gl_InstanceID': 'SV_InstanceID', 'gl_VertexIndex': 'SV_VertexID', 'gl_InstanceIndex': 'SV_InstanceID', 'gl_PrimitiveID': 'SV_PrimitiveID',
          'gl_SampleID': 'SV_SampleIndex', 'gl_Layer': 'SV_RenderTargetArrayIndex', 'gl_GlobalInvocationID': 'SV_DispatchThreadID', 'gl_LocalInvocationID': 'SV_GroupThreadID', 'gl_WorkGroupID': 'SV_GroupID', 'gl_LocalInvocationIndex': 'SV_GroupIndex'}
SYSTEM_TYPE = {'gl_Position': num('float', 4), 'gl_FragDepth': num('float'), 'gl_VertexID': num('int'), 'gl_InstanceID': num('int'), 'gl_VertexIndex': num('int'), 'gl_InstanceIndex': num('int'), 'gl_PrimitiveID': num('int'),
               'gl_SampleID': num('int'), 'gl_Layer': num('int'), 'gl_GlobalInvocationID': num('uint', 3), 'gl_LocalInvocationID': num('uint', 3), 'gl_WorkGroupID': num('uint', 3), 'gl_LocalInvocationIndex': num('uint')}
STORED = {'gl_VertexID': 'uint', 'gl_InstanceID': 'uint', 'gl_VertexIndex': 'uint', 'gl_InstanceIndex': 'uint', 'gl_PrimitiveID': 'uint', 'gl_SampleID': 'uint', 'gl_Layer': 'uint'}          # what Direct3D declares them as
FORMATS = {'r32f': 'float', 'r32i': 'int', 'r32ui': 'uint', 'r16f': 'float', 'r8': 'float', 'rg32f': 'float2', 'rg16f': 'float2', 'rg8': 'float2', 'rg32ui': 'uint2', 'rg32i': 'int2'}


def semantic(name):
    """(name in the program) -> Direct3D semantic: in_TEXCOORD0, vs_TEXCOORD0, SV_Target0."""
    m = re.fullmatch(r'(?:(?:in|vs|gs|hs|ds)_)?([A-Za-z_]+\d*)', name)
    if not m:
        raise Unsupported(f'input or output {name}')
    return m[1]


def between(p):
    """Whether a port joins the vertex and the fragment stage."""
    return not p.semantic.startswith('SV_') or p.semantic[-1].isdigit() and not p.semantic.startswith('SV_Target')


def fitted(text, t, to):
    if t.n == to.n and t.base == to.base:
        return text
    if t.dims or to.dims:
        raise Unsupported('varying arrays of two sizes')
    text = text if t.base == to.base else f'as{to.base}({text})'
    return f'({text}).{AXES[:to.n]}' if t.n > to.n else text if t.n == to.n else f'{to.text}({text}, {", ".join(["0"] * (to.n - t.n))})'


def spread(ports):
    """The ports with every array taken apart: Unity's compiler for OpenGL, Vulkan and Metal cannot index one that is an input."""
    out = []
    for p in ports:
        if p.t.dims:
            m = re.fullmatch(r'(.*?)(\d*)', p.semantic)
            out += [Port(f'{p.name}[{k}]' if p.name else '', f'{m[1]}{int(m[2] or 0) + k}', replace(p.t, dims=()), p.how, p.order) for k in range(p.t.dims[0])]
        else:
            out.append(p)
    return out


def of_point(name, k):
    """A port of control point or corner `k`: the point comes before the place in an array."""
    m = re.fullmatch(r'(\w+)(\[\d+\])?', name)
    return f'{m[1]}[{k}]{m[2] or ""}'


def link(first, then):
    """One list of varyings for every program of two adjoining stages: Direct3D matches them by position, so all must declare the same."""
    wanted = {p.semantic for p in (i for s in then for i in s.inputs) if p.name == 'gl_in_Position'}       # a geometry program reads positions
    out = {}
    for p in first:
        for o in spread(p.outputs):
            if between(o) or o.semantic in wanted:
                have = out.get(o.semantic)
                out[o.semantic] = Port('', o.semantic, o.t if have is None or o.t.n > have.t.n else have.t, have.how if have else o.how)
    for p in then:
        for i in spread(p.inputs):
            if between(i) or i.name == 'gl_in_Position':
                have = out.get(i.semantic)
                out[i.semantic] = Port('', i.semantic, i.t if have is None or i.t.n > have.t.n else have.t, i.how or (have.how if have else ''))
    return sorted(out.values(), key=lambda o: o.semantic.startswith('SV_Pos'))


ORDER = ('vertex', 'hull', 'domain', 'geometry', 'fragment')


def links(stages):
    """{stage: (varyings it takes, varyings it hands on)} of the programs of a pass, `stages`: {stage: programs}."""
    present = [s for s in ORDER if stages.get(s)]
    if stages.get('hull') or stages.get('domain'):
        tessellated(stages)
    out = {s: [None, None] for s in present}
    for a, b in zip(present, present[1:]):
        out[a][1] = out[b][0] = link(stages[a], stages[b])
    return out


def tessellated(stages):
    """Gives each tessellation program what only the other one says: the domain's layout, the number of control points, and the patch constants."""
    hulls, domains = stages.get('hull'), stages.get('domain')
    if not hulls or not domains:
        raise Unsupported('a hull program without a domain program, or the reverse')
    for p in hulls:
        copies_points(p)
    patches = {}
    for p in [*hulls, *domains]:
        for port in spread(p.patches):
            have = patches.get(port.semantic)
            patches[port.semantic] = Port('', port.semantic, port.t if have is None or port.t.n > have.t.n else have.t)
    for p in [*hulls, *domains]:
        p.tess = {**(p if p.stage == 'hull' else hulls[0]).tess, **domains[0].tess}               # Direct3D 12 says it in the hull program, the others in the domain program
        p.points, p.agreed = hulls[0].points, [patches[k] for k in sorted(patches)]


def copies_points(hull):
    """fxc leaves out a control point phase that only copies, and what it takes then reaches the domain program register by register.
    That works only while both sides give the registers the same names."""
    taken = {p.name: p.semantic for p in hull.inputs}
    handed = {p.name: p.semantic for p in hull.outputs}
    copies = dict(re.findall(r'^\s*(\w+)\[gl_InvocationID\] = (\w+)\[gl_InvocationID\];$', '\n'.join(hull.lines), re.M))
    if handed and all(n in copies and copies[n] in taken for n in handed) and any(handed[n] != taken[copies[n]] for n in handed):
        raise Unsupported('a hull program that only copies its control points under other names')


FACTORS = {'triangles': ('tri', 3, 1), 'quads': ('quad', 4, 2), 'isolines': ('isoline', 2, 0)}       # domain, edge factors, inside factors
SPACING = {'equal_spacing': 'integer', 'pow2': 'pow2', 'fractional_even_spacing': 'fractional_even', 'fractional_odd_spacing': 'fractional_odd'}


SM5 = re.compile(r'\b(StructuredBuffer|ByteAddressBuffer|RW\w+<|firstbit(?:low|high)|countbits|reversebits|f16tof32|f32tof16|mad|ddx_(?:fine|coarse)|ddy_(?:fine|coarse)|Gather\w*|CalculateLevelOfDetail\w*|SV_SampleIndex|SV_Coverage|InterlockedAdd)\b')


def plain_loops(text: str) -> str:
    """Without the `continue`s after which nothing of the loop's turn is left anyway. Unity's translator to GLSL and SPIR-V writes
    broken code for some of them; the program is the same without. Braces are on lines of their own, as d3dasm writes them."""
    lines = text.split('\n')
    code = [x.strip() for x in lines]
    opened, stack = {}, []                              # line of a `}` -> line of its `{`
    for i, x in enumerate(code):
        if x == '{':
            stack.append(i)
        elif x.startswith('}') and stack:
            opened[i] = stack.pop()
    closes = {a: b for b, a in opened.items()}

    def last(i):
        j = i + 1
        while j < len(code):
            if not code[j]:
                j += 1
                continue
            if j not in opened:
                return False
            head = code[opened[j] - 1]
            if re.match(r'(\[\w+(\(\w+\))?\] )?(while|for)\b|do$', head):
                return True
            if not (head.startswith(('if', 'else')) or head == '{' or head.endswith((';', '}'))):
                return False                            # a switch or one of its cases: it would fall through
            j += 1
            while j < len(code) and code[j].startswith('else'):     # the other ways of the same `if`
                j = closes.get(j + 1, len(code)) + 1
        return False
    return '\n'.join(x for i, x in enumerate(lines) if code[i] != 'continue;' or not last(i))


def plain_elements(text):
    """Buffers and group memory whose elements are one number in a struct are declared as that number: Unity's compiler for
    OpenGL loses the sign of a minimum or maximum inside a struct."""
    for whole, name, base in re.findall(r'(struct (\w+)\s*\{\s*(u?int|float) value\[1\];\s*\};\n)', text):
        rest = text.replace(whole, '')
        new = re.sub(rf'(StructuredBuffer<|groupshared ){name}\b', rf'\g<1>{base}', rest)
        for held in re.findall(rf'(?:StructuredBuffer<{name}>|groupshared {name}) (\w+)', rest):
            new = only_values(new, held)
        if new and not re.search(rf'\b{name}\b', new):
            text = new
    return text


def only_values(text, name):
    """`name[i].value[0]` becomes `name[i]`; None if an element is used as a whole."""
    if not text:
        return None
    out, at = [], 0
    for m in re.finditer(rf'(?<![\w.]){name}\[', text):
        if m.start() < at or text[:m.start()].rsplit('\n', 1)[-1].startswith('groupshared '):
            continue
        end = closing(text, m.end() - 1)
        if not text.startswith('.value[', end):
            return None
        # what is between the brackets can hold another element of the same buffer
        inside = only_values(text[m.end():end - 1], name)
        if inside is None and text[m.end():end - 1]:
            return None
        out += [text[at:m.end()], inside or '', ']']
        at = closing(text, end + 6)
    return ''.join(out) + text[at:]


def closing(text, k):
    """The place after the bracket that closes the one at k."""
    depth = 0
    while True:
        depth += (text[k] == '[') - (text[k] == ']')
        k += 1
        if not depth:
            return k


class Writer(Program):
    """The parts both languages end with: resources, the ports, and an entry that fills and returns them."""

    def finish(self, links=None):
        """The HLSL file. `links`: the varyings between the stages (see `links`), so both declare the same ones."""
        before, after = (links or {}).get(self.stage, (None, None))
        entry = ENTRY[self.stage]
        head = []
        for name, t in self.structs.items():
            if name in self.shown:
                head += [f'struct {name}', '{'] + [f'\t{self.field(n, f)[0]};' for n, f in t.items()] + ['};']
        for r in self.resources.values():
            if r.kind != 'uniform' or r.name in self.used:
                head.append(r.text)
        both = self.compare & self.sampled
        for tex in sorted(self.sampled):
            head.append(f'SamplerState sampler{tex};')
        for tex in sorted(self.compare):
            head.append(f'SamplerComparisonState {"sampler_LinearClampCompare" if tex in both else "sampler" + tex};')
        body = '\n'.join(self.lines)
        for tex in both:
            body = body.replace(f'compare(sampler{tex}', 'compare(sampler_LinearClampCompare')
        body = body.replace('compare(', '(')
        if self.stage == 'hull' and 'barrier();' in body:       # from Vulkan: still one function for both parts
            body = split_at_barrier(body)
        body, head = self.kept_bits(body, head)
        ins, outs = spread(self.inputs), spread(self.outputs)
        own, made = {}, {}                  # this program's own ports, by semantic: inputs and outputs
        for side, agreed, mine_all in ((ins, before, own), (outs, after, made)):
            if agreed is None:
                continue
            mine = {p.semantic: p for p in side}
            mine_all.update(mine)
            taken = {o.semantic for o in agreed}
            side[:] = [Port(mine[o.semantic].name if o.semantic in mine else '', o.semantic, o.t, o.how) for o in agreed] + [p for p in side if p.semantic.startswith('SV_') and not between(p) and p.semantic not in taken]
        geometry = self.stage == 'geometry'
        if self.stage not in ('geometry', 'hull', 'domain') or before is None:       # corners and control points stay as agreed
            rank = lambda p: (p.semantic.startswith('SV_') and not (self.stage == 'fragment' and p.semantic[-1].isdigit()), p.semantic.startswith('SV_Is'))
            ins.sort(key=rank)
        outs.sort(key=lambda p: p.semantic.startswith('SV_Pos'))
        head += self.helper_lines()
        if self.stage == 'compute':
            sig = ', '.join(f'{p.t.text} {p.name}_in : {p.semantic}' for p in ins)
            wrap = [f'[numthreads({", ".join(map(str, self.group))})]', f'void {entry}({sig})', '{'] + [f'\t{p.name} = {p.name}_in;' for p in ins] + ['\tgl_main();', '}']
            return plain_elements('\n'.join(head) + '\n\n' + body + '\n\n' + '\n'.join(wrap) + '\n')
        member = lambda p, i: f'\t{p.how + " " if p.how else ""}{STORED.get(p.name) or p.t.text} m{i}{"".join(f"[{d}]" for d in p.t.dims)} : {p.semantic};'
        if self.stage in ('hull', 'domain'):
            return self.tessellation_file(head, body, ins, outs, own, made, member)
        if geometry:
            return self.geometry_file(head, body, ins, outs, own, made, member)
        wrap = ['struct StageIn', '{'] + [member(p, i) for i, p in enumerate(ins)] + ['};'] if ins else []
        wrap += ['struct StageOut', '{'] + [member(p, i) for i, p in enumerate(outs)] + ['};'] if outs else []
        wrap += ['[earlydepthstencil]'] if self.early and self.stage == 'fragment' else []
        wrap += [f'{"StageOut" if outs else "void"} {entry}({"StageIn i" if ins else ""})', '{']
        for i, p in enumerate(ins):
            if p.name:
                want = own[p.semantic].t if p.semantic in own else p.t
                wrap.append(f'\t{p.name} = float4(i.m{i}.xyz, 1.0 / i.m{i}.w);' if p.name == 'gl_FragCoord' else f'\t{p.name} = {"int(" if p.name in STORED else ""}{fitted(f"i.m{i}", p.t, want)}{")" if p.name in STORED else ""};')
        wrap.append('\tgl_main();')
        if outs:
            wrap += ['\tStageOut o;'] + [f'\to.m{i} = {fitted(p.name, made[p.semantic].t if p.semantic in made else p.t, p.t)};' if p.name else f'\to.m{i} = ({p.t.text})0;' for i, p in enumerate(outs)] + ['\treturn o;']
        return '\n'.join(head) + '\n\n' + body + '\n\n' + '\n'.join([*wrap, '}']) + '\n'

    def kept_bits(self, body, head):
        """Variables that hold integer bits become uint (bits.py). Inputs, outputs and built-ins stay as they are declared."""
        fixed = {p.name for p in [*self.inputs, *self.outputs, *self.patches]} | self.builtins | self.incoming
        mine = {n: t for n, t in self.private.items() if n not in fixed and not n.startswith('gl_')}
        shared = {r.name for r in self.resources.values() if r.kind == 'shared' and re.match(r'groupshared float[234]? ', r.text)}
        try:
            body, carriers = bits.keep(body, {n for n, t in mine.items() if t.base == 'float' and not t.low and t.kind == 'num'} | shared)
        except ValueError as e:
            raise Unsupported(str(e)) from None
        body = without_marks(body)
        head = [line.replace('float', 'uint', 1) if line.startswith('groupshared float') and re.split(r'[\[;]', line.split()[2])[0] in carriers else line for line in head]
        head += [f'static {"uint" + t.text[5:] if n in carriers else t.text} {n}{"".join(f"[{d}]" for d in t.dims)};' for n, t in self.private.items()]
        return body, head

    def corners(self, name, sem, t, how, order=0):
        """An input with one value for each vertex of the primitive."""
        self.inputs.append(Port(name, sem, replace(t, dims=t.dims[1:]), how, order))
        self.incoming.add(name)
        t = replace(t, dims=(CORNERS[self.input_shape][1] if self.stage == 'geometry' else 0, *t.dims[1:]))
        self.private[name] = t
        self.scope[0][name] = E(name, t)

    def geometry_file(self, head, body, ins, outs, own, made, member):
        """A geometry program takes all corners of a primitive and appends what it makes to a stream."""
        counted = {p.name: p for p in ins if p.name in ('gl_PrimitiveIDIn', 'gl_InvocationID')}
        corner = [p for p in ins if p.name not in counted and p.semantic != 'SV_PrimitiveID']
        primitive, count = CORNERS[self.input_shape]
        structs = ['struct StageIn', '{'] + [member(p, i) for i, p in enumerate(corner)] + ['};', 'struct StageOut', '{'] + [member(p, i) for i, p in enumerate(outs)] + ['};']
        fill = [f'\to.m{i} = {fitted(p.name, made[p.semantic].t if p.semantic in made else p.t, p.t)};' if p.name else f'\to.m{i} = ({p.t.text})0;' for i, p in enumerate(outs)]
        emit = ['StageOut gl_vertex()', '{', '\tStageOut o;', *fill, '\treturn o;', '}']
        stream = f'inout {STREAMS[self.output_shape]}<StageOut> gs_stream'
        body = body.replace('void gl_main()', f'void gl_main({stream})')
        params = [f'{primitive} StageIn i[{count}]']
        setup = [f'\t\t{of_point(p.name, "k")} = {fitted(f"i[k].m{i}", p.t, own.get(p.semantic, p).t)};' for i, p in enumerate(corner) if p.name]
        setup = [f'\tfor (int k = 0; k < {count}; k++)', '\t{', *setup, '\t}'] if setup else []
        for name, p in counted.items():
            params.append(f'uint {name}_in : {p.semantic}')
            setup.append(f'\t{name} = int({name}_in);')
        attributes = ([f'[instance({self.instances})]'] if self.instances > 1 else []) + [f'[maxvertexcount({self.max_vertices})]']
        main = [*attributes, f'void {ENTRY["geometry"]}({", ".join([*params, stream])})', '{', *setup, '\tgl_main(gs_stream);', '}']
        return '\n'.join([*head, *structs, *emit]) + '\n\n' + body + '\n\n' + '\n'.join(main) + '\n'

    def tessellation_file(self, head, body, ins, outs, own, made, member):
        """A hull program is HLSL's control point function and its patch constant function; a domain program reads both."""
        domain, edges, inside = FACTORS[self.tess['shape']]
        count = self.points
        record = lambda name, ports: [f'struct {name}', '{'] + [member(p, i) for i, p in enumerate(ports)] + ['};']
        constants = [f'\tfloat outer[{edges}] : SV_TessFactor;'] + ([f'\tfloat inner[{inside}] : SV_InsideTessFactor;'] if inside else [])
        constants = ['struct PatchOut', '{', *constants, *(f'\t{p.t.text} c{i} : {p.semantic};' for i, p in enumerate(self.agreed)), '};']
        names = {p.semantic: p for p in spread(self.patches)}
        corners = [p for p in ins if p.semantic not in ('SV_PrimitiveID', 'SV_DomainLocation')]
        primitive = 'gl_PrimitiveID' in self.builtins
        copy = lambda source, size: [f'\tfor (int k = 0; k < {size}; k++)', '\t{', *(f'\t\t{of_point(p.name, "k")} = {fitted(f"{source}[k].m{i}", p.t, own.get(p.semantic, p).t)};' for i, p in enumerate(corners) if p.name), '\t}']
        head = [re.sub(r'^(static \S+ (\w+))\[0\]((?:\[\d+\])*;)$', lambda m: f'{m[1]}[{self.input_points() if m[2] in self.incoming else count}]{m[3]}', line) for line in head]
        if self.stage == 'domain':
            points = [*record('StageIn', corners), *constants, *record('StageOut', outs)]
            setup = copy('patch', count) + [f'\t{names[p.semantic].name} = {fitted(f"f.c{i}", p.t, names[p.semantic].t)};' for i, p in enumerate(self.agreed) if p.semantic in names]
            for level, size in (('Outer', edges), ('Inner', inside)):
                if f'gl_TessLevel{level}' in self.builtins:
                    setup += [f'\tgl_TessLevel{level}[{k}] = f.{level.lower()}[{k}];' for k in range(size)]
            if 'gl_TessCoord' in self.builtins:
                setup.append(f'\tgl_TessCoord = {"location" if edges == 3 else "float3(location, 0.0)"};')
            params = ['PatchOut f', f'const OutputPatch<StageIn, {count}> patch', f'{"float3" if edges == 3 else "float2"} location : SV_DomainLocation']
            if primitive:
                params.append('uint primitive : SV_PrimitiveID')
                setup.append('\tgl_PrimitiveID = int(primitive);')
            fill = [f'\to.m{i} = {fitted(p.name, made[p.semantic].t if p.semantic in made else p.t, p.t)};' if p.name else f'\to.m{i} = ({p.t.text})0;' for i, p in enumerate(outs)]
            main = [f'[domain("{domain}")]', f'StageOut {ENTRY["domain"]}({", ".join(params)})', '{', *setup, '\tgl_main();', '\tStageOut o;', *fill, '\treturn o;', '}']
            return '\n'.join([*head, *points]) + '\n\n' + body + '\n\n' + '\n'.join(main) + '\n'
        structs = [*record('StageIn', corners), *record('StageOut', outs), *constants]
        size = self.input_points()
        given = f'InputPatch<StageIn, {size}> patch'
        identity = ['\tgl_PrimitiveID = int(primitive);'] if primitive else []
        fill = [f'\to.m{i} = {fitted(of_point(p.name, "id"), made[p.semantic].t if p.semantic in made else p.t, p.t)};' if p.name else f'\to.m{i} = ({p.t.text})0;' for i, p in enumerate(outs)]
        back = [f'\t\t{of_point(p.name, "k")} = {fitted(f"made[k].m{i}", p.t, made.get(p.semantic, p).t)};' for i, p in enumerate(outs) if p.name]
        constant = [f'\to.c{i} = {fitted(names[p.semantic].name, names[p.semantic].t, p.t) if p.semantic in names else f"({p.t.text})0"};' for i, p in enumerate(self.agreed)]
        factors = [f'\to.{level.lower()}[{k}] = gl_TessLevel{level}[{k}];' if f'gl_TessLevel{level}' in self.builtins else f'\to.{level.lower()}[{k}] = 0.0;'
                   for level, n in (('Outer', edges), ('Inner', inside)) for k in range(n)]
        topology = 'point' if self.tess.get('point_mode') else 'line' if edges == 2 else 'triangle_ccw' if self.tess.get('winding') == 'cw' else 'triangle_cw'       # OpenGL turns the other way
        attributes = [f'[domain("{domain}")]', f'[partitioning("{SPACING[self.tess.get("spacing", "equal_spacing")]}")]', f'[outputtopology("{topology}")]',
                      f'[outputcontrolpoints({count})]', '[patchconstantfunc("patch_constants")]', *([f'[maxtessfactor({self.tess["most"]})]'] if 'most' in self.tess else [])]
        points = ['PatchOut patch_constants(' + f'{given}, const OutputPatch<StageOut, {count}> made, uint primitive : SV_PrimitiveID)', '{', *copy('patch', size),
                  *([f'\tfor (int k = 0; k < {count}; k++)', '\t{', *back, '\t}'] if back else []), *identity, '\tgl_patch();', '\tPatchOut o;', *factors, *constant, '\treturn o;', '}']
        main = [*attributes, f'StageOut {ENTRY["hull"]}({given}, uint id : SV_OutputControlPointID, uint primitive : SV_PrimitiveID)', '{', *copy('patch', size),
                '\tgl_InvocationID = int(id);', *identity, '\tgl_main();', '\tStageOut o;', *fill, '\treturn o;', '}']
        return '\n'.join([*head, *structs]) + '\n\n' + body + '\n\n' + '\n'.join([*points, '', *main]) + '\n'

    def input_points(self):
        """How many control points a patch brings in. The program's text does not say: as many as go out, unless it reads further."""
        return max(self.points, self.reach + 1)

    def control(self, name, t, how, out, order, patch, sem=None):
        """An input or output of a tessellation stage: one for the patch, or one for each control point."""
        sem = sem or semantic(name.replace('_patch', '_', 1) if patch else name)
        if patch:
            self.patches.append(Port(name, sem, t, how, order))
            self.private[name] = t
            self.scope[0][name] = E(name, t)
        elif t.dims and not out:
            self.corners(name, sem, t, how, order)
        elif t.dims and self.stage == 'hull':
            self.outputs.append(Port(name, sem, replace(t, dims=t.dims[1:]), how, order))
            t = replace(t, dims=(self.points, *t.dims[1:]))
            self.private[name] = t
            self.scope[0][name] = E(name, t)
        elif self.stage == 'domain' and out:
            self.port(name, sem, t, how, out, order)
        else:
            raise Unsupported(f'{self.stage} program: {name}')

    def port(self, name, sem, t, how, out, order=0):
        (self.outputs if out else self.inputs).append(Port(name, sem, t, how, order))
        self.private[name] = t
        self.scope[0][name] = E(name, t)

    def system(self, name):
        """A gl_ variable, declared when it is first used."""
        levels = {'gl_TessLevelOuter': num('float'), 'gl_TessLevelInner': num('float')}
        inner = {'hull': {**levels, 'gl_InvocationID': num('int'), 'gl_PrimitiveID': num('int')},
                 'domain': {**levels, 'gl_TessCoord': num('float', 3), 'gl_PrimitiveID': num('int')}}.get(self.stage, {})
        if name in inner:
            t = replace(inner[name], dims=(4,) if name in levels else ())
            self.builtins.add(name)
            self.private[name] = t
            self.scope[0][name] = E(name, t)
        elif self.stage == 'geometry' and name in ('gl_PrimitiveIDIn', 'gl_InvocationID'):
            self.port(name, 'SV_PrimitiveID' if name == 'gl_PrimitiveIDIn' else 'SV_GSInstanceID', num('int'), '', False)
        elif self.stage == 'geometry' and name in ('gl_PrimitiveID', 'gl_Layer'):
            self.port(name, SYSTEM[name], num('int'), 'nointerpolation', True)
        elif name in ('gl_Position', 'gl_FragDepth'):
            self.port(name, SYSTEM[name], SYSTEM_TYPE[name], '', True)
        elif name == 'gl_FragCoord':
            self.port(name, 'SV_Position', num('float', 4), '', False)
        elif name == 'gl_FrontFacing':
            self.port(name, 'SV_IsFrontFace', num('bool'), '', False)
        elif name in SYSTEM:
            self.port(name, SYSTEM[name], SYSTEM_TYPE[name], '', False)
        else:
            raise Unsupported(f'built-in {name}')

    def texture(self, name, t):
        i = t.info
        shape = ('Texture2DMS' if i['ms'] else 'Texture' + i['dim']) + ('Array' if i['array'] else '')
        if i['image']:
            text = f'RW{"Buffer" if i["dim"] == "Buffer" else shape}<{self.item(i)}> {name};'
        else:
            text = f'{"Buffer" if i["dim"] == "Buffer" else shape}<{i.get("low") or i["base"]}{"" if i.get("single") else 4}> {name};'
        self.resources[name] = Resource(name, 'tex', text, i['image'])

    def compared(self, e, tex, how, uv, ref, offset, n):
        s = self.sampler_for(tex, True)
        args = ', '.join([uv.text, ref, *(x.text for x in offset)])
        return E(f'{e.text}.{how}compare({s}, {args})', num('float', n))


class OpenGL(Writer):
    """One stage of an OpenGL, OpenGL ES 3 or ES 2 program."""

    inherits = True                     # an operation or constructor has the precision of what goes into it
    counts_signed = True                # `findMSB` and its kin give an `int`

    def __init__(self, text, stage, defines=None):
        if stage == 'geometry':                                     # `gl_in` is the only block of its kind: an array of its own
            text = re.sub(r'\bgl_in\[([^\[\]]+)\]\.gl_Position', r'gl_in_Position[\1]', text)
        if stage == 'hull':
            text = split_hull(text)
        super().__init__(text, stage, defines)
        self.private, self.shown, self.renamed = {}, set(), {}
        self.waiting = []
        if stage == 'hull':
            self.reach = max([int(k) for k in re.findall(r'\bvs_\w+\[(\d+)\]\.', text)] or [0])
        self.top()
        if stage == 'geometry' and (self.input_shape not in CORNERS or self.output_shape not in STREAMS or not self.max_vertices):
            raise Unsupported('geometry program without its primitive layout')

    def call(self, name, a):
        if self.stage == 'geometry' and name in ('EmitVertex', 'EndPrimitive'):
            return E('gs_stream.Append(gl_vertex())' if name == 'EmitVertex' else 'gs_stream.RestartStrip()', num('float'))
        return super().call(name, a)

    def look(self, name):
        if name == 'gl_in_Position' and name not in self.scope[0]:
            self.corners(name, 'SV_Position', num('float', 4), '')
        if name.startswith('gl_') and name not in self.scope[0]:
            if name == 'gl_FragData':
                self.port('gl_FragData', 'SV_Target', T('float', 4, (4,)), '', True)
            else:
                self.system(name)
        return super().look(name)

    def layout(self):
        got = {}
        self.need('(')
        while not self.take(')'):
            k = self.next()
            if self.take('='):
                got[k] = self.expression().text
            elif k != ',':
                got[k] = True
        return got

    def top(self):
        while self.at < len(self.tok):
            lay, how, place = {}, '', ''
            while True:
                t = self.peek()
                if t == 'layout':
                    self.next()
                    lay.update(self.layout())
                elif t in ('flat', 'centroid', 'noperspective', 'sample'):
                    how = {'flat': 'nointerpolation'}.get(self.next(), t)
                elif t == 'patch':
                    lay[self.next()] = True
                elif t in SKIP or t == 'precision':
                    lay[t] = True
                    self.next()
                elif t in ('uniform', 'in', 'out', 'buffer', 'shared', 'attribute', 'varying', 'inout'):
                    place = self.next()
                else:
                    break
            if lay.get('precision'):
                while self.next() != ';':
                    pass
                continue
            if self.take(';'):                                      # layout(local_size_x = 8, ...) in;
                if self.stage == 'geometry':
                    for k, v in lay.items():
                        if k == 'invocations':
                            self.instances = int(v.rstrip('uU'), 0)
                        elif k == 'max_vertices':
                            self.max_vertices = int(v.rstrip('uU'), 0)
                        elif place == 'in' and k in CORNERS:
                            self.input_shape = k
                            for port in self.waiting:           # inputs come before the primitive's layout
                                self.corners(*port)
                        elif place == 'out' and k in STREAMS:
                            self.output_shape = k
                self.early |= 'early_fragment_tests' in lay
                if self.stage == 'hull' and 'vertices' in lay:
                    self.points = int(lay['vertices'].rstrip('uU'), 0)
                if self.stage == 'domain':
                    for k in lay:
                        if k in FACTORS:
                            self.tess['shape'] = k
                        elif k in SPACING:
                            self.tess['spacing'] = k
                        elif k in ('cw', 'ccw'):
                            self.tess['winding'] = k
                        elif k == 'point_mode':
                            self.tess['point_mode'] = True
                if 'local_size_x' in lay:
                    self.group = [int(str(lay.get(f'local_size_{a}', '1')).rstrip('uU'), 0) for a in 'xyz']
                continue
            if place == 'shared' and self.peek() == 'struct' and self.peek(1) == '{':
                self.next()
                name = f'Shared{len(self.structs)}'
                self.structure(name)
                self.shown.add(name)
                self.variable(self.next(), T(name, 1, self.dims(), 'struct'), place, how, lay)
                self.need(';')
                continue
            if self.peek() == 'atomic_uint':                        # the hidden counter of an append or consume buffer
                self.next()
                name = self.next()
                self.scope[0][name] = E(name, num('uint'), True, ('counter', name.removesuffix('_counter')))
                self.need(';')
                continue
            if self.peek() == 'struct':
                self.next()
                self.structure(self.next())
                self.need(';')
                continue
            if place in ('uniform', 'buffer') and self.peek(1) == '{':
                self.interface(self.next(), place, lay)
                continue
            if self.peek() == 'struct' or not self.peek():
                raise Unsupported('unnamed struct')
            t = self.type_of(self.next())
            if t is None:
                raise Unsupported(f'declaration {" ".join(self.tok[self.at - 1:self.at + 5])}')
            before = self.dims()
            name = self.next()
            if self.peek() == '(':
                self.widened |= name != 'main' and ('mediump' in lay or 'lowp' in lay)
                self.function(t, name)
                continue
            t = lowered(t, lay)
            u = replace(t, dims=before + self.dims(), info=dict(t.info))
            self.variable(name, u, place, how, lay)
            while self.take(','):
                name = self.next()
                self.variable(name, replace(t, dims=self.dims(), info=dict(t.info)), place, how, lay)
            self.need(';')
        if 'main' not in self.functions:
            raise Unsupported('no main')
        if self.stage == 'fragment' and self.private.get('gl_FragData'):
            top = max([int(k) for l in self.lines for k in re.findall(r'gl_FragData\[(\d)\]', l)] or [0])
            self.private['gl_FragData'].dims = (top + 1,)
        if self.stage == 'vertex':
            self.outputs.sort(key=lambda p: p.order)

    def structure(self, name):
        self.need('{')
        fields = {}
        while not self.take('}'):
            words = []
            while self.peek() in SKIP:
                words.append(self.next())
            t = self.type_of(self.next())
            if t is None:
                raise Unsupported(f'struct {name}')
            t = lowered(t, words)
            d = self.dims()
            n = self.next()
            fields[n] = replace(t, dims=d + self.dims(), info={})
            self.need(';')
        self.structs[name] = fields
        return fields

    def interface(self, name, place, lay):
        fields = self.structure(name)
        self.structs.pop(name)
        if self.peek() != ';':                                               # a name for the whole: its fields are asked for through it, and refused as unknown
            self.next()
        self.need(';')
        if place == 'uniform':
            rows = []
            for n, t in fields.items():
                text, short = self.field(n, t)
                rows.append(f'\t{text};')
                self.scope[0][n] = self.value(short, n, t)
                self.shown |= {t.base} if t.kind == 'struct' else set()
            self.resources[name] = Resource(name, 'block', '\n'.join([f'cbuffer {name}', '{', *rows, '}']))
            return
        (n, t), = fields.items() if len(fields) == 1 else [(None, None)]
        rw = 'readonly' not in lay
        if t.kind == 'struct':
            self.shown.add(t.base)
            self.resources[name] = Resource(name, 'buffer', f'{"RW" if rw else ""}StructuredBuffer<{t.base}> {name};', rw)
            self.scope[0][n] = E(name, t)
        elif t.base == 'uint' and t.n == 1:
            self.resources[name] = Resource(name, 'raw', f'{"RW" if rw else ""}ByteAddressBuffer {name};', rw)
            self.scope[0][n] = E(name, t, True, ('raw',))
        else:
            raise Unsupported(f'buffer {name}')

    def variable(self, name, t, place, how, lay):
        if t.kind == 'tex':
            t.info['item'] = next((FORMATS[k] for k in lay if k in FORMATS), None)
            plain = name[len('hlslcc_zcmp'):] if name.startswith('hlslcc_zcmp') else name
            t.info['plain'] = plain
            self.scope[0][name] = E(plain, t)
            if plain not in self.resources:
                self.texture(plain, t)
            return
        if place == 'uniform':
            text, short = self.field(name, t)
            self.resources[name] = Resource(name, 'uniform', f'{text};')
            self.scope[0][name] = self.value(short, name, t)
        elif place in ('in', 'attribute', 'out', 'varying'):
            if name in SYSTEM or name == 'gl_FragCoord':                    # declared again, to promise which way it goes: still the same one
                if 'origin_upper_left' in lay or 'pixel_center_integer' in lay:
                    raise Unsupported('gl_FragCoord counted from another corner')
                return
            out = place == 'out' or place == 'varying' and self.stage == 'vertex'
            order = int(str(lay.get('location', len(self.outputs))))
            if self.stage in ('hull', 'domain'):
                return self.control(name, t, how, out, order, 'patch' in lay)
            if self.stage == 'geometry' and not out:
                if len(t.dims) != 1:
                    raise Unsupported(f'geometry input {name}')
                port = (name, semantic(name), t, how, order)
                if self.input_shape:
                    self.corners(*port)
                else:
                    self.waiting.append(port)
                return
            self.port(name, semantic(name), t, how, out, order)
        elif place == 'shared':
            self.scope[0][name] = E(name, t)
            self.shown |= {t.base} if t.kind == 'struct' else set()
            self.resources[name] = Resource(name, 'shared', f'groupshared {t.text} {name}{"".join(f"[{d}]" for d in t.dims)};')
        elif place:
            raise Unsupported(f'{place} variable')
        else:
            if self.take('='):
                if t.dims and self.type_of(self.peek()) is not None:
                    while self.next() != '(':
                        pass
                    v = '{' + ', '.join(x.text for x in self.args()) + '}'
                else:
                    v = self.expression().text
                self.lines.append(f'static const {t.text} {name}{"".join(f"[{d}]" for d in t.dims)} = {v};')
            else:
                self.private[name] = t
            self.scope[0][name] = E(name, t)

    def function(self, t, name):
        self.need('(')
        self.functions[name] = t
        self.scope.append({})
        args = []
        while not self.take(')'):
            way = ''
            self.widened |= self.peek() in ('mediump', 'lowp')           # parameters and results are declared at full precision
            while self.peek() in SKIP or self.peek() in ('in', 'out', 'inout', 'void'):
                w = self.next()
                way = w + ' ' if w in ('out', 'inout') else way
            if self.take(')'):
                break
            u = self.type_of(self.next())
            n = self.next()
            u = T(u.base, u.n, self.dims(), u.kind, u.info)
            self.scope[-1][n] = E(n, u)
            args.append(f'{way}{u.text} {n}{"".join(f"[{d}]" for d in u.dims)}')
            self.take(',')
        if self.take(';'):
            self.scope.pop()
            return
        self.out(f'{t.text} {"gl_main" if name == "main" else name}({", ".join(args)})')
        self.block()
        self.scope.pop()

    def dialect_call(self, name, a):
        first = a[0] if a else None
        tex = first is not None and first.t.kind == 'tex'
        if tex and first.t.info['image']:
            return self.image(name, first, a[1:])
        if tex:
            return self.sample(name, first, a[1:])
        if name in ('barrier', 'memoryBarrierShared', 'groupMemoryBarrier', 'memoryBarrier', 'memoryBarrierBuffer', 'memoryBarrierImage', 'memoryBarrierAtomicCounter'):
            void = T('void', 1, (), 'void')
            return E({'barrier': 'GroupMemoryBarrierWithGroupSync()', 'memoryBarrierShared': 'GroupMemoryBarrier()', 'groupMemoryBarrier': 'AllMemoryBarrier()', 'memoryBarrier': 'AllMemoryBarrier()'}.get(name, 'DeviceMemoryBarrier()'), void)
        if name in ('atomicCounterIncrement', 'atomicCounterDecrement') and first is not None and first.special:
            return E(f'{first.special[1]}.{name[13:]}Counter()', num('uint'))
        if name.startswith('atomic') and first is not None:
            return self.atomic(name[6:], first, a[1:])
        return None

    ATOMIC = {'Add': 'Add', 'And': 'And', 'Or': 'Or', 'Xor': 'Xor', 'Min': 'Min', 'Max': 'Max', 'Exchange': 'Exchange', 'CompSwap': 'CompareExchange'}

    def atomic(self, what, at, rest):
        how = self.ATOMIC.get(what)
        if how is None:
            raise Unsupported(f'atomic{what}')
        self.temps = getattr(self, 'temps', 0) + 1
        old = f'atomic_{self.temps}'
        args = ', '.join(x.text for x in rest)
        if at.special and at.special[0] == 'rawitem':
            call = f'{at.special[1]}.Interlocked{how}({at.special[2]}, {args}, {old})'
        else:
            call = f'Interlocked{how}({at.text}, {args}, {old})'
        self.out(f'{at.t.text} {old}; {call};')
        return E(old, at.t)

    def image(self, name, e, a):
        item = self.item(e.t.info)
        n = int(item[-1]) if item[-1].isdigit() else 1
        base = e.t.info['base']
        c = a[0].text if a else ''
        k = a[0].t.n if a else 0
        at = E(f'{e.text}[({num("uint", k).text}){a[0].p}]' if a else '', num(base, n))
        if name == 'imageStore':
            return E(f'{at.text} = {self.cut(a[1], 0, n).text if n < 4 else a[1].text}', num(base, n))
        if name == 'imageLoad':
            fill = {1: '0, 0, 1', 2: '0, 1', 3: '1'}.get(n)
            return E(at.text if n == 4 else f'{num(base, 4).text}({at.text}, {fill})', num(base, 4))
        if name == 'imageSize':
            return self.size_helper(e, '0')
        if name.startswith('imageAtomic'):
            return self.atomic(name[11:], at, a[1:])
        raise Unsupported(name + c)

    def sample(self, name, e, a):
        i = e.t.info
        tex, uv = i['plain'], a[0] if a else None
        n = COORDS[i['dim']] + i['array']
        if name in ('textureSize', 'textureQueryLevels'):
            r = self.size_helper(e, a[0].text if a else '0')
            return r if name == 'textureSize' else E(f'gl_levels({e.text})', num('int'))
        if name == 'texelFetch' or name == 'texelFetchOffset':
            if i['dim'] == 'Buffer':
                return self.tex_call('Load', e, '', uv)
            if i['ms']:
                return self.tex_call('Load', e, '', uv, a[1:2])
            return self.tex_call('Load', e, '', E(f'{num("int", n + 1).text}({uv.text}, {a[1].text})', num('int', n + 1)), a[2:3])
        # the offset comes last, but before a bias
        offset = [a.pop(1 if re.search('texture(2D|3D)?(Proj)?Offset', name) else -1)] if 'Offset' in name and not name.startswith('textureGather') else []
        kind = name.replace('Offset', '').replace('EXT', '').replace('ARB', '')
        kind = re.sub(r'^texture(2D|3D|Cube)', 'texture', kind) if i and re.match(r'texture(2D|3D|Cube)', kind) else kind
        if 'Proj' in kind:
            uv = E(f'{uv.p}.{AXES[:n]} / {uv.p}.{AXES[uv.t.n - 1]}', num('float', n), False)
            kind = kind.replace('Proj', '')
        if kind == 'textureGather':
            offsets = [a.pop(1)] if 'Offset' in name and not i['shadow'] else [a.pop(2)] if 'Offset' in name else []
            if i['shadow']:
                return self.compared(e, tex, 'GatherCmp', uv, a[1].text, offsets, 4)
            part = int(re.sub(r'\D', '', a[1].text) or 0) if len(a) > 1 else 0
            return self.tex_call('Gather' + ('Red', 'Green', 'Blue', 'Alpha')[part], e, self.sampler_for(tex), uv, offsets)
        if kind in ('textureQueryLod', 'textureQueryLOD'):
            s = self.sampler_for(tex)
            return E(f'float2({e.text}.CalculateLevelOfDetail({s}, {uv.text}), {e.text}.CalculateLevelOfDetailUnclamped({s}, {uv.text}))', num('float', 2))
        if i['shadow']:
            if uv.t.n > n:
                c, r = self.cut(uv, 0, n), f'{uv.p}.{AXES[n]}'
            else:
                c, r = uv, a[1].text
            if not all(nothing(x) for x in a[1 if uv.t.n > n else 2:]):
                raise Unsupported('shadow lookup in a chosen mip level')
            return self.compared(e, tex, 'SampleCmpLevelZero' if kind != 'texture' or self.stage != 'fragment' else 'SampleCmp', c, r, offset, 1)
        uv = self.cut(uv, 0, n)
        s = self.sampler_for(tex)
        if kind == 'texture':
            if self.stage != 'fragment':
                return self.tex_call('SampleLevel', e, s, uv, [E('0.0', num('float')), *offset])
            return self.tex_call('SampleBias', e, s, uv, [a[1], *offset]) if len(a) > 1 else self.tex_call('Sample', e, s, uv, offset)
        if kind == 'textureLod':
            return self.tex_call('SampleLevel', e, s, uv, [a[1], *offset])
        if kind == 'textureGrad':
            return self.tex_call('SampleGrad', e, s, uv, [a[1], a[2], *offset])
        raise Unsupported(name)


def nothing(e):
    """Whether it says 0 in every part."""
    return not re.sub(r'\b(float|half|int|uint|min16float)\d?\b|[(){},\s]|\b0(\.0*)?[fhu]?(?![\w.])', '', e.text)


def split_hull(text):
    """HLSLcc's one hull function, cut at its barrier: what runs for every control point, and what runs once for the patch."""
    cut = re.search(r'\bbarrier\(\);\s*if\s*\(gl_InvocationID == 0\)\s*\{', text)
    end = text.rfind('}')
    if not cut or end < cut.end():
        raise Unsupported('hull program without patch constants')
    first = ''.join(re.findall(r'\bImmCB_\w+\[\d+\] = [^;]+;\s*', text))        # constants set at the start: both parts read them
    return text[:cut.start()] + '}\nvoid gl_patch()\n{\n' + first + text[cut.end():end]


def split_at_barrier(body):
    """gl_main cut in two at its barrier, both parts with its local variables."""
    body, n = re.subn(r'void gl_main\(\)\n\{\n((?:\t(?:int|float|bool|uint)[234]? \w+;\n)*)(.*?)\tbarrier\(\);\n\tif \(gl_InvocationID == 0\)\n\t\{\n(.*?)\n\t\}\n(?:\treturn;\n)?\}',
                      lambda m: f'void gl_main()\n{{\n{m[1]}{m[2]}}}\nvoid gl_patch()\n{{\n{m[1]}{m[3]}\n}}', body, flags=re.S)
    if n != 1:
        raise Unsupported('hull program without patch constants')
    return body


def opengl(text):
    """{stage: program} of a whole OpenGL program."""
    out = {}
    for name, stage in (('VERTEX', 'vertex'), ('HULL', 'hull'), ('DOMAIN', 'domain'), ('GEOMETRY', 'geometry'), ('FRAGMENT', 'fragment')):
        part = section(text, name)
        if part:
            out[stage] = OpenGL(part, stage)
    if not out and 'local_size_x' in text:
        return {'compute': OpenGL(text, 'compute')}
    return out


class Metal(Writer):
    """One Metal program."""

    KNOWN = {'has_base_vertex_instance': 'false', 'has_lod_query': 'true'}                # Direct3D counts vertices and instances from zero
    SYSTEM = {'position': 'gl_FragCoord', 'front_facing': 'gl_FrontFacing', 'vertex_id': 'gl_VertexID', 'instance_id': 'gl_InstanceID', 'primitive_id': 'gl_PrimitiveID', 'sample_id': 'gl_SampleID',
              'thread_position_in_grid': 'gl_GlobalInvocationID', 'thread_position_in_threadgroup': 'gl_LocalInvocationID', 'threadgroup_position_in_grid': 'gl_WorkGroupID', 'thread_index_in_threadgroup': 'gl_LocalInvocationIndex'}
    ATOMIC = {'fetch_add': 'Add', 'fetch_and': 'And', 'fetch_or': 'Or', 'fetch_xor': 'Xor', 'fetch_min': 'Min', 'fetch_max': 'Max', 'exchange': 'Exchange', 'compare_exchange_weak': 'CompareExchange'}

    def __init__(self, text, stage, group=None):
        """`group`: the size of a compute program's thread group, which Metal code does not say."""
        # a query newer Metal has, with a stand-in after it: `if(...) query; else #else stand-in; #endif`
        text = re.sub(r'#if __METAL_VERSION__ >= \d+\s*if\(has_lod_query\)\s*([^;]*;)\s*else\s*#else.*?#endif', r'\1', text, flags=re.S)
        if '[[patch(' in text.replace(' ', ''):
            raise Unsupported('tessellation programs (Metal code holds the vertex and hull programs together in a compute kernel)')
        text = text[text.index('#include <metal_stdlib>'):text.rindex('}') + 1]
        super().__init__(text, stage)
        self.private, self.shown, self.group, self.written = {}, set(), group, None
        # HLSL takes the sign of a minimum or maximum from the declaration, Metal from a cast in the call
        by_sign = {k: {m[1] for m in re.finditer(rf'atomic_fetch_(?:min|max)_explicit\(\s*reinterpret_cast\s*<\s*\w+ atomic_{k}\s*\*\s*>\s*\(\s*&\s*(\w+)', text)} for k in ('int', 'uint')}
        for by in by_sign.values():                                     # the methods of a raw buffer go by the value's type instead
            by.difference_update(re.findall(r'device uint\s*\*\s*(\w+)', text))
        if by_sign['int'] & by_sign['uint']:
            raise Unsupported('a buffer with signed and unsigned minimum or maximum')
        self.signed = by_sign['int']
        for k, v in self.KNOWN.items():
            self.scope[0][k] = E(v, num('bool'))
        self.how = {}
        self.top()

    def attributes(self):
        out = []
        while self.take('[['):
            depth, words = 1, []
            while depth:
                t = self.next()
                depth += (t == '[[') - (t == ']]')
                words.append(t)
                if not t:
                    raise Unsupported('attribute')
            out.append(' '.join(words[:-1]))
        return out

    def template(self):
        """<float, access::sample> after a texture type."""
        self.need('<')
        inside = []
        while not self.take('>'):
            inside.append(self.next())
        return inside

    def top(self):
        while self.at < len(self.tok):
            t = self.peek()
            if t == 'using':
                while self.next() != ';':
                    pass
            elif t == 'template':
                while self.peek() != '{':
                    self.next()
                self.skip_group('{', '}')
                self.take(';')
            elif t == 'struct':
                self.next()
                name = self.next()
                if self.take(';'):
                    continue
                self.structure(name)
                self.need(';')
            elif t in ('vertex', 'fragment', 'kernel'):
                self.next()
                self.program()
            elif t == '[[':
                self.early |= 'early_fragment_tests' in self.attributes()
            elif t == ';':
                self.next()
            elif t in ('constant', 'constexpr') or self.type_of(t) or t in SKIP or t in ('static', 'inline'):
                self.global_or_function()
            else:
                raise Unsupported(f'{t} at the top')
        if 'main' not in self.functions:
            raise Unsupported('no main')

    def structure(self, name):
        self.need('{')
        fields = {}
        while not self.take('}'):
            while self.peek() in SKIP:
                self.next()
            t = self.type_of(self.next())
            if t is None:
                raise Unsupported(f'struct {name}')
            d = self.dims()
            n = self.next()
            d += self.dims()
            marks = self.attributes()
            fields[n] = replace(t, dims=d, info={})
            if any('flat' in m for m in marks):
                self.how[n] = 'nointerpolation'
            elif any(m.startswith('centroid') for m in marks):
                self.how[n] = 'centroid'
            elif any('no_perspective' in m for m in marks):
                self.how[n] = 'noperspective'
            self.need(';')
        if name.endswith('_Type') and name[:-5] in self.signed:
            fields = {n: replace(f, base='int') if f.base == 'uint' else f for n, f in fields.items()}
        self.structs[name] = fields

    def global_or_function(self):
        k = 0
        while self.peek(k) in SKIP or self.peek(k) in ('static', 'inline', 'constexpr'):
            k += 1
        name = self.peek(k + 1)
        if self.peek(k + 2) == '(':
            self.at += k
            t = self.type_of(self.next())
            self.next()
            return OpenGL.function(self, t, name)
        if self.peek(k + 2) == '[' and self.type_of(self.peek(k)):       # a table: constant float4 ImmCB_0[4] = { .. };
            self.at += k
            t = self.type_of(self.next())
            self.next()
            t = replace(t, dims=self.dims())
            self.need('=')
            text = self.expression().text
            self.need(';')
            self.out(f'static const {t.text} {name}{"".join(f"[{d}]" for d in t.dims)} = {text};')
            self.scope[0][name] = E(name, t)
            return None
        while self.next() != ';':                                    # function constants
            if not self.peek():
                raise Unsupported('constant')
        if name not in self.scope[0]:
            self.scope[0][name] = E('0', num('int'))
        return None

    def stage_struct(self, name, t):
        """`Mtl_VertexOut output;` becomes one variable for each member."""
        if t.kind != 'struct' or not t.base.startswith('Mtl_'):
            return False
        self.ports(name, t, True)
        return True

    def ports(self, name, t, out):
        names = {}
        for n, f in self.structs[t.base].items():
            sem = {'mtl_Position': 'SV_Position', 'mtl_Depth': 'SV_Depth', 'mtl_CoverageMask': 'SV_Coverage', 'mtl_Layer': 'SV_RenderTargetArrayIndex'}.get(n) or semantic(n)
            if n in ('mtl_PointSize',):
                continue
            v = {'mtl_Position': 'gl_Position', 'mtl_Depth': 'gl_FragDepth'}.get(n, f'{"out" if out else "in"}_{n}')
            self.port(v, sem, f, self.how.get(n, '') if not out or self.stage == 'vertex' else '', out)
            names[n] = E(v, f)
        self.scope[-1 if out else 0][name] = E(name, t, True, ('flat', names))

    def special_member(self, e, name, f):
        return e.special[1][name]

    def returned(self, e):
        return 'return;' if e is None or e.special[:1] == ('flat',) else f'return {e.text};'

    def program(self):
        if self.peek() == '[[':
            self.early |= 'early_fragment_tests' in self.attributes()
        self.next()                                                 # result type: its struct is declared again inside
        self.next()
        self.need('(')
        while not self.take(')'):
            words = []
            while self.peek() in SKIP or self.peek() == 'threadgroup':
                words.append(self.next())
            word = self.next()
            if word == 'atomic_uint':                                   # the hidden counter of a buffer
                self.need('*')
                name = self.next()
                self.attributes()
                self.take(',')
                if not name.endswith('_counter'):
                    raise Unsupported(f'parameter {name}')
                self.scope[0][name] = E(name, T('counter', 1, (), 'counter'), True, ('counter', name[:-8]))
                continue
            if word.startswith(('texture', 'depth')):
                inside = self.template()
                t = self.type_of(word)
                t.info.update(base={'half': 'float', 'short': 'int', 'ushort': 'uint'}.get(inside[0], inside[0]), low=NARROW.get(inside[0]), image=any('write' in w for w in inside), single=word.startswith('depth'), plain='', shadow=False)
            else:
                t = self.type_of(word)
            if t is None:
                raise Unsupported(f'parameter {word}')
            ref = self.next() if self.peek() in ('&', '*') else ''
            name = self.next()
            marks = self.attributes()
            self.parameter(name, t, ref, words, marks)
            self.take(',')
        self.functions['main'] = T('void', 1, (), 'void')
        self.out('void gl_main()')
        self.block()

    def parameter(self, name, t, ref, words, marks):
        if t.kind == 'tex':
            t.info['plain'] = name
            self.texture(name, t)
            self.scope[0][name] = E(name, t)
        elif t.kind == 'sampler':
            self.scope[0][name] = E(name, t)
        elif ref == '&' and t.kind == 'struct':
            rows = []
            for n, f in self.structs[t.base].items():
                text, short = self.field(n, f)
                rows.append((text, short, n, f))
                self.shown |= {f.base} if f.kind == 'struct' else set()
            if name in ('VGlobals', 'FGlobals', 'Globals'):
                for text, short, n, f in rows:
                    self.resources[n] = Resource(n, 'uniform', f'{text};')
                    self.used.add(n)
            else:
                self.resources[name] = Resource(name, 'block', '\n'.join([f'cbuffer {name}', '{', *(f'\t{r[0]};' for r in rows), '}']))
            self.scope[0][name] = E('', t)
        elif ref == '*' and f'{name}_Type' in self.structs and self.structs[f'{name}_Type'] and t.base != f'{name}_Type':
            (n, f), = self.structs[f'{name}_Type'].items()                                # an instancing buffer: an array in a constant buffer
            self.shown |= {f.base}
            self.resources[name] = Resource(name, 'block', '\n'.join([f'cbuffer {name}', '{', f'\t{self.field(n, f)[0]};', '}']))
            self.scope[0][name] = E(n, f)
        elif ref == '*':
            rw = 'const' not in words and 'device' in words
            if t.kind == 'struct':
                self.shown.add(t.base)
                self.resources[name] = Resource(name, 'buffer', f'{"RW" if rw else ""}StructuredBuffer<{t.base}> {name};', rw)
                self.scope[0][name] = E(name, T(t.base, 1, (0,), 'struct'))
            elif self.stage == 'compute' and self.typed(name):
                base = self.typed(name)
                self.resources[name] = Resource(name, 'typed', f'{"RW" if rw else ""}Buffer<{base}> {name};', rw)
                self.scope[0][name] = E(name, T('uint', 1, (0,)), True, ('typed', base))
            else:
                self.resources[name] = Resource(name, 'raw', f'{"RW" if rw else ""}ByteAddressBuffer {name};', rw)
                self.scope[0][name] = E(name, T('uint', 1, (0,)), True, ('raw',))
        elif t.kind == 'struct' and marks and marks[0].startswith('stage_in'):
            self.ports(name, t, False)
        elif marks:
            mark = marks[0].split()[0]
            if mark in self.SYSTEM:
                self.system(self.SYSTEM[mark])
                self.scope[0][name] = E(self.SYSTEM[mark], self.scope[0][self.SYSTEM[mark]].t)
                if mark in ('vertex_id', 'instance_id'):
                    self.private[self.SYSTEM[mark]] = t
                    self.scope[0][name].t = t
                    self.inputs[-1].t = t
            elif mark in ('base_vertex', 'base_instance'):
                self.scope[0][name] = E('0', num('uint'))
            else:
                raise Unsupported(f'parameter {marks[0]}')
        else:
            raise Unsupported(f'parameter {name}')

    def typed(self, name):
        """The element type of a `Buffer<float>` or `RWBuffer<uint>`, '' for a raw buffer. Both are an array of words in Metal code,
        but a raw buffer is indexed by its bytes: `[(at >> 2)]`."""
        seen = set()
        for k in range(self.at, len(self.tok) - 1):
            if self.tok[k] != name or self.tok[k + 1] != '[':
                continue
            depth, end = 0, k + 1
            while True:
                depth += (self.tok[end] == '[') - (self.tok[end] == ']')
                if not depth:
                    break
                end += 1
            if '>>' in self.tok[k:end]:
                return ''
            before, after = self.tok[k - 5:k], self.tok[end + 1:end + 6]
            seen.add('float' if before == ['as_type', '<', 'float', '>', '('] or after == ['=', 'as_type', '<', 'uint', '>'] else 'uint')
        return 'uint' if len(seen) != 1 else seen.pop()

    def index(self, e, i):
        if e.special and e.special[0] == 'typed':
            text = f'{e.text}[{i.text}]'
            return E(f'asuint({text})' if e.special[1] == 'float' else text, num('uint'), True, ('typeditem', text, e.special[1]))
        return super().index(e, i)

    def unary(self):
        self.take('&')                                              # `&compare_value`, the only address outside a cast
        return super().unary()

    def primary(self):
        if self.peek() != 'reinterpret_cast':
            return super().primary()
        self.next()                                                 # reinterpret_cast<device atomic_uint *>(&buffer[..])
        inside = self.template()
        if len(inside) != 3 or inside[1] not in ('atomic_uint', 'atomic_int') or inside[2] != '*':
            raise Unsupported('cast of a pointer')
        self.need('(')
        self.need('&')
        e = self.expression()
        self.need(')')
        return replace(e, t=num(inside[1][7:]))

    def assignment(self):
        k = self.at
        text = super().assignment()
        item = self.item_written
        self.item_written = None
        if item:                                                    # Unity writes four values to one place, whatever the element holds
            if self.written and item[0] == self.written[0]:
                if text != self.written[1]:
                    raise Unsupported('a typed buffer with more than one value in each element (Metal code keeps only the last)')
                return ''
            self.written = item[0], text
        elif self.at > k:
            self.written = None
        return text

    item_written = None

    def assigned(self, e, op, v):
        if e.special and e.special[0] == 'typeditem':
            if op != '=':
                raise Unsupported(f'{op} on a typed buffer')
            self.item_written = e.special[1:]
            return f'{e.special[1]} = {f"asfloat({v.text})" if e.special[2] == "float" else v.text}'
        return super().assigned(e, op, v)

    def simple(self, end):
        if self.peek() == 'threadgroup':                            # shared by the group: HLSL declares it outside
            self.next()
            t = self.type_of(self.next())
            name = self.next()
            t = replace(t, dims=self.dims())
            if name in self.signed and t.base == 'uint':
                t = replace(t, base='int')
            self.shown |= {t.base} if t.kind == 'struct' else set()
            self.resources[name] = Resource(name, 'shared', f'groupshared {t.text} {name}{"".join(f"[{d}]" for d in t.dims)};')
            self.scope[-1][name] = E(name, t)
            return ''
        if self.peek() == 'constexpr' and self.peek(1) == 'sampler':     # an inline sampler: Unity makes it again from its name
            self.at += 2
            name = self.next()
            self.skip_group('(', ')')
            self.scope[-1][name] = E(name, T('SamplerState', 1, (), 'sampler'))
            return ''
        return super().simple(end)

    def atomic(self, what, a):
        if a and a[0].t.kind == 'counter':
            if what not in ('fetch_add', 'fetch_sub') or a[1].text not in ('1', '0x1', '1u', '0x1u'):
                raise Unsupported(f'{what} on a counter')
            buffer = a[0].special[1]                                # Direct3D gives the count after taking one off, Metal the one before
            return E(f'{buffer}.IncrementCounter()', num('uint')) if what == 'fetch_add' else E(f'{buffer}.DecrementCounter() + 1u', num('uint'), False)
        if what not in self.ATOMIC:
            raise Unsupported(f'atomic {what}')
        at, rest = a[0], [x for x in a[1:] if not x.text.startswith('memory_order')]
        rest = [x if x.t.base == at.t.base else E(f'as{at.t.base}({x.text})', at.t) for x in rest]
        self.temps = getattr(self, 'temps', 0) + 1
        old = f'atomic_{self.temps}'
        args = ', '.join(x.text for x in rest)
        target = f'{at.special[1]}.Interlocked{self.ATOMIC[what]}({at.special[2]}' if at.special and at.special[0] == 'rawitem' else f'Interlocked{self.ATOMIC[what]}({at.special[1] if at.special and at.special[0] == "typeditem" else at.text}'
        kept = 'uint' if at.special and at.special[0] == 'rawitem' or at.special and at.special[0] == 'typeditem' else at.t.base
        self.out(f'{kept} {old}; {target}, {args}, {old});')
        if what == 'compare_exchange_weak':
            self.out(f'{a[1].text} = {old};')                       # what was there goes into the variable with the expected value
        return E(old, num(kept))

    def dialect_call(self, name, a):
        m = re.fullmatch(r'atomic_(\w+)_explicit', name)
        if m:
            return self.atomic(m[1], a)
        if name in ('threadgroup_barrier', 'simdgroup_barrier'):     # Unity writes the second for a barrier that does not wait
            flags = set(re.findall(r'mem_flags::mem_(\w+)', a[0].text))
            what = 'All' if flags > {'threadgroup'} else 'Group' if flags == {'threadgroup'} else 'Device'
            return E(f'{what}MemoryBarrier{"WithGroupSync" if name[0] == "t" else ""}()', T('void', 1, (), 'void'))
        if name in ('bitFieldExtractU', 'bitFieldExtractI'):        # (width, offset, value)
            self.helpers.add('gl_field')
            n = max(x.t.n for x in a)
            one = lambda k: 'gl_field(' + ', '.join(f'{x.p}.{AXES[k]}' if x.t.n > 1 else said(x) if x is a[2] else x.text for x in a) + ')'
            return E(one(0) if n == 1 else f'{num(a[2].t.base, n).text}({", ".join(map(one, range(n)))})', num(a[2].t.base, n))
        if name == 'discard_fragment':
            return E('discard', T('void', 1, (), 'void'))
        if name in ('firstBit_hi', 'clz', 'firstBit_lo', 'ctz'):    # of an `int` HLSL looks for the highest 0 when it is negative, and gives a `uint`
            t = num('uint', a[0].t.n)
            bits_ = a[0].text if a[0].t.base == 'uint' else f'({t.text}){a[0].p}'
            e = E(f'31 - firstbithigh({bits_})', t, False) if name in ('firstBit_hi', 'clz') else E(f'firstbitlow({bits_})', t)
            return e if a[0].t.base == 'uint' else E(f'({num("int", t.n).text}){e.p}', num('int', t.n), False)
        if name in ('level', 'bias', 'gradient2d', 'gradient3d', 'gradientcube', 'min_lod_clamp'):
            return E(name, T(name, 1, (), 'option', {'args': a}))
        return None

    def call(self, name, a):
        if name == 'bitFieldInsert':                                # (width, offset, inserted, base)
            a = [a[3], a[2], a[1], a[0]]
        return super().call(name, a)

    def method(self, e, name, a):
        i = e.t.info
        if name.startswith('get_'):
            what = name[4:]
            if what == 'num_mip_levels':
                self.size_helper(e, '0')
                return E(f'uint(gl_levels({e.text}))', num('uint'))
            part = {'width': 'x', 'height': 'y', 'depth': 'z', 'array_size': 'z'}.get(what)
            if part is None:
                raise Unsupported(name)
            return E(f'uint({self.size_helper(e, a[0].text if a else "0").text}.{part})', num('uint'))
        option = {x.t.base: x.t.info['args'] for x in a if x.t.kind == 'option'}
        channel = [x for x in a if x.t.base.startswith('component::')]
        a = [x for x in a if x.t.kind != 'option' and x not in channel]
        plain = COORDS[i['dim']]
        if name in ('read', 'write'):
            value = a.pop(0) if name == 'write' else None
            at = a.pop(0)
            if i['array']:
                at = E(f'uint{plain + 1}({at.text}, {a.pop(0).text})', num('uint', plain + 1))
            if i['image']:
                return E(f'{e.text}[{at.text}]' + (f' = {value.text}' if value else ''), num(i['base'], 4))
            if i['ms']:
                return self.tex_call('Load', e, '', at, a[:1])
            if i['dim'] == 'Buffer':
                return self.tex_call('Load', e, '', at)
            return self.tex_call('Load', e, '', E(f'int{at.t.n + 1}({at.text}, {a[0].text if a else "0"})', num('int', at.t.n + 1)))
        s, uv = a.pop(0).text, a.pop(0)
        if i['array']:
            k = a.pop(0)
            uv = E(f'{num("float", uv.t.n + 1).text}({uv.text}, {k.text})', num('float', uv.t.n + 1))
        tex = i['plain']
        own = s == f'sampler{tex}'
        if name in ('sample_compare', 'gather_compare'):
            zero = 'level' in option and not (self.stage == 'fragment' and 'Cube' in i['dim'])  # GL has no such cube lookup
            how = 'GatherCmp' if name[0] == 'g' else 'SampleCmpLevelZero' if zero else 'SampleCmp'
            self.compare.add(s[7:] if s.startswith('sampler') else tex)
            args = ', '.join([uv.text, a[0].text, *(x.text for x in a[1:])])
            return E(f'{e.text}.{how}compare({s}, {args})', num('float', 4 if name[0] == 'g' else 1))
        if not s.startswith('sampler'):
            raise Unsupported(f'sampler {s}')
        self.sampled.add(tex if own else s[7:])
        if name == 'gather':
            part = channel[0].text[-1] if channel else 'x'
            if a and a[0].text.replace(' ', '') == 'int2(0,0)':
                a = a[1:]
            return self.tex_call('Gather' + {'x': 'Red', 'y': 'Green', 'z': 'Blue', 'w': 'Alpha'}[part], e, s, uv, a)
        if name in ('calculate_clamped_lod', 'calculate_unclamped_lod'):
            return E(f'{e.text}.CalculateLevelOfDetail{"Unclamped" if "un" in name else ""}({s}, {uv.text})', num('float'))
        if name != 'sample':
            raise Unsupported(name)
        if 'level' in option:
            return self.tex_call('SampleLevel', e, s, uv, [*option['level'], *a])
        if 'bias' in option:
            return self.tex_call('SampleBias', e, s, uv, [*option['bias'], *a])
        grad = next((v for k, v in option.items() if k.startswith('gradient')), None)
        if grad:
            return self.tex_call('SampleGrad', e, s, uv, [*grad, *a])
        return self.tex_call('Sample' if self.stage == 'fragment' else 'SampleLevel', e, s, uv, a if self.stage == 'fragment' else [E('0.0', num('float')), *a])
