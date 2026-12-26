"""One method's machine code back to what it did in terms of the managed program.

The code is run once with symbols instead of numbers. Addresses resolve to fields, array elements and static fields through
the types of what they start from, calls to methods through the program's tables, and calls into the Il2Cpp runtime to
the instruction they stand for (new, box, throw, ...). Loops need types before their bodies were seen: what one pass
learns about them is handed to the next, until nothing changes. Whatever has no certain meaning raises Unknown.
"""
import bisect, collections, copy, functools, itertools, re, struct, sys, time

import cxx
import guards
import machine as mc
import roles
from machine import alike as same
from machine import E, Block, as_float, as_int, binary, compare, const, fconst, high, insert, isc, join, low, negate, real, select, sx, tr, zx
from program import Type, prim
from assembly import FULL
from shapes import BYTES, CAST, NULL, NoWay, PER_THREAD, RANGE, SIGNED, TooLong, Unknown

sys.setrecursionlimit(20000)
BOOL, INT = prim('bool'), prim('int')
NATURAL = {'bool': 8, 'byte': 8, 'sbyte': 8, 'char': 16, 'short': 16, 'ushort': 16, 'int': 32, 'uint': 32, 'float': 32, 'long': 64, 'ulong': 64, 'double': 64}
WHOLE = {'char', 'byte', 'sbyte', 'short', 'ushort', 'int', 'uint', 'long', 'ulong'}
# fields of the runtime's class structure: static fields, class constructor state, hierarchy, its depth, interface table, its length, virtual methods, element class
CLASS_AT = {31: dict(statics=0xb8, ready=0xe0, hierarchy=0xc8, depth=0x130, interfaces=0xb0, count=0x12e, virtual=0x138, element=0x40)}
EXPORTS = {'il2cpp_object_new': 'new', 'il2cpp_array_new_specific': 'newarr', 'il2cpp_value_box': 'box', 'il2cpp_runtime_class_init': 'init', 'il2cpp_raise_exception': 'raise', 'il2cpp_object_isinst': 'isinst',
           'il2cpp_class_is_assignable_from': 'assignable', 'il2cpp_gc_wbarrier_set_field': 'barrier3', 'il2cpp_object_unbox': 'unbox'}


MATH = {k + x: (v, n) for k, v, n in (('sin', 'Sin', 1), ('cos', 'Cos', 1), ('tan', 'Tan', 1), ('asin', 'Asin', 1), ('acos', 'Acos', 1), ('atan', 'Atan', 1), ('atan2', 'Atan2', 2), ('pow', 'Pow', 2), ('exp', 'Exp', 1),
                                      ('log', 'Log', 1), ('log10', 'Log10', 1), ('sqrt', 'Sqrt', 1), ('floor', 'Floor', 1), ('ceil', 'Ceiling', 1), ('fmod', '%', 2), ('sinh', 'Sinh', 1), ('cosh', 'Cosh', 1), ('tanh', 'Tanh', 1)) for x in ('', 'f')}


NO_WAY_BACK = {'__cxa_throw', '__cxa_rethrow', '_Unwind_Resume', 'abort', 'exit', '_ZSt9terminatev', '__stack_chk_fail', '_CxxThrowException'}

KEPT = {f'System.Collections.Generic.{x}`1': (f'System.Collections.Generic.{x}`1', 'get_Default') for x in ('EqualityComparer', 'Comparer')}   # one object for good, made
KEPT['System.Linq.EmptyEnumerable`1'] = 'System.Linq.Enumerable', 'Empty'                        # by the property that hands it out: {class of the static field: (class, method)}
NUMBERS = {'eq', 'ne', 'slt', 'sle', 'sgt', 'sge', 'ult', 'ule', 'ugt', 'uge'}

class Runtime:
    """Which addresses are which of the runtime's own functions."""
    def __init__(self, program, shapes):
        self.p, self.s, self.dis = program, shapes, mc.Disassembler(program.l.arch)
        self.cache = {}
        self.at = dict(CLASS_AT.get(int(program.m.version), CLASS_AT[31]))
        self.at.setdefault('flags', self.at['depth'] + 5)
        self.role = {}
        for name, role in EXPORTS.items():
            a = program.l.symbols.get(name)
            if a:
                self.role.setdefault(self.thunk(a), role)
        roles.votes(self)

    def code(self, a, end=None):
        if a not in self.cache:
            if len(self.cache) > 1500:                               # a whole library, disassembled, would take gigabytes
                for old in list(self.cache)[:500]:
                    del self.cache[old]
            rows = self.p.l.pieces.get(a) if end is None else None
            try:
                self.cache[a] = [c for at, to in rows or [(a, end or self.p.end_of(a))] for c in self.dis(self.p.l.bytes(at, to - at), at)]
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

    def layout(self, code, depth, flags):
        """Where a class keeps its depth in the hierarchy (two of them are compared) and its flags (tested before its constructor state)."""
        for i, (_, _, op, args) in enumerate(code[:-3]):
            if op == 'movzx':
                m = re.search(r', byte ptr \[\w+ \+ (0x1[0-9a-f]{2})\]$', args)
                if m and any(c[2] == 'cmp' and re.match(r'byte ptr \[\w+ \+ ' + m[1] + r'\], \w+$', c[3]) for c in code[i + 1:i + 5]):
                    depth[int(m[1], 16)] += 1
            elif op == 'test':
                m = re.match(r'byte ptr \[(\w+) \+ (0x1[0-9a-f]{2})\], [24]$', args)
                if m and code[i + 2][2] == 'cmp' and code[i + 2][3] == f'dword ptr [{m[1]} + {self.at["ready"]:#x}], 0':
                    flags[int(m[2], 16)] += 1

    @functools.cached_property
    def natives(self):
        """(the runtime's functions that look up one in another library, {where such a pointer is kept: the method it was looked up for})."""
        finders, kept = collections.Counter(), {}
        for k, d in enumerate(self.p.m.methods if self.p.l.arch == 'x64' else ()):
            if not d.flags & 0x2000 or k not in self.p.code_of:
                continue
            code = self.code(self.p.code_of[k])
            for i, c in enumerate(code):
                if c[2] != 'call' or not c[3].startswith('0x'):
                    continue
                for at, size, op, args in code[i + 1:i + 32]:
                    m = re.match(r'qword ptr \[rip ([+-]) (0x[0-9a-f]+)\], rax$', args)
                    if op == 'mov' and m:
                        finders[self.thunk(int(c[3], 16))] += 1
                        kept.setdefault(at + size + (1 if m[1] == '+' else -1) * int(m[2], 16), k)
                    if m or op == 'call' or op[0] == 'j' or re.match(r'(rax|eax|al)\b', args):
                        break
        return {a for a, n in finders.items() if n >= max(2, finders.most_common(1)[0][1] // 10)}, kept

    # ---- copies of methods -----------------------------------------------------------------------
    def size(self, a):
        rows = self.p.l.pieces.get(a)
        return sum(b - x for x, b in rows) if rows else None

    @functools.cached_property
    def sizes(self):
        out = collections.defaultdict(list)
        for a in self.p.at_code:
            n = self.size(a)
            if n:
                out[n].append(a)
        return out

    def normal(self, a):
        """A function's code without what differs between two copies of it: its place, and which of its flags say that its references were looked up."""
        out = []
        code = self.code(a)
        inside = {c[0] for c in code}
        for at, size, op, args in code:
            if op in ('nop', 'int3'):
                continue
            m = re.search(r'\[rip ([+-]) (0x[0-9a-f]+)\]', args)
            if m:
                to = at + size + (1 if m[1] == '+' else -1) * int(m[2], 16)
                args = args.replace(m[0], '[flag]' if self.p.l.writable(to) and to not in self.p.usages and args.startswith('byte ptr') else f'[{to:x}]')
            elif re.fullmatch(r'0x[0-9a-f]+', args) and op != 'push':
                to = int(args, 16)
                args = f'+{to - a:x}' if to in inside else f'{self.thunk(to):x}'
            out.append((op, args))
        return out

    @functools.lru_cache(None)
    def copy_of(self, a):
        """The address of the method that a function without a name is a copy of (methods asked to be inlined get one in every file that calls them)."""
        n = self.size(a)
        if not n or a in self.p.at_code:
            return None
        mine = self.normal(a)
        if len(mine) < 4:
            return None
        got = next((b for b in self.sizes.get(n, ()) if self.normal(b) == mine), None)
        if a not in self.references[0]:
            return got if got is not None and self.wrapper(self.thunk(a)) is None else None
        if got is not None:
            return got
        rows = self.references[1][self.references[0][a]]                   # more or less was inlined into it, but a method starts by looking up all it refers to
        if len(rows) == 1:
            return rows[0]
        if self.does_the_same is None or a in self.asking or len(self.asking) > 2 or len(mine) > 400:
            return None
        self.asking.append(a)
        try:
            rows = [b for b in rows if len(self.p.at_code[b]) == 1 and len(self.code(b)) <= 400]
            same = [b for b in rows if self.does_the_same(a, self.p.at_code[b][0][0])] if len(rows) <= 400 else []
        finally:
            self.asking.pop()
        return same[0] if len(same) == 1 else None

    does_the_same = None                                                  # (code, method): whether one reads like the other

    @functools.cached_property
    def asking(self):
        return []

    @functools.cached_property
    def references(self):
        """({function: what it looks up when it first runs}, {such a list: methods})."""
        l, inits, by = self.p.l, {}, collections.defaultdict(list)
        role = {a for a, r in self.role.items() if r == 'metadata'}
        if l.arch != 'x64' or not l.unwind or not role:
            return inits, by
        roots = sorted((a, b, first) for first, rows in l.pieces.items() for a, b in rows)
        starts = [r[0] for r in roots]
        done = set()
        for va, n, off, x in l.segments:
            if not x:
                continue
            for m in re.finditer(rb'\x48\x8d' + (b'\x0d' if l.windows else b'\x3d') + rb'(....)\xe8(....)|\xc6\x05....\x01', l.raw[off:off + n], re.S):
                at = va + m.start()
                k = bisect.bisect_right(starts, at) - 1
                if k < 0 or at >= roots[k][1] or roots[k][2] in done:
                    continue
                f = roots[k][2]
                if m[1] is None:
                    done.add(f)
                    continue
                to, call = at + 7 + struct.unpack('<i', m[1])[0], at + 12 + struct.unpack('<i', m[2])[0]
                if to in self.p.usages and call in role:
                    inits.setdefault(f, []).append(to)
        inits = {f: tuple(v) for f, v in inits.items()}
        for f, v in inits.items():
            if f in self.p.at_code:
                by[v].append(f)
        return inits, by

    def thrower(self, a):
        """True for the class library's methods that do nothing but throw."""
        m = self.p.m
        return any(s is None and self.p.full[m.methods[k].declaring] == 'System.ThrowHelper' and m.string(m.methods[k].name).startswith('Throw') and self.p.type(m.methods[k].returns).name == 'void' and 'IfNull' not in m.string(m.methods[k].name) for k, s in self.p.at_code.get(a, ()))

    @functools.lru_cache(None)
    def error(self, a, depth=0):
        """The exception a function of the runtime makes, by the name it mentions."""
        if self.what(a) == 'null':
            return NULL
        try:
            code = self.reached(a)[:60]
        except (KeyError, Unknown):
            return None
        if name := self.names_error(code):
            return name
        calls = [int(c[3].lstrip('#'), 16) for c in code if c[2] in ('call', 'bl', 'jmp', 'b') and c[3].lstrip('#').startswith('0x')]
        return next((e for q in calls if depth < 4 and q != a and (e := self.error(q, depth + 1))), None)

    def names_error(self, code):
        """The exception whose name this code itself mentions: only the runtime's own functions do."""
        page = {}
        for at, size, op, args in code[:60]:
            to = None
            if op == 'lea' and (m := re.search(r'\[rip ([+-]) (0x[0-9a-f]+)\]', args)):
                to = at + size + int(m[1] + m[2], 16)
            elif op == 'adrp':
                r, v = args.split(', ')
                page[r] = int(v.lstrip('#'), 16)
            elif op == 'add' and (m := re.fullmatch(r'x\d+, (x\d+), #(0x[0-9a-f]+|\d+)', args)) and m[1] in page:
                to = page[m[1]] + int(m[2], 0)
            if to is not None:
                try:
                    text = bytes(self.p.l.bytes(to, 64)).split(b'\0')[0]
                except KeyError:
                    continue
                if re.fullmatch(rb'[A-Z][A-Za-z]+Exception', text):
                    return 'System.' + text.decode()
        return None

    @functools.lru_cache(None)
    def reached(self, a):
        """The instructions a function can get to: its listing goes on into the functions behind it."""
        code = {c[0]: c for c in self.code(a)}
        todo, seen = [a], set()
        while todo:
            at = todo.pop()
            while at in code and at not in seen:
                seen.add(at)
                _, size, op, args = code[at]
                to = args.split(', ')[-1].lstrip('#')
                if op not in ('call', 'bl') and to.startswith('0x') and (op[0] == 'j' or op == 'b' or op[:2] in ('b.', 'cb', 'tb')):
                    todo.append(int(to, 16))
                if op.split(' ')[-1] in ('ret', 'jmp', 'b', 'br', 'ud2', 'int3', 'brk', 'udf', 'hlt'):
                    break
                at += size
        return [code[at] for at in sorted(seen)]

    @functools.lru_cache(None)
    def fails(self, a, depth=0):
        """The exception of a function that does nothing but raise it. A part of a method that the compiler moved out, such as a
        finally block that throws, ends in an error as well, but does the method's own work before."""
        e = self.error(a)
        if e is None or self.what(a) == 'null':
            return e
        code = self.reached(a)
        if self.names_error(code):
            return e
        inside, piece, plain = {c[0] for c in code}, False, True
        for at, size, op, args in code:
            to = args.split(', ')[-1].lstrip('#')
            to = int(to, 16) if to.startswith('0x') else None
            if op in ('call', 'bl', 'jmp', 'b') and to is not None and to not in inside:
                role = self.what(to)
                if self.p.at_code.get(to) or role not in (None, 'null', 'raise'):
                    return None
                if role is None and self.error(to) is None:
                    plain &= self.ends_here(to)                       # it does something else first
                elif role is None and depth < 4 and self.fails(to, depth + 1) is None:
                    return None
                piece |= role == 'null' or role is None and to in self.endings      # only methods call these
            elif op[0] == 'j' and op != 'jmp' or op[:2] in ('b.', 'cb', 'tb'):
                plain = False
            elif (m := re.match(r'(?:\w+ ptr )?\[(\w+)', args)) and m[1] not in ('rsp', 'rbp') and op not in ('cmp', 'test', 'push') or op[:2] == 'st' and '[sp' not in args and '[x29' not in args:
                plain = False
        return e if plain or not piece else None

    @functools.cached_property
    def endings(self):
        """Functions after which a method's code just stops: they do not come back."""
        out, all_calls = collections.Counter(), collections.Counter()
        for a in self.p.at_code:
            code = [c for c in self.code(a) if c[2] not in ('nop', 'int3', 'ud2', 'brk', 'udf')]
            all_calls.update(int(c[3].lstrip('#'), 16) for c in code if c[2] in ('call', 'bl') and c[3].lstrip('#').startswith('0x'))
            if code and code[-1][2] in ('call', 'bl') and code[-1][3].lstrip('#').startswith('0x'):
                out[int(code[-1][3].lstrip('#'), 16)] += 1
        for a in [a for a, n in out.items() if n < all_calls[a] / 100]:       # one odd method says nothing about a function used everywhere
            del out[a]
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
        """The name of a function of another library, when this is the way to it, or of one of the C library's that was linked in."""
        if a in self.maths:
            return self.maths[a]
        if self.reports(a):
            return self.reports(a)
        return self.linked.get(a) or self.imported(a)

    @functools.cached_property
    def linked(self):
        return cxx.find(self.p.l, self.dis, self.imported)

    def imported(self, a):
        c = next((c for c in self.dis(self.p.l.bytes(a, 24), a) if c[2] not in ('endbr64', 'bnd')), None) if self.p.l.inside(a) else None
        m = re.search(r'\[rip ([+-]) (0x[0-9a-f]+)\]', c[3]) if c and c[2].split(' ')[-1] == 'jmp' else None
        return self.p.l.imports.get(c[0] + c[1] + (1 if m[1] == '+' else -1) * int(m[2], 16)) if m else None

    @functools.cached_property
    def maths(self):
        """{address: C name} of the C library's calculations, seen in the methods that do nothing but call them."""
        out, m = {}, self.p.m
        names = {(v, n): k for k, (v, n) in MATH.items() if k[-1] != 'f'}
        names['Ceil', 1] = 'ceil'
        for cls in ('UnityEngine.Mathf', 'System.MathF', 'System.Math'):
            t = m.types[self.p.find[cls]] if cls in self.p.find else None
            for k in range(t.methodStart, t.methodStart + t.methodCount) if t else ():
                c = names.get((m.string(m.methods[k].name), m.methods[k].parameterCount))
                if c is None or k not in self.p.code_of:
                    continue
                code = self.code(self.p.code_of[k])
                here = {x[0] for x in code}
                to = {int(x[3], 16) for x in code if x[2] in ('call', 'jmp') and x[3].startswith('0x') and int(x[3], 16) not in here}
                to = {x for x in to if x not in self.p.at_code and self.role.get(x) is None and self.role.get(self.thunk(x)) is None}
                kinds = {self.p.type(m.params[m.methods[k].parameterStart + j].type).name for j in range(m.methods[k].parameterCount)}
                if len(to) == 1 and len(kinds) == 1:
                    single = kinds == {'float'} and not any(x[2] == 'cvtss2sd' for x in code)
                    out.setdefault(to.pop(), c + 'f' * single)
        return out

    @functools.lru_cache(None)
    def reports(self, a, deep=True):
        """The C name a calculation gives itself when it reports an error."""
        l = self.p.l
        if self.p.at_code.get(a) or not l.windows:
            return None
        code = self.code(a)
        for at, size, op, args in code:
            m = re.search(r'\[rip ([+-]) (0x[0-9a-f]+)\]', args) if op == 'lea' else None
            to = at + size + (1 if m[1] == '+' else -1) * int(m[2], 16) if m else None
            if to and l.inside(to, False) and to not in self.p.usages:
                name = bytes(l.bytes(to, 8)).split(b'\0')[0].decode('latin1')
                if name in MATH:
                    return name
        ways = {int(c[3], 16) for c in code if c[2] in ('call', 'jmp') and c[3].startswith('0x')} - {c[0] for c in code}
        return next((n for n in (self.reports(self.thunk(x), False) for x in ways) if n), None) if deep else None

    def ends_here(self, a):
        return (a in self.endings or self.gone(a)) and not self.p.at_code.get(a)

    @functools.lru_cache(None)
    def gone(self, a, depth=0):
        """True for a function of the runtime that never comes back: every way through it ends in an exception."""
        if depth > 4 or self.p.at_code.get(a) or not self.p.l.inside(a):
            return False
        try:
            code = {c[0]: c for c in self.dis(self.p.l.bytes(a, 0x400), a)}
        except KeyError:
            return False
        todo, seen, ended = [a], set(), False
        while todo:
            at = todo.pop()
            while at not in seen:
                c = code.get(at)
                if c is None or len(seen) > 250:
                    return False
                seen.add(at)
                op, to = c[2], c[3].split(', ')[-1].lstrip('#')
                to = int(to, 16) if to.startswith('0x') else None
                if op.split(' ')[-1] == 'ret':
                    return False
                if op in ('ud2', 'int3', 'brk', 'hlt'):
                    break
                if op in ('call', 'bl'):
                    if to is not None and (to in self.endings or self.name(to) in NO_WAY_BACK or self.gone(to, depth + 1)):
                        ended = True
                        break
                elif op in ('jmp', 'b', 'br'):
                    if to is None:
                        if self.name(a) not in NO_WAY_BACK:
                            return False
                        ended = True
                    elif to in code and to >= a:
                        todo.append(to)
                    elif to in self.endings or self.name(to) in NO_WAY_BACK or self.gone(to, depth + 1):
                        ended = True
                    else:
                        return False
                    break
                elif op[0] == 'j' or op[:2] in ('b.', 'cb', 'tb'):
                    todo.append(to)
                at += c[1]
        return ended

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

    def thrown_inside(self, a):
        """True for methods with try blocks, where the library says so."""
        u = getattr(self.p.l, 'handlers', None)
        return bool(u) and a in u

    def what(self, a):
        self.endings
        if a not in self.role and a in self.references[0] and not self.p.at_code.get(a) and self.copy_of(a):
            return None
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
        if self.fills(a, code):
            return 'fill'
        if self.rounds(a):
            return 'round'
        if self.copies(a, code):
            return 'copy'
        if self.unboxes(code, seen):
            return 'nullable'
        words = {code[x][2] for x in seen if x in code}
        if not inner and len(seen) < 24 and {'bts', 'shr', 'lock cmpxchg'} <= words and any(code[x][2] == 'lea' and '[rip' in code[x][3] for x in seen if x in code):
            return 'barrier'                                       # a bit in the garbage collector's own table for a place that was written to
        if len(seen) < 12 and first in (None, 'other', 'barrier') and any(w in ('lock cmpxchg', 'cmpxchg') for w in words):
            return 'exchange'
        if 'barrier' in inner:                                     # it writes something as well
            return None
        if not inner and len(seen) < 8 and any(w in ('mfence', 'dmb') or w.startswith('lock') for w in words):
            return 'init'                                          # a memory barrier: what volatile fields compile to
        if 'metadata' in inner and any(code[x][2] in ('mov', 'strb') and (code[x][3].startswith('byte ptr [rip') or code[x][2] == 'strb') for x in seen if x in code):
            return None                                            # it notes that it has run once: a method without a name, which begins with looking up what it refers to
        if inner and inner <= {'init', 'null'} and 'init' in inner or inner == {'null'} and len(seen) < 8:
            return 'init'                                          # sees to a class, or checks for null, and returns
        inner -= {'init', 'null', 'raise'}
        return inner.pop() if len(inner) == 1 else None


    def fills(self, a, code):
        """The C library's memset: one byte spread over eight, then written up to a length."""
        rows = [code[x] for x in sorted(code) if x < a + 0x40][:8]
        text = [f'{c[2]} {c[3]}' for c in rows]
        return self.p.l.arch == 'x64' and text[:2] == ['mov r11, rcx', 'movzx edx, dl'] and text[2].startswith('movabs r9, 0x101010101010101') and text[3] == 'imul r9, rdx' and text[4] == 'cmp r8, 0x10'

    def copies(self, a, code):
        """The C library's memcpy and memmove: a table of moves for up to 15 bytes comes first."""
        rows = [code[x] for x in sorted(code) if x < a + 0x20][:4]
        text = [f'{c[2]} {c[3]}' for c in rows]
        return self.p.l.arch == 'x64' and self.p.l.windows and len(text) == 4 and text[0] == 'mov rax, rcx' and text[1].startswith('lea r10, [rip - ') and text[2] == 'cmp r8, 0xf' and text[3].startswith('ja ')

    @functools.cached_property
    def size_at(self):
        """Where a class keeps the size of its instances: boxing takes the object's header off it."""
        if self.p.l.arch != 'x64':
            return None
        for a in [a for a, role in self.role.items() if role == 'box']:
            try:
                rows = [c for _, c in sorted((c[0], c) for c in self.dis(self.p.l.bytes(self.thunk(a), 0x140), self.thunk(a)))]
            except KeyError:
                continue
            for i, c in enumerate(rows):
                m = re.fullmatch(r'(\w+), dword ptr \[\w+ \+ (0x[0-9a-f]+)\]', c[3])
                if c[2] in ('mov', 'movsxd') and m and int(m[2], 16) >= 0xc0:
                    r = 'r' + m[1][1:] if m[1][0] == 'e' else m[1].rstrip('d')
                    if any(q[2] == 'lea' and re.search(rf'\[{r} - 0x10\]', q[3]) or q[2] in ('sub', 'add') and q[3] in (f'{r}, 0x10', f'{r}, -0x10', f'{m[1]}, 0x10', f'{m[1]}, -0x10') for q in rows[i + 1:i + 14]):
                        return int(m[2], 16)
        return None

    def per_thread(self, a):
        """True for a function that looks up a number in the class it is given and leaves the rest to another: how a class's data for this thread is found."""
        try:
            code = [f'{c[2]} {c[3]}' for c in self.dis(self.p.l.bytes(self.thunk(a), 16), self.thunk(a))[:2]]
        except KeyError:
            return False
        return len(code) == 2 and bool(re.fullmatch(r'mov (ecx, dword ptr \[rcx|edi, dword ptr \[rdi) \+ 0x[0-9a-f]+\]', code[0]) and re.fullmatch('jmp 0x[0-9a-f]+', code[1]))

    def unboxes(self, code, seen):
        """Unboxing to a nullable value: the value and a flag behind it, or nothing at all."""
        if self.p.l.arch != 'x64' or not self.p.l.windows or not 14 <= len(seen) <= 34 or self.size_at is None:
            return False
        text = [f'{code[x][2]} {code[x][3]}' for x in sorted(seen) if x in code]
        ends = [m for m in (re.fullmatch(r'mov byte ptr \[(\w+)\], ([01])', x) for x in text) if m]
        return (any(re.fullmatch(rf'mov(sxd)? \w+, dword ptr \[rdx \+ {self.size_at:#x}\]', x) for x in text) and len(ends) == 2 and ends[0][1] == ends[1][1] and {ends[0][2], ends[1][2]} == {'0', '1'}
                and 'test rcx, rcx' in text and any(re.fullmatch(r'lea rdx, \[rcx \+ 0x10\]', x) for x in text) and sum(x.startswith('call ') for x in text) == 2)

    def rounds(self, a):
        """Rounding to the nearest even number, as the runtime writes it out: the part behind the point is compared with a half, then floor or ceil."""
        try:
            code = [c for c in self.code(a) if c[2] not in ('nop', 'int3')] if self.p.l.arch == 'x64' and self.p.l.inside(a) else []
        except KeyError:
            return False
        if not 40 <= len(code) <= 60 or [c[2] for c in code].count('cvttsd2si') != 2 or sum(f'{c[2]} {c[3]}' == 'test al, 1' for c in code) != 2:
            return False
        values, calls = [], []
        for c in code:
            m = re.search(r'\[rip ([+-]) (0x[0-9a-f]+)\]', c[3])
            if m:
                n = 8 if 'qword' in c[3] else 4
                values.append((c[2], struct.unpack('<d' if n == 8 else '<f', self.p.l.bytes(c[0] + c[1] + (1 if m[1] == '+' else -1) * int(m[2], 16), n))[0]))
            elif c[2] in ('call', 'jmp') and c[3].startswith('0x') and not code[0][0] <= int(c[3], 16) <= code[-1][0]:
                calls.append(int(c[3], 16))
        return (values == [('ucomisd', .5), ('addss', 1.), ('addss', .5), ('ucomisd', -.5), ('subss', 1.), ('subss', .5)]
                and len(calls) == 4 and calls[0] == calls[2] and len(set(calls)) == 3 and not any(x in self.p.at_code for x in calls)
                and (self.name(calls[1]) or 'floorf') == 'floorf' and (self.name(calls[3]) or 'ceilf') == 'ceilf')


class Open(Unknown):
    """A helper without a name is called here: its code is to be read in place."""
    def __init__(self, reason, block, step, at, tail):
        super().__init__(reason)
        self.block, self.step, self.at, self.tail = block, step, at, tail


def room(v):
    """True for a register that holds nothing yet, and for a part of one: `push rax` only makes room on the stack."""
    v = real(v)
    while v.op in ('tr', 'lo', 'hi') or v.op == 'shr' and isc(real(v.a[1])):
        v = real(v.a[0])
    return v.op == 'undef'


class Slow(Unknown):
    """The search for an interface's method stands here with a call of its own behind it, and so does the runtime's function for the same: that one is enough."""


class Ways(Unknown):
    """What a block does depends on the way it was reached: the code from one place on is needed once for each."""
    def __init__(self, reason, block, groups, last):
        super().__init__(reason)
        self.block, self.groups, self.last = block, groups, last


class Lifter:
    """Shared by all processors; a subclass knows registers and instructions."""
    def __init__(self, program, shapes, runtime):
        self.p, self.m, self.s, self.r, self.conv = program, program.m, shapes, runtime, shapes.convention()
        self.at = runtime.at
        self.never_none = set()

    # ---- one method ----------------------------------------------------------------------------
    def lift(self, k, variant=0, plain=False, opening=False):
        self.k, d = k, self.m.methods[k]
        self.opening, self.opaque, self.shut, self.nested = opening, set(), set(), {}
        self.raw, self.rounded = getattr(self, 'raw', False), False
        self.d, self.k = d, k
        t = self.m.types[d.declaring]
        cls, own = self.p.unbound(t.container), self.p.unbound(d.container)
        self.start, self.twins, self.solid = self.stead or self.p.code_of.get(k), {}, ()
        if self.start is None:
            rows = self.p.shared.get(k)
            if not rows:
                raise Unknown('no code')
            self.start, *given = rows[variant]
            cls, own = (tuple(v if g == prim('object') else Type('var', v.name, v.index, of=g) for v, g in zip(vs, gs)) for vs, gs in zip((cls, own), given))
            self.solid = {self.s.regular(v.of) for v in (*cls, *own) if v.of is not None}
            if self.solid:
                self.pair(k, cls, own, 0)
        me = Type('inst' if cls else 'def', self.p.full[t.i], t.i, cls, value=bool(t.bits & 1))
        self.me = me
        self.about = E('usage', ('method', (k, (k, cls, own))), 64) if cls or own else None
        self.static = bool(d.flags & 0x10)
        self.types = ([] if self.static else [me.ref() if me.value else me]) + [self.s.put(self.p.type(self.m.params[d.parameterStart + j].type), cls, own) for j in range(d.parameterCount)]
        self.back = self.s.put(self.p.type(d.returns), cls, own)
        return self.counted(plain)

    slots = None
    insn = None
    stead = None                      # code to read as if it were the method's own
    doubled = False                     # that was done
    torn = False                     # a value was called that may be a variable or a copy of it
    pieces = False                   # structs in fields without a name are read number by number
    slow = False                      # interface methods are found by the runtime's function alone
    one_door = True                     # copy the start of loops that are entered at more than one place
    insist = False                    # take ways apart even where learning more might have been enough

    def counted(self, plain):
        kept, mc.Numbered.last = mc.Numbered.last, 0             # a method recovered in the middle of another leaves its numbers alone
        try:
            return self.work(plain)
        finally:
            mc.Numbered.last = kept

    def filled(self, start, kinds, k):
        """The code at `start`, which belongs to no method: it calls the constructors of the attributes in a list. kinds: their types; k: a method of the same assembly."""
        d = self.m.methods[k]
        self.k, self.d, self.start, self.twins, self.solid, self.about, self.static = k, d, start, {}, (), None, True
        self.opening, self.opaque, self.shut, self.nested, self.raw, self.rounded = False, set(), set(), {}, False, False
        self.me = Type('def', self.p.full[d.declaring], d.declaring)
        self.slots = [E('param', 1 + i, 64, False, t) for i, t in enumerate(kinds)]
        self.types, self.back = [prim('System.IntPtr')], prim('void')
        return self.counted(False)

    def slot(self, addr, n):
        """One of those attributes: the list starts with how many there are, then says where they are."""
        terms, off = self.split(addr)
        if len(terms) != 1 or terms[0][1] != 1 or n != self.p.w:
            return None
        x = terms[0][0]
        if x.op == 'param' and x.a == 0 and off == self.p.w:
            return E('slots', (), 64)
        i, odd = divmod(off, self.p.w)
        return self.slots[i] if x.op == 'slots' and not odd and 0 <= i < len(self.slots) else None

    def text_at(self, a):
        """Text of the library itself, as C keeps it."""
        l, out = self.p.l, bytearray()
        if l.writable(a) or not l.inside(a):
            return None
        while len(out) < 1 << 16:
            c = l.bytes(a + len(out), 1)
            if c == b'\0':
                try:
                    return out.decode()
                except UnicodeDecodeError:
                    return None
            out += c
        return None

    def work(self, plain):
        self.homes, self.homeless, self.vacated = {}, {None} if plain else set(), {}
        self.graph()
        self.hints, self.banned, self.moved, self.wanted = {}, set(), set(), set()
        self.revised, self.counters = set(), set()
        self.late = time.process_time() + 60 + sum(len(b.code) for b in self.blocks) / 100
        again = copies = opened = pairs = 0
        most = max(24, len(self.blocks) // 12)
        while again < 16:
            again += 1
            self.changed, stopped, left = False, None, len(self.homeless)
            try:
                self.run()
                if self.incomplete:
                    raise Unknown('part of a type parameter argument')
            except TooLong:
                raise
            except Ways as e:
                if copies >= most or not self.separate(e.block, e.groups, e.last):
                    raise Unknown(str(e))
                copies, again = copies + 1, 0
                self.homes, self.homeless, self.vacated = {}, {None} if plain else set(), {}
                self.hints, self.banned, self.moved, self.made = {}, set(), set(), {}
                continue
            except Slow:
                self.slow, again = True, 0
                self.homes, self.homeless, self.vacated = {}, {None} if plain else set(), {}
                self.hints, self.banned, self.moved, self.made = {}, set(), set(), {}
                continue
            except Open as e:
                opened += 1
                if opened <= 40 and self.open_up(e.block, e.step, e.at, e.tail):
                    again = 0
                    self.homes, self.homeless, self.vacated = {}, {None} if plain else set(), {}
                    self.hints, self.banned, self.moved, self.made = {}, set(), set(), {}
                else:
                    self.shut.add(e.at)
                    again -= 1
                continue
            except Unknown as e:                                    # a value from a loop may still be without a type: what was seen so far helps the next pass
                stopped = e
                if isinstance(e, mc.Halves) and self.one_double(e.pair) and pairs < 60:
                    pairs, again = pairs + 1, again - 1                       # a step ahead that comes once for each place, not a guess that may go back
                self.finished = True
                for b in self.blocks:
                    for v, phi in list(b.waiting.items()):
                        try:
                            self.fill(b, v, phi)
                        except Unknown:
                            pass
                    b.waiting = {}
            self.learn()
            self.not_read_back()
            self.left_behind()
            if len(self.homeless) > left:
                again -= 1                      # a place given up as a variable is learned once, however many there are
            if not self.changed:
                if stopped:
                    e = getattr(stopped, 'ways', None)                  # nothing more to learn: now the ways are worth taking apart
                    if not e or not self.insist or copies >= most or not self.separate(e.block, e.groups, e.last):
                        raise stopped
                    copies, again = copies + 1, 0
                    self.homes, self.homeless, self.vacated = {}, {None} if plain else set(), {}
                    self.hints, self.banned, self.moved, self.made = {}, set(), set(), {}
                    continue
                break
        else:
            raise Unknown('types of a loop did not settle')
        self.settle()
        self.nothing_lost()
        self.still_ends()
        self.placed = True                                              # what is read where is decided now
        return self

    def still_ends(self):
        """A loop the machine code can leave has to be one the result can leave: where a condition was taken for
        settled although memory changes it, the loop would go on for ever."""
        def leaving(follow):
            back, todo = collections.defaultdict(list), []
            for b in self.blocks:
                if b.index in self.reached:
                    ways = follow(b)
                    if not ways:
                        todo.append(b)
                    for q in ways:
                        back[q].append(b)
            seen = set(todo)
            while todo:
                for q in back[todo.pop()]:
                    if q not in seen:
                        seen.add(q)
                        todo.append(q)
            return seen
        if leaving(lambda b: b.next) - leaving(self.targets):
            raise Unknown('a loop that would never end')

    def passes_on(self, to):
        """True for a function that raises what it is handed: `throw`, or what sends an exception on."""
        role = self.r.what(to)
        return role == 'raise' or role is None and self.r.ends_here(to) and self.r.error(to) is None and not self.r.thrower(to) and not self.candidates(to)

    def left_behind(self):
        """A place that a second variable takes over is written piece by piece, and what came before the piece that
        gave it away went to the first variable. Where that is read later and nobody seems to have set it, the two are not told apart."""
        def unset(v, seen):
            v = real(v)
            if id(v) in seen:
                return False
            seen.add(id(v))
            if v.op == 'phi':
                return any(unset(x, seen) for _, x in v.a['args'])
            return v.op == 'undef' or v.op in ('cat', 'zx', 'tr', 'lo', 'hi') and any(unset(x, seen) for x in v.a if isinstance(x, E))
        for o, v in self.doubts:
            if o not in self.homeless and unset(v, set()):
                self.homeless.add(o)
                self.homes.pop(o, None)
                self.changed = True

    def not_read_back(self):
        """A variable passed by reference is read back after the call, which does not happen when the call raises.
        Where what follows a handler reads it, the place has to be a variable all along."""
        for t, off, size in self.lent:
            if off not in self.wanted and self.looked_at(t.hand, off, size):
                self.wanted.add(off)
                self.changed = True

    def looked_at(self, b, off, size):
        """True if some way from b reads these bytes of the stack before it writes all of them anew."""
        seen, todo = set(), [b]
        while todo:
            b = todo.pop()
            if b in seen:
                continue
            seen.add(b)
            for write, o, n in self.seen.get(b, ()):
                if write and o <= off and off + size <= o + n:
                    break
                if not write and o < off + size and off < o + n:
                    return True
            else:
                todo += self.targets(b) if b.term else ()
        return False

    def nothing_lost(self):
        """Every call of the machine code that passes an exception on is still a way out of the result, unless it is
        part of a check that the instructions of IL make themselves. A way that was lost would end as if nothing had happened."""
        bad = next((q for b in self.blocks if b.index in self.reached for q in getattr(b, 'stmts', ()) if q.op in ('cleared', 'pstore')), None)
        if bad is not None:
            raise Unknown('a write to part of a field' if bad.op == 'cleared' else 'a partial write to a type parameter')
        shown = {c[0] for b in self.blocks if b.index in self.reached and b.term[0] in ('throw', 'rethrow', 'fail') for c in b.code}
        own = {b.at for b in self.blocks}                             # a jump to one of these is no call of a function
        for b in self.blocks:
            for pc, size, op, args in b.code:
                to = args.lstrip('#')
                if pc not in shown and op in ('call', 'bl', 'jmp', 'b') and to.startswith('0x') and int(to, 16) not in own and self.passes_on(int(to, 16)) and not self.only_throws(b) and not self.none_waits(b):
                    raise Unknown('a way that passes an exception on is lost')

    def raises_itself(self, c):
        """True for a `throw` or a passing on: a way out of its own, which the handlers around it have to get."""
        return c[2] in ('call', 'jmp') and c[3].startswith('0x') and self.passes_on(int(c[3], 16))

    def none_waits(self, b):
        """True for passing on what a finally block was told to, in a method that has no try block: the C++ compiler
        saw that the block in front of it cannot raise and took it out, but not the question behind the finally block."""
        second = {'rdx': 'edx, edx', 'rsi': 'esi, esi'}.get(self.conv.ints[1])          # `throw` says here where it is, passing on says nothing
        return not self.trys and any(c[2] == 'xor' and c[3] == second for c in b.code)

    def put_aside(self, x):
        """Give an exception that waited for a finally block its type again: caught on one way, nothing on the other."""
        x = real(x)
        if x.t is None and x.op == 'phi' and isinstance(x.a, dict):
            rows = [real(v) for _, v in x.a['args']]
            if any(v.op == 'caught' for v in rows) and all(v.op == 'caught' or isc(v, 0) or v is x for v in rows):
                x.t = Type('def', 'System.Exception', self.p.find['System.Exception'])
        return x

    def pair(self, k, cls, own, depth):
        """Remember what generic code refers to by its type parameters: code made for one set of types only shows the result."""
        d = self.m.methods[k]
        image, real_ones = self.m.image_of[d.declaring], [tuple(self.solid_of(v) for v in vs) for vs in (cls, own)]
        rows = self.p.contexts.get(self.m.string(image.name), ({}, 0))[0]
        for token in (d.token, self.m.types[d.declaring].token):
            for i in range(rows.get(token, (0, 0))[1]):
                open_one = self.p.context(image, token, i, cls, own, self.s.put)
                plain = self.p.context(image, token, i, *real_ones, self.s.put)
                if open_one is None or not self.mentions_solid(plain):
                    continue
                key = self.key_of(plain)
                if key in self.twins:
                    if self.twins[key] is not None and self.key_of(self.twins[key]) != self.key_of(open_one):
                        self.twins[key] = None                               # two things that look the same here
                    continue
                self.twins[key] = open_one
                if open_one[0] == 'method' and depth < 4:                    # what the compiler may have put in its place
                    q, c, o = open_one[1][1]
                    self.pair(q, c, o, depth + 1)

    def solid_of(self, t):
        """The type with what stands for its type parameters in this code."""
        if t.kind == 'var':
            r = t.of if t.of is not None else prim('object')
            return r.ref() if t.byref else r
        if t.kind == 'inst':
            return Type('inst', t.name, t.index, tuple(self.solid_of(a) for a in t.args), byref=t.byref, value=t.value)
        if t.kind in ('array', 'ptr'):
            return Type(t.kind, of=self.solid_of(t.of), rank=t.rank, byref=t.byref, value=t.value)
        return t

    def key_of(self, u):
        kind, v = u
        if kind != 'method':
            return 'type', self.s.regular(v)
        k, spec = v
        _, cls, own = self.p.spec(spec) if spec is not None else (k, (), ())
        return 'method', k, tuple(map(self.s.regular, cls)), tuple(map(self.s.regular, own))

    def mentions_solid(self, u):
        def within(t):
            return self.s.regular(t) in self.solid or any(map(within, t.args)) or t.kind in ('array', 'ptr') and within(t.of)
        kind, v = u
        if kind == 'field':
            return within(v[0])
        if kind in ('class', 'type'):
            return within(v)
        if kind != 'method' or v[1] is None:
            return False
        _, cls, own = self.p.spec(v[1])
        return any(map(within, (*cls, *own)))

    def widen(self, u):
        """A reference in code made for one set of types, in terms of the type parameters."""
        if not self.solid or u is None or not self.mentions_solid(u):
            return u
        if u[0] == 'field':
            return 'field', (self.widen(('class', u[1][0]))[1], u[1][1])
        key = self.key_of(u)
        got = self.twins.get(key)
        if got is None and key not in self.twins and u[0] == 'method':       # code made for any object: which class it is here is known if this method can only mean one
            alike = lambda xs, ys: len(xs) == len(ys) and all(x == y or x == prim('object') and self.s.reference(y) for x, y in zip(xs, ys))
            rows = [(q, v) for q, v in self.twins.items() if q[:2] == key[:2] and alike(key[2], q[2]) and alike(key[3], q[3])]
            got = rows[0][1] if len(rows) == 1 else None
        if got is None:
            raise Unknown('a type that may or may not be the type parameter')
        return u[0], got[1]

    def run(self):
        self.incomplete = False
        self.seq, self.vars, self.unboxed, self.news, self.phis = 0, [], {}, [], []
        self.same_code, self.based = 0, False
        self.finished, self.promises, self.refs = False, [], {}
        self.kept, self.stores, self.placed = [], [], False
        self.reckoned, self.quiet_loops = set(), [b for b in self.blocks if b.index in self.quiet]
        self.lent, self.seen, self.doubts = [], {}, []                                   # places passed by reference in try blocks; places read
        for b in self.blocks:
            b.reset()
        first = self.blocks[0]
        self.b = first
        self.enter(first)
        self.housed = {}
        for off, t in sorted(self.homes.items()):
            self.vars.append(t)
            n = len(self.vars) - 1
            if off >= 0:                                              # it came in on the stack
                if self.var_struct(t):
                    try:
                        v = self.struct_at(E('sp', off), t)
                    except Unknown:
                        v = None
                    if v is not None:
                        self.emit(E('store', ('local', n, t, (), v), 0, False, t))
                else:
                    rows = [(path, self.read_leaf(self.stack_load, off + o, size, x), x) for o, size, path, x in self.s.leaves(t)]
                    if not any(v.op == 'undef' or v.op == 'cat' and any(real(q).op == 'undef' for q in v.a) for _, v, _ in rows):
                        v = self.build(t, [(path, v) for path, v, _ in rows])
                        for path, w, x in [((), v, t)] if v.op != 'make' else rows:
                            self.emit(E('store', ('local', n, t, path, w), 0, False, x))
            self.housed[off] = t, n
        reached = {first.index}
        for b in self.blocks:
            if b.index not in reached:
                continue
            self.b = b
            self.flags = None
            b.term = None
            if b.kind:
                self.special(b)
            if time.process_time() > self.late:
                raise TooLong('a method that takes too long to work out')
            for i, insn in enumerate(b.code):
                self.insn, self.step_no = insn, i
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
        for t, v in self.kept:
            if (id(t), v) not in self.moved and any(b in t.body and off < v[1] + 4 and v[1] < off + n for b, off, n, _ in self.stores):
                self.moved.add((id(t), v))
                self.changed = True
                self.settle_down(v[1])
        one = None
        for b, v, value in self.promises:
            for q in b.preds:
                if q.done and b.index in q.live and q in b.loop and not self.equal(x := real(self.get(v, q)), value):
                    if x.op == 'phi':                                        # a loop inside this one that leaves it alone shows only now
                        one = self.settled() if one is None else one
                        if one.get(id(x)) is not None and self.equal(one[id(x)], value):
                            continue
                    self.banned.add((b.index, v, 'through'))
                    self.hints.get((b.index, v), {}).pop('through', None)
                    self.changed = True
                    break

    def goes_round(self, terms):
        """A loop's number that an address on the stack depends on can only be one that is the same each time around: from the next pass on it is taken for that, and checked in the end."""
        todo, seen = [real(x) for x, _ in terms], set()
        while todo:
            x = todo.pop()
            if id(x) in seen:
                continue
            seen.add(id(x))
            if x.op == 'phi':
                b, v = x.block, x.a['at'][1]
                if x.a['kind'] in ('whole', 'narrow') and b.loop is not None and b.waiting.get(v) is x and (b.index, v, 'through') not in self.banned:
                    hint = self.hints.setdefault((b.index, v), {})
                    if not hint.get('through'):
                        hint['through'] = self.changed = self.rounded = True
            elif x.op in ('zx', 'sx', 'tr', 'lo'):
                todo.append(real(x.a[0]))
            elif x.op in ('add', 'sub', 'shl', 'mul', 'ins', 'and', 'or'):
                todo += [real(x.a[0]), real(x.a[1])]

    def by_ways(self, terms, reason, codes=False):
        """Give up on a number that depends on the way to an earlier block, so that the code from there on is taken once for each way."""
        for x, _ in terms:
            todo, seen = [real(x)], set()
            while todo:
                x = todo.pop()
                if id(x) in seen:
                    continue
                seen.add(id(x))
                if x.op == 'phi':
                    if x.a['kind'] not in ('whole', 'narrow', 'pair') or x.block.waiting.get(x.a['at'][1]) is x or x.a['at'][1] in x.block.waiting:
                        continue
                    groups = {}
                    for q, v in x.a['args']:
                        v = real(v)
                        groups.setdefault(v.a if isc(v) else id(v) if codes else None, []).append(q)
                    if len(groups) > 1:
                        raise Ways(reason, x.block, list(groups.values()), self.b)
                    todo += [real(v) for _, v in x.a['args']]
                elif x.op in ('zx', 'sx', 'tr', 'lo') or x.op in ('kfield', 'code') and codes:
                    todo.append(real(x.a[0]))
                    if x.op == 'kfield':                                   # the place in the table depends on the way
                        todo += [real(v) for v, _ in x.a[2] or ()] if len(x.a) > 2 else []
                elif x.op in ('add', 'sub', 'shl', 'mul', 'ins', 'and', 'or'):
                    todo += [real(x.a[0]), real(x.a[1])]

    def separate(self, first, groups, last):
        """Copy the blocks from one block to another, a copy for each group of ways that lead to the first."""
        def reach(b, follow):
            seen, todo = set(), [b]
            while todo:
                for n in follow(todo.pop()):
                    if n is not first and n not in seen:
                        seen.add(n)
                        todo.append(n)
            return seen
        area = reach(first, lambda b: b.next) & (reach(last, lambda b: b.preds) | {last}) | {first}
        inner, more = [], True
        while more:                                                        # try blocks are copied as a whole
            more = False
            for t in self.trys:
                if t.begin in area and t not in inner:
                    inner.append(t)
                    area |= t.body | {t.hand}
                    more = True
        if any(first in t.body or first is t.hand for t in inner) or len(self.blocks) + len(area) * (len(groups) - 1) > 5000:
            return False
        groups = [[self.blocks[q] if isinstance(q, int) else q for q in g] for g in groups]
        maps = [{b: b for b in area}]
        for _ in groups[1:]:
            new = {b: mc.Block(b.at) for b in area}
            trys = {}
            for t in inner:
                trys[id(t)] = u = copy.copy(t)
                self.trys.insert(self.trys.index(t) + 1, u)
                u.begin, u.hand, u.first, u.body = new[t.begin], new[t.hand], new[t.first], {new[b] for b in t.body}
            for t in inner:
                u = trys[id(t)]
                u.up = trys.get(id(t.up), t.up)
            for b, n in new.items():
                n.code, n.end, n.index = b.code, b.end, b.index
                n.kind = b.kind and (b.kind[0], trys.get(id(b.kind[1]), b.kind[1]))
                n.part = b.part and trys.get(id(b.part), b.part)
            for t in self.trys:
                if t not in inner and id(t) not in {id(u) for u in trys.values()}:
                    t.body |= {new[b] for b in area if b in t.body}
            maps.append(new)
        entry = {q: m[first] for g, m in zip(groups, maps) for q in g}
        old = {b: list(b.next) for b in {*area, *entry}}
        for b in entry:
            if b not in area:
                b.next = [entry[b] if n is first else n for n in old[b]]
        for m in maps:
            for b in area:
                m[b].next = [entry.get(b, m[first]) if n is first else m.get(n, n) for n in old[b]]
        self.throws, self.quiet, self.slot_cache = {}, set(), {}
        self.arrange(self.blocks[0])
        return True

    def targets(self, b):
        t = b.term
        return {'jump': lambda: [t[1]], 'if': lambda: [t[2], t[3]], 'try': lambda: [t[1], t[2]], 'landing': lambda: t[1], 'switch': lambda: [*t[2], t[3]]}.get(t[0], lambda: [])()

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
            if self.slow and (o in ('uge', 'ult') or isc(y, 0) and o in ('eq', 'ne')):              # as if the object's class had no interfaces
                n = y if o in ('uge', 'ult') else x
                while n.op in ('zx', 'tr'):
                    n = real(n.a[0])
                if n.op == 'kfield' and n.a[1] == self.at['count'] and not any(n.a[2:]) and real(n.a[0]).op == 'objklass':
                    return const(int(o in ('uge', 'eq')), 1)
            if isc(y, 0) and o in ('eq', 'ne') and (x.op in ('rgctx', 'klass', 'usage', 'caught') and x.a is not None or x.op == 'call' and x.a[0] in self.never_none):
                return const(int(o == 'ne'), 1)
            if y.op == 'klass' and o in ('eq', 'ne'):
                if x.op == 'ancestor' and x.a[0].op == 'objklass':
                    got = x.a[0].a[0]
                elif x.op == 'objklass' and self.closed(y.t):
                    got = x.a[0]
            elif x.op == y.op == 'kfield' and not any(x.a[2:]) and not any(y.a[2:]) and real(x.a[0]).op == 'objklass' and real(y.a[0]).op == 'klass' and x.a[1] == y.a[1]:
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
        return [(c.a[0], c.t) if isinstance(c, E) else c for c in self.known(b) if not isinstance(c, E) or c.op == 'is']

    def nil(self, x, b=None, to=None):
        """True for a value that was compared with zero on the way here (or at the end of a block, on the way to another)."""
        rows = self.known(b)
        if to is not None and b.term[0] == 'if' and b.term[2] is not b.term[3]:
            rows = [*rows, real(b.term[1]) if b.term[2] is to else negate(real(b.term[1]))]
        return any(isinstance(c, E) and c.op == 'cmp' and c.a[0] == 'eq' and isc(real(c.a[2]), 0) and self.equal(c.a[1], x) for c in rows)

    def known(self, b=None):
        """Conditions that hold in a block, and (object, type) of what was checked."""
        b, out = b or self.b, []
        out += b.sure
        seen = {b.index}
        while True:
            live = [x for x in b.preds if self.known_reached(b, x)]
            q = live[0] if len(live) == 1 and live[0].done else b.up         # the only way here says more than what all ways once had in common
            if q is None or q.index in seen:
                break
            seen.add(q.index)
            out += [s for s in q.sure]
            if q.done and q.term[0] == 'if' and q.term[2] is not q.term[3] and live == [q]:
                c, todo = real(q.term[1]), []
                todo = [c if q.term[2] is b else negate(c)]
                while todo:
                    c = real(todo.pop())
                    if c.op == 'and' and c.w == 1:
                        todo += c.a
                    else:
                        out.append(c)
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

    def flagged(self, c, x):
        """The class that x is of when c holds, where c asks for a flag that is only set on ways on which x was found to be one."""
        c = real(c)
        if c.op != 'cmp' or c.a[0] != 'ne' or not isc(real(c.a[2]), 0):
            return None
        flag = tested = real(c.a[1])
        while flag.op in ('zx', 'sx', 'tr', 'lo'):
            flag = real(flag.a[0])
        if flag.op != 'phi' or not flag.a['args'] or flag.a['at'][1] in flag.block.waiting:
            return None
        found = None
        for q, v in flag.a['args']:
            v = real(tr(as_int(real(v)), tested.w))                          # only the part of the register that is asked for
            if not isc(v):
                return None
            if v.a:
                here = {t for o, t in self.facts(q) if not t.value and self.equal(o, x)}
                found = here if found is None else found & here
        t = found.pop() if found and len(found) == 1 else None
        interface = x.t.kind in ('def', 'inst') and self.m.types[x.t.index].flags & 0x20
        return t if t is not None and (x.t == prim('object') or interface or self.s.derives(t, x.t)) else None

    def narrowed(self, x):
        """What a check made of an object, when its class says more than x's does: registers filled before the check still hold x."""
        b = self.b
        while True:
            for o, e in b.casts:
                t = x.t
                if self.equal(x, o) and e.t != t and (t == prim('object') or self.s.derives(e.t, t) or t.kind in ('def', 'inst') and self.m.types[t.index].flags & 0x20):
                    return e
            if b.up is None or b.up is b:
                return x
            b = b.up

    def proven_type(self, e, base, b=None, depth=0):
        """The sharpest class deriving from base proven for e on every live way to b."""
        e = real(e)
        if depth > 6:
            return None
        if e.t is not None and not e.t.value and self.s.derives(e.t, base):
            return e.t
        b = b or self.b
        def best(v, facts):
            found = None
            for o, k in facts:
                if self.equal(o, v) and not k.value and self.s.derives(k, base):
                    if found is None or self.s.derives(k, found):
                        found = k
            return found
        def edge_facts(q, dst):
            out = list(self.facts(q))
            if q.done and q.term[0] == 'if' and q.term[2] is not q.term[3]:
                todo = [real(q.term[1]) if q.term[2] is dst else negate(real(q.term[1]))]
                while todo:
                    c = real(todo.pop())
                    if c.op == 'and' and c.w == 1:
                        todo += c.a
                    elif c.op == 'is':
                        out.append((c.a[0], c.t))
            return out
        if e.op == 'phi' and isinstance(e.a, dict) and e.a.get('args'):
            arms = [(q, real(v)) for q, v in e.a['args'] if q.index in self.known_reached(e.block, q)]
            if not arms or not all(q.done for q, _ in arms):
                return None
            ts = [best(v, edge_facts(q, e.block)) or self.proven_type(v, base, q, depth + 1) for q, v in arms]
            if not all(x is not None for x in ts):
                return None
            t = functools.reduce(self.s.common, ts)
            return t if self.s.derives(t, base) else None
        if e.t is None or not self.s.reference(e.t):
            return None
        t = best(e, self.facts(b))
        if t is not None:
            return t
        preds = [q for q in b.preds if q.index in self.known_reached(b, q)]
        if preds and all(q.done for q in preds):
            ts = [best(e, edge_facts(q, b)) for q in preds]
            if all(x is not None for x in ts):
                t = functools.reduce(self.s.common, ts)
                if self.s.derives(t, base):
                    return t
        return None

    def failure(self, b):
        """The error a block raises, by name."""
        for _ in range(8):
            if b.end[0] != 'jump':
                break
            b = b.next[0]
        call = next((c for c in reversed(b.code) if c[2] in ('call', 'bl', 'jmp', 'b')), None)
        a = call[3].lstrip('#') if call else ''
        return self.r.fails(int(a, 16)) if a.startswith('0x') else None

    def raised_by(self, b):
        """The try blocks around the call with which a block raises its error."""
        if not getattr(self, 'trys', None):
            return ()
        for _ in range(8):
            if b.end[0] != 'jump':
                break
            b = b.next[0]
        call = next((c for c in reversed(b.code) if c[2] in ('call', 'bl', 'jmp', 'b')), None)
        return (call and self.guard.chain(call[0])) or ()

    def passed(self, b, c, way):
        """A check that throws when it fails: from here on what it checked is certain."""
        c, error = real(c), self.failure(way)
        soft = error == NULL
        b.within = tuple(t.at_check(b, way) for t in self.raised_by(way))
        if c.op == 'cmp' and c.a[0] == 'ne' and error == CAST:                   # `as` that must not fail
            e, o = real(c.a[1]), None
            if e.op == 'as' and isc(real(c.a[2]), 0) and len(e.a) == 1 and self.s.reference(e.t):
                e.op, o = 'cast', real(e.a[0])
                b.casts.append((o, e))
                for v, x in list(b.defs.items()):
                    if real(x) is o:
                        b.defs[v] = e
        if c.op != 'is' and error in (NULL, RANGE):
            b.check = c, error
        if c.op == 'is':
            o, t = real(c.a[0]), c.t
            if t.value:
                b.sure.append((o, t))
                if error == CAST:
                    b.check = c, error
                return
            e = self.emit(E('as' if soft else 'cast', (o,), 64, False, t))         # `x as T` without a check of its own: null, and the use of it fails
            b.casts.append((o, e))
            for v, x in list(b.defs.items()):
                if real(x) is o or self.equal(x, o):
                    b.defs[v] = e
            if soft:
                b.check = E('cmp', ('ne', e, const(0)), 1), NULL

    def prune(self, b):
        t = b.term
        if t[0] == 'if':
            c = self.meaning(t[1])
            t = b.term = ('if', c, *t[2:])
            if self.rounded and c.op == 'cmp' and isc(real(c.a[2])):          # which way a try block was left, noted as a number: the code behind it is needed once for each
                x = real(c.a[1])
                while x.op in ('zx', 'sx', 'tr', 'lo'):
                    x = real(x.a[0])
                if x.op == 'phi' and x.a['at'][1] not in x.block.waiting and all(isc(real(v)) for _, v in x.a['args']):
                    self.by_ways([(x, 1)], 'a try block that is left in several ways')
            if c.op == 'cmp' and c.a[0] in NUMBERS:                     # a register that was just found to be zero often serves as the zero of the next comparison
                x, y = real(c.a[1]), real(c.a[2])
                for v, w in ((x, y), (y, x)):
                    of = v
                    while of.op in ('tr', 'zx', 'sx', 'lo'):
                        of = real(of.a[0])
                    if isc(w) and not isc(of) and self.nil(of, b):
                        c = compare(c.a[0], *((const(0, v.w), w) if v is x else (w, const(0, v.w))))
                        break
            if isc(c):
                b.term = ('jump', t[2] if c.a else t[3])
            elif self.only_throws(t[2]):                          # null, range and cast checks: the managed instruction makes them itself
                self.passed(b, negate(c), t[2])
                b.term = ('jump', t[3])
            elif self.only_throws(t[3]):
                self.passed(b, c, t[3])
                b.term = ('jump', t[2])
            elif t[2] is t[3]:
                b.term = ('jump', t[2])

    def only_throws(self, b):
        """True for a block that does nothing but raise one of the runtime's own errors."""
        if b.index not in self.throws:
            self.throws[b.index] = False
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
        if b.kind and b.kind[0] == 'hand':
            e = b.defs[v] = self.thrown(b.kind[1], v)
            return e
        ready = [q for q in preds if q.done]
        if b.loop is not None and self.untouched(b, v) and (self.single_entry(b) or (b.index, v, 'through') not in self.banned):
            ready = [q for q in ready if q not in b.loop]
            if not self.single_entry(b):
                self.promises.append((b, v, None))
        elif b.loop is not None and self.hints.get((b.index, v), {}).get('through'):
            ready = [q for q in ready if q not in b.loop]
            self.promises.append((b, v, None))
        elif b.loop is not None and self.single_entry(b) and self.hints.get((b.index, v), {}).get('stride'):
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

    def single_entry(self, b):
        """True when no live edge from outside b.loop enters a loop block other than b."""
        return not any(p not in b.loop and (p.done and q.index in p.live or not p.done and p.index >= b.index)
                       for q in b.loop if q is not b for p in q.preds)

    def arrived(self, b, v, ready):
        if len(ready) == 1:
            e = b.defs[v] = self.decided(self.get(v, ready[0]), ready[0], b)
            return e
        if not ready:
            raise NoWay('code without a way in')
        self.phi(b, v)
        self.fill(b, v, None, ready)
        return real(b.defs[v])

    def decided(self, e, q, b):
        """A choice between two values where the way from q to b already tells which one."""
        t = q.term if q.done else None
        if e.op != 'select' or not t or t[0] != 'if' or t[2] is t[3] or b not in t[2:4]:
            return e
        c, x = real(t[1]), real(e.a[0])
        for d, hit in ((c, b is t[2]), (real(negate(c)), b is not t[2])):
            if self.equal(d, x):
                return real(e.a[1] if hit else e.a[2])
        return e

    def known_reached(self, b, q):
        if not q.done and (self.finished or q.index < self.b.index):              # passed over: nothing leads there
            return ()
        return () if q.done and b.index not in q.live else (q.index,)

    def one_double(self, pair):
        """Two merged halves turned out to be a double: from the next pass on they merge as one."""
        todo, seen, new = [pair], set(), False
        while todo:
            for x in map(real, todo.pop().a):
                if x.op != 'phi' or x.w != 32 or id(x) in seen or not isinstance(x.a, dict) or x.a['kind'] != 'whole':
                    continue
                seen.add(id(x))
                at = x.a['at']
                if not isinstance(at[1], tuple) and '.' not in at[1] or isinstance(at[1], tuple) and at[1][0] != 's':
                    continue
                if (*at, 'pair') in self.banned:                            # ruled out early on, for this half alone: the other one settles it, once
                    other = self.partner(at[1])[0]
                    if at in self.revised or (at[0], other, 'pair') in self.banned or not self.hints.get((at[0], other), {}).get('pair'):
                        continue
                    self.revised.add(at)
                    self.banned.discard((*at, 'pair'))
                for half in (at[1], self.partner(at[1])[0]):               # the other half may be the same number whichever way the code came
                    hint = self.hints.setdefault((at[0], half), {})
                    if not hint.get('pair') or not hint.get('f'):
                        hint.update(pair=True, f=True)
                        self.changed = new = True
                todo += [E('cat', (v, v), 64) for _, v in x.a['args']]
        return new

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
            e = E('phi', {'at': (b.index, v), 'of': (v,), 'kind': 'scaled', 'size': hint['scaled'], 'rest': hint.get('rest', 0), 'args': []}, 32, False, INT)
            b.defs[v] = E('mul', (E('sx', (e,), 64), const(hint['scaled'])), 64)
            if hint.get('rest'):
                b.defs[v] = E('add', (b.defs[v], const(hint['rest'])), 64)
        elif hint.get('low'):
            e = E('phi', [], hint['low'], False, hint.get('t'))
            b.defs[v] = E('ins', (E('undef', v, w), e), w)
            e.a = {'at': (b.index, v), 'of': (v,), 'kind': 'low', 'args': []}
        elif hint.get('narrow'):
            e = E('phi', [], hint['narrow'], False, hint.get('t'))
            b.defs[v] = E('zx', (e,), w)
            e.a = {'at': (b.index, v), 'of': (v,), 'kind': 'narrow', 'args': []}
        else:
            e = E('phi', [], w, hint.get('f', False), hint.get('t') or hint.get('guess'))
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
                if x.op == 'cat' and all(real(y).op == 'undef' for y in x.a):          # nothing there this way
                    x = E('undef', real(x.a[0]).a, 64, e.f)
                if x.op == 'cat':
                    self.ban(e, 'pair')
            else:
                x = self.get(v, q)
                if kind == 'scaled':
                    size = e.a['size']
                    terms, off = self.split(x)
                    rest = e.a['rest']                                       # what this pass reckoned with
                    if off % size and not rest and not terms and (*e.a['at'], 'rest') not in self.banned:
                        self.hints[e.a['at']]['rest'] = off % size
                        self.changed = True
                        off -= off % size
                    off -= rest
                    inner = [y for y, k in terms if k % size and y.op == 'phi' and y.w == 64 and k == 1 and isinstance(y.a, dict) and y.a['kind'] == 'whole' and y.a.get('at')]
                    if len(inner) == len([k for _, k in terms if k % size]) == 1 and (*inner[0].a['at'], 'scaled') not in self.banned:
                        hint = self.hints.setdefault(inner[0].a['at'], {})       # it comes from a loop inside, which counts bytes as well
                        if hint.get('scaled') != size:
                            hint['scaled'], self.changed = size, True
                            if rest:
                                hint['rest'] = rest
                        x = const(0, 32)
                    elif off % size or any(k % size for _, k in terms):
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
            if ts and all(t is not None for t in ts) and not any(x.op in ('klass', 'statics') for x in vals) and all(self.s.reference(t) for t in ts):
                e.t = functools.reduce(self.s.common, ts)
        if vals and all(self.equal(x, vals[0]) for x in vals[1:]):
            e.op, e.a = 'same', vals[0]
            if kind == 'whole' and b.loop is not None and not ways and (b.index, v, 'through') not in self.banned and not self.hints.setdefault((b.index, v), {}).get('through'):
                self.hints[(b.index, v)]['through'] = True                # it goes around the loop unchanged: from the next pass on it is known from the start
                self.changed = True
            t, half = e.a.t, vals[0]
            if (kind == 'whole' and b.loop is not None and not ways and half.op in ('lo', 'hi') and real(half.a[0]).f and (b.index, v, 'through') in self.banned
                    and (b.index, v, 'pair') not in self.banned and not self.hints.setdefault((b.index, v), {}).get('pair')):
                self.hints[(b.index, v)].update(pair=True, f=True)        # half of a double goes in, and the pass did not get to what comes around: most likely the same
                self.changed = True
            if kind == 'whole' and b.loop is not None and not ways and e.w == 64 and t is not None and self.s.reference(t) and (b.index, v, 'guess') not in self.banned and not self.hints.setdefault((b.index, v), {}).get('guess'):
                self.hints[(b.index, v)]['guess'] = t                     # or the pass did not get to the end of the loop: most likely the same kind of thing
                self.changed = True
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

    def settled(self):
        """{id of a merge: the one value it can have, or the merge itself where there are more}."""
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
        return value

    def learn(self):
        """What the finished pass shows about values that merge."""
        value = self.settled()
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
            if hint.get('guess') and not hint.get('t') and not all(isc(x, 0) or x.t is not None and self.s.reference(x.t) for x in args):
                self.ban(e, 'guess')
                continue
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
                    ends = self.sources(e)
                    halves = [real(x.a[0]) for x in ends if x.op in ('lo', 'hi') or x.op == 'tr' and x.a[0].w == 64]
                    if halves and len(halves) == len([x for x in ends if not isc(mc.as_c(x))]) and all(x.w == 64 for x in halves) and not any(x.op == 'phi' and x is e for x in halves):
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
                if x.op in ('klass', 'statics'):                            # its type is that of the class, not of an object
                    ts = []
                    break
                if x.t is not None and not isc(x):
                    ts.append(x.t)
            if ts and not e.f:
                t = ts[0]
                for u in ts[1:]:
                    if u != t:
                        t = self.s.common(t, u) if self.s.reference(u) and self.s.reference(t) else t if self.s.simple(t) and self.s.simple(u) else None
                        if t is None:
                            break
                if t is not None:
                    note('t', t)

    def sources(self, e):
        """What a merged half can be, seen through other merges of halves."""
        out, seen, todo = [], {id(e)}, [e]
        while todo:
            for _, x in todo.pop().a['args']:
                x = real(x)
                if x.op == 'undef' or id(x) in seen:
                    continue
                seen.add(id(x))
                if x.op == 'phi' and x.w == 32 and x.a['kind'] == 'whole' and (isinstance(x.a['at'][1], tuple) or '.' in x.a['at'][1]):
                    todo.append(x)
                else:
                    out.append(x)
        return out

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
            if b.index not in self.quiet or self.hints.get((b.index, v), {}).get('written') or v in self.slots_written(b):
                return False
            self.reckoned.add((b.index, v))
            return True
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
        if e.op == 'store' and e.a[0] == 'local' and room(e.a[4]):          # room for a value to come
            return e
        if e.op == 'store' and self.b.stmts and self.b.stmts[-1].op in ('store', 'load', 'cleared'):
            self.cleared_whole(e)
        self.seq += 1
        e.seq, e.block = self.seq, self.b
        self.b.stmts.append(e)
        return e

    def natural(self, t):
        """(width, float) of a value of a simple, object or pointer type."""
        if self.s.empty(t):
            return (8, False)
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
            if self.var_struct(big[2].t) and big[2].op == 'part':
                return E('vslice', (big[2], start - big[0], size), 8 * size, False, big[2].t)
            return tr(binary('shr', as_int(big[2]), const(8 * (start - big[0]), 8)), 8 * size)
        out = const(0, 8 * size)
        for o, n, v in parts:
            if start <= o and o + n <= start + size:
                out = binary('or', out, binary('shl', zx(as_int(v), 8 * size), const(8 * (o - start), 8)))
        return out

    def scatter(self, t, read):
        """[(path, value)] of a struct whose bytes `read(offset, size)` gives."""
        return [(path, self.read_leaf(read, o, n, x)) for o, n, path, x in self.s.leaves(t)]

    def read_leaf(self, read, off, size, t):
        """A type parameter is one field in IL but can occupy several machine words."""
        if not self.var_struct(t):
            return self.typed(read(off, size), t)
        parts, o = [], 0
        while o < size:
            n = next(n for n in (8, 4, 2, 1) if n <= size - o and (off + o) % min(4, n) == 0)
            parts.append((o, n, read(off + o, n)))
            o += n
        v = self.assemble_var_parts(parts, t, size)
        if v is None:
            raise Unknown('part of a type parameter')
        return v

    def typed(self, e, t):
        """The value as one of type t, as far as its class (float or not) goes."""
        w, f = self.natural(t)
        e = real(e)
        if self.s.empty(t):
            while e.op in ('zx', 'sx', 'tr'):
                e = real(e.a[0])
            return e if e.t == t else E('make', (t, ()), 0, False, t)
        if self.var_struct(t):
            return e if e.t == t and e.op not in ('pload', 'pparam', 'vslice') else (self.assemble_var(e, t, self.s.measure(t)[0]) or e)
        return as_float(tr(e, w) if not e.f else e) if f else tr(as_int(e), w) if not self.s.reference(t) else e

    def same_place(self, a, b):
        return len(a) == len(b) and all(x is y or (self.equal(x, y) if isinstance(x, E) and isinstance(y, E) else x == y) for x, y in zip(a, b))

    def merged(self):
        """Structs whose pieces come together from several ways: kept in a variable, which each way fills as a whole."""
        seen, done = set(), {}

        def inside(v, b, q, depth=0):
            """What a value is on the way from q to b."""
            v = real(v)
            if v.op == 'phi' and v.block is b:
                return next((x for w, x in v.a['args'] if w is q), None) if v.a['kind'] in ('whole', 'low', 'narrow', 'pair') else None
            if v.op in ('const', 'fconst', 'param'):
                return v
            if depth >= 6:
                return None
            if v.op in ('zx', 'sx', 'tr'):
                x = inside(v.a[0], b, q, depth + 1)
                return x and {'zx': zx, 'sx': sx, 'tr': tr}[v.op](x, v.w)
            if v.op == 'shr' and isc(real(v.a[1])):
                x = inside(v.a[0], b, q, depth + 1)
                return x and binary('shr', x, real(v.a[1]))
            if v.op in ('lo', 'hi', 'bits', 'float'):
                x = inside(v.a[0], b, q, depth + 1)
                if x and v.op == 'float' and real(x).op == 'cat' and x.w == 64:
                    return None                                          # the halves can stay separate
                return x and {'lo': low, 'hi': high, 'bits': as_int, 'float': as_float}[v.op](x)
            return None

        def meets(v, depth=0):
            v = real(v)
            if v.op == 'phi':
                return v.block
            if depth < 6 and (v.op in ('zx', 'sx', 'tr', 'lo', 'hi', 'bits', 'float') or v.op == 'shr' and isc(real(v.a[1]))):
                return meets(v.a[0], depth + 1)
            return None

        def join_up(e, depth=0):
            t, rows = e.a
            b = next((x for x in (meets(v) for _, v in rows) if x is not None), None)
            if b is None or depth > 6 or b.index not in self.reached:
                return
            if time.process_time() > self.late:                               # each round makes new values, so `done` does not end it where many ways meet
                raise TooLong('a method that takes too long to work out')
            key = b.index, self.s.regular(t), tuple(id(real(v)) for _, v in rows)
            if key in done:
                if done[key] is not None:
                    e.op, e.a = 'same', done[key]
                return
            done[key] = None
            ways, got = [q for q in b.preds if q.done and b.index in q.live], []
            here = self.b, self.seq
            for q in ways:
                parts = [(p, inside(v, b, q)) for p, v in rows]
                if any(v is None for _, v in parts):
                    return
                self.b, self.seq = q, max([x.seq for x in q.stmts], default=0)
                v = self.build(t, [(p, self.typed(v, self.type_of_path(t, p))) for p, v in parts])
                self.b, self.seq = here
                if v.op == 'make':
                    join_up(v, depth + 1)
                got.append((q, real(v)))
            if all(v.op == 'make' for _, v in got):
                return
            self.vars.append(t)
            n = len(self.vars) - 1
            for q, v in got:
                w = E('store', ('local', n, t, (), v), 0, False, t)
                w.block, w.seq = q, max([x.seq for x in q.stmts], default=0) + .5
                q.stmts.append(w)
            out = E('load', ('local', n, t, ()), 0, False, t)
            out.block, out.seq = b, min([x.seq for x in b.stmts], default=1) - .5
            b.stmts.insert(0, out)
            e.op, e.a, done[key] = 'same', out, out

        def look(x):
            todo = [x]
            while todo:
                y = todo.pop()
                if isinstance(y, E):
                    y = real(y)
                    if id(y) in seen:
                        continue
                    seen.add(id(y))
                    if y.op == 'make' and isinstance(y.a[0], Type) and y.a[1]:
                        join_up(y)
                        y = real(y)
                    todo.append(y.a)
                elif isinstance(y, (tuple, list)):
                    todo += y
                elif isinstance(y, dict):
                    todo += [v for _, v in y.get('args', ())]
        for b in list(self.blocks):
            if b.index in self.reached:
                for q in list(b.stmts):
                    look(q)
                if not b.term:
                    raise Unknown('code without an end')
                look([x for x in b.term[1:] if isinstance(x, E)])

    def build(self, t, rows):
        """A struct value from its parts; the whole it was taken from, if it was."""
        if self.s.empty(t):
            return real(rows[0][1]) if len(rows) == 1 and not rows[0][0] and real(rows[0][1]).t == t else E('make', (t, ()), 0, False, t)
        if self.var_struct(t) and len(rows) == 1 and not rows[0][0]:
            return real(rows[0][1])
        first = real(rows[0][1]) if rows else None
        if first is not None and first.op in ('part', 'load'):
            path = first.a[-1]
            cut = len(path) - len(rows[0][0])
            if cut >= 0 and all(real(v).op == first.op and self.same_place(real(v).a[:-1], first.a[:-1]) and real(v).a[-1] == path[:cut] + p for p, v in rows):
                vs = [real(v) for _, v in rows]
                if first.op == 'part':
                    if cut == 0 and first.a[0].t == t:
                        return first.a[0]
                    if self.type_of_path(first.a[0].t, path[:cut]) == t:
                        return E('part', (first.a[0], path[:cut]), 0, False, t)
                elif self.type_of_path(self.root_type(first.a), path[:cut]) == t:
                    e = self.whole_load(vs, path[:cut], t)
                    if e is not None:
                        return e
        if len(rows) > 1:
            e = self.copied_whole(t, rows)
            if e is not None:
                return e
        return E('make', (t, tuple(rows)), 0, False, t)

    def whole_load(self, vs, path, t):
        """One load in place of those of all its parts, where nothing can have changed it in between."""
        at, start = None, min(v.seq for v in vs)
        if self.placed or path and self.tucked_away(path[-1]):
            pass
        elif self.steady(start, self.seq + 1, vs[0].block):
            at = self.b
        elif all(v.block is vs[0].block for v in vs) and not any(start < q.seq < max(v.seq for v in vs) and q.op not in ('load', 'pload', 'len') for q in vs[0].block.stmts):
            at = vs[0].block                                               # something happened since: it is what was there then
        if at is None:
            return None
        e = E('load', (*vs[0].a[:-1], path), 0, False, t)
        e.block, e.seq = at, start
        k = next((n for n, q in enumerate(at.stmts) if q.seq >= start), len(at.stmts))
        at.stmts.insert(k, e)
        return e

    def origin(self, v):
        """([loads or parts], first byte, number of bytes): the bytes of one place that a value is, or None."""
        v = real(v)
        if v.op in ('load', 'part'):
            t = v.a[0].t if v.op == 'part' else None
            if v.op == 'part' and t is None or v.op == 'load' and v.a[0] not in ('obj', 'elem', 'ref', 'local', 'statics'):
                return None
            rows, path = self.s.leaves(t) if v.op == 'part' else self.cells(*v.a[:3]), v.a[-1]
            spans = [(o, o + n) for o, n, q, _ in rows if q[:len(path)] == path]
            return ([v], min(a for a, _ in spans), max(b for _, b in spans) - min(a for a, _ in spans)) if spans else None
        if v.op not in ('tr', 'lo', 'hi', 'shr', 'cat', 'bits', 'float') or v.op == 'shr' and (real(v.a[1]).op != 'const' or real(v.a[1]).a % 8):
            return None
        got = self.origin(v.a[0])
        if got is None:
            return None
        loads, at, n = got
        if v.op in ('tr', 'lo'):
            return (loads, at, v.w // 8) if n >= v.w // 8 else None
        if v.op == 'hi':
            return (loads, at + 4, 4) if n == 8 else None
        if v.op == 'shr':
            k = real(v.a[1]).a // 8
            return (loads, at + k, n - k) if n > k else None
        if v.op == 'cat':
            up = self.origin(v.a[1])
            return (loads + up[0], at, n + up[2]) if up and n == 4 and up[1] == at + n and self.one_place(loads + up[0]) else None
        return got

    def one_place(self, loads):
        a = loads[0]
        return all(b.op == a.op and (b.a[0] is a.a[0] if a.op == 'part' else self.same_place(b.a[:-1], a.a[:-1])) for b in loads)

    def copied_whole(self, t, rows):
        """The struct that a struct was copied from in pieces of other sizes than its fields have."""
        got = []
        for _, v in rows:
            g = self.origin(v)
            if g is None or got and not self.one_place([got[0][0][0], *g[0]]):
                return None
            got.append(g)
        spans = {q: (o, n) for o, n, q, _ in self.s.leaves(t)}
        if any(p not in spans for p, _ in rows) or len(rows) < len(spans):
            return None
        base = got[0][1] - spans[rows[0][0]][0]
        if any((at - base, n) != spans[p] for (_, at, n), (p, _) in zip(got, rows)):
            return None
        first = got[0][0][0]
        root = first.a[0].t if first.op == 'part' else self.root_type(first.a)
        starts = {}
        for o, n, q, _ in self.s.leaves(root) if first.op == 'part' else self.cells(*first.a[:3]):
            for i in range(len(q)):
                starts[q[:i]] = min(o, starts.get(q[:i], o))
        path = next((q for q, o in starts.items() if o == base and (q or root is not None) and self.type_of_path(root, q) == t), None)
        if path is None:
            return None
        if first.op == 'part':
            return E('part', (first.a[0], path), 0, False, t) if path else first.a[0]
        loads = {id(v): v for g in got for v in g[0]}
        return self.whole_load(list(loads.values()), path, t)

    def root_type(self, a):
        kind, x, y, _ = a
        return y if kind in ('ref', 'local', 'unboxed') else x.t.of if kind == 'elem' and x.t else None

    def type_of_path(self, t, path):
        if path:
            f, owner = path[-1]
            return next((x for _, g, x in self.s.fields(owner) if g == f), None) or self.s.put(self.p.type(self.m.fields[f].type), owner.args)
        return t

    def steady(self, a, b, block):
        """No effects between two points: the first in this block or in one that leads nowhere else than here."""
        now, seen = self.b, 0
        while now is not block:
            if seen > 20 or any(q.op not in ('load', 'len') for q in now.stmts):
                return False
            ways = [q for q in now.preds if q.done and now.index in q.live]
            if len(ways) != 1 or not all(q.done for q in now.preds if self.known_reached(now, q)):
                return False
            now, seen = ways[0], seen + 1
        return not any(a < q.seq < b and q.op not in ('load', 'len') for q in block.stmts)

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

    def pile(self, addr, n):
        """(place, number) of an entry in the pile of exceptions that are being handled, where a handler cannot know how many there were
        before. It puts its own on top and only ever looks at that one: the numbers then are the same, whatever they are."""
        if n != self.p.w or real(addr).op != 'add':
            return None
        terms, off = self.split(addr)
        base, rest = [x for x, k in terms if x.op == 'sp' and k == 1], [(x, k) for x, k in terms if x.op != 'sp']
        if len(base) != 1 or not isinstance(base[0].a, int) or len(rest) != 1 or rest[0][1] != n or rest[0][0].op not in ('sx', 'zx'):
            return None
        off, x = off + base[0].a, real(rest[0][0].a[0])
        while x.op == 'add' and isc(real(x.a[1])):                       # there is room for a few: the number never gets so high that it matters
            off, x = off + n * mc.SIGN(real(x.a[1]).a, 32), real(x.a[0])
        if x.op == 'load' and x.a[0] == 'local' and x.w == 32:
            at = next((o for o, (t, i) in self.housed.items() if i == x.a[1] and self.s.simple(t) == 'int'), None)
            if at is not None and off < at <= off + 64 * n and at not in self.counters:         # it was taken for a variable of the method
                self.counters.add(at)
                self.leave_home(at)
                raise Unknown('the height of the pile of exceptions')
        if x.op == 'phi' and isinstance(x.a, dict) and any(real(v).op == 'lost' or real(v).op == 'add' and real(real(v).a[0]).op == 'lost' for _, v in x.a['args']):
            self.by_ways([(x, 1)], 'an exception on a pile of unknown height', True)            # two handlers go on together
        return (off, x) if x.op == 'lost' and isinstance(x.a[0], tuple) and x.a[0][0] == 's' and off < x.a[0][1] <= off + 64 * n else None

    def place(self, addr):
        """(kind, root, extra, offset) of an address: which object, array element, static block or struct it lies in."""
        addr = real(addr)
        if addr.op == 'sp':
            return 'stack', None, None, addr.a
        terms, off = self.split(addr)
        if not terms:
            return 'fixed', None, None, off & mc.MASK[64]
        bases = [(x, k) for x, k in terms if k == 1 and (x.op in ('klass', 'statics', 'sp', 'usage', 'rgctx', 'method', 'objklass', 'local', 'unbox', 'kfield', 'helper', 'fixed', 'bounds') or x.t is not None and (self.s.reference(x.t) or self.s.pointer(x.t)))]
        if not bases and len([x for x, k in terms if x.op == 'phi' and x.w == 64]) == 1 and len(terms) == 1:
            return 'loose', terms[0][0], None, off
        if len(bases) != 1:
            if any(x.op == 'cat' for x, _ in terms):                        # a pointer that goes around a loop in two halves of a vector register
                self.goes_round([(v, 1) for x, _ in terms if x.op == 'cat' for v in x.a if real(v).op == 'phi' and str(real(v).a['at'][1]).startswith(('xmm', 'v'))])
            why = Unknown('an address without a known start')
            try:                                                            # calls that share their last instructions: each way on its own, if nothing else helps
                self.by_ways(terms, str(why), True)
            except Ways as ways:
                why.ways = ways
            raise why
        base = bases[0][0]
        rest = [(x, k) for x, k in terms if x is not base]
        if base.op == 'sp':
            if rest:
                self.goes_round(rest)
                self.by_ways(rest, 'a computed place on the stack')
                raise Unknown('a computed place on the stack')
            return 'stack', None, None, base.a + off
        if base.op in ('klass', 'statics', 'usage', 'rgctx', 'method', 'objklass', 'kfield', 'helper', 'bounds'):
            return base.op, base, rest, off
        if base.op == 'local':
            return 'local', base.a[0], base.t.plain(), off
        if base.op == 'unbox':
            return 'unboxed', base, base.a[1], off
        t = base.t
        if self.s.pointer(t):
            of = t.plain() if t.byref else t.of if t.kind == 'ptr' else None
            if of is not None and not t.byref and of.name == 'void' and base.op in ('load', 'part') and base.a[-1]:
                f, owner = base.a[-1][-1]                                 # a native array's: what lies there, its type says
                if owner.name == 'Unity.Collections.NativeArray`1' and self.m.string(self.m.fields[f].name) == 'm_Buffer':
                    of = owner.args[0]
            if of is None or rest and t.byref:
                raise Unknown('arithmetic on a pointer')
            size = 0 if t.byref or of.name == 'void' or of.kind == 'var' else self.s.measure(of)[0]
            if rest or size and not 0 <= off < size:
                for x, k in rest if size else ():
                    if k % size:
                        self.count_bytes(x, k, size)
                if not size or any(k % size for _, k in rest):
                    raise Unknown('arithmetic on a pointer')
                at, off = divmod(off, size)
                index = const(at, 64)
                for x, k in rest:
                    index = binary('add', binary('mul', as_int(x), const(k // size, 64)), index)
                base = E('at', (base, index, of), 64, False, Type('ptr', of=of))
            return 'ref', base, of, off
        if t.kind == 'array' and (not 0 <= off < 4 * self.p.w or rest):            # a negative place is an index the check before it never lets through
            size = self.s.measure(t.of)[0]
            at, inner = divmod(off - 4 * self.p.w, size)
            if t.rank > 1:
                return 'elem', base, self.indices(base, rest, at, size), inner
            index = const(at, 32)
            for x, k in rest:
                if k % size:
                    self.count_bytes(x, k, size)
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
        base = self.narrowed(base)
        t = base.t
        k = self.sharper(base)
        if k != t and k is not None:
            if k.value and off >= 2 * self.p.w:
                return 'unboxed', E('unbox', (base, k), 64), k, off - 2 * self.p.w
            if not k.value:
                return 'obj', base, k, off
        return 'obj', base, None, off

    def indices(self, base, rest, at, size, split=True):
        """The indices into an array of several dimensions out of the one place in memory they were made into: (i * length 1 + j) * length 2 + k."""
        if any(k % size for _, k in rest):
            raise Unknown('an array index of another size')
        terms, out = [(x, k // size) for x, k in rest], []
        single = split and not at and len(terms) == 1 and terms[0][1] == 1
        for d in range(base.t.rank - 1, 0, -1):
            inner, outer, more = [], [], 0
            for x, k in terms:
                factors, todo = [], [x]
                while todo:
                    y = real(todo.pop())
                    if y.op == 'mul':
                        todo += y.a[::-1]
                    else:
                        factors.append(y)
                n = next((i for i, y in enumerate(factors) if self.length_of(y, base) == d), None)
                if n is None:
                    inner.append((x, k))
                    continue
                left = factors[:n] + factors[n + 1:]
                if not left:
                    more += k
                    continue
                y = left[0]
                for z in left[1:]:
                    y = binary('mul', y, z)
                parts, c = self.split(y)
                outer += [(z, q * k) for z, q in parts]
                more += c * k
            out.append(self.index_of(inner, at))
            terms, at = outer, more
        left = [x for x, _ in terms] + [x for x in out]
        phis = self.index_phis(left, base)
        if phis:
            # A choice of complete offsets, e.g. (i-1)*width+j or i*width+j-1.
            # Recover coordinates on the incoming edges, before narrowing the offset.
            # A running offset around a loop is not such a choice.
            p = phis[0]
            if (single and len(phis) == 1 and rest[0][0] is p and p.w == 64 and p.block is not None
                    and p.a['kind'] == 'whole' and not p.block.waiting and not p.block.loop):
                rows = []
                for q, v in p.a['args']:
                    parts, offset = self.split(v)
                    rows.append((q, self.indices(base, parts, offset, 1, False)))
                axes = []
                for d in range(base.t.rank):
                    args = [(q, i.a[d]) for q, i in rows]
                    axis = E('phi', {'at': (p.block.index, ('index', p.a['at'], d)), 'kind': 'index', 'of': (), 'args': args}, 32, False, INT)
                    axis.block, axis.seq = p.block, 0
                    self.phis.append(axis)
                    axes.append(axis)
                return E('indices', tuple(axes), 32)
            self.by_ways([(p, 1) for p in phis], 'a place in an array of several dimensions, counted by itself', True)
        return E('indices', (self.index_of(terms, at), *out[::-1]), 32)

    def index_phis(self, roots, base):
        """Phis inside an index whose incoming arms carry a dimension length of `base`."""
        bases = {id(base)}
        if base.op == 'phi' and isinstance(base.a, dict):
            bases |= {id(real(v)) for _, v in base.a['args']}

        def has_len(e, seen):
            todo = [e]
            while todo:
                y = real(todo.pop())
                if id(y) in seen:
                    continue
                seen.add(id(y))
                if y.op == 'len' and len(y.a) == 2 and (id(real(y.a[0])) in bases or self.equal(y.a[0], base)):
                    return True
                if y.op == 'phi' and isinstance(y.a, dict):
                    todo += [v for _, v in y.a['args']]
                elif y.op in ('add', 'sub', 'mul', 'zx', 'sx', 'tr'):
                    todo += [a for a in y.a if isinstance(a, E)]
            return False
        found, seen, todo = [], set(), list(roots)
        while todo:
            y = real(todo.pop())
            if id(y) in seen:
                continue
            seen.add(id(y))
            if y.op == 'phi' and isinstance(y.a, dict):
                if any(has_len(v, set()) for _, v in y.a['args']):
                    found.append(y)
            elif y.op in ('add', 'sub', 'mul', 'zx', 'sx', 'tr'):
                todo += [a for a in y.a if isinstance(a, E)]
        return found

    def index_of(self, terms, at):
        index = const(at, 32)
        for x, k in terms:
            i = as_int(x)
            i = real(i.a[0]) if i.op in ('zx', 'sx') and i.a[0].w == 32 else tr(i, 32)
            index = binary('add', binary('mul', i, const(k, 32)), index)
        return index

    def length_of(self, x, base):
        """Which dimension of this array a 64-bit number is the length of."""
        x = real(x)
        x = real(x.a[0]) if x.op == 'zx' else x
        return x.a[1] if x.op == 'len' and len(x.a) == 2 and (real(x.a[0]) is base or self.equal(x.a[0], base)) else None

    def count_bytes(self, x, k, size):
        """A loop that counts bytes, not elements: the next pass knows."""
        at = x.a.get('at') if x.op == 'phi' and isinstance(x.a, dict) else None
        if at and x.w == 64 and k > 0 and size % k == 0 and (*at, 'scaled') not in self.banned and self.hints.setdefault(at, {}).get('scaled') != size // k:
            self.hints[at]['scaled'] = size // k
            self.changed = True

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
        a = real(addr)
        if n == 8 and a.op == 'select' and self.references_only(a):
            return self.choose_value(a.a[0], self.load(a.a[1], n), self.load(a.a[2], n))
        if n == 8 and self.strings(a):
            e = E('table', (*a.a, 'texts'), 64, False, prim('string'))     # one of several strings, by number
            e.block = a.block
            return e
        if real(addr).op == 'wrapper' and n == 8:
            return real(addr).a[0]
        if self.slots is not None:
            got = self.slot(addr, n)
            if got is not None:
                return got
        got = self.chosen(addr, n)
        if got:
            return self.load(binary('add', got[0], const(got[1])), n)
        pile = self.pile(addr, n)
        if pile:
            off, count = pile
            there = real(self.get(f'height {off}'))
            if there is not count and not self.equal(there, count):
                self.by_ways([(count, 1), (there, 1)], 'an exception on a pile of unknown height', True)
                raise Unknown('an exception on a pile of unknown height')
            return self.get(f'pile {off}')
        kind, x, y, off = self.place(addr)
        w = self.p.w
        if kind == 'stack':
            return self.stack_load(off, n)
        if kind == 'loose':
            return self.spread(x, off, n) or E('kfield', (x, off), 8 * n)
        if kind == 'fixed':
            return self.fixed_load(off, n)
        if kind == 'rgctx' and off % w == 0 and n == w and not y:
            image, token, cls, own = x.a
            got = self.p.context(image, token, off // w, cls, own, self.s.put)
            if got is None:
                raise Unknown('an entry of a generic table that is not there')
            if got[0] == 'constrained':
                got = self.constrained(*got[1])
            return self.reference(got)
        if kind == 'statics' and x.t.name == 'System.EmptyArray`1' and n == w:
            return self.emit(E('call', (self.library('System.Array', 'Empty', 0), Type('def', 'System.Array', self.p.find['System.Array']), x.t.args, (), False), 64, False, Type('array', of=x.t.args[0])))
        if kind == 'statics' and off == 0 and n == w and x.t.name in KEPT and self.m.image_of[x.t.index] is not self.m.image_of[self.d.declaring]:
            cls, name = KEPT[x.t.name]
            own = Type('def', cls, self.p.find[cls]) if cls != x.t.name else x.t
            k = self.library(cls, name, 0)
            back = self.signature(k, *((x.t.args, ()) if own is x.t else ((), x.t.args)))[2]
            self.never_none.add(k)
            return self.emit(E('call', (k, own, () if own is x.t else x.t.args, (), False), 64, False, back))
        if kind == 'klass':
            if off == self.at['statics']:
                return E('statics', (x,), 64, False, x.t)
            if n == 1 and off == self.at['flags']:                          # the first of the flags: set up without an error
                return const(1, 8)
            if n == 1 and off == self.at['flags'] + 1:                      # it has a class constructor (which has run, see below)
                return const(2, 8)
            if off == self.at['statics'] + w and n == w and x.t.kind == 'inst':
                return E('rgctx', (self.m.image_of[x.t.index], self.m.types[x.t.index].token, x.t.args, ()), 64)
            if n == 4 and off == self.r.size_at and x.t.value and x.t.kind in ('prim', 'def', 'inst') and not self.open_type(x.t):
                return const(2 * w + self.s.measure(x.t)[0], 32)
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
            if x.a[0] == 'method' and off == (4 if self.m.version >= 29 else 3) * w and n == w and x.a[1][1] is not None:       # the class it belongs to
                k, cls, _ = self.p.spec(x.a[1][1])
                i = self.m.methods[k].declaring
                return E('klass', None, 64, False, Type('inst' if cls else 'def', self.p.full[i], i, tuple(cls), value=bool(self.m.types[i].bits & 1)))
            if x.a[0] == 'method' and off == (7 if self.m.version >= 29 else 6) * w and n == w and x.a[1][1] is not None:
                k, cls, own = self.p.spec(x.a[1][1])
                return E('rgctx', (self.m.image_of[self.m.methods[k].declaring], self.m.methods[k].token, cls, own), 64)
            return E('kfield', (x, off), 8 * n)
        if kind == 'helper':
            return E('kfield', (x, off), 8 * n)
        if kind == 'bounds':
            d, inner = divmod(off, 2 * w)
            if y or inner or n not in (4, w) or not 0 <= d < real(x.a[0]).t.rank:
                raise Unknown('the bounds of an array')
            e = self.emit(E('len', (real(x.a[0]), d), 32, False, INT))
            return e if n == 4 else zx(e, 64)
        if kind == 'char':
            return self.emit(E('call', (self.library('System.String', 'get_Chars'), Type('def', 'System.String', self.p.find['System.String']), (), (x, y), False), 16, False, prim('char')))
        if kind == 'obj' and off == 0 and n == w:
            return E('objklass', (x,), 64)
        if kind == 'elem' or kind == 'obj' and x.t.kind == 'array':
            if kind == 'obj':
                if off == 2 * w and n == w and x.t.rank > 1:
                    return E('bounds', (x,), 64)
                if off == 3 * w:
                    e = self.emit(E('len', (x,), 32, False, INT))
                    return e if n == 4 else zx(e, 64)
                raise Unknown('the head of an array')
        if kind == 'obj' and x.t == prim('string') and off == 2 * w and n == 4:
            return self.emit(E('call', (self.library('System.String', 'get_Length'), Type('def', 'System.String', self.p.find['System.String']), (), (x,), False), 32, False, INT))
        if kind == 'obj' and x.op == 'boxed' and off == 2 * w:                       # a number that was boxed for a call and is taken out again
            box = real(x.a[0])
            if box.op == 'box' and self.s.simple(box.t) and 8 * n <= self.natural(box.t)[0]:
                return tr(as_int(box.a[0]), 8 * n)
        if kind == 'obj' and off >= 2 * w and self.unboxed.get(self.key(x)) is not None:
            t = self.unboxed[self.key(x)]
            kind, x, y, off = 'unboxed', E('unbox', (x, t), 64), t, off - 2 * w
        if kind == 'elem' and off + n > self.s.measure(x.t.of)[0]:                 # several elements at once
            size = self.s.measure(x.t.of)[0]
            if off or n % size:
                raise Unknown('parts of several array elements')
            return self.gather([(o, size, self.load(binary('add', addr, const(o)), size)) for o in range(0, n, size)], 0, n)
        got = []
        for o, size, path, t in self.s.near(self.cells(kind, x, y), off, n):
            if self.var_struct(t):
                if o == off and size == n:
                    got.append((o, size, self.emit(E('load', (kind, x, y, path), 8 * size, False, t))))
                else:
                    lo, hi = max(off, o), min(off + n, o + size)
                    got.append((lo, hi - lo, self.emit(E('pload', (kind, x, y, path, lo - o, hi - lo, size), 8 * (hi - lo), False, t))))
                continue
            width, f = self.natural(t)
            got.append((o, size, self.emit(E('load', (kind, x, y, path), width, f, t))))
        if not got:
            if self.unused(kind, x, y, off, n):
                return E('undef', ('padding', off), 8 * n)
            why = f'no field at {off:#x} of {x.t.name if isinstance(x, E) and x.t else kind}'
            self.other_class(x, why)
            raise Unknown(why)
        return self.gather(got, off, n)

    def unused(self, kind, x, y, off, n):
        """True for bytes between fields: a struct that is copied as a whole takes them along."""
        if kind == 'statics':                                                       # only inside a field that is a struct: what lies between fields is another matter
            for o, _, path, _ in self.s.statics(x.t):
                if len(path) > 1:
                    u = self.s.put(self.p.type(self.m.fields[path[0][0]].type), x.t.args)
                    at = o - next(q for q, _, inner, _ in self.s.leaves(u) if [f for f, _ in inner] == [f for f, _ in path[1:]])
                    if at <= off and off + n <= at + self.s.measure(u)[0]:
                        return self.s.padding(u, off - at, n)
            return False
        t = (y or x.t) if kind == 'obj' else x.t.of if kind == 'elem' else y if kind in ('ref', 'local') else None
        return isinstance(t, Type) and self.s.padding(t, off, n, kind != 'obj')

    def other_class(self, x, reason):
        """An object that is of one class or another by the way here has its fields where its own class puts them: take each way alone."""
        if isinstance(x, E) and real(x).op == 'phi' and len({real(v).t for _, v in real(x).a['args']}) > 1:
            self.by_ways([(x, 1)], reason, True)

    def strings(self, v):
        """True for a table of the places that strings are kept in."""
        if v.op != 'table' or v.w != 64 or len(v.a) != 3 or v.a[2] != 8:
            return False
        u = self.p.usage(self.p.usages.get(self.p.l.fixed.get(v.a[1]), 0))
        return bool(u) and u[0] == 'string'

    def references_only(self, v):
        """True for one of several places that each hold a string, a type or a method, whatever decides between them."""
        v = real(v)
        return isc(v) and v.a in self.p.usages or v.op == 'select' and v.t is None and all(map(self.references_only, v.a[1:]))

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
                non_null = lambda r: r.op in ('statics', 'local', 'sp') or r.op == 'param' and r.a == 0 and not self.static and (r.t is None or r.t.kind != 'array')
                if len(terms) == 1 and all(len(rows) == 1 and rows[0][1] == 1 and non_null(rows[0][0]) for rows, _ in (p, q)):
                    return x.a[0], binary('add', x.a[1], const(off)), binary('add', x.a[2], const(off))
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
        roots = [y for y, j in terms if y.t is not None and (self.s.reference(y.t) or self.s.pointer(y.t))]
        if len(roots) != 1 or roots[0].t.kind == 'array':
            return None
        for x, k in terms:                                                # a field picked by a number that can only be one of a few
            some = self.few(x) if x is not roots[0] else None
            if some and len(some) > 1:
                rest = const(off)
                for y, j in terms:
                    if y is not x:
                        rest = binary('add', rest, binary('mul', y, const(j)))
                v, others = min(some), some - {min(some)}
                whole = real(x.a[0]) if x.op == 'oneof' else x
                other = const(min(others)) if len(others) == 1 else E('oneof', (whole, frozenset(others)), whole.w)
                return compare('eq', whole, const(v, whole.w)), binary('add', rest, const(v * k)), binary('add', rest, binary('mul', other, const(k)))
        return None

    def few(self, x, depth=0):
        """The numbers a value can only be, when there are few."""
        x = real(x)
        if x.op == 'const':
            return {x.a}
        if x.op == 'oneof':
            return set(x.a[1])
        if x.w == 1 or x.t is not None and self.s.simple(x.t) == 'bool':
            return {0, 1}
        got = None
        if depth > 5 or x.f or x.t is not None:
            return None
        if x.op == 'zx':
            got = self.few(x.a[0], depth + 1)
        elif x.op == 'sx':
            w = real(x.a[0]).w
            got = self.few(x.a[0], depth + 1)
            got = got and {mc.SIGN(v, w) & mc.MASK[x.w] for v in got}
        elif x.op == 'select':
            p, q = self.few(x.a[1], depth + 1), self.few(x.a[2], depth + 1)
            got = p and q and p | q
        elif x.op == 'phi' and x.a['kind'] in ('whole', 'narrow') and x.a['args'] and x.block.waiting.get(x.a['at'][1]) is not x:
            got = set()
            for _, y in x.a['args']:
                y = self.few(y, depth + 1) if real(y) is not x else set()
                if y is None:
                    return None
                got |= y
        elif x.op in ('xor', 'and', 'or', 'add', 'sub', 'mul', 'shl') and isc(real(x.a[1])):
            got = self.few(x.a[0], depth + 1)
            got = got and {real(binary(x.op, const(v, x.w), x.a[1])).a for v in got}
        return got if got and len(got) <= 6 else None

    def stack_choice(self, e, off, n):
        """What lies at one of several places on the stack, one for each way that led here, when nothing was written to them since."""
        got = []
        for q, x in e.a['args']:
            at, parts = real(x).a + off, []
            if self.housed and any(self.home(at + o, 4) for o in range(0, n, 4)) or at % 4 or n not in (4, 8):
                return None
            for o in range(0, n, 4):
                now, then = self.get(('s', at + o)), self.get(('s', at + o), q)
                if now is not then and not (now.op == 'phi' and now.block is e.block and isinstance(now.a, dict) and now.a['at'][1] == ('s', at + o)
                                            and now.a['kind'] == 'whole' and any(w is q and real(v) is then for w, v in now.a['args'])):
                    return None
                parts.append(then)
            v = parts[0] if n == 4 else join(*parts)
            if v.op == 'undef':
                return None
            got.append((q, v))
        if len({v.f for _, v in got if v.op != 'const'}) > 1:
            return None
        if any(v.f for _, v in got):
            got = [(q, as_float(v)) for q, v in got]
        ts = [v.t for _, v in got]
        r = E('phi', {'at': (e.block.index, ('at', *e.a['at'], off)), 'of': (), 'kind': 'whole', 'args': got}, 8 * n, any(v.f for _, v in got))
        if all(t is not None for t in ts):
            r.t = functools.reduce(self.s.common, ts) if all(self.s.reference(t) for t in ts) else ts[0] if len(set(ts)) == 1 else None
        r.block = e.block
        self.phis.append(r)
        return r

    def spread(self, e, off, n):
        """Memory at an address that was chosen before: the choice of what is there."""
        rows = e.a['args']
        if not rows or e.block.waiting.get(e.a['at'][1]) is e:
            return None
        if all(real(x).op == 'sp' and isinstance(real(x).a, int) for _, x in rows):
            return self.stack_choice(e, off, n)
        if all(real(x).op == 'klass' for _, x in rows):                   # one class or another: what is asked of it is the way to its static fields, or whether it is set up
            got = [(q, self.load(binary('add', x, const(off)), n)) for q, x in rows]
            return self.brought(e, off, n, got) if all(real(v).op in ('statics', 'const') for _, v in got) else None
        if off == 0 and n == 8 and all(real(x).op == 'wrapper' for _, x in rows):
            self.by_ways([(e, 1)], 'an exception from more than one try block', True)
        picked = lambda x: n == 8 and not off and (self.strings(x) or x.op == 'select' and self.references_only(x))
        if not all(real(x).op == 'const' or picked(real(x)) for _, x in rows):
            return self.each_way(e, off, n)
        got = [(q, self.fixed_load(real(x).a + off & mc.MASK[64], n) if isc(real(x)) else self.load(x, n)) for q, x in rows]
        return self.brought(e, off, n, got)

    def each_way(self, e, off, n):
        """A field on one way and a constant on another, read by one load after both: each is read at the end of its own way."""
        rows = [(q, real(x)) for q, x in e.a['args']]
        if not any(isc(x) for _, x in rows) or not self.steady(-1, self.seq + 1, e.block):
            return None                                                    # without a constant the address is a `ref`
        if not all(isc(x) or (x.op == 'statics' or x.op == 'add' and x.t is None) and q.live == {e.block.index} for q, x in rows):
            return None
        got, here = [], (self.b, self.seq)
        for q, x in rows:
            if isc(x):
                got.append((q, self.fixed_load(x.a + off & mc.MASK[64], n)))
                continue
            self.b, self.seq = q, max((v.seq for v in q.stmts), default=0)
            try:
                v = self.load(binary('add', x, const(off)), n)
            finally:
                self.b, self.seq = here
            if v.op != 'load':
                return None
            got.append((q, v))
        return self.brought(e, off, n, got)

    def brought(self, e, off, n, got):
        ts = [v.t for _, v in got]
        r = E('phi', {'at': (e.block.index, ('at', *e.a['at'], off)), 'of': (), 'kind': 'whole', 'args': got}, 8 * n)
        if all(t is not None for t in ts) and not any(v.op in ('klass', 'statics') for _, v in got):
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
        if real(addr).op == 'thrown':
            if real(value).op == 'caught':
                return None
            if real(value).op == 'phi' and isinstance(real(value).a, dict) and all(real(v).op == 'caught' for _, v in real(value).a['args']):
                self.by_ways([(real(value), 1)], 'an exception from more than one try block', True)
        ways = self.fork(addr)
        if ways:                                                       # one of two fields is written to
            c, p, q = ways
            t = next((x for _, size, path, x in self.cells(*self.place(p)[:3]) if size == n and self.is_at(p, path, n)), None) if self.place(p)[0] in ('obj', 'ref', 'statics') else None
            if t is None:
                raise Unknown('a write to one of two places')
            p = self.pointed(p, t.ref())
            more = self.fork(q)
            if more:
                raise Unknown('a write to one of several places')
            e = E('select', (c, p, self.pointed(q, t.ref())), 64, False, t.ref())
            self.emit(E('store', ('ref', e, t, (), self.typed(value, t)), 0, False, t))
            return None
        got = self.chosen(addr, n)
        if got:
            return self.store(binary('add', got[0], const(got[1])), value, n)
        pile = self.pile(addr, n)
        if pile:
            off, count = pile
            for o in range(off, count.a[0][1], 4):
                self.stack_store(o, E('lost', (('s', o), 'pile'), 32), 4)     # which of them it was is not known
            self.b.defs[f'pile {off}'], self.b.defs[f'height {off}'] = real(value), count
            return None
        kind, x, y, off = self.place(addr)
        value = real(value)
        if kind == 'stack':
            return self.stack_store(off, value, n)
        if kind == 'fixed':
            if off in self.p.usages or not self.p.l.inside(off) and not self.p.l.writable(off):
                raise Unknown('a write to fixed memory')
            return None                                                # the runtime's "already initialised" flags
        if kind not in ('obj', 'statics', 'elem', 'ref', 'local'):
            why = Unknown(f'a write into {kind}')
            if kind == 'loose':                                        # ends of several ways written as one: their variables lie in different places
                try:
                    self.by_ways([(x, 1)], str(why), True)
                except Ways as ways:
                    why.ways = ways
            raise why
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
        cells = self.s.near(self.cells(kind, x, y), off, n)
        if not cells:
            if self.unused(kind, x, y, off, n):
                return None
            why = f'no field at {off:#x} to write'
            self.other_class(x, why)
            raise Unknown(why)
        if any(self.var_struct(t) for _, _, _, t in cells):
            return self.store_var(kind, x, y, off, n, value, cells)
        if any(o < off or o + size > off + n for o, size, *_ in cells):
            return self.store_parts(kind, x, y, off, n, value, cells)
        for o, size, path, t in cells:
            v = value if size == n else self.slice(value, o - off, size, n)
            self.emit(E('store', (kind, x, y, path, self.typed(v, t)), 0, False, t))
            if len(path) > 1 or kind in ('elem', 'ref', 'local'):
                self.join_stores()

    def var_struct(self, t):
        """True for a type parameter whose build-time representative is a struct."""
        return getattr(t, 'kind', None) == 'var' and self.s.struct(t)

    def var_padding(self, t, k):
        """True when byte k of a struct type parameter's representative belongs to no field."""
        return t.of is not None and not any(a <= k < a + m for a, m, _, _ in self.s.leaves(t.of))

    def same_src(self, a, b):
        if a[0] != b[0]:
            return False
        if a[0] == 'pload':
            return a[1] == b[1] and a[4] == b[4] and (a[2] is b[2] or isinstance(a[2], E) and isinstance(b[2], E) and self.equal(a[2], b[2]) or a[2] == b[2]) and (a[3] is b[3] or isinstance(a[3], E) and isinstance(b[3], E) and self.equal(a[3], b[3]) or a[3] == b[3])
        return a == b

    def var_bytes(self, v, n, t, depth=0):
        """Per-byte provenance of `v` as `n` bytes of struct type parameter `t`, or None if unknown."""
        v = real(v)
        if depth > 16:
            return None
        if v.op == 'undef':
            return [('undef',)] * n
        if v.op == 'const':
            return [('zero',) if not (v.a >> 8 * k & 0xff) else None for k in range(n)]
        if v.op == 'fconst':
            if str(float(v.a)) == '0.0':
                return [('zero',)] * n
            return None
        if v.op == 'pload' and v.a[6] == self.s.measure(t)[0] and v.t == t and v.a[5] == n:
            key = ('pload', v.a[0], v.a[1], v.a[2], v.a[3])
            return [('src', key, v, v.a[4] + k) for k in range(n)]
        if v.op == 'load' and v.t == t and n == self.s.measure(t)[0]:
            key = ('pload', v.a[0], v.a[1], v.a[2], v.a[3])
            return [('src', key, v, k) for k in range(n)]
        if v.op == 'pparam' and v.a[3] == t and v.a[2] == n:
            return [('src', ('pparam', v.a[0]), v, v.a[1] + k) for k in range(n)]
        if v.op == 'param' and v.t == t and n == self.s.measure(t)[0]:
            return [('src', ('pparam', v.a), v, k) for k in range(n)]
        if v.op == 'vslice' and real(v.a[0]).t == t and v.a[2] == n:
            inner = real(v.a[0])
            return [('src', ('val', id(inner)), inner, v.a[1] + k) for k in range(n)]
        if v.t == t and n == self.s.measure(t)[0] and v.op not in ('pload', 'pparam', 'vslice', 'cat', 'lo', 'hi', 'tr', 'zx', 'shr', 'shl', 'or', 'and', 'bits', 'float'):
            return [('src', ('val', id(v)), v, k) for k in range(n)]
        if v.op == 'cat':
            lw = real(v.a[0]).w // 8
            if not 0 < lw < n:
                return None
            lo = self.var_bytes(v.a[0], lw, t, depth + 1)
            hi = self.var_bytes(v.a[1], n - lw, t, depth + 1)
            return lo + hi if lo is not None and hi is not None else None
        if v.op in ('bits', 'float'):
            return self.var_bytes(v.a[0], n, t, depth + 1)
        if v.op == 'lo':
            b = self.var_bytes(v.a[0], 8, t, depth + 1)
            return b[:n] if b is not None else None
        if v.op == 'hi':
            b = self.var_bytes(v.a[0], 8, t, depth + 1)
            return b[4:4 + n] if b is not None else None
        if v.op == 'tr':
            w = max(real(v.a[0]).w // 8, n)
            b = self.var_bytes(v.a[0], w, t, depth + 1)
            return b[:n] if b is not None else None
        if v.op == 'zx':
            iw = max(real(v.a[0]).w // 8, 1)
            b = self.var_bytes(v.a[0], iw, t, depth + 1)
            if b is None:
                return None
            return (b + [('zero',)] * (n - len(b)))[:n]
        if v.op == 'shr' and isc(real(v.a[1])) and not real(v.a[1]).a % 8:
            c = real(v.a[1]).a // 8
            w = max(real(v.a[0]).w // 8, n + c)
            b = self.var_bytes(v.a[0], w, t, depth + 1)
            if b is None:
                return None
            out = b[c:] + [('zero',)] * c
            return out[:n]
        if v.op == 'shl' and isc(real(v.a[1])) and not real(v.a[1]).a % 8:
            c = real(v.a[1]).a // 8
            b = self.var_bytes(v.a[0], n, t, depth + 1)
            if b is None:
                return None
            return ([('zero',)] * c + b)[:n]
        if v.op == 'or':
            a = self.var_bytes(v.a[0], n, t, depth + 1)
            b = self.var_bytes(v.a[1], n, t, depth + 1)
            if a is None or b is None:
                return None
            out = []
            for x, y in zip(a, b):
                if x is None or y is None:
                    out.append(None)
                elif x[0] == 'zero':
                    out.append(y)
                elif y[0] == 'zero':
                    out.append(x)
                else:
                    return None
            return out
        if v.op == 'and' and isc(real(v.a[1])):
            m = real(v.a[1]).a
            a = self.var_bytes(v.a[0], n, t, depth + 1)
            if a is None:
                return None
            out = []
            for k in range(n):
                byte = m >> 8 * k & 0xff
                if byte == 0:
                    out.append(('zero',))
                elif byte == 0xff:
                    out.append(a[k])
                else:
                    out.append(None)
            return out
        return None

    def store_var(self, kind, x, y, off, n, value, cells):
        """Write overlapping one or more struct type parameter fields."""
        for o, size, path, t in cells:
            lo, hi = max(o, off), min(o + size, off + n)
            m = hi - lo
            if not self.var_struct(t):
                v = value if m == n else self.slice(value, lo - off, m, n)
                self.store_parts(kind, x, y, lo, m, v, [(o, size, path, t)])
                continue
            v = value if m == n else self.slice(value, lo - off, m, n)
            if lo == o and m == size:
                whole = self.assemble_var(v, t, size)
                if whole is not None:
                    self.emit(E('store', (kind, x, y, path, whole), 0, False, t))
                    self.join_stores()
                    continue
            self.emit(E('pstore', (kind, x, y, path, lo - o, m, v), 0, False, t))
            self.join_var(kind, x, y, path, t, size)

    def whole_var_load(self, src_key, refs, t, size):
        """Emit or reuse one whole load of a struct type parameter source."""
        sk, sx, sy, sp = src_key[1:]
        block = refs[0].block
        if not all(r.block is block for r in refs):
            return None
        stmts = block.stmts
        at, last = min(r.seq for r in refs), max(r.seq for r in refs)
        for q in stmts:
            if at < q.seq < last and q.op not in ('load', 'pload', 'len'):
                if q.op in ('store', 'pstore'):
                    # Interleaved copies in either direction between a local and the heap.
                    # A byref, in contrast, could name either place.
                    dst = q.a[0]
                    heap = ('elem', 'obj', 'statics')
                    if sk == 'local' and dst in heap or dst == 'local' and sk in heap:
                        continue
                return None
        for r in refs:
            if r.op == 'load' and r.t == t:
                return r
        e = E('load', (sk, sx, sy, sp), 8 * min(size, 8), False, t)
        e.block, e.seq = block, at
        k = next((i for i, q in enumerate(stmts) if q.seq >= at), len(stmts))
        stmts.insert(k, e)
        return e

    def assemble_var_bytes(self, got, t, size, insert_load=True):
        """Given byte map {k: ('zero'|'undef'|('src', key, expr, off))}, return whole value of type t or None."""
        live = []
        for k in range(size):
            if self.var_padding(t, k):                                     # padding may also have been zero-extended
                continue
            item = got.get(k)
            if item is None or item[0] == 'undef':
                return None
            live.append((k, item))
        if not live:
            return None
        if all(item[0] == 'zero' for _, item in live):
            return const(0, 64)
        if not all(item[0] == 'src' and item[3] == k for k, item in live):
            return None
        first_key = live[0][1][1]
        if not all(self.same_src(item[1], first_key) for _, item in live):
            return None
        if first_key[0] == 'pparam':
            return E('param', first_key[1], 8 * min(size, 8), False, t)
        if first_key[0] == 'val':
            return live[0][1][2]
        if first_key[0] == 'pload':
            refs = list({id(item[2]): item[2] for _, item in live}.values())
            if len(refs) == 1 and refs[0].op == 'load' and refs[0].t == t:
                return refs[0]
            return self.whole_var_load(first_key, refs, t, size) if insert_load else None
        return None

    def assemble_var(self, v, t, size, insert_load=True):
        v = real(v)
        if v.t == t and v.op not in ('pload', 'pparam', 'vslice', 'cat', 'lo', 'hi', 'tr', 'zx', 'shr', 'shl', 'or', 'and', 'bits', 'float'):
            return v
        b = self.var_bytes(v, size, t)
        if b is None or any(x is None and not self.var_padding(t, k) for k, x in enumerate(b)):
            return None
        return self.assemble_var_bytes({k: x for k, x in enumerate(b) if x is not None}, t, size, insert_load)

    def join_var(self, kind, x, y, path, t, size):
        """Join a straight run of partial writes into one whole assignment or clear of a struct type parameter."""
        pstores = []
        for q in reversed(self.b.stmts):
            if q.op == 'pstore' and q.t == t and q.a[3] == path and self.at_place(q, kind, x, y):
                pstores.append(q)
            elif q.op in ('load', 'pload', 'store', 'pstore') and self.at_place(q, kind, x, y):
                # Vector stores may finish a neighbouring field first. Only pass it
                # when the actual byte ranges are disjoint, including explicit layouts.
                if q.a[3] == path:
                    break
                cells = self.cells(kind, x, y)
                here = [(o, n) for o, n, p, _ in cells if p == path]
                other = [(o, n) for o, n, p, _ in cells if p[:len(q.a[3])] == q.a[3]]
                if not here or not other or any(a < b + m and b < a + n for a, n in here for b, m in other):
                    break
            elif q.op not in ('load', 'pload', 'len'):
                break
        if not pstores:
            return
        got = {}
        for q in pstores:                                               # newest first
            at, m, val = q.a[4], q.a[5], q.a[6]
            bs = self.var_bytes(val, m, t)
            if bs is None:
                return
            for k in range(m):
                if bs[k] is None and not self.var_padding(t, at + k):
                    return
                if bs[k] is not None:
                    got.setdefault(at + k, bs[k])
        # Reject if an aliased copy writes over source bytes before they are read.
        live = [(k, got[k]) for k in range(size) if k in got and got[k][0] != 'undef']
        if not live:
            return
        if all(item[0] == 'src' for _, item in live) and live[0][1][1][0] == 'pload':
            key = live[0][1][1]
            if self.same_src(key, ('pload', kind, x, y, path)):
                return
        whole = self.assemble_var_bytes(got, t, size)
        if whole is None:
            return
        for q in pstores:
            self.b.stmts.remove(q)
        self.emit(E('store', (kind, x, y, path, whole), 0, False, t))
        if len(path) > 1 or kind in ('elem', 'ref', 'local'):
            self.join_stores()

    def store_parts(self, kind, x, y, off, n, value, cells):
        """A write that ends inside a field, or that a struct has fields of several sizes for: whole fields as far as they
        go, and for the rest the number with some of its bytes put in."""
        touched = {i for o, size, *_ in cells for i in range(max(o, off), min(o + size, off + n))}
        whole = sorted((c for c in cells if off <= c[0] and c[0] + c[1] <= off + n), key=lambda c: (c[0], -c[1], (self.s.simple(c[3]) in ('float', 'double')) != value.f))
        left = set(touched)
        for o, size, path, t in whole:
            if left.issuperset(range(o, o + size)):
                left -= set(range(o, o + size))
                self.emit(E('store', (kind, x, y, path, self.typed(value if size == n else self.slice(value, o - off, size, n), t)), 0, False, t))
        while left:
            a = b = min(left)
            while b in left:
                left.discard(b)
                b += 1
            around = [c for c in cells if c[0] <= a and b <= c[0] + c[1]]
            if not around and (ends := [c[0] + c[1] for c in cells if c[0] <= a < c[0] + c[1]]):      # the end of one field and the start of the next
                left.update(range(max(ends), b))
                b = max(ends)
                around = [c for c in cells if c[0] <= a and b <= c[0] + c[1]]
            number = min((c for c in around if self.s.simple(c[3]) in WHOLE), key=lambda c: c[1], default=None)
            zero = value.op == 'const' and not value.a >> 8 * (a - off) & (1 << 8 * (b - a)) - 1
            real_one = next((c for c in around if self.s.simple(c[3]) in ('float', 'double')), None) if not number else None
            if real_one:                                                    # `x = -x` turns one bit round
                o, size, path, t = real_one
                same = self.changed_part(value, kind, x, y, path, 8 * (a - o), 8 * size, (1 << 8 * (b - a)) - 1) if b - a == n else None
                if same is not None and same.op == 'xor' and isc(real(same.a[1]), 1 << 8 * size - 1):
                    self.emit(E('store', (kind, x, y, path, self.typed(E('fneg', (as_float(same.a[0]),), 8 * size, True), t)), 0, False, t))
                    continue
            if number is not None:
                self.put_in(kind, x, y, number, a, b, value, off, n)
            elif zero and around:
                self.clear_part(kind, x, y, min(around, key=lambda c: c[1]), a, b)
            else:
                raise Unknown('a write to part of a field')

    def put_in(self, kind, x, y, cell, a, b, value, off, n):
        """The bytes a to b of a number, taken from a value written at off."""
        o, size, path, t = cell
        w, shift, some = 8 * size, 8 * (a - o), (1 << 8 * (b - a)) - 1
        if value.op == 'const':
            v = const(value.a >> 8 * (a - off) & some, w)
        elif b - a in (1, 2, 4):
            v = real(value if b - a == n else self.slice(value, a - off, b - a, n))
        else:
            raise Unknown('a write to part of a field')
        same = self.changed_part(v, kind, x, y, path, shift, w, some)
        if same is None:
            old = self.emit(E('load', (kind, x, y, path), w, False, t))
            kept = binary('and', as_int(old), const((1 << w) - 1 & ~(some << shift), w))
            same = kept if isc(v, 0) else binary('or', kept, const(v.a << shift, w) if v.op == 'const' else binary('shl', zx(as_int(v), w), const(shift, 8)))
        self.emit(E('store', (kind, x, y, path, self.typed(same, t)), 0, False, t))

    def changed_part(self, v, kind, x, y, path, shift, w, some):
        """`flags |= 0x1000` changes one byte only: the number it makes of the whole field, when that was read just before."""
        if v.op not in ('or', 'and', 'xor') or real(v.a[1]).op != 'const':
            return None
        old = real(v.a[0])
        old = real(old.a[0]) if old.op == 'tr' else old
        if shift:
            if old.op != 'shr' or not isc(real(old.a[1]), shift):
                return None
            old = real(old.a[0])
        old = real(old.a[0]) if old.op == 'bits' else old
        if old.op != 'load' or old.w != w or old.a[0] != kind or old.a[3] != path or not self.at_place(old, kind, x, y):
            return None
        for q in reversed(self.b.stmts):
            if q is old:
                c = (real(v.a[1]).a & some) << shift
                return binary(v.op, old, const(c | (1 << w) - 1 & ~(some << shift) if v.op == 'and' else c, w))
            if q.op != 'load':
                return None
        return None

    def at_place(self, q, kind, x, y):
        """True for a load or store of the object, variable or class that kind, x and y name."""
        alike = lambda a, b: a is b or a == b or isinstance(a, E) and isinstance(b, E) and self.equal(a, b)
        return q.a[0] == kind and alike(q.a[1], x) and alike(q.a[2], y)

    def clear_part(self, kind, x, y, cell, a, b):
        """Zeros over some bytes of a field that holds no whole number. Compilers clear neighbouring fields with writes that
        overlap: the rest of the bytes gets its zeros just before or after."""
        o, size, path, t = cell
        have = set(range(a - o, b - o))
        for q in reversed(self.b.stmts):
            if q.op == 'load' and q.a[3] != path:
                continue
            if q.op not in ('store', 'cleared'):
                break
            if q.a[3] != path or not self.at_place(q, kind, x, y):
                if q.op == 'store' and not q.a[3]:
                    break
                continue
            if q.op == 'store':
                v = real(q.a[4])
                if isc(v, 0) or v.op == 'fconst' and str(float(v.a)) == '0.0':                                  # zero already; -0.0 is not
                    return
                break
            have |= q.a[4]
            self.b.stmts.remove(q)
            break
        if len(have) == size:
            self.emit(E('store', (kind, x, y, path, self.typed(const(0, 8 * size), t)), 0, False, t))
        else:
            self.emit(E('cleared', (kind, x, y, path, have), 0, False, t))

    def cleared_whole(self, e):
        """A field that is written as a whole right after some of its bytes were cleared."""
        for q in reversed(self.b.stmts):
            if q.op == 'cleared' and e.a[3] == q.a[3][:len(e.a[3])] and self.at_place(q, *e.a[:3]):
                self.b.stmts.remove(q)
                return
            if q.op not in ('store', 'cleared') and (q.op != 'load' or q.a[3] == e.a[3]):
                return

    def is_at(self, addr, path, n):
        kind, x, y, off = self.place(addr)
        return any(o == off and size == n and p == path for o, size, p, _ in self.cells(kind, x, y))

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
            return self.reference(self.widen(u))
        if a in l.fixed:
            return const(l.fixed[a], 64)
        if l.writable(a):
            if n == 1 or n == 4:
                return const(1, 8 * n)                                  # "already initialised" flags: initialising is the runtime's business
            k = self.r.natives[1].get(a)
            if k is not None and n == 8:                                # a function of another library, once it was looked up
                return E('native', (k,), 64)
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
        if kind == 'constrained':
            t, k, spec = v
            return E('usage', ('method', (k, spec)), 64, False, t)
        return E('usage', (kind, v), 64)

    # ---- stack -----------------------------------------------------------------------------------
    def home(self, off, n):
        """(start, type, variable) of the struct variable that some bytes of the stack belong to."""
        return next(((o, t, v) for o, (t, v) in self.housed.items() if off < o + self.s.measure(t)[0] and o < off + n and not any(map(self.follows, self.vacated.get(o, ())))), None)

    def follows(self, place):
        """True where the code now stepped through can only be reached after a point, or is after it: not by the order of the blocks."""
        b, step = place
        if self.b is b:
            return self.step_no >= step
        seen, todo = set(), [b]
        while todo:
            for q in todo.pop().next:
                if q is self.b:
                    return True
                if q not in seen:
                    seen.add(q)
                    todo.append(q)
        return False

    def vacate(self, off):
        """From here on the place holds something else: compilers use a place again once its variable is done with."""
        if any(b.loop and self.b in b.loop for b in self.blocks):
            return self.leave_home(off)
        self.vacated.setdefault(off, []).append((self.b, self.step_no))
        self.changed = True
        raise Unknown('a place on the stack with two uses')

    def leave_home(self, off):
        self.homeless.add(off)
        self.homes.pop(off, None)
        self.changed = True
        raise Unknown('a place on the stack with two uses')

    def home_read(self, home, leaf):
        o, t, var = home
        _, _, path, x = leaf
        for q in reversed(self.b.stmts[-16:]):
            if q.op == 'load' and q.a[0] == 'local' and q.a[1] == var and q.a[3] == path:
                return q
            if q.op == 'store' and q.a[0] == 'local' and q.a[1] == var:
                if q.a[3] == path:
                    return real(q.a[4])
                break
            if q.op == 'pstore' and q.a[0] == 'local' and q.a[1] == var:
                break
            if q.op not in ('load', 'pload', 'store', 'pstore'):
                break
        w, f = self.natural(x)
        return self.emit(E('load', ('local', var, t, path), w, f, x))

    def home_load(self, home, off, n):
        o, t, var = home
        at, leaves = off - o, self.s.leaves(t)
        leaf = next((r for r in leaves if r[0] == at and r[1] == n), None)
        if leaf:
            return self.home_read(home, leaf)
        for a, m, path, x in leaves:
            if self.var_struct(x) and a <= at and at + n <= a + m:
                for q in reversed(self.b.stmts[-16:]):
                    if q.op == 'store' and q.a[0] == 'local' and q.a[1] == var and q.a[3] == path:
                        return E('vslice', (real(q.a[4]), at - a, n), 8 * n, False, x)
                    if q.op in ('store', 'pstore') and q.a[0] == 'local' and q.a[1] == var:
                        break
                    if q.op not in ('load', 'pload', 'store', 'pstore'):
                        break
                return self.emit(E('pload', ('local', var, t, path, at - a, n, m), 8 * n, False, x))
        if n == 8 and off % 4 == 0:
            return join(self.stack_load(off, 4), self.stack_load(off + 4, 4))
        inner = [r for r in leaves if at <= r[0] and r[0] + r[1] <= at + n]
        if inner:
            return self.gather([(r[0], r[1], self.home_read(home, r)) for r in inner], at, n)
        big = next((r for r in leaves if r[0] <= at and at + n <= r[0] + r[1]), None)
        if big:
            return self.slice(self.home_read(home, big), at - big[0], n, big[1])
        return E('undef', ('s', off), 8 * n)

    def settle_down(self, at):
        """A number or object on the stack that changes while a try block runs: a variable, so that its handler sees the last value."""
        rows = [(off, n, v) for _, off, n, v in self.stores if off < at + 4 and at < off + n]
        if len({(off, n) for off, n, _ in rows}) != 1:
            return
        off, n, ts = rows[0][0], rows[0][1], [v.t for _, _, v in rows if v.t is not None and not isc(v, 0)]
        if off in self.homes or off in self.homeless or off in self.counters or any(off < o + self.s.measure(u)[0] and o < off + n for o, u in self.homes.items()):
            return
        if n == self.p.w and ts and all(self.s.reference(t) and not t.byref for t in ts):
            if any(v.t is None and not isc(v, 0) for _, _, v in rows):
                return
            t = functools.reduce(self.s.common, ts)
        elif any(self.s.reference(t) or self.s.pointer(t) or t.byref or self.s.struct(t) for t in ts):
            return
        else:
            t = next((x for x in ts if self.s.measure(x)[0] == n), None)
            if t is None:
                floats = all(v.f or v.op in ('const', 'fconst') for _, _, v in rows) and any(v.f for _, _, v in rows)
                t = prim({(8, True): 'double', (4, True): 'float', (8, False): 'long', (4, False): 'int', (2, False): 'short', (1, False): 'byte'}.get((n, floats), 'int'))
        self.homes[off] = t

    def home_store(self, home, off, v, n):
        o, t, var = home
        at, size = off - o, self.s.measure(t)[0]
        if n == 8 and (at < 0 or at + n > size):
            for k in (0, 4):
                self.stack_store(off + k, self.slice(v, k, 4, 8), 4)
            return
        leaves = self.s.leaves(t)
        if self.var_struct(t):
            if 0 <= at and at + n <= size:
                return self.store_var('local', var, t, at, n, v, leaves)
            if n == 8:
                for k in (0, 4):
                    self.stack_store(off + k, self.slice(v, k, 4, 8), 4)
                return
            self.leave_home(o)
        if at >= 0 and self.cut_off(leaves, at, v, n):
            self.leave_home(o)                  # something wider than the field: the struct would cut it off, so this is another use
        for a, m, path, x in leaves:
            if a >= at + n or a + m <= at:
                continue
            if self.var_struct(x):
                lo, hi = max(a, at), min(a + m, at + n)
                w = real(v if hi - lo == n else self.slice(v, lo - at, hi - lo, n))
                self.store_var('local', var, t, lo - a, hi - lo, w, [(0, m, path, x)])
                continue
            if a < at or a + m > at + n:
                self.leave_home(o)
            w = real(v if m == n else self.slice(v, a - at, m, n))
            if m == 8 and self.leftover(w, x):
                self.leave_home(o)                  # an object where the struct has a number: another variable's turn
            if m == 8 and self.s.reference(x) and (w.f or w.op == 'cat' and not all(isc(real(q), 0) or real(q).op == 'undef' for q in w.a)):
                self.vacate(o)
            if m == 8 and w.op == 'cat' and self.natural(x)[1] and not any(real(q).op in ('phi', 'undef') for q in w.a) and not all(real(q).op in ('const', 'fconst') for q in w.a):
                self.vacate(o)                  # a struct of two small fields is no double
            if w.op == 'undef' or w.op == 'cat' and all(real(q).op == 'undef' for q in w.a):
                continue
            if w.op == 'cat' and any(real(q).op == 'undef' for q in w.a):
                self.vacate(o)
            self.emit(E('store', ('local', var, t, path, self.typed(w, x)), 0, False, x))
            self.join_stores()

    def cut_off(self, leaves, at, v, n):
        """True when a write starts at a field, is wider than it and holds something where the struct has no field."""
        v = real(v)
        if n == 8 and v.op == 'cat':                                # two halves, as a copy makes them: each for itself
            return self.cut_off(leaves, at, v.a[0], 4) or self.cut_off(leaves, at + 4, v.a[1], 4)
        lost = [k for k in range(n) if not any(a <= at + k < a + m for a, m, _, _ in leaves)]
        return any(self.occupied(v) >> k & 1 for k in lost) and any(a == at and m < n for a, m, _, _ in leaves)

    def occupied(self, v):
        """Which bytes of a value may hold something, a bit for each: the others are zero or were never set."""
        v = real(v)
        if v.op == 'undef':
            return 0
        if v.op == 'const':
            return sum(1 << k for k in range(v.w // 8 or 1) if v.a >> 8 * k & 255)
        if v.op == 'zx':
            return self.occupied(v.a[0])
        if v.op == 'cat':
            return self.occupied(v.a[0]) | self.occupied(v.a[1]) << 4
        if v.op == 'or':
            return self.occupied(v.a[0]) | self.occupied(v.a[1])
        if v.op == 'and':
            c = real(v.a[1])                        # what is kept beside a byte or two just written is left over from before
            if isc(c) and c.a & mc.MASK[v.w] in {~(m << s) & mc.MASK[v.w] for m in (255, 65535) for s in range(0, v.w, 8)}:
                return 0
            return self.occupied(v.a[0]) & self.occupied(v.a[1])
        all_of_it = (1 << (v.w + 7) // 8) - 1
        if v.op == 'tr':
            return self.occupied(v.a[0]) & all_of_it
        if v.op == 'shl' and isc(real(v.a[1])) and not real(v.a[1]).a % 8:
            return self.occupied(v.a[0]) << real(v.a[1]).a // 8 & all_of_it
        return all_of_it

    def hides(self, t):
        """True for structs with fields this method cannot name."""
        return any(self.hidden_field(f) for _, _, path, _ in self.s.leaves(t) for f, _ in path)

    def hidden_field(self, f):
        return self.p.type(self.m.fields[f].type).attrs & 7 != 6 and self.m.image_of[self.p.field_owner(f)] is not self.m.image_of[self.d.declaring]

    def tucked_away(self, step):
        """True for a field this method cannot name, once reading it as a whole, through a property, did not work."""
        return self.pieces and self.hidden_field(step[0])

    def join_stores(self):
        """Fields of a struct written one after the other out of one value: the struct as a whole."""
        last = next((q for q in reversed(self.b.stmts) if q.op == 'store'), None)
        if last is None:                                                    # what was written had no bytes that count
            return
        kind, x, y, path, _ = last.a
        for cut in range(len(path)):
            t = path[cut][1]
            leaves = self.s.leaves(t) if t.value else ()
            if not leaves or len(leaves) == 1 and (not self.hides(t) or cut and self.tucked_away(path[cut - 1])):
                continue
            (below, names), front, got = self.s.below(t), path[:cut], {}
            here = lambda q: q.a[0] == kind and (q.a[1] is x or isinstance(x, E) and isinstance(q.a[1], E) and self.equal(q.a[1], x) or q.a[1] == x) and (q.a[2] is y or not isinstance(y, E) or isinstance(q.a[2], E) and self.equal(q.a[2], y))
            seen = []
            for q in reversed(self.b.stmts[-80:]):
                if q.op in ('load', 'pload'):
                    if q.a[3] and q.a[3][-1][0] in names:
                        seen.append(q)
                    continue
                if q.op != 'store':
                    break
                inside = below.get(q.a[3][cut:]) if len(q.a[3]) > cut and q.a[3][:cut] == front else None
                if inside and here(q):
                    for p in inside:
                        got.setdefault(p, q)
                    if len(got) == len(leaves):
                        break
                elif len(q.a[3]) <= cut and here(q):
                    break
                elif q.a[3] and q.a[3][-1][0] in names:
                    break
            if len(got) < len(leaves):
                continue
            leaf = {p: self.inner(q.a[4], p[len(q.a[3]) - cut:]) for p, q in got.items()}
            if any(v is None or v.op == 'undef' for v in leaf.values()):
                continue
            vals = [*leaf.values(), *(real(q.a[4]) for q in got.values())]
            first = min(q.seq for q in got.values())
            if any(q.seq > first and here(q) and not any(q is v for v in vals) for q in seen):
                continue
            keep = list(self.b.stmts)
            for q in {id(q): q for q in got.values()}.values():
                self.b.stmts.remove(q)
            v = self.build(t, [(p, leaf[p]) for _, _, p, _ in leaves])
            clear = kind == 'local' and any(self.var_struct(x) for _, _, _, x in leaves) and all(isc(v, 0) for v in leaf.values())
            if v.op == 'make' and not clear and not self.hides(t):
                self.b.stmts[:] = keep
                continue
            self.emit(E('store', (kind, x, y, front, v), 0, False, t))
            return

    def inner(self, v, path):
        """A field of a struct value."""
        v = real(v)
        if not path:
            return v
        if v.op == 'make':
            return next((real(x) for p, x in v.a[1] if p == path), None)
        x = self.type_of_path(v.t, path) if v.t is not None else None
        return E('part', (v.a[0], v.a[1] + path) if v.op == 'part' else (v, path), *self.natural(x), x) if x is not None else None

    def stack_load(self, off, n):
        if not isinstance(off, int):
            raise Unknown('a stack pointer of unknown value')
        self.seen.setdefault(self.b, []).append((False, off, n))
        home = self.housed and self.home(off, n)
        if home:
            return self.home_load(home, off, n)
        self.doubts += [(o, self.get(('s', a))) for o in self.vacated if o in self.housed and o < off + n and off < o + self.s.measure(self.housed[o][0])[0] for a in range(off // 4 * 4, off + n, 4)]
        if n == 8 and off % 4 == 0:
            return join(self.get(('s', off)), self.get(('s', off + 4)))
        if n == 4 and off % 4 == 0:
            return self.get(('s', off))
        if n < 4 and off % 4 + n <= 4:
            return tr(binary('shr', as_int(self.get(('s', off // 4 * 4))), const(8 * (off % 4), 8)), 8 * n)
        if n == 8:
            return join(self.stack_load(off, 4), self.stack_load(off + 4, 4))
        a, b = (as_int(self.get(('s', off // 4 * 4 + k))) for k in (0, 4))       # over two places
        if a.op == b.op == 'undef':
            return E('undef', ('s', off), 8 * n)
        a, b = (const(0, 32) if x.op == 'undef' else x for x in (a, b))
        return tr(binary('or', binary('shr', a, const(8 * (off % 4), 8)), binary('shl', b, const(32 - 8 * (off % 4), 8))), 8 * n)

    def stack_store(self, off, v, n):
        if not isinstance(off, int):
            raise Unknown('a stack pointer of unknown value')
        self.seen.setdefault(self.b, []).append((True, off, n))
        home = self.housed and self.home(off, n)
        if home:
            return self.home_store(home, off, v, n)
        for b in self.quiet_loops:                                      # by an address that only the loop itself loads: not seen when the loop began
            if self.b in b.loop:
                for s in range(off // 4 * 4, off + n, 4):
                    if (b.index, ('s', s)) in self.reckoned:
                        self.hints.setdefault((b.index, ('s', s)), {})['written'] = True
                        self.changed = True
        d = self.b.defs
        if self.trys:
            self.stores.append((self.b, off, n, real(v)))
        rv = real(v)
        if self.var_struct(rv.t) and rv.op not in ('pload', 'pparam', 'vslice') and off % 4 == 0:
            for o in range(0, n, 4):
                m = min(4, n - o)
                d[('s', off + o)] = E('vslice', (rv, o, m), 8 * m, False, rv.t)
            return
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
        elif n == 8:
            self.stack_store(off, low(v), 4)
            self.stack_store(off + 4, high(v), 4)
        else:                                                                   # over two places
            v, k = as_int(v), 4 - off % 4
            v = zx(v, 32) if v.w < 32 else v
            for o, m, x in ((off, k, v), (off + k, n - k, binary('shr', v, const(8 * k, 8)))):
                base, shift = o // 4 * 4, 8 * (o % 4)
                some = mc.MASK[8 * m] if 8 * m in mc.MASK else (1 << 8 * m) - 1
                old = as_int(self.get(('s', base)))
                keep = binary('and', const(0, 32) if old.op == 'undef' else old, const(~(some << shift) & mc.MASK[32], 32))
                d[('s', base)] = binary('or', keep, binary('shl', binary('and', x, const(some, 32)), const(shift, 8)))

    def spill(self, off, t, keep=False):
        """A struct on the stack as a local variable with an address; `bring` reads it back. A raising call skips
        that, so a place a handler looks at afterwards is a variable all along, whatever its type."""
        size = self.s.measure(t)[0]
        watched = off in self.wanted
        if watched and not self.s.struct(t):
            there = self.homes.get(off)
            if there is not None and self.s.measure(there)[0] == size:
                if self.alike(there, t):
                    t = there                                           # the same variable, as something else first named it
                elif self.s.reference(t) and self.s.reference(there) and self.s.derives(t, there):
                    self.homes[off] = t
                    self.changed = True
        if watched and (None in self.homeless or off in self.homeless or
                        not self.s.struct(t) and any((o != off or u != t) and off < o + self.s.measure(u)[0] and o < off + size for o, u in self.homes.items())):
            raise Unknown('a variable passed by reference in a try block that cannot be kept in one place')
        if (self.s.struct(t) or keep and getattr(t, 'kind', None) == 'var' or watched) and None not in self.homeless:
            if off in self.housed and self.housed[off][0] == t and self.home(off, self.s.measure(t)[0]):   # not once the place has another use
                return self.housed[off][1]
            there = self.homes.get(off)
            if there is not None and getattr(there, 'kind', None) == getattr(t, 'kind', None) == 'inst' and there.index == t.index and there != t:
                vague = lambda u: sum(a.name in ('object', 'System.Object') for a in u.args)
                if vague(t) < vague(there):
                    self.homes[off] = t
                    self.changed = True
                there = t
            clash = [o for o, u in self.homes.items() if there != t and off < o + self.s.measure(u)[0] and o < off + self.s.measure(t)[0]]
            if clash:
                self.leave_home(clash[0])
            if off not in self.homeless and off not in self.homes:
                self.homes[off] = t                                      # from the next pass on it is a variable all along
                self.changed = True
        rows = []
        if self.var_struct(t):
            try:
                v = self.struct_at(E('sp', off), t)
            except Unknown:
                v = None
            if v is not None:
                rows.append(((), v, t))
        else:
            for o, n, path, x in self.s.leaves(t):
                try:
                    v = self.read_leaf(self.stack_load, off + o, n, x)
                except mc.Halves:                                   # not a missing value: the next pass joins its halves
                    raise
                except Unknown:
                    continue
                if v.op != 'undef' and not (v.op == 'cat' and any(real(q).op == 'undef' for q in v.a)) and not self.leftover(v, x):
                    rows.append((path, v, x))
        self.lent += [(q, off, size) for q in self.trys if self.b in q.body]
        self.vars.append(t)
        n = len(self.vars) - 1
        if self.var_struct(t):
            if rows:
                self.emit(E('store', ('local', n, t, (), rows[0][1]), 0, False, t))
            return n
        if rows and len(rows) == len(self.s.leaves(t)) and self.s.struct(t):
            v = self.build(t, [(path, v) for path, v, _ in rows])
            if v.op != 'make' or self.hides(t):
                self.emit(E('store', ('local', n, t, (), v), 0, False, t))
                return n
        for path, v, x in rows:
            self.emit(E('store', ('local', n, t, path, v), 0, False, x))
        return n

    def leftover(self, v, t):
        """An object where a number is to be: what another variable left behind in a place on the stack that is used again. No
        number field ever holds an object, so nothing reads it; pointers can, so they stay as they are."""
        v = real(v)
        return v.t is not None and self.s.reference(v.t) and self.s.simple(t) is not None and not self.s.pointer(t)

    def bring(self, off, t, n):
        if off in self.housed and self.housed[off][1] == n:
            return
        if self.var_struct(t):
            size = self.s.measure(t)[0]
            e = self.emit(E('load', ('local', n, t, ()), 8 * min(size, 8), False, t))
            for o in range(0, size, 4):
                m = min(4, size - o)
                self.stack_store(off + o, E('vslice', (e, o, m), 8 * m, False, t), m)
            return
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
        top = real(self.get(self.conv.stack))
        if top.op != 'sp':
            raise Unknown('an argument on a stack of unknown height')
        return self.stack_load(top.a + where[1] - self.pushed, 8)

    def argument(self, t, places):
        """The value a call passes for a parameter of type t."""
        if self.s.struct(t):
            if places and places[0][0] == 'by':
                return self.struct_at(self.read(places[0][2]), t)
            parts = [(o, n if n == 4 else 8, tr(self.read(w), 32) if n == 4 and not self.read(w).f and self.read(w).op != 'cat' else self.half(self.read(w)) if n == 4 else self.read(w)) for o, n, w in places]
            if self.var_struct(t):
                v = self.assemble_var_parts(parts, t, self.s.measure(t)[0])
                if v is None:
                    # The first pass through a loop may still be missing the stride of an
                    # array pointer. Finish the pass to see its update, never emit this pass.
                    if any(b.waiting and b.loop and self.b in b.loop for b in self.blocks):
                        self.incomplete = True
                        return E('undef', 'unfinished argument', 0, False, t)
                    raise Unknown('part of a type parameter argument')
                return v
            return self.build(t, self.scatter(t, lambda o, n: self.gather_wide(parts, o, n)))
        v = self.read(places[0][2])
        if v.op == 'sp' and self.s.reference(t):                      # a value boxed on the stack, for a method of its base class
            k = self.stack_load(v.a, 8)
            if k.op == 'klass' and k.t is not None and k.t.value:
                w, f = self.natural(k.t)
                at = E('sp', v.a + 2 * self.p.w)
                x = self.struct_at(at, k.t) if self.s.struct(k.t) else self.typed(self.load(at, w // 8), k.t)
                return self.emit(E('boxed', (self.emit(E('box', (x,), 64, False, k.t)),), 64, False, prim('object')))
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

    def assemble_var_parts(self, parts, t, size):
        """Assemble a whole struct type parameter from [(offset, byte_count, expr)] pieces."""
        got = {}
        for o, n, v in parts:
            bs = self.var_bytes(v, n, t)
            if bs is None:
                return None
            for k in range(n):
                if bs[k] is not None:
                    got[o + k] = bs[k]
        return self.assemble_var_bytes(got, t, size)

    def struct_at(self, ptr, t):
        kind, x, y, off = self.place(ptr)
        if kind == 'stack':
            return self.build(t, self.scatter(t, lambda o, n: self.stack_load(off + o, n)))
        return self.build(t, self.scatter(t, lambda o, n: self.load(binary('add', ptr, const(o)), n)))

    def candidates(self, target):
        return self.p.at_code.get(target) or self.p.at_code.get(self.r.copy_of(target)) or self.p.at_code.get(self.r.thunk(target)) or (self.r.behind.get(self.r.thunk(target)) if not self.r.role.get(self.r.thunk(target)) else None) or []

    def signature(self, k, cls=(), own=()):
        d = self.m.methods[k]
        t = self.m.types[d.declaring]
        owner = Type('inst' if cls else 'def', self.p.full[t.i], t.i, tuple(cls), value=bool(t.bits & 1))
        ts = ([] if d.flags & 0x10 else [owner.ref() if owner.value else owner]) + [self.s.put(self.p.type(self.m.params[d.parameterStart + j].type), cls, own) for j in range(d.parameterCount)]
        return owner, ts, self.s.put(self.p.type(d.returns), cls, own)

    def follow(self, a):
        """Do what a small function does right here: for code that many methods share, when it does not matter which is meant."""
        code = [c for c in self.r.code(self.r.thunk(a)) if c[2] not in ('nop', 'int3', 'endbr64')]
        end = next((i for i, c in enumerate(code) if c[2] == 'ret'), None)
        if self.conv.stack != 'rsp' or end is None or end > 24 or any(c[2] in ('call', 'push', 'pop', 'leave') or c[2][0] == 'j' or 'rsp' in c[3].replace('[rsp', '[') or 'rbp' in c[3] for c in code[:end]):
            return False
        here, sp = self.insn, real(self.get('rsp'))
        if sp.op != 'sp' or not isinstance(sp.a, int):
            return False
        self.b.defs['rsp'] = E('sp', sp.a - self.pushed)
        for c in code[:end]:
            self.insn = c
            self.step(*c)
        self.insn, self.b.defs['rsp'] = here, sp
        return True

    def named(self):
        """The method a function without a name must be: generic ones are handed their own description after their arguments."""
        for i in range(len(self.conv.ints)):
            try:
                v = real(self.get(self.conv.ints[i]))
            except Unknown:
                return None
            if v.op == 'undef':
                continue
            if v.op == 'usage' and v.a[0] == 'method' and v.a[1][1] is not None and v is not self.about:
                k, cls, own = self.p.spec(v.a[1][1])
                _, ts, back = self.signature(k, cls, own)
                places, _ = self.conv.arguments([*ts, prim('System.IntPtr')], back)
                if places[-1][0][2] == ('r', self.conv.ints[i]):
                    return k, cls, own, v.t
                return None
        return None

    def invoker(self, a):
        """A virtual or interface call the compiler moved out of line: slot, [interface,] object and arguments are handed on."""
        text = ' '.join(c[3] for c in self.r.code(a) if '[' in c[3])
        for h in (0, 1):                                                       # after the place for the result, if there is one
            try:
                slot, x, y = (real(self.get(r)) for r in self.conv.ints[h:h + 3])
            except (Unknown, ValueError):
                return None
            if slot.op == 'usage' and slot.a[0] == 'method' and slot.a[1][1] is not None and hex(self.at['interfaces']) in text:     # a generic method: it is named as a whole
                k, cls, own = self.p.spec(slot.a[1][1])
                if own and self.m.types[self.m.methods[k].declaring].flags & 0x20 and (self.conv.arguments([prim('System.IntPtr'), *self.signature(k, cls, own)[1]], self.signature(k, cls, own)[2])[1] is not None) == bool(h):
                    return k, cls, own, (prim('System.IntPtr'),)
            while slot.op in ('zx', 'tr'):
                slot = real(slot.a[0])
            if slot.op != 'const' and self.nil(slot):                          # the register was just compared with zero
                slot = const(0)
            if hex(self.at['interfaces']) in text or hex(self.at['virtual']) in text:
                for v in (slot, x):                                            # one call for several: each way has its own
                    if v.op == 'phi' and isinstance(v.a, dict) and {real(w).op for _, w in v.a['args']} <= {'const', 'klass'}:
                        self.by_ways([(v, 1)], f'a function of the runtime at {a:#x}', True)
            if slot.op != 'const' or slot.a > 0xfff:
                continue
            if x.op == 'klass' and x.t.kind in ('def', 'inst') and self.m.types[x.t.index].flags & 0x20 and hex(self.at['interfaces']) in text:
                k = next((k for k in self.methods_of(x.t) if self.m.methods[k].slot == slot.a), None)
                got = (k, x.t.args, (), (INT, prim('System.IntPtr')))
            elif x.t is not None and self.s.reference(x.t) and hex(self.at['virtual']) in text:
                got = (*self.virtual(self.sharper(x), slot.a), (INT,))
            else:
                continue
            if got[0] is not None:
                _, ts, back = self.signature(*got[:3])
                if (self.conv.arguments([*got[3], *ts], back)[1] is not None) == bool(h):
                    return got
        return None

    def nothing(self, rows):
        """Which empty method is called: the constructor of an object's class or base class, or the only one its class has."""
        o = real(self.get(self.conv.ints[0]))
        if o.t is None or not self.s.reference(o.t):
            return None
        name = lambda k: self.m.string(self.m.methods[k].name)
        own = [k for k in self.methods_of(o.t) if self.m.methods[k].parameterCount == 0 and name(k) == '.ctor'] if o.t.kind in ('def', 'inst') or o.t == prim('object') else []
        if o.op == 'new':
            if not own:
                return None
            shared = self.p.shared.get(own[0])
            code, filled = self.p.code_of.get(own[0], shared[0][0] if shared else None), any(q.op == 'store' and q.a[0] == 'obj' and real(q.a[1]) is o for b in self.blocks for q in b.stmts if b.done or b is self.b)
            if own[0] in {q for q, _ in rows} or not filled and (code is None or self.r.empty(code)):
                return own[0], o.t.args, ()
            return next(k for k in self.methods_of(prim('object')) if name(k) == '.ctor'), (), ()     # its own is part of this method and ends with that of System.Object
        if o.op == 'param' and o.a == 0 and name(self.k) == '.ctor' and not self.static and not self.based:
            up = self.s.parent(self.me)
            if up is not None:
                k = next((k for k in self.methods_of(up) if self.m.methods[k].parameterCount == 0 and name(k) == '.ctor'), None)
                if k is not None and (k in {q for q, _ in rows} or self.r.empty(self.p.code_of.get(k, 0))):
                    self.based = True
                    return k, up.args, ()
        fits = [(k, o.t.args, ()) for k, spec in rows if spec is None and self.m.methods[k].declaring == o.t.index and not self.m.methods[k].flags & 0x10 and name(k) != '.ctor']
        return fits[0] if len(fits) == 1 else None

    def rank(self, k):
        """Among methods with the same code: public before hidden, current before obsolete, declared first."""
        d = self.m.methods[k]
        image = self.m.image_of[d.declaring]
        rows = self.p.attributes_of(image).get(d.token, ())
        old = any(self.p.full[self.m.methods[c].declaring] == 'System.ObsoleteAttribute' for c, *_ in rows)
        i, shown = d.declaring, d.flags & 7 == 6
        while i is not None and shown:
            shown = self.m.types[i].flags & 7 in (1, 2)
            i = self.p.outer.get(i)
        return 0 if shown else 1 if image is self.m.image_of[self.d.declaring] else 2, old, k

    def nameless(self, k):
        """True when the source of this method could not have called k by name."""
        d = self.m.methods[k]
        name = self.m.string(d.name)
        if '<' in name or '.' in name and name not in ('.ctor', '.cctor'):     # made by the compiler, or a way to reach it through an interface only
            return True
        image, mine = self.m.image_of[d.declaring], self.m.image_of[self.d.declaring]
        inside = image is mine
        if not inside:
            seen = self.p.sees(mine.assembly)
            if seen is not None and image.assembly not in seen:
                return True
            inside = self.m.string(mine.name).removesuffix('.dll') in self.p.friends(image)
        around, i = [], self.d.declaring
        while i is not None:
            around.append(i)
            i = self.p.outer.get(i)
        bases, t = set(), self.me
        while t is not None:
            bases.add(t.index)
            t = self.s.parent(t)

        def let(access, i):                                                  # the six kinds of access, of a member of type i
            derived = i in bases
            return access == 6 or i in around or access == 3 and inside or access == 4 and derived or access == 5 and (inside or derived) or access == 2 and inside and derived
        i = d.declaring
        if not let(d.flags & 7, i):
            return True
        while i is not None:
            up, v = self.p.outer.get(i), self.m.types[i].flags & 7
            if up is None:
                if not (v == 1 or inside):
                    return True
            elif not let({2: 6, 3: 1, 4: 4, 5: 3, 6: 2, 7: 5}.get(v, 1), up):
                return True
            i = up
        return False

    def unset(self, k):
        """How many places that a call of k fills hold nothing: its arguments, and the description after them, which is nothing for a plain method."""
        _, ts, back = self.signature(k)
        places, _ = self.conv.arguments([*ts, prim('System.IntPtr')], back)
        out = 0
        for n, at in enumerate(places):
            try:
                v = real(self.read(at[0][2]))
            except Unknown:
                out += 1
                continue
            out += v.op == 'undef' or n == len(ts) and not (v.op == 'const' and v.a == 0 or v.op == 'usage')
        return out

    def told(self, k):
        """The forms of a generic method that the lookup tables of this one mention."""
        d, out = self.d, {}
        image = self.m.image_of[d.declaring]
        rows = self.p.contexts.get(self.m.string(image.name), ({}, 0))[0]
        _, (_, cls, own) = self.about.a[1] if self.about else (0, (0, (), ()))
        for token in (d.token, self.m.types[d.declaring].token):
            for i in range(rows.get(token, (0, 0))[1]):
                u = self.p.context(image, token, i, cls, own, self.s.put)
                if u is not None and u[0] == 'method' and u[1][0] == k:
                    out[self.key_of(u)] = (k, *self.p.spec(u[1][1])[1:])
        return list(out.values())

    def kinds_at(self, ptr):
        """The structs that begin at an address, or None when what lies there does not say."""
        try:
            kind, x, y, off = self.place(ptr)
            if kind == 'stack':
                if not isinstance(off, int) or off % 4 or self.housed and self.home(off, 4):
                    h = self.housed and self.home(off, 4)
                    return {h[1]} if h and h[0] == off else None
                v = real(self.get(('s', off)))
                while v.op in ('lo', 'tr', 'zx', 'float', 'bits'):
                    v = real(v.a[0])
                if v.op not in ('part', 'load') or v.op == 'load' and v.a[0] == 'elem' and not v.a[3]:
                    return None
                path, root, at = v.a[-1], v.a[0].t if v.op == 'part' else self.root_type(v.a), 0
            elif kind not in ('obj', 'ref', 'statics', 'elem', 'local', 'unboxed') or kind == 'ref' and y is None:
                return None
            else:
                got = next(((o, path) for o, _, path, _ in self.cells(kind, x, y) if o == off), None)
                if got is None:
                    return None
                path, root, at = got[1], self.root_type((kind, x, y, got[1])), 0
        except Unknown:
            return None
        out = set()
        for i in range(len(path) + 1):                                   # the struct that field i lies in, if nothing lies before the field
            t = path[i][1] if i < len(path) else None
            if t is not None and self.s.struct(t) and next((o for o, _, p, _ in self.s.leaves(t) if p == path[i:]), 1) == 0:
                out.add(t)
        return out or None

    def next_ones(self, where):
        """The structs whose methods can be what this call and those after it do with one place on the stack, one property after the other."""
        code, i = self.b.code, self.step_no
        if where[0] != 'r' or not code[i][2].startswith('call'):
            return None
        table = self.r.__dict__.setdefault('on_one_place', {})
        if code[i][0] in table:
            return table[code[i][0]]
        sets = lambda q: re.match(rf'{where[1]}, \[', q[3]) and q[2] == 'lea'
        at = next((q[3] for q in reversed(code[:i]) if sets(q) or q[2].startswith('call')), '')
        found, there = None, at
        for q in code[i:] if at.startswith(f'{where[1]}, [') else ():
            if sets(q):
                there = q[3]
            elif q[2].startswith('call'):
                if there == at and q[3].startswith('0x'):
                    owners = {self.signature(k)[0] for k, s in self.candidates(int(q[3], 16)) or () if s is None and not self.m.methods[k].flags & 0x10}
                    owners = {t for t in owners if t.value}
                    if not owners or found is not None and not found & owners:
                        break                                          # the place is something else from here on
                    found = owners if found is None else found & owners
                there = None
        table[code[i][0]] = found
        return found

    def waits(self, k):
        """False when it is this method's turn: an attribute's constructor is called first, and once."""
        o = self.read(self.conv.arguments(*self.signature(k)[1:])[0][0][0][2])
        made = any(q.op == 'call' and real(q.a[3][0]) is o for b in self.blocks for q in b.stmts if q.op == 'call' and q.a[3])
        return made == (self.m.string(self.m.methods[k].name) == '.ctor')

    def made_as_another(self, k):
        """True for a constructor of a type that the new object it is called on does not have."""
        if self.m.methods[k].flags & 0x10 or self.m.string(self.m.methods[k].name) != '.ctor':
            return False
        owner, ts, back = self.signature(k)
        if owner.value:
            return False
        try:
            o = real(self.read(self.conv.arguments(ts, back)[0][0][0][2]))
        except Unknown:
            return False
        return o.op == 'new' and o.t is not None and not self.s.derives(o.t, owner)

    def given(self, k):
        """True when a struct that a method takes by address is one of that very type."""
        _, ts, back = self.signature(k)
        places, _ = self.conv.arguments(ts, back)
        for t, at in zip(ts, places):
            if self.s.struct(t) and at[0][0] == 'by':
                try:
                    there = self.kinds_at(self.read(at[0][2]))
                except Unknown:
                    continue
                if there and t in there:
                    return True
        return False

    def looks(self, k):
        """False when an argument is plainly of another type than the method takes."""
        _, ts, back = self.signature(k)
        places, _ = self.conv.arguments(ts, back)
        for t, at in zip(ts, places):
            try:
                v = real(self.read(at[0][2]))
                if self.s.struct(t):
                    if at[0][0] == 'by':
                        v = real(self.load(v, 4))
                        while v.op in ('lo', 'hi', 'tr', 'zx'):
                            v = real(v.a[0])
                        o = real(v.a[0]).t if v.op == 'part' else None
                        if o is not None and self.s.struct(o) and o.plain() != t.plain():
                            return False
                    elif self.an_object_for_a_number(t, at):
                        return False
                    continue
            except Unknown:
                continue
            if v.t is None or t.byref or v.t.byref:
                continue
            if self.s.reference(t) != self.s.reference(v.t) and v.op != 'const':
                return False
            if self.s.reference(t) and self.s.reference(v.t) and t != prim('object') and v.t != prim('object') and not self.s.derives(v.t, t) and not self.s.derives(t, v.t) and not self.m.types[t.index].flags & 0x20:
                return False
        return True

    def an_object_for_a_number(self, t, at):
        """True when a register holds an object where the struct that a method takes has a plain number."""
        for o, n, where in at:
            x = next((x for a, m, _, x in self.s.leaves(t) if a == o and m == n), None)
            if x is None or self.s.simple(x) not in ('long', 'ulong'):
                continue
            v = real(self.read(where))
            if v.op != 'const' and v.t is not None and v.t.kind != 'var' and not v.t.byref and self.s.reference(v.t):
                return True
        return False

    def misfit(self, t, at):
        """An argument that cannot be of this type: the address of something on the stack where an object or a number belongs."""
        if self.s.struct(t) or self.s.pointer(t) or t.byref or at[0][2][0] != 'r' or t.name in ('System.IntPtr', 'System.UIntPtr') or t.kind == 'var':
            return False
        try:
            v = self.read(at[0][2])
            if v.op != 'sp' or not isinstance(v.a, int):
                return False
            if self.s.reference(t):                                        # a value boxed on the stack is an object too
                k = real(self.stack_load(v.a, 8))
                return not (k.op == 'klass' and k.t is not None and k.t.value and (t.name in ('object', 'System.Object') or self.s.derives(k.t, t)))
        except Unknown:
            return False
        return self.s.simple(t) is not None

    def described(self, x):
        """The methods whose descriptions a value can be, by the way taken."""
        out, todo, seen = set(), [real(x)], set()
        while todo:
            x = todo.pop()
            if id(x) not in seen:
                seen.add(id(x))
                if x.op == 'phi':
                    todo += [real(v) for _, v in x.a['args']]
                elif x.op == 'usage' and x.a[0] == 'method':
                    out.add(x.a[1][0])
        return out

    def only_fit(self, fits):
        """A method called on a place on the stack that nothing is known about yet, such as a constructor: the only one that can take
        these arguments. No description where one would be is what a method without type parameters gets."""
        for k, cls, own in fits:
            owner, ts, back = self.signature(k, cls, own)
            places, _ = self.conv.arguments([*ts, prim('System.IntPtr')], back)
            try:
                o, mark = self.read(places[0][0][2]), real(self.read(places[-1][0][2]))
            except Unknown:
                return []
            if self.m.methods[k].flags & 0x10 or not owner.value or o.op != 'sp' or mark.op != 'const' or mark.a:
                return []
        left = [f for f in fits if self.looks(f[0])]
        told = left and any(self.s.reference(t) and real(self.read(at[0][2])).t is not None for k in (left[0][0],) for t, at in
                            zip(self.signature(k)[1][1:], self.conv.arguments(self.signature(k)[1], self.signature(k)[2])[0][1:]))
        return left if len(left) == 1 and told else []

    def choose(self, rows):
        """Which of the methods that share this code is meant: the last argument says so, or the object it is called on."""
        fits, hidden = [], []
        for k, spec in rows:
            if self.solid and spec is not None:
                try:
                    spec = self.widen(('method', (k, spec)))[1][1]
                except Unknown:
                    continue
            d, cls, own = self.p.spec(spec) if spec is not None else (k, (), ())
            owner, ts, back = self.signature(k, cls, own)
            places, _ = self.conv.arguments([*ts, prim('System.IntPtr')], back)
            if self.conv.stack == 'rsp' and any(self.misfit(t, at) for t, at in zip(ts, places)):
                continue
            try:
                mark = self.read(places[-1][0][2])
            except Unknown:
                mark = None
            if mark is not None and mark.op == 'phi' and k in self.described(mark):
                self.by_ways([(mark, 1)], f'code shared by {len(rows)} methods', True)     # one call for two: a description for each way to it
            if mark is not None and mark.op == 'usage' and mark.a[0] == 'method' and mark is not self.about:   # what this method was told, left in its register, says nothing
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
        if fits and len(fits) + len(hidden) > 1:                           # an object that was made just now says which constructor it can be
            fits = [f for f in fits if not self.made_as_another(f[0])]
        if len(fits) > 1:
            better, maybe = [], []
            for k, cls, own in fits:
                owner, ts, _ = self.signature(k)
                if self.m.methods[k].flags & 0x10:
                    continue
                o = self.read(self.conv.arguments(ts, self.signature(k)[2])[0][0][0][2])
                t = real(o.a[0]).t if o.op == 'boxed' and real(o.a[0]).op == 'box' else o.t
                there = self.kinds_at(o) if owner.value and (o.t is None or self.s.pointer(o.t)) else None
                if there is not None:
                    if owner in there:
                        better.append((k, cls, own))
                    continue
                if not owner.value and t is not None and (t.name in ('object', 'System.Object') or self.s.reference(t) and self.s.derives(owner, t)):
                    maybe.append((k, cls, own))                          # nothing speaks against it
                if o.op == 'boxed' and t is not None and self.s.derives(t, owner):
                    better.append((k, cls, own))
                    continue
                if o.op == 'sp' and isinstance(o.a, int):
                    h = self.housed and self.home(o.a, 1)
                    if h and h[0] == o.a and h[1] == owner or not h and owner.value and self.next_ones(self.conv.arguments(ts, self.signature(k)[2])[0][0][0][2]) == {owner}:
                        better.append((k, cls, own))
                elif o.t is not None and (o.t.plain() == owner or self.s.reference(o.t) and self.s.derives(o.t, owner)):
                    better.append((k, cls, own))
            fits = better or maybe or self.only_fit(fits) or [f for f in fits if self.m.methods[f[0]].flags & 0x10]
            if len(fits) > 1:                                              # the linker keeps one copy of equal code: any of these does the same
                order = lambda k: (self.slots is not None and self.waits(k), self.nameless(k), self.unset(k), *self.rank(k))
                fits = sorted((f for f in fits if self.looks(f[0])), key=lambda f: order(f[0]))
                kinds = {self.signature(f[0])[2] for f in fits}
                if len(kinds) > 1:                                         # structs of the same shape: what the argument is taken from tells them apart
                    sure = [f for f in fits if self.given(f[0])]
                    fits = sure or fits
                    kinds = {self.signature(f[0])[2] for f in fits}
                    if all(self.s.struct(t) for t in kinds) and len({tuple((o, n, self.natural(x)) for o, n, _, x in self.s.leaves(t)) for t in kinds}) == 1:
                        kinds = {self.signature(fits[0][0])[2]}              # the same numbers in the same places
                if len(kinds) > 1 and (not all(self.s.simple(t) for t in kinds) or len({self.natural(t) for t in kinds}) > 1):
                    raise Unknown(f'code shared by {len(rows)} methods')
                self.same_code += len(fits) > 1
                fits = fits[:1]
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
            if not fits:                                                   # or what this method can look up: the compiler leaves out a description nobody reads
                told = [r for k in {k for k, _, _ in hidden} for r in self.told(k)]
                fits = told if len(told) == 1 else []
            if not fits and len(hidden) == 1 and not any(a.name in ('object', 'System.Object') for a in (*cls, *own)):
                fits = hidden
        if len(fits) != 1:
            raise Unknown(f'code shared by {len(rows)} methods')
        return fits[0]

    def call(self, target, tail=False):
        target = real(target)
        self.pushed = 0 if tail or self.conv.stack != 'rsp' else 8         # a call puts the way back below the arguments
        if target.op == 'native':
            return self.invoke(target.a[0], (), (), False)
        if target.op == 'const':
            role = self.r.what(target.a)
            rows = self.candidates(target.a)
            if self.trys and not rows and self.unwinder(target.a, role):
                return None
            if role and not rows:
                return self.runtime(role, target.a)
            if not rows and self.r.name(target.a) in MATH:
                return self.mathematics(self.r.name(target.a))
            if self.r.name(target.a) in ('modf', 'modff') and all(self.m.string(self.m.methods[q[0]].name) == 'ModF' for q in rows):
                return self.two_parts(self.r.name(target.a) == 'modff')
            if not rows:
                k = self.named()
                if k:
                    return self.invoke(*k[:3], k[3] is not None, on=k[3])
                if self.r.ends_here(target.a) and self.r.fails(target.a) in self.p.find:       # nothing was checked: the code just ends in this error
                    self.b.term = ('fail', self.r.fails(target.a))
                    return None
                k = self.invoker(target.a)
                return self.invoke(*k[:3], True, before=k[3]) if k else self.helper(target.a)
            k = self.named()
            if k and k[3] is not None and self.resolves_constrained(k[3], *k[:3], rows):
                return self.invoke(*k[:3], True, on=k[3])
            if self.r.empty(target.a) and len(rows) > 1:
                k = self.nothing(rows)
                if k is None:                                              # one of many empty methods: nothing happens either way
                    self.clobber()
                    return None
                return self.invoke(*k, False)
            try:
                k = self.choose(rows)
            except Unknown as e:
                if not self.follow(target.a):
                    self.look_into(target.a, str(e))
                    raise
                return self.b.defs.get(self.conv.result[0])
            return self.invoke(*k, False)
        if target.op == 'code':
            u = target.a[0]
            k, spec = u.a[1]
            d, cls, own = self.p.spec(spec) if spec is not None else (k, (), ())
            return self.invoke(k, cls, own, u.t is not None, on=u.t)
        if target.op == 'kfield' and real(target.a[0]).op == 'objklass' and target.a[1] >= self.at['virtual']:
            o = real(real(target.a[0]).a[0])
            t = self.sharper(o) if o.t is not None else None
            slot, odd = divmod(target.a[1] - self.at['virtual'], 2 * self.p.w)
            if odd or t is None:
                raise Unknown('a virtual call without a type')
            if any(target.a[2:]):
                return self.either(t, slot, target.a[2])
            return self.invoke(*self.virtual(t, slot), True)
        if target.op == 'load' and target.a[3] and self.m.string(self.m.fields[target.a[3][-1][0]].name) == 'invoke_impl':
            o = real(target.a[1])
            k = next((k for k in self.methods_of(o.t) if self.m.string(self.m.methods[k].name) == 'Invoke'), None)
            if k is None:
                raise Unknown('a call through a delegate of unknown type')
            self.delegate = o
            return self.invoke(k, o.t.args, (), True, this=o)
        if target.op == 'kfield' and self.generic_virtual(target):
            return None
        if target.op in ('kfield', 'phi'):
            if self.interface(target):
                return None
        if target.op in ('kfield', 'phi', 'code') and self.conv.stack == 'rsp':
            self.by_ways([(target, 1)], 'a call to a computed address', True)
        raise Unknown(f'a call to a computed address ({target.op})')

    def either(self, t, slot, terms):
        """A call of one of two virtual methods: a condition was turned into a distance between their places in the table."""
        x, k = terms[0]
        x, size = real(x), 2 * self.p.w
        y, scale = x, k
        while y.op == 'zx' or y.op == 'shl' and isc(real(y.a[1])) and real(y.a[1]).a < 16 and mc.known_bits(y.a[0]) <= 8:
            scale, y = scale << real(y.a[1]).a if y.op == 'shl' else scale, real(y.a[0])
        if len(terms) == 1 and x.op == 'select' and all(isc(real(v)) for v in x.a[1:]):
            c, steps = x.a[0], [real(v).a * k for v in x.a[1:]]
        elif len(terms) == 1 and (y.w == 1 or y.t is not None and self.s.simple(y.t) == 'bool'):
            c, steps = y if y.w == 1 else compare('ne', y, const(0, y.w)), [scale, 0]
        else:
            v = y                                                           # the place comes from the class's list of interfaces
            while v.op in ('sx', 'zx', 'tr') or v.op == 'add' and isc(real(v.a[1])):
                v = real(v.a[0])
            if not self.slow and v.op == 'kfield' and v.a[1] == self.p.w and real(v.a[0]).op == 'kfield' and real(v.a[0]).a[1] == self.at['interfaces']:
                raise Slow('a virtual call whose method depends on a number')
            raise Unknown('a virtual call whose method depends on a number')
        if any(n % size for n in steps):
            raise Unknown('a virtual call without a type')
        first, second = (self.virtual(t, slot + n // size) for n in steps)
        shape = [(ts[1:], back) for _, ts, back in (self.signature(*first), self.signature(*second))]
        if shape[0] != shape[1] or any(self.m.methods[q[0]].flags & 0x10 for q in (first, second)):
            raise Unknown('a call of one of two methods that take different things')
        before = len(self.b.stmts)
        got = self.invoke(*first, True)
        e = next(q for q in self.b.stmts[before:] if q.op == 'call' and q.a[0] == first[0])
        rows = [E('call', e.a, e.w, e.f, e.t), E('call', (second[0], self.signature(*second)[0], tuple(second[2]), *e.a[3:]), e.w, e.f, e.t)]
        for q in rows:
            q.block, q.seq = e.block, e.seq
        e.op, e.a = 'either', (c, *rows)
        return got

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

    def two_parts(self, single):
        """`modf` of the C library: what is behind the point comes back, what is before it goes to an address. The runtime
        rounds with it. An endless number leaves 0 there but NaN with `x % 1`, so il.py takes the first only where that
        makes no difference."""
        r, to, w = self.conv.vecs[0], real(self.get(self.conv.ints[self.conv.stack == 'rsp' and self.p.l.windows])), 32 if single else 64
        x = as_float(self.get(f'{r}.0') if single else join(self.get(f'{r}.0'), self.get(f'{r}.1')))
        rows = E('math', ('Truncate', x), w, True), E('math', ('%1', x, E('fconst', 1.0, w, True)), w, True)
        for e in rows:
            e.block, e.seq = self.b, self.seq
        self.clobber()
        self.store(to, rows[0], w // 8)
        self.write(('x', r, 0), rows[1])

    def methods_of(self, t):
        if t.kind == 'prim':
            t = Type('def', FULL[t.name], self.p.find[FULL[t.name]])
        if t.kind == 'var':
            return self.methods_of(self.s.bound(t))
        d = self.m.types[t.index]
        return range(d.methodStart, d.methodStart + d.methodCount)

    def virtual(self, t, slot):
        if t.kind == 'prim':
            t = Type('def', {'string': 'System.String', 'object': 'System.Object'}[t.name], self.p.find[{'string': 'System.String', 'object': 'System.Object'}[t.name]])
        if t.kind == 'var':
            return self.virtual(self.s.bound(t), slot)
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

    def resolves_constrained(self, t, k, cls, own, rows):
        """True when `rows` holds the method that `t` resolves (k, cls, own) to."""
        if t.kind == 'var' and t.of is None:
            return any(r == k for r, _ in rows)
        if own:
            return False
        s = self.solid_of(t)
        if s.kind == 'prim':
            name = FULL.get(s.name)
            if name is None or name not in self.p.find:
                return False
            s = Type('def', name, self.p.find[name], value=s.value)
        if s.kind not in ('def', 'inst'):
            return False
        d = self.m.methods[k]
        i, up, slot = d.declaring, self.m.types[s.index], d.slot
        if self.m.types[i].flags & 0x20:
            offs = [self.m.interface_offsets[x] for x in range(up.offsetsStart, up.offsetsStart + up.offsetsCount)]
            offs = [(self.s.put(self.p.type(x), s.args), off) for x, off in offs]
            fits = {off for x, off in offs if x.index == i and [self.s.regular(a) for a in x.args] == [self.s.regular(self.solid_of(a)) for a in cls]}
            if len(fits) != 1:
                return False
            slot += fits.pop()
        try:
            got, _, _ = self.virtual(s, slot)
        except Unknown:
            return False
        return any(r == got for r, _ in rows)

    def constrained(self, t, k, cls, own):
        """The method that a struct of a known type has in place of one of an interface or of Object."""
        if t.kind == 'var':
            return 'constrained', (t, k, (k, tuple(cls), tuple(own)))
        d = self.m.methods[k]
        i, up = d.declaring, self.m.types[t.index] if t.kind in ('def', 'inst') else None
        if up is None or not t.value or own:
            raise Unknown('a method that depends on a type parameter')
        slot = d.slot
        if self.m.types[i].flags & 0x20:
            rows = [self.m.interface_offsets[x] for x in range(up.offsetsStart, up.offsetsStart + up.offsetsCount)]
            rows = [(self.s.put(self.p.type(x), t.args), off) for x, off in rows]
            fits = {off for x, off in rows if x.index == i and [self.s.regular(a) for a in x.args] == [self.s.regular(a) for a in cls]}
            if len(fits) != 1:
                raise Unknown('an interface that a type does not name')
            slot += fits.pop()
        got, args, _ = self.virtual(t, slot)
        if self.m.methods[got].declaring != t.index:                       # inherited, so the struct is boxed for it
            raise Unknown('a method that a struct inherits')
        if self.m.methods[got].flags & 7 != 6 and self.m.image_of[t.index] is not self.m.image_of[self.d.declaring]:
            return 'constrained', (t, k, (k, tuple(cls), tuple(own)))
        return 'method', (got, (got, tuple(args), ()))

    def generic_virtual(self, target):
        """A virtual call of a generic method: the runtime is asked for the one that belongs to the object. From Unity 2021.2 on
        a method has a second address for that, and its place in the table of the object is looked up in it."""
        found = real(target.a[0])
        if found.op != 'helper' or target.a[1] not in ((0, self.p.w) if self.m.version >= 29 else (0,)) or any(target.a[2:]):
            return False
        for o, mark in itertools.permutations([real(v) for v in found.a[1][:2]]):
            if mark.op != 'usage' or mark.a[0] != 'method' or mark.a[1][1] is None:
                continue
            k, cls, own = self.p.spec(mark.a[1][1])
            d = self.m.methods[k]
            if not own or not d.flags & 0x40:
                return False
            through = self.m.types[d.declaring].flags & 0x20
            if through and mark is real(found.a[1][0]):                        # one function that is given the method and the object
                if target.a[1]:
                    return False
            elif o.op != 'kfield' or o is not real(found.a[1][0]):
                return False
            elif through:                                                      # through an interface, whose name the slow way to find it has
                slow = next((h for h in self.asked(o) if h.op == 'helper' and len(h.a[1]) >= 2 and real(h.a[1][1]).op == 'klass'), None)
                if slow is None or real(slow.a[1][1]).t.index != d.declaring:
                    return False
                slow.op = 'helped'
            elif real(o.a[0]).op != 'objklass' or not self.its_place(o, mark):
                return False
            found.op = 'helped'
            self.invoke(k, cls, own, True)
            return True
        return False

    def its_place(self, o, mark):
        """Whether an entry of an object's method table is the one a method names: as a number, or read from the method."""
        rest = [q for q in o.a[2:] if q]
        if not rest:
            return o.a[1] >= self.at['virtual']
        if len(rest) != 1 or len(rest[0]) != 1 or o.a[1] != self.at['virtual'] + self.p.w:
            return False
        x, times = real(rest[0][0][0]), rest[0][0][1]
        while x.op in ('zx', 'sx', 'tr', 'lo') or x.op == 'shl' and isc(real(x.a[1])):
            times <<= real(x.a[1]).a if x.op == 'shl' else 0
            x = real(x.a[0])
        return times == 2 * self.p.w and x.op == 'kfield' and self.equal(real(x.a[0]), mark)

    def asked(self, e):
        """The values an address in the runtime's own data was found with."""
        seen, todo = set(), [e]
        while todo:
            e = real(todo.pop())
            if id(e) not in seen:
                seen.add(id(e))
                yield e
                if e.op == 'phi':
                    todo += [x for _, x in e.a['args']]
                elif e.op == 'kfield':
                    todo.append(e.a[0])
                elif e.op in ('add', 'select', 'zx'):
                    todo += [x for x in e.a if isinstance(x, E)]

    def interface(self, target):
        """A call through an interface: the slow way to find the method names object, interface and slot."""
        found = None
        for e in self.asked(target):
            args = [real(x) for x in e.a[1]] if e.op == 'helper' else ()
            if len(args) >= 3 and args[1].op == 'klass' and args[2].op in ('const', 'zx'):
                found = e
                break
        if found is None:
            return False
        obj, it, slot = real(found.a[1][0]), real(found.a[1][1]).t, real(found.a[1][2]).a
        k = next((k for k in self.methods_of(it) if self.m.methods[k].slot == slot), None)
        if k is None:
            raise Unknown('an interface method without a place')
        found.op = 'helped'
        self.invoke(k, it.args, (), True)
        return True

    def left_over(self, v, t):
        """An argument the method never looks at holds what was in the register before: a class where an object belongs shows it."""
        todo, seen = [real(v)] if self.s.reference(t) else [], set()
        while todo:
            x = todo.pop()
            if x.op == 'klass':
                return E('undef', 'left over', 64)
            if x.op == 'phi' and x.t is None and x.a['kind'] == 'whole' and id(x) not in seen:
                seen.add(id(x))
                todo += [real(w) for _, w in x.a['args']]
        return v

    def invoke(self, k, cls, own, virtual, this=None, before=(), on=None):
        owner, ts, back = self.signature(k, cls, own)
        places, hidden = self.conv.arguments([*before, *ts], back)
        places = places[len(before):]
        name = self.m.string(self.m.methods[k].name)
        if name == 'ModF' and owner.name == 'System.Math':                  # what Math.Truncate and Math.Round are made of
            return self.two_parts(False)
        args, after = [], []
        for n, (t, at) in enumerate(zip(ts, places)):
            if n == 0 and this is not None:
                args.append(this)
                continue
            if n == 0 and on is not None:
                v = self.read(at[0][2])
                if not self.s.reference(on) or v.op == 'sp' or v.t is not None and v.t.byref or v.t is None and not isc(v):
                    if v.op == 'sp':
                        x = self.spill(v.a, on, True)
                        after.append((v.a, on, x))
                        v = E('local', (x,), 64, False, on.ref())
                    args.append(v if v.op == 'undef' else self.pointed(v, on.ref()))
                else:
                    args.append(self.left_over(self.argument(t, at), t))
                continue
            if n == 0 and t.byref and owner.value and owner.kind == 'inst':              # which List<T>.Enumerator it is, the variable knows best
                v = self.read(at[0][2])
                u = self.housed[v.a][0] if v.op == 'sp' and v.a in self.housed else None
                if u is not None and u.index == owner.index and u.args != owner.args and u.args != cls:
                    return self.invoke(k, u.args, own, virtual)
            if self.s.pointer(t) and t.byref or t.byref:
                v = self.read(at[0][2])
                if v.op == 'sp':
                    x = self.spill(v.a, t.plain())
                    after.append((v.a, t.plain(), x))
                    v = E('local', (x,), 64, False, t)
                args.append(v if v.op == 'undef' else self.pointed(v, t))      # not set: only where the method never looks at it
            else:
                args.append(self.left_over(self.argument(t, at), t))
        out = real(self.get(hidden[1])) if hidden else None
        if owner.name == 'UnityEngine.Quaternion' and self.m.image_of[owner.index] is not self.m.image_of[self.d.declaring]:
            k, args = self.degrees(k, name, args)
        first = real(args[0]) if args else None
        if name == '.ctor' and first.op == 'phi' and all(real(v).op == 'new' for _, v in first.a['args']):           # several ways that make an object share the call
            self.by_ways([(first, 0)], 'a constructor shared by several objects', True)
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
            self.emit(E('begin', (first, k, owner, own, tuple(args[1:])), 0))
            self.clobber()
            return None
        if name == 'CreateString' and owner.name in ('System.String', 'string') and len(args) > 1:    # what `new string(…)` is made of
            want = [self.s.regular(t) for t in ts[1:]]
            for q in self.methods_of(owner):
                if self.m.string(self.m.methods[q].name) == '.ctor' and [self.s.regular(t) for t in self.signature(q, (), ())[1][1:]] == want:
                    e = self.emit(E('newobj', (q, owner, tuple(args[1:])), 64, False, back))
                    self.clobber()
                    self.deliver(e, back)
                    return e
        w, f = self.natural(back) if not self.s.struct(back) else (0, False)
        e = self.emit(E('call', (k, owner, own, tuple(args), virtual), 0 if back.name == 'void' and back.kind == 'prim' else w, f, back))
        self.clobber()
        for off, t, n in after:
            self.bring(off, t, n)
        if back.kind == 'prim' and back.name == 'void':
            return None
        if hidden:
            if self.var_struct(back):
                self.store(out, e, self.s.measure(back)[0])
            else:
                for o, n, path, x in self.s.leaves(back):
                    pw, pf = self.natural(x)
                    self.store(binary('add', out, const(o)), E('part', (e, path), pw, pf, x), n)
            self.b.defs[self.conv.result[0]] = out
            return e
        self.deliver(e, back)
        return e

    def degrees(self, k, name, args):
        """Quaternion.Euler and eulerAngles, whose insides (in radians) are not public."""
        try:
            if name == 'Internal_FromEulerRad':
                v = real(args[0])
                rows = [(p, self.unscaled(x)) for p, x in v.a[1]] if v.op == 'make' else [((), None)]
                if all(x is not None for _, x in rows):
                    return self.library('UnityEngine.Quaternion', 'Euler', 1), [self.build(v.t, rows)]
            if name == 'Internal_MakePositive':
                v = real(args[0])
                rows = [real(x) for _, x in v.a[1]] if v.op == 'make' else []
                inner = [real(x.a[0]) if x.op == 'fmul' and real(x.a[1]).op == 'fconst' and abs(real(x.a[1]).a - 57.29578) < 1e-4 else None for x in rows]
                if inner and all(x is not None and x.op == 'part' for x in inner):
                    c = inner[0].a[0]
                    if c.op == 'call' and self.m.string(self.m.methods[c.a[0]].name) == 'Internal_ToEulerRad' and all(x.a[0] is c for x in inner) and c in self.b.stmts:
                        get = self.library('UnityEngine.Quaternion', 'get_eulerAngles', 0)
                        q = real(c.a[3][0])
                        self.b.stmts.remove(c)
                        self.vars.append(q.t)
                        n = len(self.vars) - 1
                        self.emit(E('store', ('local', n, q.t, (), q), 0, False, q.t))
                        return get, [E('local', (n,), 64, False, q.t.ref())]
        except Unknown:
            pass
        return k, args

    @staticmethod
    def unscaled(x):
        """Degrees, out of radians that were just made from them."""
        x = real(x)
        if x.op == 'fmul':
            for i in (0, 1):
                c = real(x.a[1 - i])
                if c.op == 'fconst' and abs(c.a - 0.017453292) < 1e-8:
                    return x.a[i]
        if x.op == 'fconst':
            v = round(x.a / 0.017453292, 4)
            return fconst(v) if abs(v * 0.017453292 - x.a) <= 1e-6 * max(abs(x.a), 1e-3) else None
        return None

    def pointed(self, v, t):
        """The address of a variable, field or array element that is passed on. An address says nothing about
        what is meant: that of a struct is also that of its first field, so it is taken as it is only when
        what lies there is of the wanted type."""
        v = real(v)
        if v.op in ('local', 'unbox') or v.t is not None and self.s.pointer(v.t):
            u = self.pointee(v)
            if u is None or self.alike(u, t.plain()):
                return v
        got = self.chosen(v, self.s.measure(t.plain())[0])
        if got and not got[1] and self.s.regular(got[0].t) == self.s.regular(t):
            return got[0]
        kind, x, y, off = self.place(v)
        if kind not in ('obj', 'statics', 'elem', 'ref', 'local', 'unboxed'):
            why = Unknown(f'the address of {kind}')
            if kind == 'loose':                              # one variable or another by the way here: if that stays so, take each way alone
                try:
                    self.by_ways([(x, 1)], str(why), True)
                except Ways as ways:
                    why.ways = ways
            raise why
        if kind == 'statics' and isinstance(y, list) and y:
            raise Unknown('an address with a computed part')
        if kind in ('obj', 'statics'):
            i = y or x.t
            rows = self.s.fields(i) if kind == 'obj' else self.static_fields(i)
            nodes = [n for o, f, _ in rows if o <= off for n in self.nodes(self.x_type(f, i), ((f, self.s.owner(i, f)),), o, off)]
        else:
            nodes = self.nodes(x.t.of if kind == 'elem' else y, (), 0, off)
        for o, path, u in nodes:
            if o == off and self.s.regular(u) == self.s.regular(t):
                return E('addr', (kind, x, y, path), 64, False, t)
        raise Unknown(f'the address of something that is no {t.name}')

    def pointee(self, v):
        """What a variable, a box or a typed address leads to; None when its type does not tell."""
        if v.op == 'unbox':
            return v.a[1]
        if v.t.byref:
            return v.t.plain()
        return v.t.of if v.t.kind == 'ptr' and v.t.of.name != 'void' else None

    def alike(self, a, b):
        """True when a place of one type can stand for a place of the other: the same type, an enum for its
        number, or references, which shared code cannot tell apart."""
        if self.s.regular(a) == self.s.regular(b) or self.s.simple(a) is not None and self.s.simple(a) == self.s.simple(b):
            return True
        if a.kind == b.kind == 'inst' and a.index == b.index:
            return all(map(self.alike, a.args, b.args))
        return 'var' not in (a.kind, b.kind) and self.s.reference(a) and self.s.reference(b)

    def around(self, addr, n):
        """[(type, offset in it)] of what lies around n bytes at an address, the smallest first."""
        addr = real(addr)
        if addr.op in ('sp', 'const', 'undef', 'local'):
            return []
        try:
            got = self.chosen(addr, n)
            if got:
                return [(got[0].t.plain(), got[1])]
            kind, x, y, off = self.place(addr)
            if kind not in ('obj', 'statics', 'elem', 'ref', 'unboxed'):
                return []
            if kind == 'statics' and isinstance(y, list) and y:
                return []
            if kind in ('obj', 'statics'):
                i = y or x.t
                rows = self.s.fields(i) if kind == 'obj' else self.static_fields(i)
                nodes = [n for o, f, _ in rows if o <= off for n in self.nodes(self.x_type(f, i), ((f, self.s.owner(i, f)),), o, off)]
            else:
                nodes = self.nodes(x.t.of if kind == 'elem' else y, (), 0, off)
            out = [(self.s.measure(u)[0], u, off - o) for o, _, u in nodes if o <= off and off + n <= o + self.s.measure(u)[0]]
        except Unknown:
            return []
        return [(u, o) for _, u, o in sorted(out, key=lambda q: q[0])]

    def chosen(self, addr, n):
        """(reference, offset from it) for an address that is one of several: a merged value, or a choice."""
        addr = real(addr)
        if addr.op in ('sp', 'const', 'undef') or addr.t is not None:
            return None
        terms, off = self.split(addr)
        x = next((x for x, k in terms if k == 1 and x.t is None and x.w == 64 and (x.op == 'select' or x.op == 'phi' and isinstance(x.a, dict) and x.a['kind'] == 'whole')), None)
        if x is None or x.op == 'phi' and len(terms) > 1:
            return None
        rest = const(off)
        for y, k in terms:
            if y is not x:
                rest = binary('add', rest, binary('mul', y, const(k)))
        key = (id(x), id(real(rest)) if len(terms) > 1 else off, n)
        if key in self.refs:
            return self.refs[key]
        self.refs[key] = None
        if x.op == 'select':
            ways = [(None, binary('add', v, rest)) for v in x.a[1:3]]
        else:
            if not x.a['args'] or x.block.waiting.get(x.a['at'][1]) is x or any(real(v) is x for _, v in x.a['args']):
                return None
            ways = [(q, binary('add', v, rest)) for q, v in x.a['args']]
        if any(real(v).op == 'const' for _, v in ways):
            return None
        rows = [self.around(v, n) for _, v in ways]
        for t, o in rows[0]:
            if not all(any(self.s.regular(u) == self.s.regular(t) and i == o for u, i in r) for r in rows[1:]):
                continue
            back = lambda v: binary('add', v, const(-o)) if o else v
            try:
                values = []
                for q, v in ways:
                    got = self.chosen(back(v), self.s.measure(t)[0])
                    values.append((q, got[0] if got and not got[1] else self.pointed(back(v), t.ref())))
            except Unknown:
                continue
            if x.op == 'select':
                r = E('select', (x.a[0], values[0][1], values[1][1]), 64, False, t.ref())
            else:
                r = E('phi', {'at': (x.block.index, ('ref', *x.a['at'], off, n)), 'of': (), 'kind': 'whole', 'args': values}, 64, False, t.ref())
                r.block = x.block
                self.phis.append(r)
            self.refs[key] = r, o
            return self.refs[key]
        return None

    def x_type(self, f, i):
        owner = self.s.owner(i, f)
        return self.s.put(self.p.type(self.m.fields[f].type), owner.args)

    def static_fields(self, i):
        """[(offset, field, None)] of a type's static fields, a struct once and from its first byte."""
        rows = {}
        for o, _, path, _ in self.s.statics(i):
            f = path[0][0]
            if f not in rows:
                inner = next((a for a, _, q, _ in self.s.leaves(self.x_type(f, i)) if q == path[1:]), 0) if len(path) > 1 else 0
                rows[f] = o - inner, f, None
        return list(rows.values())

    def nodes(self, t, path, at, off):
        """What covers one offset in a value: itself, its parts, their parts."""
        if at == off or at < off < at + self.s.measure(t)[0]:
            yield at, path, t
            if self.s.struct(t):
                for o, f, x in self.s.fields(t):
                    if at + o <= off:
                        yield from self.nodes(x, (*path, (f, t)), at + o, off)

    def deliver(self, e, back):
        """Put a call's result where the caller finds it."""
        if not self.s.struct(back):
            place = self.conv.results(back)[0][2]
            self.write(place, sx(e, 32) if e.w < 32 and self.s.simple(back) in SIGNED else e)
            return
        if self.var_struct(back):
            size = self.s.measure(back)[0]
            if size in (4, 8):
                e.w = 8 * size
            for o, n, place in self.conv.results(back):
                k = min(n, size - o)
                self.write(place, e if o == 0 and k == size and e.w else E('vslice', (e, o, k), 8 * k, False, back))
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

    def look_into(self, a, reason):
        """Raises Open when a function is to be read in place of its call."""
        a = self.r.thunk(a)
        if a not in self.shut:
            self.opaque.add(a)
            if self.opening:
                raise Open(reason, self.b, self.step_no, a, self.pushed == 0)

    def open_up(self, b, i, a, tail):
        """Only where a call is the same as a jump there and back."""
        return False

    def helper(self, a):
        """A function of the runtime whose meaning is not known (yet)."""
        args = [self.get(r) for r in self.conv.ints[:4]]
        last = self.b.stmts[-1] if self.b.stmts else None
        if last is not None and last.op == 'store' and last.a[4] is not None and self.points(args[0], last) and (args[1] is real(last.a[4]) or self.equal(args[1], last.a[4])):
            self.r.role[a] = 'barrier'                                   # it follows a write and is given its address and value: the garbage collector's note
            self.clobber()
            return None
        got = self.type_by_name(args)
        if got is not None:
            return got
        if args[0].op == 'klass' and self.r.per_thread(a) and any(o < 0 for o, _, _, _ in self.s.statics(args[0].t)):
            self.clobber()                                                 # where the class keeps the fields that every thread has for itself
            self.b.defs[self.conv.result[0]] = e = binary('add', E('statics', (args[0],), 64, False, args[0].t), const(PER_THREAD & mc.MASK[64]))
            return e
        if args[0].op == 'phi' and isinstance(args[0].a, dict) and all(real(v).op == 'klass' for _, v in args[0].a['args']):       # `new` of one class or another
            self.by_ways([(args[0], 1)], f'a function of the runtime at {a:#x}', True)
        text = self.text_at(args[0].a) if self.slots is not None and args[0].op == 'const' else None
        if text is not None:                                              # a string made from it
            self.clobber()
            self.b.defs[self.conv.result[0]] = E('text', text, 64, False, prim('string'))
            return None
        if args[0].op == 'klass' and args[0].t.kind == 'array' and args[0].t.rank > 1 and args[1].op == 'sp' and isinstance(args[1].a, int):
            sizes = [tr(as_int(self.stack_load(args[1].a + o * self.p.w, self.p.w)), 32) for o in range(args[0].t.rank)]
            e = self.emit(E('newarr', tuple(sizes), 64, False, args[0].t))       # the only thing made out of these two: the array
            self.clobber()
            self.b.defs[self.conv.result[0]] = e
            return e
        what = real(args[1])                                               # object, interface, slot: the search for the method, which `interface` reads as a whole
        if not (what.op == 'klass' and what.t.kind in ('def', 'inst') and self.m.types[what.t.index].flags & 0x20 and isc(real(args[2])) and real(args[2]).a < 0x1000):
            self.look_into(a, f'a function of the runtime at {a:#x}')
        e = self.emit(E('helper', (a, tuple(args)), 64))
        self.clobber()
        self.b.defs[self.conv.result[0]] = e
        return e

    def type_by_name(self, args):
        """Type.GetType(name): the runtime calls it itself, to look in the calling assembly first."""
        f = real(args[0])
        if f.op != 'usage' or f.a[0] != 'method' or f.a[1][1] is not None:
            return None
        k = f.a[1][0]
        d = self.m.methods[k]
        n = d.parameterCount
        if self.p.full[d.declaring] != 'System.Type' or self.m.string(d.name) != 'GetType' or not 1 <= n <= 2 or not d.flags & 0x10:
            return None
        me = real(args[n + 1])
        if me.op != 'usage' or me.a[0] != 'method' or self.m.methods[me.a[1][0]].declaring < 0:
            return None
        owner, ts, back = self.signature(k)
        if any(t != u for t, u in zip(ts, (prim('string'), prim('bool')))):
            return None
        e = self.emit(E('call', (k, owner, (), tuple(self.typed(tr(v, 8) if t == prim('bool') else v, t) for v, t in zip(args[1:], ts)), False), 64, False, back))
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
        if role == 'fill':
            to, n = real(arg[0]), real(arg[2])
            if to.op != 'sp' or not isinstance(to.a, int) or not isc(n) or not 0 < n.a <= 4096 or not isc(tr(real(arg[1]), 8), 0) or n.a % 4 or to.a % 4:
                raise Unknown('memory filled with one value')
            for o in range(0, n.a, 4):
                self.stack_store(to.a + o, const(0, 32), 4)
            self.clobber()
            self.b.defs[self.conv.result[0]] = to
            return None
        if role == 'copy':
            self.copied(real(arg[0]), real(arg[1]), real(arg[2]))
            self.clobber()
            self.b.defs[self.conv.result[0]] = arg[0]
            return None
        if role == 'nullable' and arg[1].op == 'klass' and arg[1].t.value:
            t = Type('inst', 'System.Nullable`1', self.p.find['System.Nullable`1'], (arg[1].t,), value=True)
            e = self.emit(E('cast', (arg[0],), 0, False, t))
            for o, n, path, x in self.s.leaves(t):
                w, f = self.natural(x)
                self.store(binary('add', arg[2], const(o)), E('part', (e, path), w, f, x), n)
            self.clobber()
            return None
        if role == 'box' and arg[0].op == 'phi' and self.conv.stack == 'rsp':
            self.by_ways([(arg[0], 1)], 'boxing of one of several types', True)
        if role == 'round':
            v = self.single('xmm0')
            self.clobber()
            self.set_single('xmm0', E('f2f', (E('math', ('Round', E('f2f', (v,), 64, True)), 64, True),), 32, True), True)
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
        elif role == 'assignable' and arg[0].op == 'klass' and arg[1].op == 'objklass':
            e = zx(E('is', (real(arg[1].a[0]),), 1, False, arg[0].t), 64)
        elif role == 'isinst' and arg[1].op == 'klass' and arg[0].op == 'cast' and arg[0].t == arg[1].t:
            e = arg[0]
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
            if e.op == 'helper' and self.r.error(e.a[0]) in self.p.find:                     # one that the runtime made for it, as for `checked`
                self.b.term = ('fail', self.r.error(e.a[0]))
                e.op = 'helped'
                return None
            exc = Type('def', 'System.Exception', self.p.find['System.Exception'])
            if e.t is None or not self.s.derives(e.t, exc):
                e = self.narrowed(e)
            if e.t is None or not self.s.derives(e.t, exc):
                t = self.proven_type(e, exc)
                if t is None:
                    raise Unknown(f'raising something unknown ({e.op})')
                e = self.emit(E('cast', (e,), 64, False, t))
            self.b.term = ('throw', e)
            q = self.emit(E('throw', (e,), 0))
            if isc(real(arg[1]), 0):                                # a `throw` names the method it is in; passing one on names none
                self.rethrows.add(q)
            return None
        elif self.r.ends_here(a) and self.r.fails(a) in self.p.find:
            self.b.term = ('fail', self.r.fails(a))
            return None
        else:
            return self.helper(a)
        self.clobber()
        self.b.defs[self.conv.result[0]] = e
        return e

    def open_type(self, t):
        return t.kind == 'var' or any(map(self.open_type, t.args)) or t.of is not None and self.open_type(t.of)

    def copied(self, to, of, n):
        """A struct copied by the C library."""
        if not isc(n) or not 0 < n.a <= 1 << 14:
            raise Unknown('a copy of unknown size')
        t = None
        for ptr in (of, to):
            kind, x, y, off = self.place(ptr)
            if kind == 'stack' or t is not None:
                continue
            for o, _, path, cell_t in self.cells(kind, x, y):
                if o == off:
                    root = [self.root_type((kind, x, y, ()))] if off == 0 and kind in ('local', 'elem', 'ref') else []
                    t = next((u for u in [*root, *(p[1] for p in path), cell_t] if u is not None and self.s.struct(u) and self.s.measure(u)[0] == n.a), None)
                    break
        if t is None:
            if n.a % 4:
                raise Unknown('a copy of something unknown')
            off = real(to).a if real(to).op == 'sp' else self.split(to)[1]
            at = [0, *range(off % 8 and 4, n.a, 8)] if off % 4 == 0 else range(0, n.a, 4)       # in pieces that end where 8 byte fields do
            at = [*dict.fromkeys(at), n.a]
            rows = [(o, e - o, self.load(binary('add', of, const(o)), e - o)) for o, e in zip(at, at[1:])]
            for o, size, v in rows:
                self.store(binary('add', to, const(o)), v, size)
            return
        v = self.struct_at(of, t)
        if self.var_struct(t):
            self.store(to, v, n.a)
            return
        for o, size, path, x in self.s.leaves(t):
            w, f = self.natural(x)
            self.store(binary('add', to, const(o)), self.inner(v, path) if v.op == 'make' else E('part', (v, path), w, f, x), size)

    def exchange(self, arg, a):
        """Interlocked.CompareExchange: the runtime's own function is called in its place."""
        kind, x, y, off = self.place(arg[0])
        if kind == 'statics' and isinstance(y, list) and y:
            raise Unknown('an address with a computed part')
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

    # ---- try blocks --------------------------------------------------------------------------------
    def special(self, b):
        """The block before a try block, and the one where its exceptions arrive."""
        kind, t = b.kind
        if kind == 'try':
            b.term = ('try', t.first, t.hand)
            return
        e = self.emit(E('caught', (t,), 64, False, Type('def', 'System.Exception', self.p.find['System.Exception'])))
        b.defs['flags'] = E('undef', 'flags')
        for r in self.volatile:
            for v in [f'{r}.{n}' for n in range(4)] if r.startswith('xmm') else [r]:
                b.defs[v] = E('undef', r, self.width(v))
        sp = real(self.get('rsp', t.begin))
        if sp.op != 'sp':
            raise Unknown('a stack of unknown depth')
        if self.guard.parts:                                              # the handler is a function of its own that is told where the method's stack is
            t.frame = sp.a
            b.defs['rdx'] = sp
            b.defs['rsp'] = E('sp', -(1 << 24) * (self.trys.index(t) + 1) - 8)
            if t.spot is not None:
                w = E('wrapper', (e,), 64)
                b.defs[('s', sp.a + t.spot)], b.defs[('s', sp.a + t.spot + 4)] = low(w), high(w)
        else:
            b.defs['rsp'] = sp
            b.defs['rax'], b.defs['rdx'] = E('flying', (e,), 64), const(1)
        b.term = ('landing', list(b.next)) if len(b.next) > 1 else ('jump', b.next[0])

    def writes_before_throw(self, b, r):
        return True

    def thrown(self, t, v):
        """What a variable holds when an exception arrives: the same as before the try block, unless something in it was written since."""
        if isinstance(v, tuple):
            if (id(t), v) in self.moved:
                return E('lost', (v, id(t)) if v[1] in self.counters else v, 32)      # some number: all that matters is that it stays the same one
            self.kept.append((t, v))
        elif any((r := v.split('.')[0]) in q.writes and (any(n in t.body for n in q.next) or bool(q.end) and q.end[0] == 'tail' or self.writes_before_throw(q, r))
                 for q in t.body if not q.part and not (q.kind and q.kind[0] == 'hand')):
            return E('lost', v, self.width(v))
        return self.get(v, t.begin)

    def go_on(self):
        """The end of a handler that is a function of its own: it says where the method goes on."""
        t, v = self.b.part, real(self.get('rax'))
        if t.back:
            v = tr(v, 32)
            if isc(v):
                if v.a >= len(t.back):
                    raise Unknown('a handler that goes on nowhere')
                self.b.term = ('jump', next(n for n in self.b.next if n.at == t.back[v.a]))
            elif len(t.back) == 2:
                self.b.term = ('if', compare('eq', v, const(0, 32)), *self.b.next)
        if self.b.term is None:
            raise Unknown('a handler that goes on nowhere')
        for r in ('rbx', 'rbp', 'rsi', 'rdi', 'r12', 'r13', 'r14', 'r15', *(f'xmm{n}' for n in range(6, 16))):
            for x in [f'{r}.{n}' for n in range(4)] if r.startswith('xmm') else [r]:
                self.b.defs[x] = self.get(x, t.hand)
        self.b.defs['rsp'] = E('sp', t.frame)
        self.clobber()

    def unwinder(self, a, role):
        """The C++ library's part in try blocks."""
        if self.guard.parts:
            if role:
                return False
            x, y = (real(self.get(r)) for r in self.conv.ints[:2])
            if self.sent_on(a, role, self.put_aside(x)):                  # what a finally block does with an exception in newer builds
                return True
            if x.op == 'sp' and self.follow(a):                          # the pile of exceptions being handled
                self.kept_aside()
                return True
            if not self.b.part or x.op != 'sp' or y.op != 'const' or not y.a or real(self.stack_load(x.a, 8)).op != 'caught':
                return False
            self.b.term = ('rethrow',)
            return True
        name, x = self.r.name(a), self.put_aside(self.get(self.conv.ints[0]))
        if name == guards.CATCH and x.op == 'flying':
            self.clobber()
            self.b.defs['rax'] = E('wrapper', x.a, 64)
        elif name in guards.DONE:
            self.clobber()
        elif name == '__cxa_allocate_exception':
            self.clobber()
            self.b.defs['rax'] = self.fresh = E('thrown', (), 64)
        elif self.sent_on(a, role, x):
            pass
        elif name == '__cxa_rethrow' or name == '__cxa_throw' and x.op == 'thrown':
            self.b.term = ('rethrow',)
        else:
            return False
        return True

    def sent_on(self, a, role, x):
        """A function that never comes back and is handed an exception: not the one `throw` calls, it passes the exception on."""
        if role is not None or not self.r.ends_here(a) or self.r.error(a) is not None or x.t is None or not self.s.reference(x.t):
            return False
        self.runtime('raise', a)
        self.rethrows.add(self.b.stmts[-1])
        return True

    def kept_aside(self):
        """After a small function was done in place: what it returned stays, the rest of the changeable registers is gone."""
        got = self.b.defs.get(self.conv.result[0])
        self.clobber()
        if got is not None:
            self.b.defs[self.conv.result[0]] = got

    # ---- start and end of the method ---------------------------------------------------------------
    def enter(self, b):
        places, hidden = self.conv.arguments([*self.types, prim('System.IntPtr')] if self.about else self.types, self.back)
        self.pushed = 0
        if self.about:                                                    # shared code is told which method it is
            self.arrive(b, places[-1][0][2], self.about)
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
                    self.emit(E('store', ('local', len(self.vars) - 1, t, (), p), 0, False, t))
                    self.arrive(b, at[0][2], E('local', (len(self.vars) - 1,), 64, False, t.ref()))
                    continue
                if self.var_struct(t):
                    size = self.s.measure(t)[0]
                    for o, m, where in at:
                        k = min(m, size - o)
                        if o == 0 and k == size:
                            self.arrive(b, where, E('param', n, 8 * min(k, 8), False, t))
                        else:
                            self.arrive(b, where, E('pparam', (n, o, k, t), 8 * min(k, 8), False, t))
                    continue
                if self.s.empty(t):
                    parts = [(0, 1, E('param', n, 8, False, t))]
                else:
                    parts = []
                    for o, size, path, x in self.s.leaves(t):
                        w, f = self.natural(x)
                        parts.append((o, size, E('part', (p, path), w, f, x)))
                for o, size, where in at:
                    wide = size == 8 and any(a < o + 8 and o + 4 < a + s for a, s, _ in parts)
                    self.arrive(b, where, self.gather(parts, o, 8 if wide else 4))
            else:
                w, f = self.natural(t)
                e = E('param', n, w, f, t)
                if n == 0:
                    self.it = e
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
            if self.var_struct(t):
                v = self.assemble_var_parts(parts, t, self.s.measure(t)[0])
                if v is None:
                    raise Unknown('part of a type parameter result')
                self.b.term = ('return', v)
            else:
                self.b.term = ('return', self.build(t, self.scatter(t, lambda o, n: self.gather_wide(parts, o, n))))
        else:
            v = self.argument(t, self.conv.results(t))
            self.b.term = ('return', self.pointed(v, t) if t.byref and not isc(v) else v)

    def returned(self, e):
        """A call in place of the end: its result is the method's."""
        if self.b.term is None:
            self.leave()

    # ---- after the last pass -----------------------------------------------------------------------
    def settle(self):
        """Constructors that were folded into this method, and leftovers that have no meaning."""
        for e in reversed(self.news):
            if e.op == 'new' and e.block.index in self.reached:
                self.constructor(e)
        for b in self.blocks:
            for q in [q for q in b.stmts if q.op == 'newobj'] if b.index in self.reached else ():
                self.iterator(b, q)
            for q in b.stmts if b.index in self.reached else ():
                if q.op == 'call' and self.m.methods[q.a[0]].flags & 0x2000:
                    ts = self.signature(q.a[0], q.a[1].args, q.a[2])[1]
                    q.a = (*q.a[:3], tuple(self.managed_form(v, t) for v, t in zip(q.a[3], ts)), *q.a[4:])
        self.merged()
        if not self.raw and not self.static and not self.me.value and self.m.string(self.d.name) == '.ctor':
            self.base()
        here, seen = (self.b, self.seq), set()
        for b in self.blocks:
            if b.index in self.reached:
                rows = [(q, q.seq) for q in b.stmts] + [(e, max((q.seq for q in b.stmts), default=0) + 1) for e in b.term[1:2] if isinstance(e, E)]
                for q, at in rows:
                    for e in list(self.values_in(q, seen)):
                        if e.op == 'make':
                            self.b, self.seq = b, at
                            e.a = e.a[0], tuple(self.whole_fields(*e.a))
        self.b, self.seq = here
        self.fold_var_locals()
        self.drop_copies()

    def fold_var_locals(self):
        """Drop redundant initial zero stores and forward param copies of type-parameter locals."""
        if not any(t.kind == 'var' for t in self.vars):
            return
        reached = [b for b in self.blocks if b.index in self.reached]
        preds = collections.defaultdict(list)
        for b in reached:
            for q in self.targets(b):
                if q.index in self.reached:
                    preds[q.index].append(b)
        out_state = {}
        first_idx = reached[0].index if reached else None
        for b in reached:
            if b.index == first_idx:
                state = {n: ('zero',) for n, t in enumerate(self.vars) if t.kind == 'var' and n != self.result}
            elif b.kind or b.loop or not preds[b.index] or any(p.index not in out_state for p in preds[b.index]):
                state = {}
            else:
                state = dict(out_state[preds[b.index][0].index])
                for p in preds[b.index][1:]:
                    ps = out_state[p.index]
                    state = {k: v for k, v in state.items() if ps.get(k) == v}
            kept = []
            for q in b.stmts:
                if q.op == 'load' and q.a[0] == 'local' and not q.a[3] and state.get(q.a[1], (None,))[0] == 'param':
                    q.op, q.a = 'same', state[q.a[1]][1]
                    continue
                if q.op == 'store' and q.a[0] == 'local' and not q.a[3] and isc(real(q.a[4]), 0) and state.get(q.a[1]) == ('zero',):
                    continue
                root = q.a[4] if q.op == 'store' and q.a[0] == 'local' else q
                for e in self.values_in(root, set()):
                    if e.op == 'local':
                        state.pop(e.a[0], None)
                    elif e.op == 'addr' and e.a[0] == 'local':
                        state.pop(e.a[1], None)
                    elif e.op == 'load' and e.a[0] == 'local' and state.get(e.a[1]) == ('zero',):
                        state.pop(e.a[1], None)
                if q.op == 'store' and q.a[0] == 'local':
                    m, val = q.a[1], real(q.a[4])
                    if not q.a[3] and val.op == 'param' and not self.types[val.a].byref and self.vars[m].kind == 'var':
                        state[m] = ('param', val)
                    else:
                        state.pop(m, None)
                elif q.op == 'pstore' and q.a[0] == 'local':
                    state.pop(q.a[1], None)
                kept.append(q)
            b.stmts[:] = kept
            for x in b.term[1:]:
                if isinstance(x, E):
                    for e in self.values_in(x, set()):
                        if e.op == 'local':
                            state.pop(e.a[0], None)
                        elif e.op == 'addr' and e.a[0] == 'local':
                            state.pop(e.a[1], None)
                        elif e.op == 'load' and e.a[0] == 'local' and state.get(e.a[1]) == ('zero',):
                            state.pop(e.a[1], None)
            out_state[b.index] = state

    def drop_copies(self):
        """Remove local copies of type-parameter arguments that are only read whole and never addressed."""
        if not any(t.kind == 'var' for t in self.vars):
            return
        seen, all_e = set(), []
        roots = [e for b in self.blocks if b.index in self.reached for e in (*(q for q in b.stmts if q.op != 'load'), *(x for x in b.term[1:2] if isinstance(x, E)))]
        for r in roots:
            for e in self.values_in(r, seen):
                all_e.append(e)
        stores, used_addr, part_loads = collections.defaultdict(list), set(), set()
        for e in all_e:
            if e.op == 'local':
                used_addr.add(e.a[0])
            elif e.op == 'addr' and e.a[0] == 'local':
                used_addr.add(e.a[1])
            elif e.op == 'store' and e.a[0] == 'local':
                stores[e.a[1]].append(e)
            elif e.op == 'load' and e.a[0] == 'local' and e.a[3]:
                part_loads.add(e.a[1])
        first = set(id(q) for q in self.blocks[0].stmts)
        drop = {}
        for n, t in enumerate(self.vars):
            if t.kind != 'var' or n == self.result or n in used_addr or n in part_loads or len(stores[n]) != 1:
                continue
            st = stores[n][0]
            if id(st) in first and not st.a[3] and real(st.a[4]).op == 'param':
                drop[n] = st
        if not drop:
            return
        gone = set(id(st) for st in drop.values())
        self.blocks[0].stmts[:] = [q for q in self.blocks[0].stmts if id(q) not in gone]
        for e in all_e:
            if e.op == 'load' and e.a[0] == 'local' and e.a[1] in drop:
                e.op, e.a = 'same', real(drop[e.a[1]].a[4])
        remap, new_vars = {}, []
        for n, t in enumerate(self.vars):
            if n not in drop:
                remap[n] = len(new_vars)
                new_vars.append(t)
        self.vars = new_vars
        if self.result is not None:
            self.result = remap[self.result]
        for e in all_e:
            if id(e) in gone:
                continue
            if e.op == 'local':
                e.a = (remap[e.a[0]],)
            elif e.op in ('load', 'store', 'addr') and e.a[0] == 'local':
                e.a = ('local', remap[e.a[1]], *e.a[2:])
        for b in self.blocks:
            if b.index not in self.reached:
                continue
            kept = []
            for q in b.stmts:
                if q.op == 'load' and q.a[0] == 'local' and id(q) not in seen:
                    if q.a[1] in drop:
                        continue
                    q.a = ('local', remap[q.a[1]], *q.a[2:])
                kept.append(q)
            b.stmts[:] = kept

    def values_in(self, e, seen):
        """A value and what it is made of, the parts first."""
        todo = [(real(e), False)]
        while todo:
            x, ready = todo.pop()
            if ready:
                yield x
                continue
            if id(x) in seen:
                continue
            seen.add(id(x))
            todo.append((x, True))
            if x.op == 'make':
                more = [v for _, v in x.a[1]]
            elif x.op == 'phi':
                more = [v for _, v in x.a['args']] if isinstance(x.a, dict) else []
            else:
                more = [w for v in (x.a if isinstance(x.a, tuple) else ()) for w in (v if isinstance(v, tuple) else (v,))]
            todo += [(real(v), False) for v in more if isinstance(v, E)]

    def whole_fields(self, t, rows):
        """The parts of a struct, with those structs in it as one part that were taken over whole."""
        by = {}
        for path, v in rows:
            by.setdefault(path[:1], []).append((path[1:], v))
        for p, below in by.items():
            if len(below) > 1 and all(q for q, _ in below):
                x = self.type_of_path(t, p)
                e = self.build(x, below)
                if e.op != 'make':
                    yield p, e
                    continue
                below = self.whole_fields(x, below)
            for q, v in below:
                yield (*p, *q), v

    def managed_form(self, v, t):
        """What C# passes to native code where the machine code passes the place of its contents: null, or the first element."""
        e = real(v)
        safe_i = self.p.find.get('System.Runtime.InteropServices.SafeHandle')
        if safe_i is not None:
            safe = Type('def', 'System.Runtime.InteropServices.SafeHandle', safe_i)
            if self.s.derives(t, safe):
                def unwrap(x):
                    if x.op == 'load' and x.a[0] == 'obj' and len(x.a[3]) == 1:
                        f, owner = x.a[3][0]
                        h = real(x.a[1])
                        if self.m.string(self.m.fields[f].name) == 'handle' and self.s.derives(owner, safe) and h.t is not None and self.s.derives(h.t, t):
                            return h
                    return None
                if (got := unwrap(e)) is not None:
                    return got
                if e.op in ('select', 'phi'):
                    rows = [(None, real(x)) for x in e.a[1:3]] if e.op == 'select' else [(b, real(x)) for b, x in e.a['args']]
                    inner = [unwrap(x) for _, x in rows if not isc(x, 0)]
                    if inner and len(inner) in (1, len(rows) - 1) and all(x is not None for x in inner):
                        whole = inner[0]
                        if all(self.equal(x, whole) for x in inner):
                            if e.op == 'select':
                                c = real(e.a[0])
                                fits = c.op == 'cmp' and self.equal(c.a[1], whole) and isc(real(c.a[2]), 0) and c.a[0] == ('eq' if isc(rows[0][1], 0) else 'ne')
                            else:
                                fits = all(not isc(x, 0) or self.nil(whole, b, e.block) for b, x in rows)
                            if fits:
                                return whole
        off = 4 * self.p.w if t.kind == 'array' else 2 * self.p.w + 4 if t == prim('string') else None
        if off is None or e.op not in ('select', 'phi'):
            return v
        if e.op == 'select':
            c, rows = real(e.a[0]), [(None, real(x)) for x in e.a[1:3]]
        else:
            rows = [(b, real(x)) for b, x in e.a['args']]
        inner = [x for _, x in rows if not isc(x, 0)]
        if len(inner) not in (1, len(rows) - 1) or any(x.op != 'add' or not isc(real(x.a[1]), off) for x in inner) or not inner:
            return v
        whole = real(inner[0].a[0])
        if whole.t is None or whole.t.kind != t.kind or any(not self.equal(x.a[0], whole) for x in inner):
            return v
        if e.op == 'select':
            fits = c.op == 'cmp' and self.equal(c.a[1], whole) and isc(real(c.a[2]), 0) and c.a[0] == ('eq' if isc(rows[0][1], 0) else 'ne')
        else:
            fits = all(not isc(x, 0) or self.nil(whole, b, e.block) for b, x in rows)
        return whole if fits else v

    def base(self):
        """The constructor of the base class, when it was folded into this one."""
        up, first = self.s.parent(self.me), self.blocks[0]
        named = lambda q: q.op == 'call' and self.m.string(self.m.methods[q.a[0]].name) == '.ctor' and real(q.a[3][0]).op == 'param' and real(q.a[3][0]).a == 0
        there = [q for b in self.blocks if b.index in self.reached for q in b.stmts if named(q)]
        if up is None or up.name in ('object', 'System.Object') or there:
            for q in there if up is not None else ():
                if self.m.methods[q.a[0]].declaring not in (self.me.index, up.index) and len(q.a[3]) == 1:       # that of a class further down, which is all the one of the base class calls
                    k = next((k for k in self.methods_of(up) if self.only_calls(k, q.a[0])), None)
                    if k is not None:
                        q.a = (k, up, (), *q.a[3:])
            return
        rows, best = self.onwards(first), None
        for k in self.methods_of(up):                                     # the linker kept one copy: this one does nothing but call that of its base class
            if self.p.code_of.get(k) == self.start and self.m.string(self.m.methods[k].name) == '.ctor' and self.signature(k, up.args)[1][1:] == self.types[1:]:
                args = tuple(E('param', i, self.natural(t)[0], self.natural(t)[1], t) for i, t in enumerate(self.types[1:], 1))
                n = E('call', (k, up, (), (self.it, *args), False), 0, False, prim('void'))
                n.block, n.seq = first, 0
                first.stmts, first.term, self.reached = [n], ('return', None), {first.index}
                return
        for k in self.methods_of(up):
            if self.m.string(self.m.methods[k].name) == '.ctor':
                got = self.matched(self.it, k)
                if got and (best is None or (len(got[1]), -len(got[0])) > (len(best[2]), -len(best[1]))):
                    best = (k, *got)
        if best is None:
            return
        k, args, used = best
        n = E('call', (k, up, (), (self.it, *args), False), 0, False, prim('void'))
        if not used:
            n.block, n.seq = first, 0
            first.stmts.insert(0, n)
            return
        at = max(i for i, (_, q) in enumerate(rows) if any(q is u for u in used))
        paths = [u.a[3] for u in used if u.op == 'store']
        if any(q.op == 'load' and q.a[0] == 'obj' and real(q.a[1]) is self.it and any(p[:len(q.a[3])] == q.a[3][:len(p)] for p in paths) for _, q in rows[:at]):
            return                                                        # something looked at them before all was done
        b, last = rows[at]
        n.block, n.seq = b, last.seq
        b.stmts[b.stmts.index(last)] = n
        for b, q in rows:
            if q is not last and any(q is u for u in used):
                b.stmts.remove(q)

    def iterator(self, b, n):
        """A method that only makes its iterator, folded into its caller: turn it back into the call."""
        t = n.t
        name, up = re.match(r'<([^<>]+)>d__\d+(`\d+)?$', self.m.string(self.m.types[t.index].name)), self.p.outer.get(t.index)
        if not name or up is None:
            return
        rows = self.onwards(b)
        at = next(i for i, (_, q) in enumerate(rows) if q is n)
        filled, last = {}, None
        for i, (_, q) in enumerate(rows[at + 1:], at + 1):
            if q.op == 'store' and q.a[0] == 'obj' and real(q.a[1]) is n and len(q.a[3]) == 1 and not self.mentions(q.a[4], n):
                filled[self.m.string(self.m.fields[q.a[3][0][0]].name)] = q
                last = i
            elif self.mentions(q, n):
                break
        fits, called = [], lambda q: {'<>4__this'} | {pre + self.m.string(self.m.params[q.parameterStart + j].name) for j in range(q.parameterCount) for pre in ('', '<>3__')}
        d = self.m.types[up]
        if self.d.declaring == up and self.m.string(self.d.name) == name[1] and filled.keys() <= called(self.d):
            return                                                         # this is the method that makes it
        for k in range(d.methodStart, d.methodStart + d.methodCount):
            q = self.m.methods[k]
            if k == self.k or self.m.string(q.name) != name[1]:
                continue
            count = len(self.p.unbound(d.container))
            if len(t.args) != count + len(self.p.unbound(q.container)):
                continue
            cls, own = t.args[:count], t.args[count:]
            owner, ts, back = self.signature(k, cls, own)
            fixed = q.flags & 0x10
            names = ([] if fixed else ['<>4__this']) + [self.m.string(self.m.params[q.parameterStart + j].name) for j in range(q.parameterCount)]
            stores = [filled.get(f'<>3__{x}') or filled.get(x) for x in names]
            if all(stores) and len(stores) == len(filled) and self.s.reference(back) and self.s.derives(t, back) and all(self.s.regular(s.t) == self.s.regular(x) for s, x in zip(stores, ts)):
                fits.append((k, owner, own, stores, bool(q.flags & 0x40), back))
        if len(fits) != 1 or last is None:
            return
        k, owner, own, stores, virtual, back = fits[0]
        home, end = rows[last]
        e = E('call', (k, owner, tuple(own), tuple(s.a[4] for s in stores), virtual), 64, False, back)
        e.block, e.seq = home, end.seq
        home.stmts[home.stmts.index(end)] = e
        for c, q in rows[at:last]:
            if q is n or any(q is s for s in stores):
                c.stmts.remove(q)
        for c in self.blocks:
            c.stmts[:] = [q for q in c.stmts if q.op != 'same' or real(q) is not n]
            if c.check and self.never_null(c.check[0], n):
                c.check = None
        n.op, n.a = 'same', e

    def constructor(self, e):
        t, b = e.t, e.block
        if self.folded_delegate(e):
            return
        ctors = [k for k in self.methods_of(t) if self.m.string(self.m.methods[k].name) == '.ctor']
        best = None
        for k in ctors:
            got = self.matched(e, k)
            if got and (best is None or (len(got[1]), -len(got[0])) > (len(best[2]), -len(best[1]))):
                best = (k, *got)
        plain = next((k for k in ctors if self.m.methods[k].parameterCount == 0), None)
        rows = self.onwards(b)
        begin = next((q for _, q in rows if q.op == 'begin' and real(q.a[0]) is e), None)
        if best is None and plain is not None and (begin is None or len(begin.a) == 1):
            best = plain, (), []                                      # what it does is still to be seen in this method: twice makes no difference for fields
            if any(q.op != 'store' and q.op != 'begin' for q in self.contents(plain) or ()):
                raise Unknown('a constructor folded into its caller')
        if best is None:
            raise Unknown('a constructor folded into its caller')
        k, args, used = best
        order = {id(q): i for i, (_, q) in enumerate(rows)}
        last = max(used, key=lambda q: order[id(q)], default=e)
        home = {id(q): c for c, q in rows}
        n = E('newobj', (k, t, tuple(args)), 64, False, t)
        early = next((q for _, q in rows[:order[id(last)]] if q is not e and q is not begin and not any(q is u for u in used) and self.mentions(q, e)), None)
        if early is not None:                                       # fields that were filled before the constructor was done
            if any(self.mentions(E('make', tuple(args)), q) for _, q in rows[order[id(early)]:]) or any(
                    q.op == 'store' and not any(q is u for u in used) and any(u.op == 'store' and u.a[3] == q.a[3] and order[id(u)] > i for u in used)
                    for i, (_, q) in enumerate(rows[:order[id(last)]]) if self.mentions(q, e)):
                raise Unknown('a constructor folded into its caller')
            n.block, n.seq = home[id(early)], early.seq
            n.block.stmts.insert(n.block.stmts.index(early), n)
            home[id(last)].stmts.remove(last)
        else:
            n.block, n.seq = home[id(last)], last.seq
            n.block.stmts[n.block.stmts.index(last)] = n
        for q in [*used, e, begin]:
            if q is not None and q is not last and q in home[id(q)].stmts:
                home[id(q)].stmts.remove(q)
        e.op, e.a = 'same', n

    def never_null(self, c, n):
        """True for a check that something just made is there."""
        c = real(c)
        return c.op == 'cmp' and c.a[0] == 'ne' and real(c.a[1]) is n and isc(real(c.a[2]), 0)

    def onwards(self, b):
        """[(block, statement)] from a block on, as far as there is only one way."""
        out, seen = [], set()
        while b.index not in seen:
            seen.add(b.index)
            out += [(b, q) for q in b.stmts]
            if b.term is None or b.term[0] != 'jump' or sum(q.done and b.term[1].index in q.live for q in b.term[1].preds) != 1:
                break
            b = b.term[1]
        return out

    def for_types(self, k, body, flow, args):
        """The statements of a generic class's constructor, as they are for these types."""
        table = self.r.__dict__.setdefault('for_types', {})
        if (k, args) not in table:
            done = {}

            def put(x):
                if isinstance(x, tuple):
                    return tuple(map(put, x))
                if isinstance(x, Type):
                    return self.s.put(x, args, ())
                if not isinstance(x, E):
                    return x
                x = real(x)
                if id(x) not in done:
                    done[id(x)] = x if isinstance(x.a, dict) else E(x.op, put(x.a), x.w, x.f, x.t if x.t is None else put(x.t))
                return done[id(x)]
            rows = [put(q) for q in body]
            table[k, args] = rows, {id(done[i]): n for i, n in flow.items() if i in done}
        return table[k, args]

    def contents(self, k):
        """The statements of a constructor that goes straight to its end."""
        table = self.r.__dict__.setdefault('simple', {})
        if k not in table:
            table[k] = None
            try:
                x = type(self)(self.p, self.s, self.r)
                x.raw = True
                x.lift(k)
                blocks = [b for b in x.blocks if b.index in x.reached]
                if all(b.term[0] in ('jump', 'return') for b in blocks):
                    out, b, flow = [], x.blocks[0], self.r.__dict__.setdefault('flow', {}).setdefault(k, {})
                    while len(out) < 400:
                        out += [q for q in b.stmts if q.op not in ('load', 'same')]
                        for q in b.stmts:
                            flow[id(q)] = len(flow)
                        if b.term[0] != 'jump':
                            break
                        b = b.term[1]
                    table[k] = out
                    seen, self.r.__dict__.setdefault('looked', {})[k] = set(), set()
                    for b in blocks:
                        for q in b.stmts:
                            self.parameters(q, self.r.looked[k], seen)
            except Unknown:
                pass
        return table[k]

    def only_calls(self, k, to):
        """True for a constructor without parameters that does nothing but call the one of a class further down, `to`."""
        for _ in range(12):
            if self.m.string(self.m.methods[k].name) != '.ctor' or self.m.methods[k].parameterCount or not self.p.code_of.get(k):
                return False
            if self.p.code_of[k] == self.p.code_of.get(to):
                return True
            body = self.contents(k)
            if body is None or len(body) != 1 or body[0].op != 'call' or len(body[0].a[3]) != 1 or real(body[0].a[3][0]).op != 'param' or body[0].a[0] == k:
                return False
            k = body[0].a[0]
        return False

    def inert(self, k):
        """True for a constructor without parameters that may as well run earlier: all it does is to fill its own object with
        fixed values and new collections, and so does that of its base class."""
        table = self.r.__dict__.setdefault('still', {})
        if k in table:
            return table[k]
        table[k], d = False, self.m.methods[k]
        owner = self.p.full[d.declaring]
        if d.parameterCount or self.m.string(d.name) != '.ctor':
            return False
        if owner == 'System.Object' or owner.startswith('System.Collections.Generic.'):
            table[k] = True
            return True

        def harmless(q):
            if q.op == 'store':
                v = real(q.a[4]) if q.a[0] == 'obj' and real(q.a[1]).op == 'param' and real(q.a[1]).a == 0 else None
                return v is not None and v.op in ('const', 'fconst', 'text', 'new')
            if q.op == 'begin':
                return len(q.a) == 1 or not q.a[4] and self.inert(q.a[1])
            return q.op == 'call' and len(q.a[3]) == 1 and real(q.a[3][0]).op in ('param', 'new') and self.inert(q.a[0])
        body = self.contents(k)
        table[k] = body is not None and all(map(harmless, body))
        return table[k]

    def parameters(self, x, out, seen):
        """Which parameters a statement looks at."""
        x = real(x)
        if id(x) in seen:
            return
        seen.add(id(x))
        if x.op == 'param':
            out.add(x.a)
        todo = [x.a]
        while todo:
            y = todo.pop()
            if isinstance(y, E):
                self.parameters(y, out, seen)
            elif isinstance(y, (tuple, list)):
                todo += y
            elif isinstance(y, dict):
                todo += y.get('args', ())

    def matched(self, e, k):
        """(arguments, statements it stands for) when this constructor explains what was done to a new object."""
        body, b = self.contents(k), self.blocks[0] if e.op == 'param' else e.block
        if body is None:
            return None
        bound, made, used, looked = {}, {}, [], []
        flow = self.r.flow[k]
        if e.op != 'param' and e.t is not None and e.t.args:
            body, flow = self.for_types(k, body, flow, e.t.args)
        on_it = lambda q: q.a[0] == 'obj' and real(q.a[1]).op == 'param' and real(q.a[1]).a == 0
        final = {q.a[3]: q for q in body if q.op == 'store' and on_it(q)}
        stmts = [q for _, q in self.onwards(b)]
        inner = self.opened(e, k, body, stmts) if e.op != 'param' else None         # the base constructor's call here, taken apart as it is in there
        if inner:
            i = stmts.index(inner[0])
            stmts[i:i + 1] = inner[1]
        place = {id(q): i for i, q in enumerate(stmts)}
        start = at = stmts.index(e) + 1 if e.op != 'param' else 0
        mine = {}
        for q in stmts[start:]:
            if q.op == 'store' and q.a[0] == 'obj' and real(q.a[1]) is e:
                mine.setdefault(q.a[3], []).append(q)

        def kept(p):
            """What the constructor itself put where it reads now."""
            if p.op != 'load' or not (p.a[0] == 'local' or on_it(p)):
                return None
            rows = [q for q in body if q.op == 'store' and q.a[0] == p.a[0] and (q.a[1] == p.a[1] if p.a[0] == 'local' else on_it(q)) and (
                q.a[3] == p.a[3][:len(q.a[3])] or p.a[3] == q.a[3][:len(p.a[3])])]
            if len(rows) != 1 or rows[0].a[3] != p.a[3] or not flow.get(id(rows[0]), 1 << 30) < flow.get(id(p), -1):
                return None
            return real(rows[0].a[4])

        def number(p, depth=0):
            p = real(p)
            if p.op == 'const':
                return p.a
            if p.op == 'load':
                v = kept(p)
                return None if v is None else number(v, depth + 1)
            if p.op in ('add', 'sub', 'mul') and depth < 8:
                x, y = (number(q, depth + 1) for q in p.a)
                if x is not None and y is not None:
                    return (x + y if p.op == 'add' else x - y if p.op == 'sub' else x * y) & (1 << p.w) - 1
            return None

        def same(p, v, depth=0):
            p, v = real(p), real(v)
            if p.op == 'load':
                keep = dict(bound)
                if v.op == 'load' and p.t == v.t and p.w == v.w and p.f == v.f and place.get(id(v), -1) >= start and depth < 9 and p.a[0] != 'local' and parts(p.a, v.a, depth):
                    looked.append(v)
                    return True
                bound.clear()
                bound.update(keep)
                p = kept(p)
                return p is not None and depth < 9 and same(p, v, depth + 1)
            if v.op == 'const' and p.op in ('add', 'sub', 'mul') and p.w == v.w:
                return number(p) == v.a
            if p.op == 'len' and v.op == 'len':
                return parts(p.a, v.a, depth + 1)
            if p.op == 'param':
                if p.a == 0:
                    return v is e
                if p.a in bound:
                    return bound[p.a] is v or self.equal(bound[p.a], v)
                bound[p.a] = v
                return True
            if id(p) in made:
                return made[id(p)] is v
            if p.op != v.op or p.w != v.w or p.f != v.f or depth > 8 or p.op in ('phi', 'load', 'call', 'newobj', 'new', 'newarr', 'box', 'boxed', 'local'):
                return False
            return parts(p.a, v.a, depth)

        def parts(p, v, depth):
            if isinstance(p, E):
                return isinstance(v, E) and same(p, v, depth + 1)
            if isinstance(p, tuple):
                return isinstance(v, tuple) and len(p) == len(v) and all(parts(x, y, depth) for x, y in zip(p, v))
            return p == v

        handed, before = {}, {}

        def by_field(path, p):
            """(parameter, what it was given, the stores that say so) for a struct that the constructor copied and then stored field by field."""
            if p.op != 'load' or p.a[0] != 'local' or not 0 < len(p.a[3]) < len(path) or path[-len(p.a[3]):] != p.a[3]:
                return None
            rows = [q for q in body if q.op == 'store' and q.a[:2] == p.a[:2]]
            if len(rows) != 1 or rows[0].a[3] or real(rows[0].a[4]).op != 'param' or not flow.get(id(rows[0]), 1 << 30) < flow.get(id(p), -1):
                return None
            at = path[:-len(p.a[3])]
            if at not in handed:
                whole, leaves = mine.get(at), [(x, mine.get((*at, *x))) for _, _, x, _ in self.s.leaves(p.a[2])]
                handed[at] = (whole[0].a[4], whole[:1]) if whole else (self.whole_of(p.a[2], [(x, r[0].a[4]) for x, r in leaves]), [r[0] for _, r in leaves]) if all(r for _, r in leaves) else None
            return handed[at] and (rows[0].a[4], *handed[at])

        for q in body:
            if q.op == 'len':
                continue
            if q.op == 'store' and q.a[0] == 'local' and not q.a[3]:
                continue                                                # whoever reads it finds the value itself
            if q.op == 'store' and on_it(q):
                path, v = q.a[3], real(q.a[4])
                if final[path] is not q:
                    before.setdefault(path, []).append(v)
                    continue
                if v.op == 'load' and v.a[0] == 'local' and not v.a[3]:
                    v = kept(v) or v
                rows = mine.get(path, ())
                keep = dict(bound)
                hit = next((r for r in rows if same(v, r.a[4]) or (bound.clear() or bound.update(keep))), None)
                if hit is None and v.op == 'param' and self.s.struct(q.t or self.types[0]):
                    leaves = [(p, mine.get((*path, *p))) for _, _, p, _ in self.s.leaves(q.t)]
                    if all(r for _, r in leaves):
                        whole = self.whole_of(q.t, [(p, r[0].a[4]) for p, r in leaves])
                        if same(v, whole):
                            used += [r[0] for _, r in leaves]
                            continue
                if hit is None:
                    got = by_field(path, v)
                    if got and same(*got[:2]):
                        used += [r for r in got[2] if not any(r is u for u in used)]
                        continue
                    bound.clear()
                    bound.update(keep)
                if hit is not None:
                    used.append(hit)
                    for v in before.get(path, ()):                      # what it had put there first goes with it
                        keep = dict(bound)
                        r = next((r for r in rows if place[id(r)] < place[id(hit)] and not any(r is u for u in used) and same(v, r.a[4])), None)
                        if r is not None:
                            used.append(r)
                        else:
                            bound.clear()
                            bound.update(keep)
                elif v.op not in ('const', 'fconst') or not any(p[:len(path)] == path[:len(p)] for p in mine):      # an initial value may have been written over at once, an argument is needed
                    return None
                continue
            if q.op not in ('call', 'newobj', 'newarr', 'box', 'boxed', 'store') or q.op == 'store' and q.a[0] == 'local':
                return None
            base = q.op == 'call' and self.m.string(self.m.methods[q.a[0]].name) == '.ctor' and real(q.a[3][0]).op == 'param' and real(q.a[3][0]).a == 0
            if base and q.a[1].name == 'System.Object':
                continue
            want = ('begin', (q.a[0], q.a[1], q.a[2], q.a[3][1:])) if base and e.op != 'param' else (q.op, q.a)
            for i in range(at, len(stmts)):
                r, keep = stmts[i], dict(bound)
                have = r.a[1:] if r.op == 'begin' else r.a
                if r.op == want[0] and (r.t == q.t or r.op not in ('newarr', 'box', 'store')) and len(have) == len(want[1]) and (not base or e.op == 'param' or real(r.a[0]) is e) and parts(want[1], have, 0):
                    made[id(q)] = r
                    used.append(r)
                    at = i + 1
                    break
                bound.clear()
                bound.update(keep)
            else:
                if base and len(q.a[3]) == 1 and not any(r.op == 'begin' and real(r.a[0]) is e for r in stmts):
                    continue                                            # it does nothing, so nothing was left of it
                return None
        n = self.m.methods[k].parameterCount
        for i in range(1, n + 1):
            if i not in bound:
                t = self.p.type(self.m.params[self.m.methods[k].parameterStart + i - 1].type)
                if i in self.r.looked[k] or self.s.struct(t) or t.byref:
                    return None
                w, f = self.natural(t)                                  # it does not look at this one, so nobody knows what it was given
                bound[i] = fconst(0.0, w) if f else const(0, w)
        if used:
            stop = max(place[id(q)] for q in used)
            mine_too = {id(q) for q in used}
            if looked and any(id(q) not in mine_too and (q.op in ('call', 'newobj', 'throw', 'helper') or q.op == 'store' and not (isinstance(q.a[1], E) and real(q.a[1]) is e) and (
                    any(q.a[3][:len(v.a[3])] == v.a[3][:len(q.a[3])] for v in looked if v.a[0] == q.a[0]))) for q in stmts[min(place[id(v)] for v in looked):stop]):
                return None                                             # something else happens between a value it reads and its end
            if any(q not in used and q.op not in ('load', 'begin') and self.mentions(q, e) and not (q.op == 'store' and real(q.a[1]) is e) for q in stmts[start:stop]):
                return None
        if inner:
            if not all(any(q is u for u in used) for q in inner[1]):
                return None                                             # the base constructor does something that this one does not
            used = [u for u in used if not any(u is q for q in inner[1])] + [inner[0]]
        return [bound[i + 1] for i in range(n)], used

    def opened(self, e, k, body, stmts):
        """(call of a base constructor in this method, what that one does) if the constructor looked at has the call of that one folded in."""
        call = next((q for q in stmts if q.op == 'begin' and len(q.a) > 1 and real(q.a[0]) is e), None)
        ends = {q.a[0] for q in body if q.op == 'call' and q.a[3] and real(q.a[3][0]).op == 'param' and real(q.a[3][0]).a == 0}
        if call is None or call.a[1] in ends:
            return None
        rows = [call]
        for _ in range(4):
            last = next((q for q in rows if q.op == 'begin'), None)
            if last is None or last.a[1] in ends:
                break
            _, up, owner, own, args = last.a
            does = self.contents(up)
            if does is None or owner.args or own:
                return None

            def put(x):
                if isinstance(x, tuple):
                    return tuple(put(y) for y in x)
                if not isinstance(x, E):
                    return x
                x = real(x)
                if x.op == 'param':
                    return e if x.a == 0 else args[x.a - 1]
                if x.op in ('phi', 'load') or isinstance(x.a, tuple) and any(isinstance(y, (E, tuple)) for y in x.a):
                    raise LookupError
                return x
            made = []
            try:
                for q in does:
                    if q.op == 'store' and q.a[0] == 'obj' and real(q.a[1]).op == 'param' and real(q.a[1]).a == 0:
                        made.append(E('store', put(q.a), q.w, q.f, q.t))
                    elif q.op == 'call' and q.a[3] and real(q.a[3][0]).op == 'param' and real(q.a[3][0]).a == 0 and self.m.string(self.m.methods[q.a[0]].name) == '.ctor':
                        if q.a[1].name != 'System.Object':
                            made.append(E('begin', (e, q.a[0], q.a[1], q.a[2], put(q.a[3][1:])), 0))
                    else:
                        return None
            except LookupError:
                return None
            i = rows.index(last)
            rows[i:i + 1] = made
        return (call, rows) if rows != [call] else None

    def whole_of(self, t, rows):
        """Like build, for values that are there already."""
        first = real(rows[0][1])
        if first.op == 'part' and real(first.a[0]).t == t and all(real(v).op == 'part' and real(v).a[0] is first.a[0] and real(v).a[1] == p for p, v in rows):
            return first.a[0]
        return E('make', (t, tuple(rows)), 0, False, t)

    def mentions(self, q, e, depth=0):
        def look(x):
            if isinstance(x, E):
                x = real(x)
                return x is e or depth < 7 and x.op != 'phi' and self.mentions(x, e, depth + 1)
            return isinstance(x, tuple) and any(look(y) for y in x)
        return look(q.a) if isinstance(q.a, tuple) else False

    def folded_delegate(self, e):
        """The constructor of a delegate, folded in: the fields it fills are the runtime's."""
        t, n = e.t, 0
        while t is not None and t.name != 'System.Delegate' and n < 9:
            t, n = self.s.parent(t), n + 1
        if t is None or t.name != 'System.Delegate':
            return False
        named = lambda q: self.m.string(self.m.fields[q.a[3][0][0]].name)
        rows = [(b, q) for b in self.blocks if b.index in self.reached for q in b.stmts if q.op == 'store' and q.a[0] == 'obj' and real(q.a[1]) is e]
        mine = {named(q): q for b, q in rows if b is e.block}
        k = next((k for k in self.methods_of(e.t) if self.m.string(self.m.methods[k].name) == '.ctor' and self.m.methods[k].parameterCount == 2), None)
        if k is None or 'method' not in mine or real(mine['method'].a[4]).op != 'usage':
            raise Unknown('a delegate folded into its caller')
        target = mine['m_target'].a[4] if 'm_target' in mine else const(0)
        last = max((mine[x] for x in ('method', 'm_target') if x in mine), key=lambda q: q.seq)
        n = E('newobj', (k, e.t, (target, mine['method'].a[4])), 64, False, e.t)
        n.block, n.seq = e.block, last.seq
        e.block.stmts[e.block.stmts.index(last)] = n
        for b, q in rows:
            if q in b.stmts:
                b.stmts.remove(q)
        for q in list(e.block.stmts):
            if q is e or q.op == 'begin' and real(q.a[0]) is e:
                e.block.stmts.remove(q)
        e.op, e.a = 'same', n
        return True
