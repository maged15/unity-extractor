"""Random methods in C, compiled, recovered and run beside the machine code: every one that comes back must give the same numbers.

    python tests/il2cpp_fuzz/run.py 1 2000                          seed and number of methods; clang -O2
    python tests/il2cpp_fuzz/run.py 1 2000 --cc gcc --flags=-Os --divisions
    python tests/il2cpp_fuzz/run.py --record                        write ../il2cpp_code.json again, which the unit tests run without a compiler

Needs clang or gcc on 64-bit Linux, but neither Unity nor .NET.
"""
import argparse, base64, collections, ctypes, json, random, struct, subprocess, sys, tempfile, zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import forged  # noqa: E402
import metadata as md  # noqa: E402

RECORD = Path(__file__).resolve().parent.parent / 'il2cpp_code.json'
C = {'bool': 'uint8_t', 'byte': 'uint8_t', 'sbyte': 'int8_t', 'short': 'int16_t', 'ushort': 'uint16_t', 'int': 'int32_t', 'uint': 'uint32_t', 'long': 'int64_t', 'ulong': 'uint64_t', 'float': 'float',
     'double': 'double'}
WHOLE, REAL = ('int', 'int', 'int', 'uint', 'long', 'ulong', 'byte', 'sbyte', 'short', 'ushort'), ('float', 'double')
ALL = (*WHOLE, *REAL, 'bool', 'float')
DIVISORS = (2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 15, 16, 24, 25, 30, 32, 60, 64, 90, 100, 128, 180, 255, 256, 360, 365, 500, 1000, 1024, 3600, 10000, 65535, 65536, 86400, 1000000, 10000000, -2, -3, -7, -10)
# what went wrong once, or is easily got wrong: (type it returns, types of its arguments, body)
KNOWN = [
    ('int', 'int', 'return a / 7;'), ('int', 'int', 'return a % 360;'), ('int', 'int', 'return a / 2;'), ('int', 'int', 'return a % 2;'), ('int', 'int', 'return a / 8;'), ('int', 'int', 'return a % 8;'),
    ('int', 'int', 'return a / -7;'), ('int', 'int', 'return a / 3;'), ('int', 'int', 'return (a % 3600) / 60;'), ('int', 'int', 'return a / 60 % 60;'), ('int', 'int', 'return a % 10 * 10 + a / 10 % 10;'),
    ('int', 'uint', 'return (int32_t)(a / 14);'), ('uint', 'uint', 'return a / 7;'), ('uint', 'uint', 'return a % 1000 / 100;'), ('int', 'byte', 'return a / 10;'), ('int', 'short', 'return a / 10;'),
    ('int', 'ushort', 'return a % 100;'), ('long', 'long', 'return a / 8;'), ('long', 'long', 'return a / 100;'), ('long', 'long', 'return a % 60;'), ('int', 'long', 'return (int32_t)(a / 10000000 % 60);'),
    ('int', 'long', 'return (int32_t)(a % 12);'), ('ulong', 'ulong', 'return a % 12;'), ('int', 'ulong', 'return (int32_t)(a / 5 % 60);'), ('short', 'long', 'return (int16_t)(a % -7);'),
    ('bool', 'int', 'return a % 7 == 0;'), ('bool', 'int', 'return a % 6 != 0;'), ('bool', 'uint', 'return a % 12 == 0;'), ('bool', 'long', 'return a % 10 == 0;'), ('bool', 'long', 'return a % 10 % 5 != 0;'),
    ('int', 'ushort ushort', 'return a % (b | 1);'), ('byte', 'byte byte', 'return a / (b | 1);'), ('sbyte', 'sbyte sbyte', 'return (int8_t)(a / 2 / (b | 1));'), ('short', 'short short', 'return a / 2 % (b | 1);'),
    ('bool', 'uint', 'return (int8_t)a / 2 % 7 == 0;'), ('short', 'int', 'return (int16_t)(a / 3600 % -7 / -2);'),
    ('byte', 'byte', 'uint8_t x = a; __asm__("shlb $9, %0" : "+q"(x)); return x;'), ('ushort', 'ushort', 'uint16_t x = a; __asm__("shrw $17, %0" : "+r"(x)); return x;'),
    ('sbyte', 'sbyte', 'int8_t x = a; __asm__("sarb $12, %0" : "+q"(x)); return x;'), ('byte', 'byte', 'uint8_t x = a; __asm__("rolb $11, %0" : "+q"(x)); return x;'),
    ('float', 'uint uint double', 'if (((a + b) & 8) == 0) { c = c + c - c * c; c = c + c - c * c; } return ((c < c) ? (float)c + 1.0f : (float)c * -0.001f) - ((-0.001f - (float)c) - (float)c);'),
    ('float', 'int float float', 'float x = b; for (int i = 0; i < (a & 15); i++) { if (i & 1) x = c; else x = x * 0.5f + 1.0f; } return x;'),
    ('float', 'int', 'switch (a) { case 0: return 1.5f; case 1: return -2.0f; case 2: return 0.25f; case 3: return 1e10f; case 4: return 3.0f; case 5: return 0.1f; } return 7.0f;'),
    ('int', 'int', 'switch (a) { case 0: return 15; case 1: return -2; case 2: return 25; case 3: return 100000; case 4: return 3; case 5: return 1; } return 7;'),
    ('float', 'float float', 'return ' + ' - ('.join(f'(a + {k}.0f) * (b - {k * k}.0f)' for k in range(1, 48)) + ')' * 46 + ';'),            # more values at once than 32
]


class Method:
    """The body of a method that means the same in C and C#: nothing overflows but what wraps, nothing divides by nothing."""
    def __init__(self, r, args, returns):
        self.r, self.vars, self.returns, self.n, self.loops = r, dict(args), returns, 0, 0

    def number(self, t):
        r = self.r
        if t == 'bool':
            return r.choice('01')
        if t in REAL:
            v = r.choice(('0.0', '1.0', '-1.0', '0.5', '2.0', '3.25', '100.0', '-0.001', '1e10', '0.1'))
            return v + 'f' if t == 'float' else v
        v = r.choice((0, 1, 2, 3, 4, 5, 7, 8, 10, 15, 16, 31, 32, 60, 100, 127, 128, 255, 256, 1000, 65535, 65536, r.getrandbits(31), -1, -2, -3, -10))
        return f'(({C[t]}){v}{"LL" if abs(v) >= 1 << 31 else ""})'

    def leaf(self, t):
        near = [v for v, k in self.vars.items() if k == t]
        if near and self.r.random() < .75:
            return self.r.choice(near)
        if self.vars and self.r.random() < .5:
            v = self.r.choice([*self.vars])
            if (self.vars[v] in REAL) == (t in REAL) and t != 'bool':
                return f'(({C[t]}){v})'
        return self.number(t)

    def value(self, t, depth):
        r, x = self.r, lambda u=t: self.value(u, depth - 1)
        if depth <= 0 or r.random() < .12:
            return self.leaf(t)
        q = r.random()
        if t == 'bool':
            if q < .6:
                u = r.choice(ALL)
                return f'({x(u)} {r.choice(("<", "<=", ">", ">=", "==", "!="))} {x(u)})'
            return f'({x()} {r.choice(("&&", "||"))} {x()})' if q < .85 else f'(!{x()})'
        if t in REAL:
            if q < .7:
                return f'({x()} {r.choice("+-*/+-*")} {x()})'
            if q < .85:
                return f'(({C[t]}){x(r.choice(("int", "long", "float", "double", "short")))})'
            return f'({x("bool")} ? {x()} : {x()})' if q < .95 else f'(- {x()})'
        c, w = C[t], 63 if 'long' in t else 31
        if t in ('byte', 'sbyte', 'short', 'ushort'):
            return f'(({c})({x(r.choice(("int", "int", "uint", "long")))}))' if q < .8 else self.leaf(t)
        if q < .45:
            return f'({x()} {r.choice(("+", "-", "*", "&", "|", "^", "+", "-"))} {x()})'
        if q < .55:
            return f'({x()} {r.choice(("<<", ">>"))} ' + (f'({x("int")} & {w}))' if r.random() < .4 else f'{r.randrange(1, w + 1)})')
        if q < .65:
            return f'({x()} {r.choice("/%")} ({c}){abs(k) if t[0] == "u" else k})' if (k := r.choice(DIVISORS)) and r.random() < .8 else f'(({x()} >> 1) {r.choice("/%")} ({x()} | 1))'
        if q < .7:
            return f'(({c})({r.choice("~-")} {x()}))'
        if q < .85:
            return f'(({c}){x(r.choice((*WHOLE, "bool")))})'
        if q < .88 and t in ('int', 'long'):
            y = self.leaf(r.choice(REAL))
            return f'(({c})(({y} > -1000000 && {y} < 1000000) ? {y} : 0))'
        return f'({x("bool")} ? {x()} : {x()})'

    def block(self, depth, n):
        before = dict(self.vars)
        out = ' '.join(self.statement(depth) for _ in range(n))
        self.vars = before
        return '{ ' + out + ' }'

    def statement(self, depth):
        r, q = self.r, self.r.random()
        own = [k for k in self.vars if k[0] != 'i']
        if q < .25 or not own:
            t = r.choice(ALL)
            v, self.n = f'v{self.n}', self.n + 1
            line = f'{C[t]} {v} = {self.value(t, 2)};'
            self.vars[v] = t
            return line
        if q < .6 or depth <= 0:
            v = r.choice(own)
            t = self.vars[v]
            return f'{v} = {self.value(t, 2)};' if t == 'bool' or r.random() < .5 else f'{v} {r.choice(("+=", "-=", "*=") if t in REAL else ("+=", "-=", "^=", "|=", "&="))} {self.value(t, 2)};'
        if q < .78:
            return f'if ({self.value("bool", 2)}) {self.block(depth - 1, r.randint(1, 3))}' + (f' else {self.block(depth - 1, r.randint(1, 3))}' if r.random() < .5 else '')
        if q < .9 and self.loops < 2:
            i, self.n, self.loops = f'i{self.n}', self.n + 1, self.loops + 1
            before, end = dict(self.vars), r.choice((str(r.randint(2, 40)), f'({self.value("int", 1)} & 31)'))
            self.vars[i] = 'int'
            body = self.block(depth - 1, r.randint(1, 3))
            if r.random() < .3:
                body = f'{{ if ({self.value("bool", 1)}) {r.choice(("break", "continue"))}; {body} }}'
            self.vars, self.loops = before, self.loops - 1
            return f'for (int32_t {i} = 0; {i} < {end}; {i}++) {body}' if r.random() < .7 else f'for (int32_t {i} = {end}; {i} > 0; {i} -= {r.randint(1, 3)}) {body}'
        if q < .94:
            return f'switch ({self.value("int", 1)}) {{ ' + ' '.join(f'case {k}: {self.block(0, 1)} {"break;" if r.random() < .85 else ""}' for k in range(r.randint(3, 8))) + f' default: {self.block(0, 1)} }}'
        return f'if ({self.value("bool", 1)}) return {self.value(self.returns, 1)};' if q < .96 else ';'

    def division(self, t, depth):
        r, q, c = self.r, self.r.random(), C[t]
        if depth <= 0 or r.random() < .2:
            return self.leaf(t)
        x = self.division(t, depth - 1)
        k = r.choice(DIVISORS) if r.random() < .85 else r.randrange(2, 1 << r.randrange(2, 31))
        k = abs(k) if t[0] == 'u' else k
        if q < .7:
            return f'({x} {r.choice("/%")} ({c}){k})'
        if q < .82:
            return f'({x} {r.choice("+-*")} ' + (f'({c}){r.choice((1, 2, 3, 5, 10, 100))})' if q < .76 else f'{self.division(t, depth - 1)})')
        if q < .9:
            return f'(({c})({C[r.choice(WHOLE)]}){x})'
        return f'(({x} % ({c}){k}) {r.choice(("==", "!="))} 0 ? {x} : {self.leaf(t)})' if q < .95 else f'({x} & ({c}){r.choice((7, 15, 255, 1023))})'


def method(r, divisions):
    if not divisions:
        args, returns = [r.choice(ALL) for _ in range(r.randint(1, 5))], r.choice(ALL)
        m = Method(r, zip('abcde', args), returns)
        return returns, args, ' '.join(m.statement(2) for _ in range(r.randint(0, 5))) + f' return {m.value(returns, 3)};'
    t = r.choice(('int', 'int', 'uint', 'long', 'ulong'))
    args = [r.choice((*WHOLE, t, t)) for _ in range(r.randint(1, 2))]
    m, returns = Method(r, zip('ab', args), t), r.choice((t, t, t, 'byte', 'short', 'int', 'bool'))
    if returns == 'bool':
        return returns, args, f'return {m.division(t, 2)} % {r.choice((2, 3, 5, 6, 7, 10, 12, 60))} {r.choice(("==", "!="))} 0;'
    return returns, args, f'return ({C[returns]}){m.division(t, r.randint(1, 4))};'


def compiled(methods, folder, cc, flags):
    """(the compiled library, [(name, returns, args, address)], the parts of it that code and constants lie in)."""
    lines = ['#include <stdint.h>'] + [f'{C[t]} m{k}({", ".join(f"{C[a]} {x}" for a, x in zip(args, "abcde"))}, const void* method) {{ {body} }}' for k, (t, args, body) in enumerate(methods)]
    (folder / 'code.c').write_text('\n'.join(lines + ['void end_of_code(void) {}']))
    subprocess.run([cc, '-shared', '-fPIC', '-fwrapv', '-w', '-nostdlib', '-fno-asynchronous-unwind-tables', *flags, '-o', str(folder / 'code.so'), str(folder / 'code.c'), '-lm'], check=True)
    lib = md.Library(folder / 'code.so')
    parts = [(a, bytes(lib.raw[o:o + n]), x) for a, n, o, x in lib.segments if a and not lib.writable(a)]                   # what lies at 0 is only the file's head
    return [(f'm{k}', t, args, lib.symbols[f'm{k}']) for k, (t, args, _) in enumerate(methods)], parts


def argument(r, t):
    w = forged.BITS[t]
    if t == 'bool':
        return r.randrange(2)
    if t in REAL:
        return forged.as_bits(r.choice((0.0, -0.0, 1.0, -1.0, .5, 3.7, -2.25, 1e10, -1e10, 1e20, float('inf'), float('-inf'), float('nan'), r.uniform(-50, 50), r.uniform(-5, 5), float(r.randrange(-20, 20)))), w)
    return (r.choice((0, 1, 2, 3, 4, 5, 6, 7, 10, 20, 0x7f, 0x80, 0xff, 0x7fff, 0x8000, 0xffff, 0x7fffffff, 0x80000000, 0xffffffff, (1 << 63) - 1, 1 << 63, (1 << 64) - 1)) if r.random() < .5 else
            r.getrandbits(r.choice((4, 8, 31, 64)))) & (1 << w) - 1


def answers(r, folder, methods, runs):
    """{method: [[arguments, what the machine code returns]]}"""
    kinds = {**{t: getattr(ctypes, f'c_{"u" * (t[0] in "ub")}int{w}') for t, w in forged.BITS.items() if t not in REAL}, 'sbyte': ctypes.c_int8, 'float': ctypes.c_float, 'double': ctypes.c_double}
    lib, out = ctypes.CDLL(str(folder / 'code.so')), {}
    for name, returns, args, _ in methods:
        f = getattr(lib, name)
        f.restype, f.argtypes, out[name] = kinds[returns], [kinds[a] for a in args] + [ctypes.c_void_p], []
        for _ in range(runs):
            given = [argument(r, t) for t in args]
            got = bytes(kinds[returns](f(*(kinds[t].from_buffer_copy(struct.pack('<Q', v)) for t, v in zip(args, given)), None)))
            out[name].append([given, int.from_bytes(got, 'little')])
    return out


def compare(methods, bodies, rows):
    """[(method, arguments, what the machine code gives, what the recovered code does)] of those that differ."""
    wrong = []
    for name, returns, args, _ in methods:
        for given, want in rows[name] if not isinstance(bodies[name], str) else ():
            try:
                got = forged.run(bodies[name], returns, args, given)
            except (forged.Wrong, ArithmeticError, IndexError, struct.error) as e:
                got = f'{type(e).__name__}: {e}'
            if isinstance(got, str) or not forged.same(returns, got, want):
                wrong.append((name, [hex(x) for x in given], hex(want), got if isinstance(got, str) else hex(got)))
                break
    return wrong


def attempt(seed, methods, cc, flags, runs):
    with tempfile.TemporaryDirectory() as d:
        listed, parts = compiled(methods, Path(d), cc, flags)
        rows = answers(random.Random(seed), Path(d), listed, runs)
        return listed, parts, rows, forged.recovered(listed, parts, d)


def record():
    out = []
    for seed, (cc, flags, divisions, n) in enumerate((('clang', '-O2', True, 60), ('clang', '-O1', False, 60), ('clang', '-Oz', False, 60), ('gcc', '-O2', True, 60), ('gcc', '-O1', False, 60))):
        r = random.Random(seed)
        methods = [(t, args.split(), body) for t, args, body in KNOWN] + [method(r, divisions or k % 4 == 0) for k in range(n)]
        _, _, rows, bodies = attempt(seed, methods, cc, [flags], 12)
        methods = [m for k, m in enumerate(methods) if not isinstance(bodies[f'm{k}'], str) and len(m[2]) < 1500]                          # those that are refused have nothing to compare
        listed, parts, rows, bodies = attempt(seed, methods, cc, [flags], 12)
        print(cc, flags, len(methods), 'methods', compare(listed, bodies, rows) or 'all the same')
        out.append({'compiler': f'{cc} {flags}', 'parts': [[a, base64.b64encode(zlib.compress(b, 9)).decode(), x] for a, b, x in parts],
                    'methods': [[*m, body, rows[m[0]]] for m, (*_, body) in zip(listed, methods)]})
    text = '[' + ',\n'.join('{' + f'"compiler": {json.dumps(b["compiler"])},\n"parts": {json.dumps(b["parts"])},\n"methods": [\n' + ',\n'.join(json.dumps(m, separators=(',', ':')) for m in b['methods']) + ']}' for b in out) + ']\n'
    RECORD.write_text(text, encoding='utf-8', newline='\n')


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('seed', type=int, nargs='?', default=1)
    p.add_argument('count', type=int, nargs='?', default=1000)
    p.add_argument('--cc', default='clang')
    p.add_argument('--flags', default='-O2')
    p.add_argument('--divisions', action='store_true', help='methods that mostly divide by constants')
    p.add_argument('--record', action='store_true')
    a = p.parse_args()
    if a.record:
        return record()
    r = random.Random(a.seed)
    methods = [method(r, a.divisions) for _ in range(a.count)]
    listed, _, rows, bodies = attempt(a.seed, methods, a.cc, a.flags.split(), 14)
    refused = collections.Counter(x for x in bodies.values() if isinstance(x, str))
    wrong = compare(listed, bodies, rows)
    print(f'{a.cc} {a.flags}, seed {a.seed}: {len(bodies) - sum(refused.values())} of {len(bodies)} recovered, {len(wrong)} wrong; refused:', dict(refused.most_common()))
    for name, *what in sorted(wrong, key=lambda x: len(methods[int(x[0][1:])][2]))[:8]:
        t, args, body = methods[int(name[1:])]
        print(f'  {name}: {t} ({", ".join(args)}) {body[:600]}\n    arguments {what[0]}: {what[1]}, recovered {what[2]}')
    sys.exit(bool(wrong))


if __name__ == '__main__':
    main()
