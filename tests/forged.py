"""An Il2Cpp build made up on the spot: the machine code of a few functions, and around it as much of a game as the recovery asks for.
And a small processor for the .NET code that is recovered from it. Neither needs a compiler, Unity or .NET."""
import math, struct, sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent.parent / 'il2cpp')]
import assembly, il, metadata as md, program  # noqa: E402

BITS = {'bool': 8, 'char': 16, 'sbyte': 8, 'byte': 8, 'short': 16, 'ushort': 16, 'int': 32, 'uint': 32, 'long': 64, 'ulong': 64, 'float': 32, 'double': 64}
NAMES = {'void': 'Void', 'bool': 'Boolean', 'char': 'Char', 'sbyte': 'SByte', 'byte': 'Byte', 'short': 'Int16', 'ushort': 'UInt16', 'int': 'Int32', 'uint': 'UInt32', 'long': 'Int64', 'ulong': 'UInt64',
         'float': 'Single', 'double': 'Double', 'string': 'String', 'object': 'Object'}
VERSION, TABLES, BASE = md.LAYOUTS[0], 0x40000000, 0x1000


# ---- the build -----------------------------------------------------------------------------------
class Forge:
    """global-metadata.dat of version 31, and a Linux library whose tables fit it: one class `T` with static methods in Test.dll."""
    def __init__(self, methods, parts):
        """methods: [(name, type it returns, [types of its arguments], address of its code)]; parts: [(address, bytes, is it code)]."""
        self.texts, self.at, self.types, self.kinds = bytearray(b'\0'), {'': 0}, [], {}
        self.data = bytearray(16)                                   # sixteen zeros: what every empty table points to
        self.methods, self.parts = methods, parts

    def text(self, s):
        if s not in self.at:
            self.at[s] = len(self.texts)
            self.texts += s.encode() + b'\0'
        return self.at[s]

    def type(self, name, index=0):
        """The number of a type: one of the runtime's own by its name, any other by the number of its definition."""
        if name not in self.kinds:
            self.kinds[name] = len(self.types)
            self.types.append((index, next((k for k, v in md.ELEMENT.items() if v == name), md.CLASS) << 16))
        return self.kinds[name]

    @staticmethod
    def row(layout, **values):
        rows = [x for x in layout if not x[2] or x[2] in VERSION]
        return struct.pack('<' + ''.join(x[1] for x in rows), *(values.get(x[0], -1 if x[1] == 'i' else 0) for x in rows))

    def metadata(self):
        own = [*dict.fromkeys(['Object', 'ValueType', *NAMES.values(), 'Array', 'Exception', 'Enum'])]
        short = {v: k for k, v in NAMES.items()}
        value = {NAMES[k] for k in ('void', *BITS)}
        types = []
        for i, n in enumerate([*own, 'T']):
            up = -1 if n == 'Object' else self.type('ValueType', own.index('ValueType')) if n in value or n == 'Enum' else self.type('object')
            types.append(self.row(md.TYPE, name=self.text(n), namespace=self.text('System' if n != 'T' else ''), byval=self.type(short.get(n, n), i), parent=up, methodStart=0 if n == 'T' else -1,
                                  methodCount=len(self.methods) if n == 'T' else 0, fieldCount=0, flags=0x100181 if n == 'T' else 0x100109 if n in value else 0x100001,
                                  bits=1 if n in value else 0, token=0x02000001 + (0 if n == 'T' else i)))
        self.count, methods, params = len(types), [], []
        for k, (name, returns, args, _) in enumerate(self.methods):
            methods.append(self.row(md.METHOD, name=self.text(name), declaring=len(own), returns=self.type(returns), returnToken=0x08000000, parameterStart=len(params), token=0x06000001 + k, flags=0x96,
                                    slot=0xffff, parameterCount=len(args)))
            params += [self.row(md.PARAMETER, name=self.text('abcdefgh'[j]), token=0x08000001 + len(params) + j, type=self.type(a)) for j, a in enumerate(args)]
        images = [self.row(md.IMAGE, name=self.text(n), assembly=i, typeStart=a, typeCount=c, token=1, attributeStart=0) for i, (n, a, c) in enumerate((('mscorlib.dll', 0, len(own)), ('Test.dll', len(own), 1)))]
        books = [struct.pack('<iIiiiiiIiI4i8s', i, 0x20000001, 0, i, self.text(n), 0, 0, 0x8004, 0, 0, 1, 0, 0, 0, bytes(8)) for i, n in enumerate(('mscorlib', 'Test'))]
        body = {'string': bytes(self.texts), 'methods': b''.join(methods), 'parameters': b''.join(params), 'typeDefinitions': b''.join(types), 'images': b''.join(images), 'assemblies': b''.join(books),
                'referencedAssemblies': bytes(4), 'attributeDataRange': bytes(8)}
        sections = [n for n, need in md.SECTIONS if not need or need in VERSION]
        head, data, start = b'', b'', 8 + 8 * len(sections)
        for n in sections:
            b = body.get(n, b'')
            head, data = head + struct.pack('<ii', start + len(data), len(b)), data + b + bytes(-len(b) % 4)
        return struct.pack('<Ii', md.MAGIC, 31) + head + data

    def put(self, *words):
        """The address of a row of pointers in the library's data."""
        at = TABLES + len(self.data)
        self.data += struct.pack(f'<{len(words)}Q', *words)
        return at

    def library(self):
        """Call it after `metadata`, whose types it lists."""
        types = self.put(*(self.put(*t) for t in self.types))
        nothing, sizes = self.put(*[TABLES] * self.count), self.put(*[self.put(16, 0)] * self.count)
        self.put(0, TABLES, 0, TABLES, 0, TABLES, len(self.types), types, 0, TABLES, self.count, nothing, self.count, sizes, 0, TABLES)            # Il2CppMetadataRegistration
        names = []
        for n in (b'mscorlib.dll\0\0\0\0', b'Test.dll\0\0\0\0\0\0\0\0'):
            names.append(TABLES + len(self.data))
            self.data += n
        codes = self.put(*(a for *_, a in self.methods))
        modules = self.put(self.put(names[0], 0, 0, *[0] * 12), self.put(names[1], len(self.methods), codes, *[0] * 12))
        self.put(*[0] * 12, 2, modules)                                                                                        # the end of Il2CppCodeRegistration
        parts, head, body = [*self.parts, (TABLES, bytes(self.data), False)], b'', b''
        start = 64 + 56 * len(parts)
        for a, b, code in parts:
            head += struct.pack('<IIQQQQQQ', 1, 5 if code else 4, start + len(body), a, a, len(b), len(b), 16)
            body += b + bytes(-len(b) % 16)
        return b'\x7fELF\2\1\1' + bytes(9) + struct.pack('<HHIQQQIHHHHHH', 3, 62, 1, 0, 64, 0, 0, 64, 56, len(parts), 64, 0, 0) + head + body


def recovered(methods, parts, folder):
    """{method: (IL, the deepest its stack may get, the types of its variables) or the reason why it did not come back}."""
    f, folder = Forge(methods, parts), Path(folder)
    (folder / 'global-metadata.dat').write_bytes(f.metadata())
    (folder / 'GameAssembly.so').write_bytes(f.library())
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 6000))
    p = program.Program(folder / 'global-metadata.dat', folder / 'GameAssembly.so')
    recovery, out = il.Recovery(p), {}

    class Bodies:
        def __call__(self, asm, k):
            code, stack, sig, rows = got = recovery(asm, k)
            out[p.m.string(p.m.methods[k].name)] = recovery.bad.get(k) or (code, stack, [next(n for n in BITS if md.ELEMENT[b] == n) for b in sig[2 if sig[1] < 0x80 else 3:]] if sig else [])
            return got

        def __getattr__(self, name):
            return getattr(recovery, name)
    assembly.Assembly(p, p.m.images[1], Bodies(), recovery.attributes).finish()
    p.l.raw.close()
    return out


# ---- the processor -------------------------------------------------------------------------------
class Wrong(Exception):
    """.NET would not run this code."""


def signed(v, w):
    return v - (1 << w) if v >> w - 1 & 1 else v


def as_float(v, w):
    return struct.unpack('<f' if w == 32 else '<d', v.to_bytes(w // 8, 'little'))[0]


def as_bits(x, w):
    try:
        return int.from_bytes(struct.pack('<f' if w == 32 else '<d', x), 'little')
    except OverflowError:
        return 0x7f800000 if x > 0 else 0xff800000


def rounded(x, k):
    return x if k == 'r8' else as_float(as_bits(x, 32), 32)


KIND = {**dict.fromkeys(('bool', 'char', 'sbyte', 'byte', 'short', 'ushort', 'int', 'uint'), 'i4'), 'long': 'i8', 'ulong': 'i8', 'float': 'r4', 'double': 'r8'}
WIDE = {'i4': 32, 'i8': 64, 'r4': 32, 'r8': 64}
SIGNED = ('sbyte', 'short', 'int', 'long')
CONV = {0x67: 'sbyte', 0x68: 'short', 0x69: 'int', 0x6a: 'long', 0x6b: 'float', 0x6c: 'double', 0x6d: 'uint', 0x6e: 'ulong', 0xd1: 'ushort', 0xd2: 'byte'}
LOAD = {0x46: 'sbyte', 0x47: 'byte', 0x48: 'short', 0x49: 'ushort', 0x4a: 'int', 0x4b: 'uint', 0x4c: 'long', 0x4e: 'float', 0x4f: 'double'}
STORE = {0x52: 'byte', 0x53: 'short', 0x54: 'int', 0x55: 'long', 0x56: 'float', 0x57: 'double'}
JUMPS = {0x3b: 'eq', 0x3c: 'ge', 0x3d: 'gt', 0x3e: 'le', 0x3f: 'lt', 0x40: 'ne', 0x41: 'ge.un', 0x42: 'gt.un', 0x43: 'le.un', 0x44: 'lt.un'}
TESTS = {1: 'eq', 2: 'gt', 3: 'gt.un', 4: 'lt', 5: 'lt.un'}


def widened(t, v):
    """(kind, value) that a value of a type becomes on the stack."""
    k, w = KIND[t], BITS[t]
    if k[0] == 'r':
        return k, as_float(v, w)
    v &= (1 << w) - 1
    return k, signed(v, w) & (1 << WIDE[k]) - 1 if t in SIGNED else v


def kept(t, x):
    """The bits of a value from the stack in a variable of a type."""
    k, v = x
    if KIND[t] != k and not KIND[t][0] == k[0] == 'r':
        raise Wrong(f'{k} where {t} belongs')
    return as_bits(v, BITS[t]) if k[0] == 'r' else v & (1 << BITS[t]) - 1


def converted(t, x, unsigned=False):
    k, v = x
    if KIND[t][0] == 'r':
        x = v if k[0] == 'r' else float(v if unsigned else signed(v, WIDE[k]))
        if k[0] != 'r' and t == 'float':                              # once only: by way of a double it could be rounded twice
            x = nearest(v if unsigned else signed(v, WIDE[k]))
        return KIND[t], rounded(x, KIND[t])
    if k[0] == 'r':
        w = BITS[t]
        n = 1 << w - 1 if math.isnan(v) or math.isinf(v) or not -(1 << w - 1) <= int(v) < 1 << w - (t in SIGNED) else int(v)
        return widened(t, n & (1 << w) - 1)
    return widened(t, signed(v, WIDE[k]) & (1 << 64) - 1 if t in SIGNED else v)


def nearest(n):
    """The float next to a whole number."""
    s, n = n < 0, abs(n)
    drop = max(n.bit_length() - 24, 0)
    q, rest, half = n >> drop, n & (1 << drop) - 1, (1 << drop) >> 1
    q += drop > 0 and (rest > half or rest == half and q & 1)
    return -float(q << drop) if s else float(q << drop)


def compared(op, a, b):
    if a[0] != b[0] and not a[0][0] == b[0][0] == 'r':
        raise Wrong(f'{a[0]} compared with {b[0]}')
    (k, x), (_, y), (op, _, un) = a, b, op.partition('.')
    if k[0] == 'r':
        if x != x or y != y:
            return bool(un) or op == 'ne'
    elif not un and op not in ('eq', 'ne'):
        x, y = signed(x, WIDE[k]), signed(y, WIDE[k])
    return {'eq': x == y, 'ne': x != y, 'lt': x < y, 'le': x <= y, 'gt': x > y, 'ge': x >= y}[op]


def calculated(op, a, b):
    (k, x), (j, y) = a, b
    if 0x62 <= op <= 0x64:                                            # shifts
        w = WIDE[k]
        if k[0] != 'i' or j != 'i4':
            raise Wrong(f'{k} shifted by {j}')
        y &= w - 1
        return k, (x << y if op == 0x62 else signed(x, w) >> y if op == 0x63 else x >> y) & (1 << w) - 1
    if k != j and not k[0] == j[0] == 'r':
        raise Wrong(f'{k} and {j} in one calculation')
    if k[0] == 'r':
        k = 'r8' if 'r8' in (k, j) else 'r4'
        if op == 0x5b and y == 0:
            v = math.nan if x == 0 or x != x else math.copysign(math.inf, x) * math.copysign(1, y)
        elif op in (0x58, 0x59, 0x5a, 0x5b):
            v = x + y if op == 0x58 else x - y if op == 0x59 else x * y if op == 0x5a else x / y
        elif op == 0x5d:
            v = math.nan if y == 0 or math.isinf(x) or x != x or y != y else math.fmod(x, y)
        else:
            raise Wrong(f'operation {op:#x} of {k}')
        return k, rounded(v, k)
    w = WIDE[k]
    s, t = signed(x, w), signed(y, w)
    if op in (0x5b, 0x5c, 0x5d, 0x5e) and (not y or op in (0x5b, 0x5d) and t == -1 and s == -1 << w - 1):
        raise ArithmeticError('a division that .NET throws at')
    if op in (0x5b, 0x5d):
        q = abs(s) // abs(t) * (1 if (s < 0) == (t < 0) else -1)
        v = q if op == 0x5b else s - q * t
    else:
        v = {0x58: lambda: x + y, 0x59: lambda: x - y, 0x5a: lambda: x * y, 0x5c: lambda: x // y, 0x5e: lambda: x % y, 0x5f: lambda: x & y, 0x60: lambda: x | y, 0x61: lambda: x ^ y}[op]()
    return k, v & (1 << w) - 1


def run(body, returns, types, args, steps=200000):
    """The bits of what a method returns. It is as strict as .NET about what lies on the stack."""
    code, deepest, variables = body
    args, local, stack, at = list(args), [0] * len(variables), [], 0
    where = {'a': (types, args), 'v': (variables, local)}
    num = lambda f, i: struct.unpack_from(f, code, i)[0]
    for _ in range(steps):
        if len(stack) > deepest:
            raise Wrong(f'{len(stack)} values on a stack of {deepest}')
        op, at = code[at], at + 1
        if op == 0:
            pass
        elif op <= 0x13 or op == 0xfe and code[at] in (0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x0e):       # arguments and variables
            if op == 0xfe:
                what, i, at = code[at] - 0x09, num('<H', at + 1), at + 3
            elif op >= 0x0e:
                what, i, at = op - 0x0e, code[at], at + 1
            else:
                what, i = (0 if op < 6 else 3 if op < 10 else 5), (op - 2) % 4
            kind = 'aaavvv'[what]
            t, v = where[kind]
            if what in (0, 3):
                stack.append(widened(t[i], v[i]))
            elif what in (1, 4):
                stack.append(('&', (kind, i)))
            else:
                v[i] = kept(t[i], stack.pop())
        elif 0x15 <= op <= 0x20:
            n = op - 0x16 if op < 0x1f else num('<b' if op == 0x1f else '<i', at)
            at += {0x1f: 1, 0x20: 4}.get(op, 0)
            stack.append(('i4', n & 0xffffffff))
        elif op == 0x21:
            stack.append(('i8', num('<Q', at)))
            at += 8
        elif op in (0x22, 0x23):
            stack.append(('r4', num('<f', at)) if op == 0x22 else ('r8', num('<d', at)))
            at += 4 if op == 0x22 else 8
        elif op == 0x25:
            stack.append(stack[-1])
        elif op == 0x26:
            stack.pop()
        elif op == 0x2a:
            if returns == 'void':
                x = None
            else:
                x = kept(returns, stack.pop())
            if stack:
                raise Wrong('something is left on the stack')
            return x
        elif 0x2b <= op <= 0x44:
            short = op < 0x38
            op += 0x0d if short else 0
            to, at = (num('<b', at), at + 1) if short else (num('<i', at), at + 4)
            if op in JUMPS:
                b = stack.pop()
                go = compared(JUMPS[op], stack.pop(), b)
            else:
                go = op == 0x38 or bool(stack.pop()[1]) == (op == 0x3a)
            at += to if go else 0
        elif op == 0x45:
            n, at = num('<I', at), at + 4
            i, end = stack.pop()[1], at + 4 * n
            at = end + num('<i', at + 4 * i) if i < n else end
        elif op in LOAD or op in STORE:
            v = stack.pop() if op in STORE else None
            t = LOAD.get(op) or STORE[op]
            k, to = stack.pop()
            if k != '&':
                raise Wrong(f'{k} where an address belongs')
            kinds, values = where[to[0]]
            if BITS[t] > BITS[kinds[to[1]]]:
                raise Wrong('more is read than the variable has')
            if op in LOAD:
                stack.append(widened(t, values[to[1]] & (1 << BITS[t]) - 1))
            else:
                values[to[1]] = values[to[1]] >> BITS[t] << BITS[t] | kept(t, v)
        elif 0x58 <= op <= 0x64:
            b = stack.pop()
            stack.append(calculated(op, stack.pop(), b))
        elif op in (0x65, 0x66):
            k, v = stack.pop()
            stack.append((k, -v if k[0] == 'r' else (-v if op == 0x65 else ~v) & (1 << WIDE[k]) - 1))
        elif op in CONV:
            stack.append(converted(CONV[op], stack.pop()))
        elif op == 0x76:
            stack.append(('r8', float(stack.pop()[1])))
        elif op == 0xfe and code[at] in TESTS:
            b = stack.pop()
            stack.append(('i4', int(compared(TESTS[code[at]], stack.pop(), b))))
            at += 1
        else:
            raise Wrong(f'operation {op:#x} is not known here')
    raise Wrong('it does not come to an end')


LONG = {0x0e: 1, 0x0f: 1, 0x10: 1, 0x11: 1, 0x12: 1, 0x13: 1, 0x1f: 1, 0x20: 4, 0x21: 8, 0x22: 4, 0x23: 8, **dict.fromkeys(range(0x2b, 0x38), 1), **dict.fromkeys(range(0x38, 0x45), 4),
        **dict.fromkeys(range(0xfe09, 0xfe0f), 2)}


def operations(code):
    """The operations of a method in the order they are written, without what they take."""
    at = 0
    while at < len(code):
        op, at = (0xfe00 | code[at + 1], at + 2) if code[at] == 0xfe else (code[at], at + 1)
        yield op
        at += 4 + 4 * struct.unpack_from('<I', code, at)[0] if op == 0x45 else LONG.get(op, 0)


def same(t, x, y):
    """Do the bits x and y mean the same? What a NaN holds besides is up to the processor."""
    return x == y or KIND[t][0] == 'r' and math.isnan(as_float(x, BITS[t])) and math.isnan(as_float(y, BITS[t]))
