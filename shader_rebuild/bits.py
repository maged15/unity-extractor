"""Registers that hold integer bits.

A shipped program keeps integers and floats in the same untyped registers, and its Vulkan and OpenGL forms declare many of
them float: a loop counter 3 is then the float 4.2e-45, which is flushed to zero when the recovered code is compiled again.
So a float variable that is given bits, or whose bits are read, is declared uint, and read as float only where the code does
float arithmetic with it. Storing bits in a uint and converting at each use is exact, so marking too much costs nothing.
What is followed is the moves: copies, selections and constructors, over all paths at once.
"""
from __future__ import annotations

import re

NAME = r'[A-Za-z_]\w*'
TYPE = r'(?:min16|min10)?(?:float|int|uint|bool)[234]?'
DECLARATION = re.compile(rf'(\s*)((?:static |const |groupshared )*)({TYPE}|{NAME}) ({NAME}[^()]*?|{NAME}.*=.*);(\s*//.*)?$')
FUNCTION = re.compile(rf'({TYPE}|void|{NAME}) ({NAME})\((.*)\)$')
ASSIGNMENT = re.compile(rf'(\s*)({NAME})')
OPERATOR = re.compile(r'\s*(<<|>>|[-+*/%&|^])?=(?!=)\s*')
LITERAL_BITS = re.compile(r'0x([0-9a-fA-F]+)u?|(\d+)u?')
PAIRS = {'(': ')', '[': ']', '{': '}'}


def closing(text, at):
    """Where the bracket opened at `at` closes."""
    depth = 0
    for k in range(at, len(text)):
        depth += (text[k] in '([{') - (text[k] in ')]}')
        if not depth:
            return k
    raise ValueError(text)


def parts(text, at=','):
    """`text` cut at every `at` that is outside brackets."""
    out, depth, last = [], 0, 0
    for k, c in enumerate(text):
        depth += (c in '([{') - (c in ')]}')
        if c == at and not depth:
            out.append(text[last:k].strip())
            last = k + 1
    return [*out, text[last:].strip()]


def choice(text):
    """(condition, one, other) of a selection, or None."""
    depth, first, inner = 0, None, 0
    for k, c in enumerate(text):
        depth += (c in '([{') - (c in ')]}')
        if depth:
            continue
        if c == '?':
            if first is None:
                first = k
            else:
                inner += 1
        elif c == ':' and first is not None:
            if not inner:
                return text[:first].strip(), text[first + 1:k].strip(), text[k + 1:].strip()
            inner -= 1
    return None


def reference(text, at):
    """Where the indexes and the swizzle after the name that ends at `at` end."""
    while True:
        if text[at:at + 1] == '[':
            at = closing(text, at) + 1
        else:
            m = re.compile(r'\.[xyzwrgba]{1,4}(?!\w)').match(text, at)
            if not m:
                return at
            at = m.end()


def whole(text):
    """The text without brackets around all of it."""
    text = text.strip()
    while text.startswith('(') and closing(text, 0) == len(text) - 1:
        text = text[1:-1].strip()
    return text


def moved(text):
    """What an expression only moves: (kind, parts). 'bits' is a value made of integer bits, 'name' a variable or a part of it."""
    text = whole(text)
    c = choice(text)
    if c:
        return 'choice', c
    if text.startswith('{') and closing(text, 0) == len(text) - 1:
        return 'list', parts(text[1:-1])
    m = re.match(r'\((float[234]?)\)', text)
    if m:
        rest = text[m.end():].strip()
        if rest.startswith('(') and closing(rest, 0) == len(rest) - 1 or re.match(NAME, rest) and reference(rest, re.match(NAME, rest).end()) == len(rest) or re.fullmatch(r'-?[\d.e+-]+', rest):
            return 'cast', (m[1], rest)
    m = re.match(NAME, text)
    if m:
        end = m.end()
        if text[end:end + 1] == '(' and closing(text, end) == len(text) - 1:
            inner = text[end + 1:-1]
            if m[0] == 'asfloat':
                return 'bits', inner
            if re.fullmatch(r'float[234]', m[0]):
                return 'built', (m[0], parts(inner))
        elif reference(text, end) == len(text):
            return 'name', m[0]
    return 'other', text


def floating(text, known):
    """Whether an expression is plainly a float already, so that a constructor around it only copies it."""
    kind, x = moved(text)
    if kind == 'name':
        return x in known
    if kind in ('built', 'cast', 'choice'):
        return all(floating(p, known) for p in (x[1] if kind == 'built' else [x[1]] if kind == 'cast' else x[1:]))
    return kind == 'bits' or bool(re.fullmatch(r'-?(\d+\.\d*|\.\d+)([eE][+-]?\d+)?', whole(text)))


def names(text, known):
    """The variables of `known` that an expression moves, and whether it moves a value made of bits."""
    kind, x = moved(text)
    if kind == 'name':
        return ([x] if x in known else []), False
    if kind in ('built', 'cast') and not all(floating(p, known) for p in (x[1] if kind == 'built' else [x[1]])):
        return [], False                                            # it converts what goes into it
    if kind == 'bits':
        m = LITERAL_BITS.fullmatch(x.strip())
        return [], not (m and int(m[1] or m[2], 16 if m[1] else 10) & 0x7fffffff == 0x7f800000)       # an infinity is safe as a float
    if kind in ('choice', 'list', 'built', 'cast'):
        inner = x[1:] if kind == 'choice' else x if kind == 'list' else x[1] if kind == 'built' else [x[1]]
        got = [names(p, known) for p in inner]
        return [n for g in got for n in g[0]], any(g[1] for g in got)
    return [], False


class Kept:
    """The rewrite of one program's statements, for the variables that carry bits."""

    def __init__(self, carriers, floats):
        self.carriers, self.floats = carriers, floats

    def read(self, text):
        """An expression with the carriers in it read as floats, except where their bits are asked for."""
        out, at = [], 0
        for m in re.finditer(rf'(?<![\w.])(asint|asuint|asfloat)\(|(?<![\w.]){NAME}', text):
            if m.start() < at:
                continue
            if m[1]:
                if m[1] == 'asfloat':
                    continue
                end = closing(text, m.end() - 1)
                inner = text[m.end():end]
                kind, x = moved(inner)
                if kind in ('name', 'bits', 'choice'):
                    bits = self.bits(inner)
                    alone = kind == 'name' and x in self.carriers or kind == 'bits' and LITERAL_BITS.fullmatch(x.strip())
                    if not (alone or kind == 'bits' or kind == 'choice'):
                        bits = self.read(inner)
                    out += [text[at:m.start()], bits if m[1] == 'asuint' and alone else f'{m[1]}({bits})']
                    at = end + 1
            elif m[0] in self.carriers and text[m.end():m.end() + 1] != '(':
                end = reference(text, m.end())
                out += [text[at:m.start()], f'asfloat({m[0]}{self.read(text[m.end():end])})']
                at = end
        return ''.join([*out, text[at:]])

    def bits(self, text):
        """The bits of the value of a float expression, as an expression of integers."""
        kind, x = moved(text)
        if kind == 'name' and x in self.carriers:
            text = whole(text)
            return x + self.read(text[len(x):])
        if kind == 'bits':
            x = x.strip()
            if LITERAL_BITS.fullmatch(x):
                return x if x.endswith('u') else x + 'u'
            k, y = moved(x)
            return self.read(x) if k == 'name' and y in self.carriers else f'asuint({self.read(x)})'
        if kind == 'choice':
            return f'{self.read(x[0])} ? {self.bits(x[1])} : {self.bits(x[2])}'
        if kind == 'list':
            return '{' + ', '.join(self.bits(p) for p in x) + '}'
        if kind in ('built', 'cast') and not all(floating(p, self.floats) for p in (x[1] if kind == 'built' else [x[1]])):
            return f'asuint({self.read(text)})'
        if kind == 'built':
            return f'{x[0].replace("float", "uint")}({", ".join(self.bits(p) for p in x[1])})'
        if kind == 'cast':
            return f'({x[0].replace("float", "uint")})({self.bits(x[1])})'
        return f'asuint({self.read(text)})'


def assignment(line):
    """(indent, name, indexes and swizzle, operator, value) of a statement that assigns, or None."""
    m = ASSIGNMENT.match(line)
    if not m:
        return None
    end = reference(line, m.end())
    op = OPERATOR.match(line, end)
    tail = re.search(r';(\s*//.*)?$', line)
    if not op or not tail:
        return None
    return m[1], m[2], line[m.end():end], op[1] or '', line[op.end():tail.start()]


def declared(line):
    """(indent, qualifiers, type, [(declarator, value or None)]) of a declaration, or None."""
    m = DECLARATION.match(line)
    if not m or m[3] in ('return', 'case', 'else'):
        return None
    out = []
    for d in parts(m[4]):
        name, eq, value = d.partition('=')
        if not re.fullmatch(rf'{NAME}(\[\w*\])*', name.strip()):
            return None
        out.append((name.strip(), value.strip() if eq else None))
    return m[1], m[2], m[3], out


def keep(body, given):
    """(body, the names now uint): the statements `body` with every float variable that carries integer bits declared uint.
    `given`: the float variables declared outside `body` that only this program reads and writes. Raises ValueError where
    the bits cannot be followed."""
    lines = body.split('\n')
    floats, others, parameters, functions = set(given), set(), set(), set()
    for line in lines:
        f = FUNCTION.match(line)
        if f:
            functions.add(f[2])
            parameters |= {p.split()[-1].split('[')[0] for p in parts(f[3]) if re.search(r'\bfloat[234]? \w+(\[\w*\])*$', p)}
            continue
        d = declared(line)
        if d:
            (floats if re.fullmatch(r'float[234]?', d[2]) else others).update(n.split('[')[0] for n, _ in d[3])
    known = floats | parameters
    group, seeded = {}, set()

    def find(n):
        while group.setdefault(n, n) != n:
            group[n] = n = group[group[n]]
        return n

    def flows(to, value):
        got, bits = names(value, known)
        if to in known:
            if bits:
                seeded.add(to)
            for n in got:
                group[find(n)] = find(to)

    for line in lines:
        d, a = declared(line), assignment(line)
        for name, value in d[3] if d else ():
            if value is not None:
                flows(name.split('[')[0], value)
        if a and not a[3]:
            flows(a[1], a[4])
        for m in re.finditer(r'(?<![\w.])as(?:int|uint)\(', line):
            seeded.update(names(line[m.end():closing(line, m.end() - 1)], known)[0])
    bad = {find(n) for n in seeded}
    carriers = {n for n in known if find(n) in bad}
    for name in functions:
        for line in lines:
            for m in re.finditer(rf'(?<![\w.]){name}\(', line):
                if not FUNCTION.match(line):
                    args = parts(line[m.end():closing(line, m.end() - 1)])
                    if any(names(x, carriers)[0] or names(x, carriers)[1] for x in args if x):
                        raise ValueError('integer bits handed to a function in a float')
    if carriers & (parameters | others) or functions and any(re.match(r'\s*return asfloat\(', x) for x in lines):
        raise ValueError('integer bits passed through a function, or a name with two types')
    if not carriers:
        return body, carriers
    kept, out = Kept(carriers, known), []
    for line in lines:
        d, a = declared(line), assignment(line)
        if d and any(n.split('[')[0] in carriers or v and kept.read(v) != v for n, v in d[3]):
            indent, how, kind, items = d
            for name, value in items:
                mine = name.split('[')[0] in carriers
                value = '' if value is None else f' = {kept.bits(value) if mine else kept.read(value)}'
                out.append(f'{indent}{how}{kind.replace("float", "uint") if mine else kind} {name}{value};')
        elif a and a[1] in carriers:
            indent, name, at, op, value = a
            at = kept.read(at)
            value = f'asuint(asfloat({name}{at}) {op} ({kept.read(value)}))' if op else kept.bits(value)
            out.append(f'{indent}{name}{at} = {value};')
        else:
            if re.match(r'\s*for \(', line) and any(re.search(rf'(?<![\w.]){n}(\.[xyzw]+)?\s*([-+*/]?=(?!=)|\+\+|--)', line) for n in carriers) \
                    or any(re.search(rf'(?<![\w.]){n}(\.[xyzw]+)?\s*(\+\+|--)|(\+\+|--){n}(?!\w)', line) for n in carriers):
                raise ValueError('a register with integer bits is changed in a way that is not followed')
            out.append(kept.read(line))
    return '\n'.join(out), carriers
