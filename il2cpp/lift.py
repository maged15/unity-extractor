"""One method's machine code back to what it did in terms of the managed program.

The code is run once with symbols instead of numbers. Addresses resolve to fields, array elements and static fields through
the types of what they start from, calls to methods through the program's tables, and calls into the Il2Cpp runtime to
the instruction they stand for (new, box, throw, ...). Loops need types before their bodies were seen: what one pass
learns about them is handed to the next, until nothing changes. Whatever has no certain meaning raises Unknown.
"""
import collections, functools, re, struct, sys

import machine as mc
from machine import alike as same
from machine import E, Block, as_float, as_int, binary, compare, const, fconst, high, insert, isc, join, low, negate, real, select, sx, tr, zx
from program import Type, prim
from assembly import FULL
from shapes import BYTES, SIGNED, Unknown

sys.setrecursionlimit(20000)
BOOL, INT = prim('bool'), prim('int')
NATURAL = {'bool': 8, 'byte': 8, 'sbyte': 8, 'char': 16, 'short': 16, 'ushort': 16, 'int': 32, 'uint': 32, 'float': 32, 'long': 64, 'ulong': 64, 'double': 64}
# fields of the runtime's class structure: static fields, class constructor state, hierarchy, its depth, interface table, its length, virtual methods, element class
CLASS_AT = {31: dict(statics=0xb8, ready=0xe0, hierarchy=0xc8, depth=0x130, interfaces=0xb0, count=0x12e, virtual=0x138, element=0x40)}
EXPORTS = {'il2cpp_object_new': 'new', 'il2cpp_array_new_specific': 'newarr', 'il2cpp_value_box': 'box', 'il2cpp_runtime_class_init': 'init', 'il2cpp_raise_exception': 'raise', 'il2cpp_object_isinst': 'isinst',
           'il2cpp_class_is_assignable_from': 'assignable', 'il2cpp_gc_wbarrier_set_field': 'barrier3', 'il2cpp_object_unbox': 'unbox'}


MATH = {k + x: (v, n) for k, v, n in (('sin', 'Sin', 1), ('cos', 'Cos', 1), ('tan', 'Tan', 1), ('asin', 'Asin', 1), ('acos', 'Acos', 1), ('atan', 'Atan', 1), ('atan2', 'Atan2', 2), ('pow', 'Pow', 2), ('exp', 'Exp', 1),
                                      ('log', 'Log', 1), ('log10', 'Log10', 1), ('sqrt', 'Sqrt', 1), ('floor', 'Floor', 1), ('ceil', 'Ceiling', 1), ('fmod', '%', 2), ('sinh', 'Sinh', 1), ('cosh', 'Cosh', 1), ('tanh', 'Tanh', 1)) for x in ('', 'f')}


class Runtime:
    """Which addresses are which of the runtime's own functions."""
    def __init__(self, program, shapes):
        self.p, self.s, self.dis = program, shapes, mc.Disassembler(program.l.arch)
        self.cache = {}
        self.at = dict(CLASS_AT.get(int(program.m.version), CLASS_AT[31]))
        self.role = {}
        for name, role in EXPORTS.items():
            a = program.l.symbols.get(name)
            if a:
                self.role.setdefault(self.thunk(a), role)
        self.votes()

    def code(self, a, end=None):
        if a not in self.cache:
            n = (end or self.p.end_of(a)) - a
            try:
                self.cache[a] = self.dis(self.p.l.bytes(a, n), a)
            except KeyError:
                self.cache[a] = []
        return self.cache[a]

    @functools.lru_cache(None)
    def thunk(self, a):
        """Follow functions that only jump on."""
        for _ in range(6):
            try:
                c = self.dis(self.p.l.bytes(a, 32), a)
            except KeyError:
                return a
            c = [x for x in c if x[2] not in ('endbr64', 'nop', 'bti')]
            if c and c[0][2] in ('jmp', 'b') and re.fullmatch(r'#?0x[0-9a-f]+', c[0][3]):
                a = int(c[0][3].lstrip('#'), 16)
            else:
                return a
        return a

    def votes(self):
        """Helpers without a name, recognised by how methods use them."""
        init, null, new = collections.Counter(), collections.Counter(), collections.Counter()
        m = self.p.m
        makers = {a for k, a in self.p.code_of.items() if m.string(m.methods[k].name) == '.ctor' and not m.types[m.methods[k].declaring].bits & 1}
        usages = self.p.usages
        x64 = self.p.l.arch == 'x64'
        starts = list(self.p.at_code)
        for a in starts[::max(len(starts) // 2500, 1)]:
            code = self.code(a)
            where = {c[0]: i for i, c in enumerate(code)}
            page = {}
            for i, (at, size, op, args) in enumerate(code):
                if op in ('call', 'bl') and args.lstrip('#').startswith('0x') and i:
                    to = int(args.lstrip('#'), 16)
                    if to in makers:                                       # the call before a constructor's makes the object
                        last = next((c for c in code[i - 1:max(i - 7, 0):-1] if c[2] in ('call', 'bl', 'blr')), None)
                        if last and last[3].lstrip('#').startswith('0x'):
                            new[self.thunk(int(last[3].lstrip('#'), 16))] += 1
                    if x64:
                        m = re.search(r'\[rip ([+-]) (0x[0-9a-f]+)\]', code[i - 1][3])
                        if code[i - 1][2] == 'lea' and m and at + (1 if m[1] == '+' else -1) * int(m[2], 16) in usages:
                            init[to] += 1
                    elif code[i - 1][2] == 'add' and i > 1:
                        m, q = re.fullmatch(r'(x\d+), (x\d+), #(0x[0-9a-f]+|\d+)', code[i - 1][3]), page.get(code[i - 1][3].split(', ')[1])
                        if m and q is not None and q + int(m[3], 0) in usages:
                            init[to] += 1
                elif op == 'adrp':
                    r, v = args.split(', ')
                    page[r] = int(v.lstrip('#'), 16)
                elif op == 'je' and i and code[i - 1][2] == 'test' and len(set(code[i - 1][3].split(', '))) == 1 and code[i - 1][3][0] == 'r' or op == 'cbz' and args[0] == 'x':
                    j = where.get(int(args.split(', ')[-1].lstrip('#'), 16))
                    if j is not None and code[j][2] in ('call', 'bl') and code[j][3].lstrip('#').startswith('0x'):
                        null[int(code[j][3].lstrip('#'), 16)] += 1
        known = {self.thunk(a) for a, n in init.items() if n > 2}
        new = collections.Counter({a: n for a, n in new.items() if a not in self.p.at_code and a not in known})
        if new and new.most_common(1)[0][1] >= 3:
            self.role[new.most_common(1)[0][0]] = 'new'
        for votes, role in ((init, 'metadata'), (null, 'null')):
            for a, n in votes.most_common(3):
                if n >= max(3, votes.most_common(1)[0][1] // 5) and a not in self.p.at_code:
                    self.role[a] = role

    @functools.cached_property
    def endings(self):
        """Functions after which a method's code just stops: they do not come back."""
        out = collections.Counter()
        for a in self.p.at_code:
            code = [c for c in self.code(a) if c[2] not in ('nop', 'int3', 'ud2', 'brk', 'udf')]
            if code and code[-1][2] in ('call', 'bl') and code[-1][3].lstrip('#').startswith('0x'):
                out[int(code[-1][3].lstrip('#'), 16)] += 1
        for a in out:
            self.role.pop(a, None) if self.role.get(a) not in ('raise', 'null') else None
        # the one that is handed exceptions made just before
        votes = collections.Counter()
        bad = self.p.find.get('System.Exception')
        made = set()
        for k, a in self.p.code_of.items():
            m = self.p.m
            if m.string(m.methods[k].name) == '.ctor' and bad is not None:
                i, n = m.methods[k].declaring, 0
                while i is not None and i != bad and n < 20:
                    t = self.p.type(m.types[i].parent)
                    i, n = t.index if t is not None and t.kind in ('def', 'inst') else None, n + 1
                if i == bad:
                    made.add(a)
        for a in list(self.p.at_code)[::max(len(self.p.at_code) // 4000, 1)]:
            fresh = False
            for c in self.code(a):
                if c[2] in ('call', 'bl') and c[3].lstrip('#').startswith('0x'):
                    to = int(c[3].lstrip('#'), 16)
                    if to in out and fresh:
                        votes[to] += 1
                    fresh = to in made or fresh and to not in out
                elif c[2] == 'ret':
                    fresh = False
        if votes:
            self.role[votes.most_common(1)[0][0]] = 'raise'
        return set(out)

    @functools.lru_cache(None)
    def name(self, a):
        """The name of a function of another library, when this is the way to it."""
        c = next((c for c in self.dis(self.p.l.bytes(a, 24), a) if c[2] not in ('endbr64', 'bnd')), None) if self.p.l.inside(a) else None
        m = re.search(r'\[rip ([+-]) (0x[0-9a-f]+)\]', c[3]) if c and c[2].split(' ')[-1] == 'jmp' else None
        return self.p.l.imports.get(c[0] + c[1] + (1 if m[1] == '+' else -1) * int(m[2], 16)) if m else None

    def ends_here(self, a):
        return a in self.endings and not self.p.at_code.get(a)

    @functools.cached_property
    def behind(self):
        """{address: methods} of runtime functions that methods only pass on to: they are called directly as well."""
        out = {}
        for a, rows in self.p.at_code.items():
            t = self.thunk(a)
            if t != a and t not in self.p.at_code:
                out.setdefault(t, []).extend(rows)
        return out

    @functools.lru_cache(None)
    def empty(self, a):
        """True for a function that does nothing."""
        return next((c[2] for c in self.code(self.thunk(a)) if c[2] not in ('endbr64', 'nop', 'bti')), None) == 'ret'

    def guarded(self, a):
        """True for methods with try blocks, where the library says so."""
        u = getattr(self.p.l, 'handlers', None)
        return bool(u) and a in u

    def what(self, a):
        self.endings
        if a not in self.role and self.thunk(a) not in self.role and not self.p.at_code.get(a):
            self.role[a] = None
            self.role[a] = self.wrapper(self.thunk(a))
        return self.role.get(a) or self.role.get(self.thunk(a))

    def wrapper(self, a):
        """A small function around one of the known ones (it sees to the class first) means the same."""
        inner, seen, todo, first = set(), set(), [a], None
        try:
            code = {c[0]: c for c in self.dis(self.p.l.bytes(a, 0x200), a)}
        except KeyError:
            return None
        tested = False
        number = lambda c: int(c[3].split(', ')[-1].lstrip('#'), 16) if c[3].split(', ')[-1].lstrip('#').startswith('0x') else None
        while todo:
            at = todo.pop()
            while at in code and at not in seen:
                if len(seen) > 90:
                    return None
                seen.add(at)
                c = code[at]
                if c[2] in ('ret', 'int3', 'ud2', 'brk'):
                    break
                if c[2] in ('call', 'bl', 'blr', 'br') or c[2] in ('jmp', 'b') and (number(c) is None or number(c) not in code or number(c) < a or self.role.get(number(c))):
                    to = number(c)
                    role = (self.role.get(to) or self.role.get(self.thunk(to))) if to is not None else None
                    first = first or (role or 'other')
                    inner.add(role)
                    if c[2] in ('jmp', 'b', 'br') or role in ('raise', 'null'):
                        break
                elif c[2] in ('jmp', 'b'):
                    todo.append(number(c))
                    break
                elif c[2][0] == 'j' or c[2][:2] in ('b.', 'cb', 'tb'):
                    todo.append(number(c))
                elif c[2] == 'test' and c[3] in ('rdi, rdi', 'rcx, rcx'):
                    tested = tested or first is None
                at += c[1]
        if tested and first == 'assignable':
            return 'isinst'
        words = {code[x][2] for x in seen if x in code}
        if len(seen) < 12 and first in (None, 'other') and any(w in ('lock cmpxchg', 'cmpxchg') for w in words):
            return 'exchange'
        if not inner and len(seen) < 8 and any(w in ('mfence', 'dmb') or w.startswith('lock') for w in words):
            return 'init'                                          # a memory barrier: what volatile fields compile to
        if inner and inner <= {'init', 'null'} and 'init' in inner or inner == {'null'} and len(seen) < 8:
            return 'init'                                          # sees to a class, or checks for null, and returns
        inner -= {'init', 'null', 'raise'}
        return inner.pop() if len(inner) == 1 else None


class Lifter:
    """Shared by all processors; a subclass knows registers and instructions."""
    def __init__(self, program, shapes, runtime):
        self.p, self.m, self.s, self.r, self.conv = program, program.m, shapes, runtime, shapes.convention()
        self.at = runtime.at

    # ---- one method ----------------------------------------------------------------------------
    def lift(self, k, spec=None):
        self.k, d = k, self.m.methods[k]
        self.d = d
        if k not in self.p.code_of:
            raise Unknown('the build has no code for it')
        self.start = self.p.code_of[k]
        t = self.m.types[d.declaring]
        me = Type('def', self.p.full[t.i], t.i, value=bool(t.bits & 1))
        self.me = me
        if t.container >= 0 or d.container >= 0:
            raise Unknown('generic code')
        self.static = bool(d.flags & 0x10)
        self.types = ([] if self.static else [me.ref() if me.value else me]) + [self.p.type(self.m.params[d.parameterStart + j].type) for j in range(d.parameterCount)]
        self.back = self.p.type(d.returns)
        self.graph()
        self.hints, self.banned = {}, set()
        for _ in range(16):
            self.changed, stopped = False, None
            try:
                self.run()
            except Unknown as e:                                    # a value from a loop may still be without a type: what was seen so far helps the next pass
                stopped = e
                self.finished = True
                for b in self.blocks:
                    for v, phi in list(b.waiting.items()):
                        try:
                            self.fill(b, v, phi)
                        except Unknown:
                            pass
                    b.waiting = {}
            self.learn()
            if not self.changed:
                if stopped:
                    raise stopped
                break
        else:
            raise Unknown('types of a loop did not settle')
        self.settle()
        return self

    def run(self):
        self.seq, self.vars, self.unboxed, self.news, self.phis = 0, [], {}, [], []
        self.finished, self.promises = False, []
        for b in self.blocks:
            b.reset()
        first = self.blocks[0]
        self.b = first
        self.enter(first)
        reached = {first.index}
        for b in self.blocks:
            if b.index not in reached:
                continue
            self.b = b
            self.flags = None
            b.term = None
            for i, insn in enumerate(b.code):
                self.insn = insn
                self.step(*insn)
                if b.term is not None:
                    break
            if b.term is None:
                b.term = ('jump', b.next[0]) if b.next else ('stop',)
            self.prune(b)
            b.done = True
            b.live = set(x.index for x in self.targets(b))
            reached |= b.live
        self.reached, self.finished = reached, True
        for b in self.blocks:                                     # loops: now the values from their ends are known
            for v, phi in list(b.waiting.items()):
                self.fill(b, v, phi)
            b.waiting = {}
        for b, v, value in self.promises:
            for q in b.preds:
                if q.done and b.index in q.live and q in b.loop and not self.equal(self.get(v, q), value):
                    self.banned.add((b.index, v, 'through'))
                    self.hints.get((b.index, v), {}).pop('through', None)
                    self.changed = True
                    break

    def targets(self, b):
        t = b.term
        return {'jump': lambda: [t[1]], 'if': lambda: [t[2], t[3]], 'switch': lambda: [*t[2], t[3]]}.get(t[0], lambda: [])()

    def meaning(self, c):
        """Checks of an object's class as `is`."""
        c = real(c)
        if c.op == 'not':
            return negate(self.meaning(c.a[0]))
        if c.op in ('and', 'or') and c.w == 1:
            return E(c.op, tuple(self.meaning(x) for x in c.a), 1)
        if c.op != 'cmp' or c.a[0] not in ('eq', 'ne', 'uge', 'ult', 'ule', 'ugt'):
            return c
        op = c.a[0]
        for x, y, o in ((real(c.a[1]), real(c.a[2]), op), (real(c.a[2]), real(c.a[1]), mc.SWAP[op])):
            got = None
            if y.op == 'klass' and o in ('eq', 'ne'):
                if x.op == 'ancestor' and x.a[0].op == 'objklass':
                    got = x.a[0].a[0]
                elif x.op == 'objklass' and self.closed(y.t):
                    got = x.a[0]
            elif x.op == y.op == 'kfield' and real(x.a[0]).op == 'objklass' and real(y.a[0]).op == 'klass' and x.a[1] == y.a[1]:
                if x.a[1] == self.at['depth'] and o in ('uge', 'ult') or x.a[1] == self.at['element'] and o in ('eq', 'ne') and real(y.a[0]).t.value:
                    got, y = real(x.a[0]).a[0], real(y.a[0])
            if got is not None:
                e = E('is', (real(got),), 1, False, y.t)
                if self.fact(got, y.t):
                    e = const(1, 1)
                return e if o in ('eq', 'uge') else negate(e)
        return c

    def closed(self, t):
        """True for types nothing derives from."""
        if t.kind == 'array':
            return t.of.kind != 'array' and self.closed(t.of) if self.s.reference(t.of) else True
        return t.kind == 'prim' and t.name != 'object' or t.kind in ('def', 'inst') and (t.value or bool(self.m.types[t.index].flags & 0x100))

    def facts(self, b=None):
        """[(object, type)] that hold in a block."""
        b, out = b or self.b, []
        out += b.sure
        while b.up is not None and b.up is not b:
            q = b.up
            out += [s for s in q.sure]
            ways = [x for x in b.preds if x.index in self.known_reached(b, x)]
            if ways == [q] and q.done and q.term[0] == 'if' and q.term[2] is not q.term[3]:
                c, todo = real(q.term[1]), []
                todo = [c if q.term[2] is b else negate(c)]
                while todo:
                    c = real(todo.pop())
                    if c.op == 'is':
                        out.append((real(c.a[0]), c.t))
                    elif c.op == 'and' and c.w == 1:
                        todo += c.a
            b = q
        return out

    def fact(self, o, t):
        return any(self.equal(x, o) and self.s.derives(k, t) for x, k in self.facts())

    def sharper(self, x):
        """The most exact type known of an object."""
        t = x.t
        for y, k in self.facts():
            if self.equal(x, y) and k != t and (t == prim('object') or self.s.derives(k, t) or t.kind in ('def', 'inst') and self.m.types[t.index].flags & 0x20):
                t = k
        return t

    def passed(self, b, c):
        """A check that throws when it fails: from here on what it checked is certain."""
        c = real(c)
        if c.op == 'is':
            o, t = real(c.a[0]), c.t
            if t.value:
                b.sure.append((o, t))
                return
            e = self.emit(E('cast', (o,), 64, False, t))
            for v, x in list(b.defs.items()):
                if real(x) is o or self.equal(x, o):
                    b.defs[v] = e

    def prune(self, b):
        t = b.term
        if t[0] == 'if':
            c = self.meaning(t[1])
            t = b.term = ('if', c, *t[2:])
            if isc(c):
                b.term = ('jump', t[2] if c.a else t[3])
            elif self.only_throws(t[2]):                          # null, range and cast checks: the managed instruction makes them itself
                self.passed(b, negate(c))
                b.term = ('jump', t[3])
            elif self.only_throws(t[3]):
                self.passed(b, c)
                b.term = ('jump', t[2])
            elif t[2] is t[3]:
                b.term = ('jump', t[2])

    def only_throws(self, b):
        """True for a block that does nothing but raise one of the runtime's own errors."""
        if b.index not in self.throws:
            self.throws[b.index] = self.checks(b)
        return self.throws[b.index]

    # ---- values across blocks --------------------------------------------------------------------
    def width(self, v):
        return 64 if isinstance(v, str) and '.' not in v else 32

    def get(self, v, b=None):
        b = b or self.b
        got = b.defs.get(v)
        if got is not None:
            return real(got)
        preds = [q for q in b.preds if q.index in self.known_reached(b, q)]
        if b is self.blocks[0]:
            e = b.defs[v] = E('undef', v, self.width(v))
            return e
        ready = [q for q in preds if q.done]
        if b.loop is not None and self.untouched(b, v):
            ready = [q for q in ready if q not in b.loop]
        elif b.loop is not None and self.hints.get((b.index, v), {}).get('through'):
            ready = [q for q in ready if q not in b.loop]
            self.promises.append((b, v, None))
        elif b.loop is not None and self.hints.get((b.index, v), {}).get('stride'):
            ready = [q for q in ready if q not in b.loop and b.index in q.live]
            base = self.arrived(b, v, ready)
            e = E('phi', {'at': (b.index, v), 'of': (v,), 'kind': 'count', 'args': [], 'base': base}, 32, False, INT)
            e.block = b
            self.phis.append(e)
            b.waiting[v] = e
            b.defs[v] = E('add', (base, E('mul', (E('sx', (e,), 64), const(self.hints[(b.index, v)]['stride'])), 64)), 64)
            return b.defs[v]
        elif len(ready) < len(preds):
            e = self.phi(b, v)
            b.waiting[v] = e
            return real(b.defs[v])
        ready = [q for q in ready if b.index in q.live]
        if self.promises and self.promises[-1][2] is None:
            mark = len(self.promises) - 1
            e = self.arrived(b, v, ready)
            self.promises[mark] = (b, v, e)
            return e
        return self.arrived(b, v, ready)

    def arrived(self, b, v, ready):
        if len(ready) == 1:
            e = b.defs[v] = self.get(v, ready[0])
            return e
        if not ready:
            raise Unknown('code without a way in')
        self.phi(b, v)
        self.fill(b, v, None, ready)
        return real(b.defs[v])

    def known_reached(self, b, q):
        if not q.done and (self.finished or q.index < self.b.index):              # passed over: nothing leads there
            return ()
        return () if q.done and b.index not in q.live else (q.index,)

    def partner(self, v):
        """The variable holding the other half, and whether v is the lower one."""
        if isinstance(v, tuple):
            return (('s', v[1] + 4), True) if v[1] % 8 == 0 else (('s', v[1] - 4), False)
        r, lane = v.split('.')
        return f'{r}.{int(lane) ^ 1}', int(lane) % 2 == 0

    def phi(self, b, v):
        hint = self.hints.get((b.index, v), {})
        w = self.width(v)
        if hint.get('pair'):
            other, lower = self.partner(v)
            e = E('phi', [], 64, hint.get('f', False), hint.get('t'))
            a, c = (v, other) if lower else (other, v)
            b.defs[a], b.defs[c] = low(e), high(e)
            if b.defs[a].op == 'tr':
                b.defs[a] = E('tr', (e,), 32)
            e.a = {'at': (b.index, v), 'of': (a, c), 'kind': 'pair', 'args': []}
        elif hint.get('scaled'):
            e = E('phi', {'at': (b.index, v), 'of': (v,), 'kind': 'scaled', 'size': hint['scaled'], 'args': []}, 32, False, INT)
            b.defs[v] = E('mul', (E('sx', (e,), 64), const(hint['scaled'])), 64)
        elif hint.get('low'):
            e = E('phi', [], hint['low'], False, hint.get('t'))
            b.defs[v] = E('ins', (E('undef', v, w), e), w)
            e.a = {'at': (b.index, v), 'of': (v,), 'kind': 'low', 'args': []}
        elif hint.get('narrow'):
            e = E('phi', [], hint['narrow'], False, hint.get('t'))
            b.defs[v] = E('zx', (e,), w)
            e.a = {'at': (b.index, v), 'of': (v,), 'kind': 'narrow', 'args': []}
        else:
            e = E('phi', [], w, hint.get('f', False), hint.get('t'))
            b.defs[v] = e
            e.a = {'at': (b.index, v), 'of': (v,), 'kind': 'whole', 'args': []}
        e.block, e.seq = b, 0
        self.phis.append(e)
        b.waiting.setdefault('phis', None)
        del b.waiting['phis']
        self.made = getattr(self, 'made', {})
        self.made[(b.index, v)] = e
        return e

    def fill(self, b, v, e, ways=None):
        e = e or self.made[(b.index, v)]
        kind = e.a['kind']
        rows = []
        for q in ways or b.preds:
            if not q.done or b.index not in q.live:
                continue
            if kind == 'count':
                if q not in b.loop:
                    x = const(0, 32)
                else:
                    step = self.apart(self.get(v, q), b.defs[v])
                    if step != self.hints.get((b.index, v), {}).get('stride'):
                        self.ban(e, 'stride')
                    x = binary('add', e, const(1, 32))
            elif kind == 'pair':
                x = join(self.get(e.a['of'][0], q), self.get(e.a['of'][1], q))
                if x.op == 'cat':
                    self.ban(e, 'pair')
            else:
                x = self.get(v, q)
                if kind == 'scaled':
                    size = e.a['size']
                    terms, off = self.split(x)
                    if off % size or any(k % size for _, k in terms):
                        self.ban(e, 'scaled')
                        x = const(0, 32)
                    else:
                        x = const(off // size, 32)
                        for y, k in terms:
                            y = as_int(y)
                            y = real(y.a[0]) if y.op in ('zx', 'sx') and y.a[0].w == 32 else tr(y, 32)
                            x = binary('add', binary('mul', y, const(k // size, 32)), x)
                if kind == 'low':
                    x = E('undef', v, e.w) if x.op == 'undef' else tr(as_int(x), e.w)
                if kind == 'narrow':
                    if x.op == 'undef':
                        x = E('undef', v, e.w)
                    elif mc.known_bits(x) > e.w or x.f:
                        self.ban(e, 'narrow')
                    x = tr(as_int(x), e.w) if not x.f else x
            if e.f and x.op == 'const':
                x = as_float(x)
            rows.append((q, x))
        e.a['args'] = rows
        vals = [real(x) for _, x in rows if real(x) is not e]
        if e.t is None and not e.f and ways and kind == 'whole' and e.w == 64:
            ts = [x.t for x in vals if not isc(x, 0) and x.op != 'undef']
            if ts and all(t is not None for t in ts) and not any(x.op == 'klass' for x in vals) and all(self.s.reference(t) for t in ts):
                e.t = functools.reduce(self.s.common, ts)
        if vals and all(self.equal(x, vals[0]) for x in vals[1:]):
            e.op, e.a = 'same', vals[0]
        return e

    def apart(self, x, y):
        """x - y, when that is a number."""
        (p, m), (q, n) = self.split(x), self.split(y)
        if len(p) != len(q) or not all(any(self.equal(a, c) and i == j for c, j in q) for a, i in p):
            return None
        return m - n

    def ban(self, e, what):
        self.banned.add((*e.a['at'], what))
        self.hints.get(e.a['at'], {}).pop(what, None)
        self.changed = True

    def equal(self, x, y):
        return same(x, y)

    def learn(self):
        """What the finished pass shows about values that merge."""
        value = {}
        again = True
        while again:                                              # merges of one value with itself, however many there are
            again = False
            for e in self.phis:
                if e.op != 'phi' or value.get(id(e)) is e:
                    continue
                got = None
                for _, x in e.a['args']:
                    x = real(x)
                    if x.op == 'phi':
                        x = value.get(id(x))
                        if x is None:
                            continue
                    if x is e:
                        continue
                    if got is None:
                        got = x
                    elif not self.equal(got, x):
                        got = e
                        break
                if got is not value.get(id(e)) and not (got is not None and value.get(id(e)) is not None and got is not e and self.equal(got, value[id(e)])):
                    value[id(e)] = got
                    again = True
        for e in self.phis:
            v = value.get(id(e))
            if e.op == 'phi' and v is not None and v is not e and e.block.loop is not None and e.a['kind'] == 'whole' and (*e.a['at'], 'through') not in self.banned and not self.hints.setdefault(e.a['at'], {}).get('through'):
                self.hints[e.a['at']]['through'] = True
                self.changed = True
        for e in self.phis:
            if e.op != 'phi':
                continue
            at = e.a['at']
            hint = self.hints.setdefault(at, {})
            if e.a['kind'] in ('count', 'scaled'):
                continue
            if e.block.loop is not None and e.w == 64 and e.t is None and not e.f and not hint.get('stride') and (*at, 'stride') not in self.banned and isinstance(at[1], str):
                inside = [real(x) for q, x in e.a['args'] if q in e.block.loop]
                outside = [real(x) for q, x in e.a['args'] if q not in e.block.loop]
                steps = {self.apart(x, e) for x in inside}
                if len(steps) == 1 and None not in steps and 0 not in steps and outside and all(self.is_place(x) for x in outside):
                    hint['stride'] = steps.pop()
                    self.changed = True
                    continue
            args = [real(x) for _, x in e.a['args']]
            args = [x for x in args if x is not e and x.op != 'undef']
            if not args:
                continue

            def note(k, v):
                if hint.get(k) != v and (*at, k) not in self.banned:
                    hint[k] = v
                    self.changed = True
            v = at[1]
            partly = [real(x.a[1]).w for x in args if x.op == 'ins' and self.vague(x.a[0])] if e.a['kind'] in ('whole', 'narrow') else ()
            if partly:
                hint.pop('narrow', None)
                hint.pop('t', None)
                note('low', min(partly))
                continue
            if e.a['kind'] == 'whole':
                if e.w == 32 and (isinstance(v, tuple) or '.' in v):
                    other, lower = self.partner(v)
                    halves = [real(x.a[0]) for x in args if x.op in ('lo', 'hi') or x.op == 'tr' and x.a[0].w == 64]
                    if halves and len(halves) == len([x for x in args if not isc(mc.as_c(x))]) and all(x.w == 64 for x in halves) and not any(x.op == 'phi' and x is e for x in halves):
                        note('pair', True)
                        if any(x.f for x in halves):
                            note('f', True)
                        continue
                    if any(x.op == 'phi' and x.a['kind'] == 'pair' for x in halves):
                        note('pair', True)
                        continue
                    if any(x.f for x in args) and not e.f:
                        note('f', True)
                if e.w == 64:
                    bits = max((1 if x.op == 'zx' and x.a[0].w == 1 else mc.known_bits(x)) for x in args)
                    zs = [x for x in args if x.op == 'zx']
                    if bits <= 32 and zs and not any(x.t for x in args if x.op not in ('zx', 'const')):
                        note('narrow', 1 if bits == 1 else 32 if bits > 16 or not all(x.a[0].w == 8 for x in zs) else 8)
                        continue
            elif e.a['kind'] == 'pair' and any(x.f for x in args) and not e.f:
                note('f', True)
            ts = []
            firm = [real(x.a[0]) for x in args if x.op == 'cast']
            for x in args:
                x = real(x.a[0]) if x.op == 'zx' and e.a['kind'] == 'whole' else x
                if any(x is y for y in firm):
                    continue
                if x.t is not None and not isc(x):
                    ts.append(x.t)
                elif x.op == 'klass':
                    ts = []
                    break
            if ts and not e.f:
                t = ts[0]
                for u in ts[1:]:
                    if u != t:
                        t = self.s.common(t, u) if self.s.reference(u) and self.s.reference(t) else t if self.s.simple(t) and self.s.simple(u) else None
                        if t is None:
                            break
                if t is not None:
                    note('t', t)

    def vague(self, x, depth=0):
        """True for what is left in a register from something else: compilers write the low part and forget the rest."""
        x = real(x)
        return x.op in ('undef', 'load', 'param', 'call', 'phi') and (x.op != 'phi' or depth < 3) or x.op in ('ins', 'zx', 'add', 'and', 'sx') and depth < 3 and self.vague(x.a[0], depth + 1)

    def is_place(self, x):
        """True for an address in an array."""
        try:
            return any(k == 1 and y.t is not None and y.t.kind == 'array' for y, k in self.split(x)[0]) and x.t is None
        except Unknown:
            return False

    def untouched(self, b, v):
        """True when the loop at b leaves a variable as it was."""
        if b.loop is None:
            return False
        if v == 'flags':
            return False
        if isinstance(v, tuple):
            return b.index in self.quiet and v not in self.slots_written(b)
        r = v.split('.')[0]
        return all(r not in q.writes for q in b.loop)

    def slots_written(self, b):
        if not hasattr(b.loop, 'add'):
            b.loop = set(b.loop)
        key = b.index
        if key not in self.slot_cache:
            out = set()
            for q in b.loop:
                for base, disp, n in self.stack_stores(q):
                    a = self.get(base, b)
                    if a.op == 'sp':
                        out |= {('s', x // 4 * 4) for x in range(a.a + disp, a.a + disp + n)}
            self.slot_cache[key] = out
        return self.slot_cache[key]

    # ---- making statements -----------------------------------------------------------------------
    def emit(self, e):
        self.seq += 1
        e.seq, e.block = self.seq, self.b
        self.b.stmts.append(e)
        return e

    def natural(self, t):
        """(width, float) of a value of a simple, object or pointer type."""
        s = self.s.simple(t)
        return (NATURAL[s], s in ('float', 'double')) if s else (64, False)

    # ---- structs and their parts -------------------------------------------------------------------
    def gather(self, parts, start, size):
        """`size` bytes at `start` out of [(offset, bytes, value)]."""
        if size == 8:
            whole = next((v for o, n, v in parts if o == start and n == 8), None)
            if whole is not None:
                return whole
            return join(self.gather(parts, start, 4), self.gather(parts, start + 4, 4))
        whole = next((v for o, n, v in parts if o == start and n == size), None)
        if whole is not None:
            return whole
        big = next(((o, n, v) for o, n, v in parts if o <= start and start + size <= o + n), None)
        if big:
            return tr(binary('shr', as_int(big[2]), const(8 * (start - big[0]), 8)), 8 * size)
        out = const(0, 8 * size)
        for o, n, v in parts:
            if start <= o and o + n <= start + size:
                out = binary('or', out, binary('shl', zx(as_int(v), 8 * size), const(8 * (o - start), 8)))
        return out

    def scatter(self, t, read):
        """[(path, value)] of a struct whose bytes `read(offset, size)` gives."""
        return [(path, self.typed(read(o, n), x)) for o, n, path, x in self.s.leaves(t)]

    def typed(self, e, t):
        """The value as one of type t, as far as its class (float or not) goes."""
        w, f = self.natural(t)
        e = real(e)
        return as_float(tr(e, w) if not e.f else e) if f else tr(as_int(e), w) if not self.s.reference(t) else e

    def build(self, t, rows):
        """A struct value from its parts; the whole it was taken from, if it was."""
        first = real(rows[0][1]) if rows else None
        if first is not None and first.op in ('part', 'load'):
            path = first.a[-1]
            cut = len(path) - len(rows[0][0])
            if cut >= 0 and all(real(v).op == first.op and real(v).a[:-1] == first.a[:-1] and real(v).a[-1] == path[:cut] + p for p, v in rows):
                vs = [real(v) for _, v in rows]
                if first.op == 'part':
                    if cut == 0 and first.a[0].t == t:
                        return first.a[0]
                    if self.type_of_path(first.a[0].t, path[:cut]) == t:
                        return E('part', (first.a[0], path[:cut]), 0, False, t)
                elif self.steady(min(v.seq for v in vs), self.seq + 1, vs[0].block) and self.type_of_path(self.root_type(first.a), path[:cut]) == t:
                    e = E('load', (*first.a[:-1], path[:cut]), 0, False, t)
                    e.block, e.seq = self.b, min(v.seq for v in vs)
                    k = next((n for n, q in enumerate(self.b.stmts) if q.seq >= e.seq), len(self.b.stmts))
                    self.b.stmts.insert(k, e)
                    return e
        return E('make', (t, tuple(rows)), 0, False, t)

    def root_type(self, a):
        kind, x, y, _ = a
        return y if kind in ('ref', 'local') else x.t.of if kind == 'elem' and x.t else None

    def type_of_path(self, t, path):
        if path:
            f, owner = path[-1]
            return next((x for _, g, x in self.s.fields(owner) if g == f), None) or self.s.put(self.p.type(self.m.fields[f].type), owner.args)
        return t

    def steady(self, a, b, block):
        """No effects between two points of a block."""
        return block is self.b and not any(a < q.seq < b and q.op != 'load' for q in block.stmts)

    # ---- memory ----------------------------------------------------------------------------------
    def split(self, e):
        """({value: factor}, constant) of an address."""
        terms, extra = {}, 0
        todo = [(real(e), 1)]
        while todo:
            x, k = todo.pop()
            if x.op == 'const':
                extra += mc.SIGN(x.a, 64) * k
            elif x.op == 'add' and x.t is None:
                todo += [(real(x.a[0]), k), (real(x.a[1]), k)]
            elif x.op == 'shl' and isc(real(x.a[1])):
                todo.append((real(x.a[0]), k << real(x.a[1]).a))
            elif x.op == 'mul' and isc(real(x.a[1])):
                todo.append((real(x.a[0]), k * mc.SIGN(real(x.a[1]).a, 64)))
            else:
                terms[id(x)] = (x, terms.get(id(x), (x, 0))[1] + k)
        return [v for v in terms.values() if v[1]], extra

    def place(self, addr):
        """(kind, root, extra, offset) of an address: which object, array element, static block or struct it lies in."""
        addr = real(addr)
        if addr.op == 'sp':
            return 'stack', None, None, addr.a
        terms, off = self.split(addr)
        if not terms:
            return 'fixed', None, None, off & mc.MASK[64]
        bases = [(x, k) for x, k in terms if k == 1 and (x.op in ('klass', 'statics', 'sp', 'usage', 'method', 'objklass', 'local', 'unbox', 'kfield', 'helper', 'fixed') or x.t is not None and (self.s.reference(x.t) or self.s.pointer(x.t)))]
        if not bases and len([x for x, k in terms if x.op == 'phi' and x.w == 64]) == 1 and len(terms) == 1:
            return 'loose', terms[0][0], None, off
        if len(bases) != 1:
            raise Unknown('an address without a known start')
        base = bases[0][0]
        rest = [(x, k) for x, k in terms if x is not base]
        if base.op == 'sp':
            if rest:
                raise Unknown('a computed place on the stack')
            return 'stack', None, None, base.a + off
        if base.op in ('klass', 'statics', 'usage', 'method', 'objklass', 'kfield', 'helper'):
            return base.op, base, rest, off
        if base.op == 'local':
            return 'local', base.a[0], base.t.plain(), off
        if base.op == 'unbox':
            return 'unboxed', base, base.a[1], off
        t = base.t
        if self.s.pointer(t):
            of = t.plain() if t.byref else t.of if t.kind == 'ptr' else None
            if of is None or rest and t.byref:
                raise Unknown('arithmetic on a pointer')
            if rest:
                raise Unknown('arithmetic on a pointer')
            return 'ref', base, of, off
        if t.kind == 'array' and (off >= 4 * self.p.w or rest):
            size = self.s.measure(t.of)[0]
            at, inner = divmod(off - 4 * self.p.w, size)
            index = const(at, 32)
            for x, k in rest:
                if k % size:
                    at = x.a.get('at') if x.op == 'phi' and isinstance(x.a, dict) else None
                    if at and x.w == 64 and k == 1 and (*at, 'scaled') not in self.banned and self.hints.setdefault(at, {}).get('scaled') != size:
                        self.hints[at]['scaled'] = size                   # a loop that counts bytes, not elements
                        self.changed = True
                    raise Unknown('an array index of another size')
                i = as_int(x)
                i = real(i.a[0]) if i.op in ('zx', 'sx') and i.a[0].w == 32 else tr(i, 32)
                index = binary('add', binary('mul', i, const(k // size, 32)), index)
            return 'elem', base, index, inner
        if rest:
            if t == prim('string') and len(rest) == 1 and rest[0][1] == 2 and off >= 2 * self.p.w + 4:
                i = as_int(rest[0][0])
                i = real(i.a[0]) if i.op in ('zx', 'sx') and i.a[0].w == 32 else tr(i, 32)
                return 'char', base, binary('add', i, const((off - 2 * self.p.w - 4) // 2, 32)), 0
            raise Unknown('a computed field')
        k = self.sharper(base)
        if k != t and k is not None:
            if k.value and off >= 2 * self.p.w:
                return 'unboxed', E('unbox', (base, k), 64), k, off - 2 * self.p.w
            if not k.value:
                return 'obj', base, k, off
        return 'obj', base, None, off

    def cells(self, kind, x, y):
        """[(offset, size, path, type)] of what can be read at a place."""
        if kind == 'obj':
            return self.s.inside(y or x.t)
        if kind == 'statics':
            return self.s.statics(x.t)
        if kind == 'elem':
            return self.s.leaves(x.t.of)
        return self.s.leaves(y)

    def load(self, addr, n):
        """n bytes from memory."""
        ways = self.fork(addr)
        if ways:
            c, p, q = ways
            p, q = self.load(p, n), self.load(q, n)
            return self.choose_value(c, p, q)
        kind, x, y, off = self.place(addr)
        w = self.p.w
        if kind == 'stack':
            return self.stack_load(off, n)
        if kind == 'loose':
            return self.spread(x, off, n) or E('kfield', (x, off), 8 * n)
        if kind == 'fixed':
            return self.fixed_load(off, n)
        if kind == 'klass':
            if off == self.at['statics']:
                return E('statics', (x,), 64, False, x.t)
            if n <= 4 and off == self.at['ready'] or off >= self.at['ready'] and n <= 4 and off < self.at['ready'] + 12:
                return const(1, 8 * n)
            return E('kfield', (x, off), 8 * n)
        if kind == 'objklass':
            o = real(x.a[0])
            v = off - self.at['virtual']
            if v >= 0 and n == 8 and not y:
                return E('kfield', (x, off), 64)
            return E('kfield', (x, off, tuple(y or ())), 8 * n)
        if kind == 'kfield':
            b = real(x.a[0])
            if b.op in ('objklass', 'klass') and x.a[1] == self.at['hierarchy'] and n == 8:
                return E('ancestor', (b,), 64)
            return E('kfield', (x, off), 8 * n)
        if kind == 'usage':
            if x.a[0] == 'method' and off == 0:
                return E('code', (x,), 64)
            return E('kfield', (x, off), 8 * n)
        if kind == 'helper':
            return E('kfield', (x, off), 8 * n)
        if kind == 'char':
            return self.emit(E('call', (self.library('System.String', 'get_Chars'), Type('def', 'System.String', self.p.find['System.String']), (), (x, y), False), 16, False, prim('char')))
        if kind == 'obj' and off == 0 and n == w:
            return E('objklass', (x,), 64)
        if kind == 'elem' or kind == 'obj' and x.t.kind == 'array':
            if kind == 'obj':
                if off == 3 * w:
                    e = self.emit(E('len', (x,), 32, False, INT))
                    return e if n == 4 else zx(e, 64)
                raise Unknown('the head of an array')
        if kind == 'obj' and x.t == prim('string') and off == 2 * w and n == 4:
            return self.emit(E('call', (self.library('System.String', 'get_Length'), Type('def', 'System.String', self.p.find['System.String']), (), (x,), False), 32, False, INT))
        if kind == 'obj' and off >= 2 * w and self.unboxed.get(self.key(x)) is not None:
            t = self.unboxed[self.key(x)]
            kind, x, y, off = 'unboxed', E('unbox', (x, t), 64), t, off - 2 * w
        if kind == 'elem' and off + n > self.s.measure(x.t.of)[0]:                 # several elements at once
            size = self.s.measure(x.t.of)[0]
            if off or n % size:
                raise Unknown('parts of several array elements')
            return self.gather([(o, size, self.load(binary('add', addr, const(o)), size)) for o in range(0, n, size)], 0, n)
        got = []
        for o, size, path, t in self.cells(kind, x, y):
            if o < off + n and off < o + size:
                width, f = self.natural(t)
                got.append((o, size, self.emit(E('load', (kind, x, y, path), width, f, t))))
        if not got:
            raise Unknown(f'no field at {off:#x} of {x.t.name if isinstance(x, E) and x.t else kind}')
        return self.gather(got, off, n)

    def fork(self, addr):
        """(condition, address, address) where one of two places in the same object is used."""
        addr = real(addr)
        if addr.op in ('sp', 'const') or addr.t is not None:
            return None
        terms, off = self.split(addr)
        for x, k in terms:
            if x.op == 'select' and k == 1 and x.t is None:
                p, q = self.split(x.a[1]), self.split(x.a[2])
                roots = [[y for y, j in rows if y.t is not None and self.s.reference(y.t)] for rows, _ in (p, q)]
                if len(roots[0]) == len(roots[1]) == 1 and self.equal(roots[0][0], roots[1][0]):
                    rest = const(off)
                    for y, j in terms:
                        if y is not x:
                            rest = binary('add', rest, binary('mul', y, const(j)))
                    return x.a[0], binary('add', x.a[1], rest), binary('add', x.a[2], rest)
            y = real(x.a[0]) if x.op == 'zx' else x
            if x.op == 'zx' and (y.w == 1 or y.t is not None and self.s.simple(y.t) == 'bool'):
                base = next((b for b, j in terms if j == 1 and b.t is not None and self.s.reference(b.t) and b.t.kind != 'array'), None)
                if base is not None:
                    rest = const(off)
                    for z, j in terms:
                        if z is not x:
                            rest = binary('add', rest, z if j == 1 else binary('mul', z, const(j)))
                    c = y if y.w == 1 else compare('ne', y, const(0, y.w))
                    return c, binary('add', rest, const(k)), rest
        return None

    def spread(self, e, off, n):
        """Memory at an address that was chosen before: the choice of what is there."""
        rows = e.a['args']
        if not rows or not all(real(x).op == 'const' for _, x in rows) or e.block.waiting.get(e.a['at'][1]) is e:
            return None
        got = [(q, self.fixed_load(real(x).a + off & mc.MASK[64], n)) for q, x in rows]
        ts = [v.t for _, v in got]
        r = E('phi', {'at': (e.block.index, ('at', *e.a['at'], off)), 'of': (), 'kind': 'whole', 'args': got}, 8 * n)
        if all(t is not None for t in ts) and not any(v.op == 'klass' for _, v in got):
            r.t = functools.reduce(self.s.common, ts)
        r.block = e.block
        self.phis.append(r)
        if all(self.equal(v, got[0][1]) for _, v in got):
            return got[0][1]
        return r

    def key(self, x):
        x = real(x)
        return (x.op, x.a) if x.op == 'param' else id(x)

    def store(self, addr, value, n):
        kind, x, y, off = self.place(addr)
        value = real(value)
        if kind == 'stack':
            return self.stack_store(off, value, n)
        if kind == 'fixed':
            if off in self.p.usages or not self.p.l.inside(off):
                raise Unknown('a write to fixed memory')
            return None                                                # the runtime's "already initialised" flags
        if kind not in ('obj', 'statics', 'elem', 'ref', 'local'):
            raise Unknown(f'a write into {kind}')
        if kind == 'elem' and self.b.stmts and self.b.stmts[-1].op == 'helper' and n == 8 and self.equal(self.b.stmts[-1].a[1][0], x) and self.equal(self.b.stmts[-1].a[1][1], value):
            q = self.b.stmts[-1]                                       # it looks whether the array takes the value: storing it does so, too
            self.r.role[q.a[0]] = 'init'
            q.op = 'helped'
        if kind == 'elem' and off + n > self.s.measure(x.t.of)[0]:
            size = self.s.measure(x.t.of)[0]
            if off or n % size:
                raise Unknown('parts of several array elements')
            for o in range(0, n, size):
                self.store(binary('add', addr, const(o)), self.slice(value, o, size, n), size)
            return
        cells = [c for c in self.cells(kind, x, y) if c[0] < off + n and off < c[0] + c[1]]
        if not cells:
            raise Unknown(f'no field at {off:#x} to write')
        for o, size, path, t in cells:
            if o < off or o + size > off + n:
                raise Unknown('a write to part of a field')
            v = value if size == n else self.slice(value, o - off, size, n)
            self.emit(E('store', (kind, x, y, path, self.typed(v, t)), 0, False, t))

    def slice(self, v, at, size, n):
        v = real(v)
        if n == 8 and size == 4:
            return low(v) if at == 0 else high(v)
        if at < 4 and n == 8 and v.op == 'cat':
            return self.slice(real(v.a[0]), at, size, 4)
        if at >= 4 and n == 8 and v.op == 'cat':
            return self.slice(real(v.a[1]), at - 4, size, 4)
        return tr(binary('shr', as_int(v), const(8 * at, 8)), 8 * size)

    def fixed_load(self, a, n):
        l = self.p.l
        if a in self.p.usages:
            u = self.p.usage(self.p.usages[a])
            if u is None:
                raise Unknown('a reference that leads nowhere')
            return self.reference(u)
        if a in l.fixed:
            return const(l.fixed[a], 64)
        if l.writable(a):
            if n == 1 or n == 4:
                return const(1, 8 * n)                                  # "already initialised" flags: initialising is the runtime's business
            raise Unknown('a variable of the runtime')
        try:
            raw = l.bytes(a, n)
        except KeyError:
            raise Unknown('memory outside the library') from None
        return const(int.from_bytes(raw, 'little'), 8 * n)

    def reference(self, u):
        kind, v = u
        if kind == 'class':
            return E('klass', v, 64, False, v)
        if kind == 'string':
            return E('text', v, 64, False, prim('string'))
        return E('usage', (kind, v), 64)

    # ---- stack -----------------------------------------------------------------------------------
    def stack_load(self, off, n):
        if n == 8 and off % 4 == 0:
            return join(self.get(('s', off)), self.get(('s', off + 4)))
        if n == 4 and off % 4 == 0:
            return self.get(('s', off))
        if n < 4 and off % 4 + n <= 4:
            return tr(binary('shr', as_int(self.get(('s', off // 4 * 4))), const(8 * (off % 4), 8)), 8 * n)
        raise Unknown('an uneven place on the stack')

    def stack_store(self, off, v, n):
        d = self.b.defs
        if n == 8 and off % 4 == 0:
            d[('s', off)], d[('s', off + 4)] = low(v), high(v)
        elif n == 4 and off % 4 == 0:
            d[('s', off)] = v if v.w == 32 else tr(v, 32)
        elif n < 4 and off % 4 + n <= 4:
            base, shift = off // 4 * 4, 8 * (off % 4)
            old = as_int(self.get(('s', base)))
            if old.op == 'undef':
                old = const(0, 32)
            keep = binary('and', old, const(~(mc.MASK[8 * n] << shift), 32))
            d[('s', base)] = binary('or', keep, binary('shl', zx(as_int(v), 32), const(shift, 8)))
        else:
            raise Unknown('an uneven place on the stack')

    def spill(self, off, t):
        """A struct on the stack as a local variable with an address; `bring` reads it back."""
        rows = []
        for o, n, path, x in self.s.leaves(t):
            try:
                v = self.stack_load(off + o, n)
            except Unknown:
                continue
            if v.op != 'undef' and not (v.op == 'cat' and any(real(q).op == 'undef' for q in v.a)):
                rows.append((path, self.typed(v, x), x))
        self.vars.append(t)
        n = len(self.vars) - 1
        if rows and len(rows) == len(self.s.leaves(t)) and self.s.struct(t):
            v = self.build(t, [(path, v) for path, v, _ in rows])
            if v.op != 'make':
                self.emit(E('store', ('local', n, t, (), v), 0, False, t))
                return n
        for path, v, x in rows:
            self.emit(E('store', ('local', n, t, path, v), 0, False, x))
        return n

    def bring(self, off, t, n):
        for o, size, path, x in self.s.leaves(t):
            w, f = self.natural(x)
            self.stack_store(off + o, self.emit(E('load', ('local', n, t, path), w, f, x)), size)

    # ---- calls -----------------------------------------------------------------------------------
    def library(self, cls, name, count=None):
        t = self.m.types[self.p.find[cls]]
        for k in range(t.methodStart, t.methodStart + t.methodCount):
            if self.m.string(self.m.methods[k].name) == name and (count is None or self.m.methods[k].parameterCount == count):
                return k
        raise Unknown(f'{cls}.{name} is not in this build')

    def read(self, where):
        kind = where[0]
        if kind == 'r':
            return self.get(where[1])
        if kind == 'x':
            return join(self.get(f'{where[1]}.0'), self.get(f'{where[1]}.1'))
        return self.stack_load(self.get(self.conv.stack).a + where[1] - self.pushed, 8)

    def argument(self, t, places):
        """The value a call passes for a parameter of type t."""
        if self.s.struct(t):
            if places and places[0][0] == 'by':
                return self.struct_at(self.read(places[0][2]), t)
            parts = [(o, n if n == 4 else 8, tr(self.read(w), 32) if n == 4 and not self.read(w).f and self.read(w).op != 'cat' else self.half(self.read(w)) if n == 4 else self.read(w)) for o, n, w in places]
            return self.build(t, self.scatter(t, lambda o, n: self.gather_wide(parts, o, n)))
        v = self.read(places[0][2])
        if self.s.simple(t):
            w, f = self.natural(t)
            if w == 32 and f:
                return as_float(self.half(v))
            return as_float(v) if f else tr(as_int(v), w)
        return v

    def half(self, v):
        return real(v.a[0]) if v.op == 'cat' else low(v)

    def gather_wide(self, parts, o, n):
        for a, size, v in parts:
            if a <= o and o + n <= a + size:
                return v if n == size else self.slice(v, o - a, n, size)
        raise Unknown('part of a struct argument')

    def struct_at(self, ptr, t):
        kind, x, y, off = self.place(ptr)
        if kind == 'stack':
            return self.build(t, self.scatter(t, lambda o, n: self.stack_load(off + o, n)))
        return self.build(t, self.scatter(t, lambda o, n: self.load(binary('add', ptr, const(o)), n)))

    def candidates(self, target):
        return self.p.at_code.get(target) or self.p.at_code.get(self.r.thunk(target)) or (self.r.behind.get(self.r.thunk(target)) if not self.r.role.get(self.r.thunk(target)) else None) or []

    def signature(self, k, cls=(), own=()):
        d = self.m.methods[k]
        t = self.m.types[d.declaring]
        owner = Type('inst' if cls else 'def', self.p.full[t.i], t.i, tuple(cls), value=bool(t.bits & 1))
        ts = ([] if d.flags & 0x10 else [owner.ref() if owner.value else owner]) + [self.s.put(self.p.type(self.m.params[d.parameterStart + j].type), cls, own) for j in range(d.parameterCount)]
        return owner, ts, self.s.put(self.p.type(d.returns), cls, own)

    def choose(self, rows):
        """Which of the methods that share this code is meant: the last argument says so, or the object it is called on."""
        fits, hidden = [], []
        for k, spec in rows:
            d, cls, own = self.p.spec(spec) if spec is not None else (k, (), ())
            owner, ts, back = self.signature(k, cls, own)
            places, _ = self.conv.arguments([*ts, prim('System.IntPtr')], back)
            try:
                mark = self.read(places[-1][0][2])
            except Unknown:
                mark = None
            if mark is not None and mark.op == 'usage' and mark.a[0] == 'method':
                mk, ms = mark.a[1]
                if mk == k:
                    if ms is not None:
                        d, cls, own = self.p.spec(ms)
                    return k, cls, own
                continue
            if spec is None:
                fits.append((k, (), ()))
            else:
                hidden.append((k, cls, own))
        if len(fits) > 1:
            better = []
            for k, cls, own in fits:
                owner, ts, _ = self.signature(k)
                if self.m.methods[k].flags & 0x10:
                    continue
                o = self.read(self.conv.arguments(ts, self.signature(k)[2])[0][0][0][2])
                if o.t is not None and (o.t.plain() == owner or self.s.reference(o.t) and self.s.derives(o.t, owner)):
                    better.append((k, cls, own))
            fits = better or fits
        if not fits:                                                       # a generic type's method, called without its description: the object tells
            for k, cls, own in hidden:
                if self.m.methods[k].flags & 0x10 or own or any(k == q for q, _, _ in fits):
                    continue
                owner, ts, back = self.signature(k, cls, own)
                try:
                    t = self.read(self.conv.arguments(ts, back)[0][0][0][2]).t
                except Unknown:
                    continue
                t = t.plain() if t is not None else None
                while t is not None and t.index != owner.index:
                    t = self.s.parent(t)
                if t is not None and t.kind == 'inst':
                    fits.append((k, t.args, ()))
            if not fits and len(hidden) == 1 and not any(a.name in ('object', 'System.Object') for a in (*cls, *own)):
                fits = hidden
        if len(fits) != 1:
            raise Unknown(f'code shared by {len(rows)} methods')
        return fits[0]

    def call(self, target, tail=False):
        target = real(target)
        self.pushed = 0 if tail or self.conv.stack != 'rsp' else 8         # a call puts the way back below the arguments
        if target.op == 'const':
            role = self.r.what(target.a)
            rows = self.candidates(target.a)
            if role and not rows:
                return self.runtime(role, target.a)
            if not rows and self.r.name(target.a) in MATH:
                return self.mathematics(self.r.name(target.a))
            if not rows:
                return self.helper(target.a)
            return self.invoke(*self.choose(rows), False)
        if target.op == 'code':
            k, spec = target.a[0].a[1]
            d, cls, own = self.p.spec(spec) if spec is not None else (k, (), ())
            return self.invoke(k, cls, own, False)
        if target.op == 'kfield' and real(target.a[0]).op == 'objklass' and target.a[1] >= self.at['virtual']:
            o = real(real(target.a[0]).a[0])
            t = self.sharper(o) if o.t is not None else None
            slot, odd = divmod(target.a[1] - self.at['virtual'], 2 * self.p.w)
            if odd or t is None:
                raise Unknown('a virtual call without a type')
            return self.invoke(*self.virtual(t, slot), True)
        if target.op == 'load' and target.a[3] and self.m.string(self.m.fields[target.a[3][-1][0]].name) == 'invoke_impl':
            o = real(target.a[1])
            k = next((k for k in self.methods_of(o.t) if self.m.string(self.m.methods[k].name) == 'Invoke'), None)
            if k is None:
                raise Unknown('a call through a delegate of unknown type')
            self.delegate = o
            return self.invoke(k, o.t.args, (), True, this=o)
        if target.op in ('kfield', 'phi'):
            if self.interface(target):
                return None
        raise Unknown(f'a call to a computed address ({target.op})')

    def mathematics(self, name):
        """A function of the C library."""
        single = name[-1] == 'f' and name not in ('modf',)
        method, n = MATH[name]
        args = []
        for i in range(n):
            r = self.conv.vecs[i]
            args.append(as_float(self.get(f'{r}.0') if single else join(self.get(f'{r}.0'), self.get(f'{r}.1'))))
        e = E('math', (method, *args), 32 if single else 64, True)
        e.block, e.seq = self.b, self.seq
        self.clobber()
        self.write(('x', self.conv.vecs[0], 0), e)

    def methods_of(self, t):
        if t.kind == 'prim':
            t = Type('def', FULL[t.name], self.p.find[FULL[t.name]])
        d = self.m.types[t.index]
        return range(d.methodStart, d.methodStart + d.methodCount)

    def virtual(self, t, slot):
        if t.kind == 'prim':
            t = Type('def', {'string': 'System.String', 'object': 'System.Object'}[t.name], self.p.find[{'string': 'System.String', 'object': 'System.Object'}[t.name]])
        if t.kind not in ('def', 'inst') or slot >= self.m.types[t.index].vtableCount:
            raise Unknown('a virtual call outside the method table')
        e = self.m.vtable[self.m.types[t.index].vtableStart + slot] & 0xffffffff
        got = self.p.usage(e) if e else None
        if not got or got[0] != 'method':
            for k in self.methods_of(t):                                 # abstract here: the slot belongs to one of its own methods
                if self.m.methods[k].slot == slot:
                    return k, t.args, ()
            up = self.s.parent(t)
            if up is not None and slot < self.m.types[up.index if up.index >= 0 else self.p.find['System.Object']].vtableCount:
                return self.virtual(up, slot)
            raise Unknown('an empty place in the method table')
        k, spec = got[1]
        cls = ()
        if spec is not None:
            _, cls, _ = self.p.spec(spec)
            cls = tuple(self.s.put(a, t.args) for a in cls)
        elif self.m.types[self.m.methods[k].declaring].container >= 0:
            cls = t.args
        return k, cls, ()

    def interface(self, target):
        """A call through an interface: the slow way to find the method names object, interface and slot."""
        seen, todo, found = set(), [target], None
        while todo and found is None:
            e = real(todo.pop())
            if id(e) in seen:
                continue
            seen.add(id(e))
            if e.op == 'helper':
                args = [real(x) for x in e.a[1]]
                if len(args) >= 3 and args[1].op == 'klass' and args[2].op in ('const', 'zx'):
                    found = e
            elif e.op == 'phi':
                todo += [x for _, x in e.a['args']]
            elif e.op == 'kfield':
                todo.append(e.a[0])
            elif e.op in ('add', 'select', 'zx'):
                todo += [x for x in e.a if isinstance(x, E)]
        if found is None:
            return False
        obj, it, slot = real(found.a[1][0]), real(found.a[1][1]).t, real(found.a[1][2]).a
        k = next((k for k in self.methods_of(it) if self.m.methods[k].slot == slot), None)
        if k is None:
            raise Unknown('an interface method without a place')
        found.op = 'helped'
        self.invoke(k, it.args, (), True)
        return True

    def invoke(self, k, cls, own, virtual, this=None):
        owner, ts, back = self.signature(k, cls, own)
        places, hidden = self.conv.arguments(ts, back)
        name = self.m.string(self.m.methods[k].name)
        args, after = [], []
        for n, (t, at) in enumerate(zip(ts, places)):
            if n == 0 and this is not None:
                args.append(this)
                continue
            if self.s.pointer(t) and t.byref or t.byref:
                v = self.read(at[0][2])
                if v.op == 'sp':
                    x = self.spill(v.a, t.plain())
                    after.append((v.a, t.plain(), x))
                    v = E('local', (x,), 64, False, t)
                args.append(self.pointed(v, t))
            else:
                args.append(self.argument(t, at))
        out = real(self.get(hidden[1])) if hidden else None
        first = real(args[0]) if args else None
        if name == '.ctor' and first.op == 'new' and not first.a[1:]:
            if self.s.regular(owner) == self.s.regular(first.t) or owner.index == first.t.index >= 0:
                e = self.emit(E('newobj', (k, owner, tuple(args[1:])), 64, False, first.t))
                first.op, first.a = 'same', e
                self.clobber()
                return None
            if owner.name == 'System.Object':                           # the class's own constructor was folded into this method
                self.emit(E('begin', (first,), 0))
                self.clobber()
                return None
            raise Unknown('a constructor folded into its caller')
        w, f = self.natural(back) if not self.s.struct(back) else (0, False)
        e = self.emit(E('call', (k, owner, own, tuple(args), virtual), 0 if back.name == 'void' and back.kind == 'prim' else w, f, back))
        self.clobber()
        for off, t, n in after:
            self.bring(off, t, n)
        if back.kind == 'prim' and back.name == 'void':
            return None
        if hidden:
            for o, n, path, x in self.s.leaves(back):
                pw, pf = self.natural(x)
                self.store(binary('add', out, const(o)), E('part', (e, path), pw, pf, x), n)
            self.b.defs[self.conv.result[0]] = out
            return e
        self.deliver(e, back)
        return e

    def pointed(self, v, t):
        """The address of a variable, field or array element that is passed on."""
        v = real(v)
        if v.op in ('local', 'unbox') or v.t is not None and self.s.pointer(v.t):
            return v
        kind, x, y, off = self.place(v)
        if kind not in ('obj', 'statics', 'elem', 'ref', 'local', 'unboxed'):
            raise Unknown(f'the address of {kind}')
        if kind in ('obj', 'statics'):
            i = y or x.t
            rows = self.s.fields(i) if kind == 'obj' else [(o, path[0][0], None) for o, _, path, _ in self.s.statics(i)]
            nodes = [n for o, f, _ in rows for n in self.nodes(self.x_type(f, i), ((f, self.s.owner(i, f)),), o)]
        else:
            nodes = list(self.nodes(x.t.of if kind == 'elem' else y, (), 0))
        for o, path, u in nodes:
            if o == off and self.s.regular(u) == self.s.regular(t):
                return E('addr', (kind, x, y, path), 64, False, t)
        raise Unknown(f'the address of something that is no {t.name}')

    def x_type(self, f, i):
        owner = self.s.owner(i, f)
        return self.s.put(self.p.type(self.m.fields[f].type), owner.args)

    def nodes(self, t, path, at):
        """Everything that lies in a value: itself, its parts, their parts."""
        yield at, path, t
        if self.s.struct(t):
            for o, f, x in self.s.fields(t):
                yield from self.nodes(x, (*path, (f, t)), at + o)

    def deliver(self, e, back):
        """Put a call's result where the caller finds it."""
        if not self.s.struct(back):
            place = self.conv.results(back)[0][2]
            self.write(place, sx(e, 32) if e.w < 32 and self.s.simple(back) in SIGNED else e)
            return
        parts = []
        for o, n, path, x in self.s.leaves(back):
            pw, pf = self.natural(x)
            parts.append((o, n, E('part', (e, path), pw, pf, x)))
        for o, n, place in self.conv.results(back):
            self.write(place, self.gather(parts, o, n if any(a < o + n and o + 4 <= a for a, _, _ in parts) or n == 4 else 4 if n == 8 and not any(a >= o + 4 and a < o + 8 for a, _, _ in parts) and all(size <= 4 for a, size, _ in parts if a >= o) else n))

    def write(self, place, v):
        if place[0] == 'r':
            self.b.defs[place[1]] = zx(v, 64) if v.w < 64 else v
        else:
            r = place[1]
            if v.w == 64:
                self.b.defs[f'{r}.0'], self.b.defs[f'{r}.1'] = low(v), high(v)
            else:
                self.b.defs[f'{r}.0'], self.b.defs[f'{r}.1'] = v, const(0, 32)
            self.b.defs[f'{r}.2'] = self.b.defs[f'{r}.3'] = const(0, 32)

    def clobber(self):
        for r in self.volatile:
            if r[0] in 'xv' and r[1:].isdigit() and self.conv.stack == 'sp' and r[0] == 'v' or r.startswith('xmm'):
                for n in range(4):
                    self.b.defs[f'{r}.{n}'] = E('undef', r, 32)
            else:
                self.b.defs[r] = E('undef', r)
        self.b.defs['flags'] = E('undef', 'flags')

    def helper(self, a):
        """A function of the runtime whose meaning is not known (yet)."""
        args = [self.get(r) for r in self.conv.ints[:4]]
        last = self.b.stmts[-1] if self.b.stmts else None
        if last is not None and last.op == 'store' and last.a[4] is not None and self.points(args[0], last) and (args[1] is real(last.a[4]) or self.equal(args[1], last.a[4])):
            self.r.role[a] = 'barrier'                                   # it follows a write and is given its address and value: the garbage collector's note
            self.clobber()
            return None
        e = self.emit(E('helper', (a, tuple(args)), 64))
        self.clobber()
        self.b.defs[self.conv.result[0]] = e
        return e

    def points(self, addr, store):
        try:
            kind, x, y, off = self.place(addr)
        except Unknown:
            return False
        if kind != store.a[0] or x is not store.a[1]:
            return False
        return any(o == off and path == store.a[3] for o, _, path, _ in self.cells(kind, x, y))

    def runtime(self, role, a):
        arg = [self.get(r) for r in self.conv.ints[:3]]
        if role in ('metadata', 'init', 'barrier', 'barrier3'):
            self.clobber()
            if role == 'metadata' and arg[0].op == 'const' and arg[0].a in self.p.usages:      # some callers use what it returns
                self.b.defs[self.conv.result[0]] = self.fixed_load(arg[0].a, 8)
            return None
        if role == 'new' and arg[0].op == 'klass':
            e = self.emit(E('new', (arg[0].t,), 64, False, arg[0].t))
            e.a = ()
            self.news.append(e)
        elif role == 'newarr' and arg[0].op == 'klass':
            n = as_int(arg[1])
            e = self.emit(E('newarr', (tr(n, 32),), 64, False, arg[0].t))
        elif role == 'box' and arg[0].op == 'klass':
            t = arg[0].t
            if self.s.struct(t):
                v = self.struct_at(arg[1], t)
            else:
                w, f = self.natural(t)
                v = self.typed(self.load(arg[1], w // 8), t)
            e = self.emit(E('box', (v,), 64, False, t))
            e = self.emit(E('boxed', (e,), 64, False, prim('object')))
        elif role == 'isinst' and arg[1].op == 'klass':
            e = self.emit(E('as', (arg[0],), 64, False, arg[1].t if not arg[1].t.value else prim('object')))
            if arg[1].t.value:
                e.a = (arg[0], arg[1].t)
        elif role == 'isinst':                                      # what an array takes: storing into it checks that again
            e = self.emit(E('helped', (arg[0],), 64))
        elif role == 'unbox':
            e = binary('add', arg[0], const(2 * self.p.w))
        elif role == 'null':
            self.b.term = ('stop',)
            return None
        elif role == 'exchange':
            return self.exchange(arg, a)
        elif role == 'raise':
            e = arg[0]
            if e.t is None:
                raise Unknown(f'raising something unknown ({e.op})')
            self.b.term = ('throw', e)
            self.emit(E('throw', (e,), 0))
            return None
        else:
            return self.helper(a)
        self.clobber()
        self.b.defs[self.conv.result[0]] = e
        return e

    def exchange(self, arg, a):
        """Interlocked.CompareExchange: the runtime's own function is called in its place."""
        kind, x, y, off = self.place(arg[0])
        i = y or x.t if kind in ('obj', 'statics') else None
        rows = [(o, path, t) for o, _, path, t in self.cells(kind, x, y) if o == off] if kind in ('obj', 'statics', 'elem', 'ref') else []
        t = rows[0][2] if len(rows) == 1 else None
        if t is None or not self.s.reference(t):
            return self.helper(a)
        owner = Type('def', 'System.Threading.Interlocked', self.p.find['System.Threading.Interlocked'])
        k = next((k for k in self.methods_of(owner) if self.m.string(self.m.methods[k].name) == 'CompareExchange' and self.m.methods[k].container >= 0), None)
        if k is None:
            raise Unknown('Interlocked.CompareExchange is not in this build')
        e = self.emit(E('call', (k, owner, (t,), (E('addr', (kind, x, y, rows[0][1]), 64, False, t.ref()), arg[1], arg[2]), False), 64, False, t))
        self.clobber()
        self.b.defs[self.conv.result[0]] = e
        return e

    # ---- start and end of the method ---------------------------------------------------------------
    def enter(self, b):
        places, hidden = self.conv.arguments(self.types, self.back)
        self.pushed = 0
        b.defs[self.conv.stack] = E('sp', 0)
        self.result = None
        if hidden:
            self.vars.append(self.back)
            self.result = 0
            b.defs[hidden[1]] = E('local', (0,), 64, False, self.back.ref())
        for n, (t, at) in enumerate(zip(self.types, places)):
            if self.s.struct(t):
                p = E('param', n, 0, False, t)
                if at[0][0] == 'by':
                    self.vars.append(t)
                    for o, size, path, x in self.s.leaves(t):
                        w, f = self.natural(x)
                        self.emit(E('store', ('local', len(self.vars) - 1, t, path, E('part', (p, path), w, f, x)), 0, False, x))
                    self.arrive(b, at[0][2], E('local', (len(self.vars) - 1,), 64, False, t.ref()))
                    continue
                parts = []
                for o, size, path, x in self.s.leaves(t):
                    w, f = self.natural(x)
                    parts.append((o, size, E('part', (p, path), w, f, x)))
                for o, size, where in at:
                    wide = size == 8 and any(a >= o + 4 and a < o + 8 or a == o and s == 8 for a, s, _ in parts)
                    self.arrive(b, where, self.gather(parts, o, 8 if wide else 4))
            else:
                w, f = self.natural(t)
                e = E('param', n, w, f, t)
                self.arrive(b, at[0][2], sx(e, 32) if w < 32 and self.s.simple(t) in SIGNED else e)

    def arrive(self, b, where, v):
        if where[0] == 's':
            v = zx(v, 64) if v.w < 64 and not v.f else v
            if v.w == 64:
                b.defs[('s', where[1])], b.defs[('s', where[1] + 4)] = low(v), high(v)
            else:
                b.defs[('s', where[1])] = v
        else:
            self.write(where, v)

    def leave(self):
        t = self.back
        if t.kind == 'prim' and t.name == 'void':
            self.b.term = ('return', None)
        elif self.result is not None:
            e = self.emit(E('load', ('local', 0, t, ()), 0, False, t))
            self.b.term = ('return', e)
        elif self.s.struct(t):
            parts = [(o, n, self.half(self.read(w)) if n == 4 else self.read(w)) for o, n, w in self.conv.results(t)]
            self.b.term = ('return', self.build(t, self.scatter(t, lambda o, n: self.gather_wide(parts, o, n))))
        else:
            self.b.term = ('return', self.argument(t, self.conv.results(t)))

    def returned(self, e):
        """A call in place of the end: its result is the method's."""
        if self.b.term is None:
            self.leave()

    # ---- after the last pass -----------------------------------------------------------------------
    def settle(self):
        """Constructors that were folded into this method, and leftovers that have no meaning."""
        for e in self.news:
            if e.op == 'new':
                self.constructor(e)

    def constructor(self, e):
        t, b = e.t, e.block
        ctors = [k for k in self.methods_of(t) if self.m.string(self.m.methods[k].name) == '.ctor']
        plain = next((k for k in ctors if self.m.methods[k].parameterCount == 0), None)
        begin = next((q for q in b.stmts if q.op == 'begin' and real(q.a[0]) is e), None)
        if plain is not None:
            n = E('newobj', (plain, t, ()), 64, False, t)
            n.block, n.seq = b, e.seq
            b.stmts[b.stmts.index(e)] = n
            e.op, e.a = 'same', n
        else:
            for k in ctors:
                table = self.simple_constructor(k)
                if table is None:
                    continue
                stores = {q.a[3]: q for q in b.stmts if q.op == 'store' and q.a[0] == 'obj' and real(q.a[1]) is e}
                if not all(path in stores for path in table):
                    continue
                args = [None] * self.m.methods[k].parameterCount
                for path, n in table.items():
                    args[n] = stores[path].a[4]
                if None in args:
                    continue
                last = max((stores[path] for path in table), key=lambda q: q.seq)
                n = E('newobj', (k, t, tuple(args)), 64, False, t)
                n.block, n.seq = b, last.seq
                b.stmts[b.stmts.index(last)] = n
                for path in table:
                    if stores[path] is not last:
                        b.stmts.remove(stores[path])
                b.stmts.remove(e)
                e.op, e.a = 'same', n
                break
            else:
                raise Unknown('a constructor folded into its caller')
        if begin is not None:
            b.stmts.remove(begin)

    def simple_constructor(self, k):
        """{field path: parameter} of a constructor that only keeps its arguments."""
        if k not in self.r.__dict__.setdefault('simple', {}):
            self.r.simple[k] = None
            try:
                other = type(self)(self.p, self.s, self.r).lift(k)
                stmts = [q for b in other.blocks if b.index in other.reached for q in b.stmts if q.op != 'load']
                table = {}
                for q in stmts:
                    if q.op == 'call' and self.m.string(self.m.methods[q.a[0]].name) == '.ctor':
                        continue
                    v = real(q.a[4]) if q.op == 'store' else None
                    if v is None or q.a[0] != 'obj' or real(q.a[1]).op != 'param' or v.op != 'param':
                        raise Unknown('')
                    table[q.a[3]] = v.a - 1
                self.r.simple[k] = table
            except Unknown:
                pass
        return self.r.simple[k]
