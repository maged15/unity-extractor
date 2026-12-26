"""IL for lifted methods. Whatever cannot be expressed raises Unknown and the method says so instead of having a body."""
import collections, gc, struct

import finals
import guards
import machine as mc
from assembly import Assembly, PROPERTIES, packed
from machine import E, as_int, binary, compare, const, isc, known_bits, negate, real, tr, zx
from program import Type, prim
from native import Border
from shapes import BYTES, CAST, NULL, NoWay, RANGE, SIGNED, TooLong, Unknown

RUNTIME = {'kfield', 'rgctx', 'objklass', 'ancestor', 'klass', 'helper', 'helped', 'code', 'statics'}
FINALLY = 'finally'
STATEMENTS = {'caught', 'check', 'load', 'store', 'call', 'either', 'newobj', 'newarr', 'len', 'box', 'boxed', 'as', 'cast', 'throw', 'new', 'begin', 'helper', 'helped'}
EFFECTS = STATEMENTS - {'caught', 'load', 'len', 'helped', 'as'}
HAPPENS = {'call', 'either', 'store', 'newobj', 'throw'}                             # what else can be noticed from outside
BIN = {'add': 0x58, 'sub': 0x59, 'mul': 0x5a, 'sdiv': 0x5b, 'udiv': 0x5c, 'srem': 0x5d, 'urem': 0x5e, 'and': 0x5f, 'or': 0x60, 'xor': 0x61, 'shl': 0x62, 'sar': 0x63, 'shr': 0x64, 'fadd': 0x58, 'fsub': 0x59, 'fmul': 0x5a, 'fdiv': 0x5b}
# comparison: (opcode after FE, negated)
TEST = {'eq': (1, 0), 'ne': (1, 1), 'slt': (4, 0), 'sge': (4, 1), 'sgt': (2, 0), 'sle': (2, 1), 'ult': (5, 0), 'uge': (5, 1), 'ugt': (3, 0), 'ule': (3, 1),
        'feq': (1, 0), 'fne': (1, 1), 'flt': (4, 0), 'fnlt': (4, 1), 'fgt': (2, 0), 'fngt': (2, 1), 'fge': (5, 1), 'fnge': (5, 0), 'fle': (3, 1), 'fnle': (3, 0)}
JUMP = {'eq': 0x3b, 'sge': 0x3c, 'sgt': 0x3d, 'sle': 0x3e, 'slt': 0x3f, 'ne': 0x40, 'uge': 0x41, 'ugt': 0x42, 'ule': 0x43, 'ult': 0x44,
        'feq': 0x3b, 'fge': 0x3c, 'fgt': 0x3d, 'fle': 0x3e, 'flt': 0x3f, 'fne': 0x40, 'fnlt': 0x41, 'fnle': 0x42, 'fngt': 0x43, 'fnge': 0x44}
GETTERS = {'UnityEngine.Matrix4x4': {'identityMatrix': 'get_identity', 'zeroMatrix': 'get_zero'}, 'System.Collections.Generic.List`1': {'_size': 'get_Count'}, 'System.Collections.Generic.Stack`1': {'_size': 'get_Count'}, 'System.Collections.Generic.Queue`1': {'_size': 'get_Count'}, 'System.Collections.Generic.LinkedList`1': {'count': 'get_Count'},
           'System.Collections.Generic.HashSet`1': {'_count': 'get_Count'}, 'System.Collections.Generic.LinkedListNode`1': {'item': 'get_Value'}, 'System.TimeSpan': {'_ticks': 'get_Ticks'},
           **{f'System.Collections.Generic.{x}/Enumerator': {'_current': 'get_Current', '_currentValue': 'get_Current', '_currentKey': 'get_Current', 'currentValue': 'get_Current', 'currentKey': 'get_Current', '_currentElement': 'get_Current'} for x in
              ('HashSet`1', 'Dictionary`2', 'Dictionary`2/ValueCollection', 'Dictionary`2/KeyCollection', 'Queue`1', 'Stack`1', 'LinkedList`1', 'SortedDictionary`2')},
           'System.Collections.Generic.List`1/Enumerator': {'_current': 'get_Current', 'current': 'get_Current'}, 'System.Nullable`1': {'hasValue': 'get_HasValue', 'has_value': 'get_HasValue', 'value': 'GetValueOrDefault'},
           'System.Collections.Generic.KeyValuePair`2': {'key': 'get_Key', 'value': 'get_Value'}, 'System.Collections.Generic.SortedList`2': {'_size': 'get_Count'},
           'System.ArraySegment`1': {'_array': 'get_Array', '_offset': 'get_Offset', '_count': 'get_Count'}}
MAKERS = {'System.Nullable`1': (('value',), ('hasValue', 'has_value')), 'System.Collections.Generic.KeyValuePair`2': (('key',), ('value',)), 'System.ArraySegment`1': (('_array',), ('_offset',), ('_count',)),
          'UnityEngine.Ray': (('m_Origin',), ('m_Direction',))}      # what their constructors take

SPANS = {'System.ReadOnlySpan`1': 'CreateReadOnlySpan', 'System.Span`1': 'CreateSpan'}     # the public way to make one of a place and a length
VECTORS = {'UnityEngine.Vector2', 'UnityEngine.Vector3', 'UnityEngine.Vector4', 'UnityEngine.Quaternion', 'UnityEngine.Color'}
KEPT_BY = {('MemoryPack.MemoryPackFormatterProvider/Check`1', 'registered'): 'IsRegistered'}          # what a generic method of the enclosing class returns
STAND_INS = {('UnityEngine.Quaternion', 'Internal_FromEulerRad'): ('EulerRotation', True), ('UnityEngine.Quaternion', 'Internal_ToEulerRad'): ('ToEuler', False)}


class Writer:
    def __init__(self, asm, lifted, recovery):
        self.asm, self.x, self.p, self.m, self.s, self.rec = asm, lifted, lifted.p, lifted.m, lifted.s, recovery
        self.items, self.locals, self.home, self.labels = [], [], {}, 0
        self.temps, self.numbers, self.held, self.pinned = {}, set(), [], set()
        self.finals, self.seek_finals, self.rewritten = {}, True, False

    # ---- output --------------------------------------------------------------------------------
    def op(self, code, operand=b''):
        self.items.append(('op', bytes([code]) if code < 256 else struct.pack('>H', code), operand))

    def token(self, code, ref):
        self.op(code, struct.pack('<I', self.asm.number(ref)))

    def jump(self, code, label):
        self.items.append(('jump', bytes([code]), label))

    def label(self):
        self.labels += 1
        return self.labels

    def mark(self, n):
        self.items.append(('mark', n))

    def number(self, v):
        self.numbers.add(v)
        if -1 <= v <= 8:
            self.op(0x16 + v)
        elif -128 <= v < 128:
            self.op(0x1f, struct.pack('<b', v))
        else:
            self.op(0x20, struct.pack('<i', v))

    def local(self, t, pinned=False):
        self.near(t)
        if self.asm.banned and t.kind != 'prim' and self.s.simple(t) not in BYTES:
            self.asm.vet(t)
        self.locals.append(t)
        n = len(self.locals) - 1
        if pinned:
            self.pinned.add(n)
        return n

    def ldloc(self, n):
        self.op(0x06 + n) if n < 4 else self.op(0x11, bytes([n])) if n < 256 else self.op(0xfe0c, struct.pack('<H', n))

    def stloc(self, n):
        self.op(0x0a + n) if n < 4 else self.op(0x13, bytes([n])) if n < 256 else self.op(0xfe0e, struct.pack('<H', n))

    def ldloca(self, n):
        self.op(0x12, bytes([n])) if n < 256 else self.op(0xfe0d, struct.pack('<H', n))

    def ldarg(self, n):
        self.op(0x02 + n) if n < 4 else self.op(0x0e, bytes([n])) if n < 256 else self.op(0xfe09, struct.pack('<H', n))

    def ldarga(self, n):
        self.op(0x0f, bytes([n])) if n < 256 else self.op(0xfe0a, struct.pack('<H', n))

    def push_receiver(self, e, k):
        """The address of a value of a type parameter: what is called may change it, which it could not do to a boxed copy."""
        t = e.t.plain()
        if e.t.byref:
            self.push(e)
            return self.asm.token(t)
        if e.op == 'load' and e.a[0] != 'local' or e.op == 'phi' or self.uses_of(e) > 1:
            self.x.torn = True                                            # for a class, the variable and a copy of it are the same: only code for a struct tells them apart
        if e.op == 'param' and id(e) not in self.home:
            self.ldarga(e.a)
        else:
            self.push(e, False)
            n = self.local(t)
            self.stloc(n)
            self.ldloca(n)
        return self.asm.token(t)

    def uses_of(self, e):
        """How often a value is used; that of an argument may be there more than once."""
        return sum(self.uses[id(q)] for q in self.need.values() if q is e or q.op == e.op == 'param' and q.a == e.a)

    # ---- which values are needed ---------------------------------------------------------------
    def awaited(self):
        """`await` on a task ends with a check that the C++ compiler builds in: did it fail, and if so, which error to raise. GetResult does all of that."""
        for b in self.blocks:
            c = real(b.term[1]) if b.term and b.term[0] == 'if' else None
            if c is None or c.op != 'cmp' or c.a[0] not in ('eq', 'ne') or not isc(real(c.a[2]), 0x1000000):
                continue
            v, failed = real(c.a[1]), b.term[2 + (c.a[0] == 'eq')]
            if v.op != 'and' or not isc(real(v.a[1]), 0x11000000) or real(v.a[0]).op != 'load' or not failed.stmts or failed.stmts[0].op != 'call':
                continue
            task, k = real(real(v.a[0]).a[1]), failed.stmts[0].a[0]
            if self.m.string(self.m.methods[k].name) == 'HandleNonSuccessAndDebuggerNotification' and real(failed.stmts[0].a[3][0]) is task and all(q.op != 'phi' for q in failed.stmts):
                b.term = ('jump', failed)
                self.x.awaits = {*getattr(self.x, 'awaits', ()), id(failed.stmts[0])}

    def await_ended(self, e):
        """task.GetAwaiter().GetResult()"""
        done, start = (self.library(n, w) for n, w in (('System.Runtime.CompilerServices.TaskAwaiter', 'GetResult'), ('System.Threading.Tasks.Task', 'GetAwaiter')))
        owner = Type('def', 'System.Runtime.CompilerServices.TaskAwaiter', self.p.find['System.Runtime.CompilerServices.TaskAwaiter'], value=True)
        self.push(e.a[3][0])
        self.token(0x6f, self.asm.method_token(start))
        n = self.local(owner)
        self.stloc(n)
        self.ldloca(n)
        self.token(0x28, self.asm.method_token(done))

    def library(self, name, method):
        i = self.p.find.get(name)
        k = next((k for k in self.x.methods_of(Type('def', name, i)) if self.m.string(self.m.methods[k].name) == method and self.m.methods[k].flags & 7 == 6), None) if i is not None else None
        if k is None:
            raise Unknown(f'{name}.{method}, which this build does not have')
        return k

    def plan(self):
        x = self.x
        self.blocks = [b for b in x.blocks if b.index in x.reached]
        self.awaited()
        self.demands()
        self.narrow()
        self.rewrite()
        self.merge_tests()
        self.collapse()
        self.finals = finals.Finals(self).run() if self.seek_finals else {}
        live, todo = {self.blocks[0].index}, [self.blocks[0]]
        while todo:
            for n in self.x.targets(todo.pop()):
                if n.index not in live:
                    live.add(n.index)
                    todo.append(n)
        self.blocks = [b for b in self.blocks if b.index in live]
        if not x.trys:
            self.pass_through()
        self.live = live = {b.index for b in self.blocks}
        self.joined()
        self.uses, self.need, self.users = collections.Counter(), {}, {}
        todo = []

        def use(e, b):
            if not isinstance(e, E):
                return
            e = real(e)
            if e.op == 'cat':                                       # halves of one value that went around a loop separately
                whole = mc.join(*e.a)
                if whole.op != 'cat':
                    e.op, e.a = 'same', whole
                    e = real(e)
            self.uses[id(e)] += 1
            self.users.setdefault(id(e), set()).add(b.index)
            if id(e) in self.need:
                return
            self.need[id(e)] = e
            todo.append((e, b))
        for b in self.blocks:
            for q in b.stmts:
                if q.op in EFFECTS:
                    self.uses[id(q)] += 0
                    if id(q) not in self.need:
                        self.need[id(q)] = q
                        todo.append((q, b))
            t = b.term
            for e in t[1:2]:
                if t[0] in ('if', 'switch', 'return', 'throw') and isinstance(e, E):
                    use(e, b)
        self.phis, harmless = collections.defaultdict(list), collections.Counter()
        while todo:
            e, b = todo.pop()
            here = e.block if e.block is not None else b
            if e.op == 'phi':
                self.phis[e.block.index].append(e)
                for q, v in e.a['args']:
                    if q.index in live and e.block in self.x.targets(q):
                        v = real(v)
                        if v is not e and v.op != 'undef':
                            use(v, q)
                continue
            for v in self.parts(e):
                use(v, here)
            if e.op == 'cmp' and e.a[0] in ('feq', 'fne'):
                x, y = (mc.as_float(v) for v in e.a[1:])
                harmless[id(x)] += y.op == 'fconst' and y.a != 0         # neither 0 nor NaN is that
        for e in self.need.values():
            if e.op == 'math' and e.a[0] == '%1' and self.uses[id(e)] != harmless[id(e)]:
                raise Unknown('the part behind the point, of what may be an endless number')
        self.places()
        self.enclose()

    def places(self):
        """Where a span starts is a place that the garbage collector knows, and so is what lies some elements further on, or a
        variable that only ever holds such places or null."""
        known, found = {}, True
        for e in self.need.values():
            path = e.a[3] if e.op == 'load' else e.a[1] if e.op == 'part' else ()
            if self.span_start(path):
                known[id(e)] = path[-2][1].args[0].ref()
            elif e.op == 'call' and e.t is not None and e.t.byref and self.m.string(self.m.methods[e.a[0]].name) == 'GetRawStringData':
                known[id(e)] = e.t
        if not known:
            return
        while found:
            found = False
            for e in self.need.values():
                if id(e) in known or e.w != 64 or e.f or e.t is not None:
                    continue
                if e.op == 'add':
                    t = known.get(id(real(e.a[0])))
                    if t is not None and id(real(e.a[1])) not in known:
                        known[id(e)], found = t, True
                elif e.op == 'phi':
                    vals = [real(v) for q, v in e.a['args'] if real(v) is not e]
                    kinds = {known[id(v)] for v in vals if id(v) in known}
                    if len(kinds) == 1 and all(id(v) in known or isc(v, 0) for v in vals):
                        known[id(e)], found = kinds.pop(), True
        for e in self.need.values():
            if id(e) in known:
                e.t = known[id(e)]

    def demands(self):
        """Checks that nothing afterwards repeats: an object that is never used again, or a loop that ends in an error."""
        rows = [b for b in self.blocks if b.check]
        if not rows:
            return
        need, todo = set(), []

        def want(e):
            e = real(e)
            if id(e) not in need:
                need.add(id(e))
                todo.append(e)
        for b in self.blocks:
            for q in b.stmts:
                if q.op in EFFECTS:
                    want(q)
            for e in b.term[1:2]:
                if isinstance(e, E) and b.term[0] in ('if', 'switch', 'return', 'throw'):
                    want(e)
        while todo:
            e = todo.pop()
            for v in (v for _, v in e.a['args']) if e.op == 'phi' else self.parts(e):
                want(v)
        notes = {}

        def touched(b):
            """[(objects used, arrays read or written, whether anything happens, objects unboxed)] of the statements of a block."""
            if b.index not in notes:
                out = notes[b.index] = []
                for q in b.stmts:
                    if id(q) not in need:
                        continue
                    if q.op in ('cast', 'as'):
                        out.append((id(real(q.a[0])), id(q), None))
                        continue
                    objects, arrays, opened = set(), [], set()
                    for w in (q, *(w for v in self.parts(q) for w in self.inside(v) if w.op not in STATEMENTS)):
                        if w.op in ('load', 'store', 'addr') and w.a[0] in ('obj', 'elem', 'unboxed'):
                            objects.add(id(real(w.a[1])))
                            if w.a[0] == 'elem':
                                arrays.append((id(real(w.a[1])), w.a[2]))
                        elif w.op in ('len', 'throw'):
                            objects.add(id(real(w.a[0])))
                        elif w.op == 'unbox':
                            objects.add(id(real(w.a[0])))
                            opened.add(id(real(w.a[0])))
                        elif w.op == 'call' and w.a[3] and not self.m.methods[w.a[0]].flags & 0x10:
                            objects.add(id(real(w.a[3][0])))
                        elif w.op == 'either':
                            objects.add(id(real(w.a[1].a[3][0])))
                    if objects or q.op in HAPPENS:
                        out.append((objects, arrays, q.op in HAPPENS, opened))
            return notes[b.index]

        def plain(i):
            i = real(i)
            while i.op in ('zx', 'sx', 'tr') and min(i.w, real(i.a[0]).w) >= 32:          # not (byte)k, which is another place than k
                i = real(i.a[0])
            return i

        def again(asks, j):
            """Whether a use of place j makes the same check as this one: the same place, or one further on."""
            if asks is None or not isinstance(j, E):
                return False
            i, dim = asks
            j = real(j)
            if j.op == 'indices':
                j = j.a[dim or 0]
            elif dim is not None:
                return False
            i, j = plain(i), plain(j)
            if isc(i) and isc(j):
                return j.a >= i.a
            return i is j or self.x.equal(i, j)

        def asked(c):
            """(place, dimension or None) a range check asks about."""
            if c.op != 'cmp':
                return None
            how, x, y = c.a[0], plain(c.a[1]), real(c.a[2])
            if how == 'ult' and plain(y).op == 'len':
                n, place = plain(y), x
            elif x.op == 'len' and how == 'ugt':
                n, place = x, y
            elif x.op == 'len' and how == 'ne' and isc(y, 0):
                n, place = x, y
            elif x.op == 'len' and how == 'uge' and isc(y) and y.a:
                n, place = x, const(y.a - 1, y.w)
            elif how == 'ne' and isc(y, 0) and x.op == 'and' and plain(x.a[0]).op == 'len' and isc(real(x.a[1])):
                n, low = plain(x.a[0]), ~real(x.a[1]).a & mc.MASK[x.w]        # some bit above these is set: at least so many
                if low & low + 1:
                    return None
                place = const(low, 32)
            else:
                return None
            return place, n.a[1] if len(n.a) > 1 else None

        def sure(asks, v):
            """Whether an array that was made here has that place anyway."""
            if asks is None or v.op != 'newarr':
                return False
            n, i = real(v.a[asks[1] or 0]), plain(asks[0])
            return isc(n) and isc(i) and i.a < n.a

        def repeated(b, v, which, place=None):
            seen, todo, within = set(), [], b.within

            def follow(b, same):
                ways = self.x.targets(b)
                if b.term[0] == 'try' and any(t.entries is b.kind[1].entries for t in within):
                    ways = ways[:1]           # the check is made inside this try block: an error from the use that repeats it takes the same way
                for n in ways:
                    more, met = set(same), False
                    for e in merges.get(n.index, ()):                    # the way there may already use it, or go on under another name
                        for q, x in e.a['args']:
                            if q is b:
                                x = real(x)
                                if id(x) in same:
                                    more.add(id(e))
                                met = met or any(w.op == 'addr' and w.a[0] in (('elem', 'obj'), ('elem',), (), ())[which] and id(real(w.a[1])) in same and (which != 1 or again(place, w.a[2])) for w in self.inside(x))
                    if not met and (n.index, frozenset(more)) not in seen:
                        seen.add((n.index, frozenset(more)))
                        todo.append((n, more))
            follow(b, {id(v)})
            while todo:
                n, same = todo.pop()
                if len(seen) > 500:
                    return False
                for row in touched(n):
                    if row[2] is None:
                        if row[0] in same:
                            same = same | {row[1]}
                    elif any(a in same and again(place, i) for a, i in row[1]) if which == 1 else not same.isdisjoint(row[which]):
                        if not all(n in t.body for t in within):
                            return False                  # the use lies outside the try block: its error would get past the handler
                        break
                    elif row[2]:
                        return False
                else:
                    if not self.x.targets(n):
                        return False
                    follow(n, same)
            return True
        merges = collections.defaultdict(list)
        for e in self.x.phis:
            if e.op == 'phi' and id(e) in need:
                merges[e.block.index].append(e)
        for b in rows:
            c, error = b.check
            c = real(c)
            v, which = None, {RANGE: 1, CAST: 3}.get(error, 0)
            if which == 3:                                  # what is unboxed only later, elsewhere or not at all still has to be of that type here
                v = real(c.a[0])
            elif which:                                       # without a length in it, no later use is known to make the same check
                v = next((real(w.a[0]) for w in self.inside(c) if w.op == 'len'), None)
            elif c.op == 'cmp' and c.a[0] == 'ne' and any(isc(real(y), 0) for y in c.a[1:]):
                v = next(real(y) for y in c.a[1:] if not isc(real(y), 0))
                if v.op in ('new', 'newobj', 'newarr', 'box', 'text'):
                    continue
                if v.w != 64:                               # a number asked in place of the object that is null when it is zero
                    v = None
            asks = asked(c) if which == 1 else None
            if v is not None and which == 1 and sure(asks, v):
                continue
            if v is None or not repeated(b, v, which, asks):
                e = E('check', (c, error), 0)
                at = self.under(b)
                e.block = at
                at.stmts.insert(len(at.stmts) if at is b else 0, e)

    def under(self, b):
        """Where to write the check at the end of a block. Its error may be raised in a try block that begins only behind
        it. Where other code comes first, the check stood before the try block, and only the compiler let both share the raise."""
        n, entered = b, False
        while not all(n in t.body for t in b.within):
            entered = entered or n.term[0] == 'try' and any(n.term[1] in t.body for t in b.within)
            ways = self.x.targets(n)[:1 if n.term[0] == 'try' else None]
            if len(ways) != 1 or n is not b and any(q.op in EFFECTS for q in n.stmts) or sum(ways[0] in self.x.targets(q) for q in self.blocks) != 1:
                if entered:
                    raise Unknown('a check that a handler has to see cannot be put where it sees it')
                return b
            n = ways[0]
        return n

    def parts(self, e):
        """The values a value is made of."""
        if e.op in ('param', 'const', 'fconst', 'undef', 'klass', 'text', 'usage', 'local', 'statics', 'sp'):
            return
        a = e.a
        if e.op == 'make':
            yield from (v for _, v in a[1])
        elif e.op == 'call':
            yield from a[3]
        elif e.op == 'either':
            yield a[0]
            yield from a[1].a[3]
        elif e.op == 'newobj':
            yield from a[2]
        elif e.op in ('load', 'store', 'addr'):
            kind, x, y, path = a[:4]
            if kind in ('obj', 'elem', 'ref', 'unboxed'):
                yield x
            if kind == 'elem':
                yield y
            if e.op == 'store':
                yield a[4]
        elif isinstance(a, tuple):
            for v in a:
                if isinstance(v, E):
                    yield v

    def inside(self, e):
        """Every value an expression consists of, down to statements and merges."""
        seen, todo = set(), [real(e)]
        while todo:
            v = todo.pop()
            if id(v) in seen:
                continue
            seen.add(id(v))
            yield v
            if v.op in STATEMENTS or v.op == 'phi':
                continue
            todo += [real(q) for q in self.parts(v)]

    # ---- shapes the compiler made --------------------------------------------------------------
    def narrow(self):
        """Merged registers of which only the low part counts (the rest is left over from something else) as the small values they are."""
        phis = [e for e in self.x.phis if e.op == 'phi' and not e.f and e.w in (32, 64) and (e.t is None or self.s.simple(e.t))]
        if not phis:
            return
        need, todo = {}, []

        def visit(e, d):
            e = real(e)
            if d > need.get(id(e), 0):
                need[id(e)] = d
                todo.append((e, d))
        for b in self.blocks:
            for q in b.stmts:
                for v in self.parts(q):
                    visit(v, 64)
            for e in b.term[1:2]:
                if isinstance(e, E):
                    visit(e, 64)
        while todo:
            e, d = todo.pop()
            op, a = e.op, e.a
            d = min(d, e.w or 64)
            if op == 'phi':
                for _, v in a['args']:
                    visit(v, d)
            elif op in ('tr', 'lo'):
                visit(a[0], d)
            elif op == 'zx':
                visit(a[0], min(d, real(a[0]).w))
            elif op == 'sx':
                visit(a[0], min(d, real(a[0]).w))
            elif op == 'ins':
                visit(a[1], min(d, real(a[1]).w))
                if d > real(a[1]).w:
                    visit(a[0], d)
            elif op == 'cat':
                visit(a[0], min(d, 32))
                if d > 32:
                    visit(a[1], d - 32)
            elif op == 'and' and e.w > 1 and isc(real(a[1])):
                m = real(a[1]).a & mc.MASK.get(d, (1 << d) - 1)
                if m:
                    visit(a[0], m.bit_length())
            elif op in ('and', 'or', 'xor', 'add', 'sub', 'mul') and e.w > 1 and not e.f:
                visit(a[0], d)
                visit(a[1], d)
            elif op == 'shl' and isc(real(a[1])):
                if d > real(a[1]).a:
                    visit(a[0], d - real(a[1]).a)
            elif op == 'shr' and isc(real(a[1])):
                visit(a[0], min(e.w, d + real(a[1]).a))
            else:
                for v in self.parts(e):
                    visit(v, 64)
        made = []
        for e in phis:
            d = need.get(id(e), 0)
            n = next(n for n in (8, 16, 32, 64) if n >= d)
            if d and n < e.w:
                new = E('phi', dict(e.a), n)
                new.block, new.seq = e.block, e.seq
                made.append(new)
                e.op, e.a, e.t = 'same', mc.zx(new, e.w), None
        for e in made:
            e.a['args'] = [(q, self.lowest(v, e.w)) for q, v in e.a['args']]
        flag = lambda v: v.op == 'undef' or v.w == 1 or isc(v) and v.a in (0, 1) or v.op == 'zx' and real(v.a[0]).w == 1 or v.t is not None and self.s.simple(v.t) == 'bool'
        for e in made:
            vals = [v for v in (real(v) for _, v in e.a['args']) if v.op != 'undef' and v is not e]
            ts = {v.t for v in vals if v.t is not None and not isc(v)}
            if e.w == 8 and vals and all(flag(v) for v in vals):
                e.t = prim('bool')
            elif len(ts) == 1 and all(isc(v) or v.t is not None for v in vals) and self.x.natural(next(iter(ts))) == (e.w, False):
                e.t = next(iter(ts))
        self.x.phis += made

    def lowest(self, e, n):
        """The low n bits, without anything that has no part in them."""
        e = real(e)
        if e.op == 'undef':
            return e if e.w == n else E('undef', e.a, n)
        if e.op == 'ins':
            return self.lowest(e.a[1] if real(e.a[1]).w >= n else E('or', (e.a[0], mc.zx(e.a[1], e.w)), e.w), n) if real(e.a[1]).w >= n else tr(e, n)
        if e.op == 'and' and e.w > 1 and isc(real(e.a[1])) and not real(e.a[1]).a & mc.MASK[n]:
            return const(0, n)
        if e.op in ('or', 'xor', 'and') and e.w > 1:
            x, y = self.lowest(e.a[0], n), self.lowest(e.a[1], n)
            if e.op != 'and' and isc(x, 0):
                return y
            if e.op != 'and' and isc(y, 0):
                return x
            return binary(e.op, x, y) if x.op != 'undef' and y.op != 'undef' else tr(e, n)
        if e.op == 'zx' and real(e.a[0]).w > n:
            return self.lowest(e.a[0], n)
        return tr(e, n)

    def rewrite(self):
        """Library code that was folded into the method, as the calls it was."""
        for b in self.blocks:                                             # List.Add: room left, or not
            t = b.term
            if t[0] != 'if':
                continue
            for n in t[2:4]:
                c = next((q for q in n.stmts if q.op == 'call'), None)
                if c is None or self.m.string(self.m.methods[c.a[0]].name) != 'AddWithResize':
                    continue
                k, owner, own, args, v = c.a
                add = next(k for k in self.x.methods_of(owner) if self.m.string(self.m.methods[k].name) == 'Add')
                c.a = (add, owner, own, args, v)
                b.term = ('jump', n)
                self.forget(b, owner, args[0])
                break
        self.alive()
        for b in self.blocks:                                             # what == of two rotations does
            for q in b.stmts:
                if q.op == 'call' and q.a[1].name == 'UnityEngine.Quaternion' and self.m.string(self.m.methods[q.a[0]].name) == 'IsEqualUsingDot' and self.m.image_of[q.a[1].index] is not self.m.image_of[self.x.d.declaring]:
                    d = real(q.a[3][0])
                    if d.op == 'call' and self.m.string(self.m.methods[d.a[0]].name) == 'Dot':
                        q.a = (*q.a[:3], d.a[3], False)
        for b in self.blocks:
            for q in list(b.stmts):
                if q.op not in ('load', 'store') or q.a[0] != 'elem':
                    continue
                kind, x, i, path = q.a[:4]
                x = real(x)
                if x.op != 'load' or not x.a[3]:
                    continue
                f, owner = x.a[3][-1]
                if owner.name != 'System.Collections.Generic.List`1' or self.reach(f) or len(x.a[3]) != 1:
                    continue
                name = 'get_Item' if q.op == 'load' else 'set_Item'
                k = next(k for k in self.x.methods_of(owner) if self.m.string(self.m.methods[k].name) == name)
                if q.op == 'store':
                    if path:
                        raise Unknown('a write into a list')
                    q.op, q.a, q.w = 'call', (k, owner, (), (x.a[1], i, q.a[4]), False), 0
                    self.forget(b, owner, x.a[1])
                    continue
                t = owner.args[0]
                w, fl = (0, False) if self.s.struct(t) else self.x.natural(t)
                c = E('call', (k, owner, (), (x.a[1], i), False), w, fl, t)
                c.block, c.seq = b, q.seq
                b.stmts[b.stmts.index(q)] = c
                q.op, q.a = 'same', E('part', (c, path), q.w, q.f, q.t) if path else c
        for b in self.blocks:                                             # List.Clear
            for q in list(b.stmts):
                if q.op != 'store' or q.a[0] != 'obj' or len(q.a[3]) != 1 or q.a[3][0][1].name != 'System.Collections.Generic.List`1' or not isc(real(q.a[4]), 0) or self.m.string(self.m.fields[q.a[3][0][0]].name) != '_size' or self.reach(q.a[3][0][0]):
                    continue
                owner, obj = q.a[3][0][1], q.a[1]
                named = lambda s, name: s.op in ('load', 'store') and s.a[0] == 'obj' and len(s.a[3]) == 1 and s.a[3][0][1] == owner and self.x.equal(s.a[1], obj) and self.m.string(self.m.fields[s.a[3][0][0]].name) == name
                if not any(named(s, '_version') and s.op == 'store' for s in b.stmts):
                    continue
                if b.term[0] == 'if':
                    for n, j in (b.term[2:4], b.term[:1:-1]):
                        if n.term == ('jump', j) and [s.op for s in n.stmts if s.op != 'load'] == ['call']:
                            c = next(s for s in n.stmts if s.op == 'call')
                            if self.m.string(self.m.methods[c.a[0]].name) == 'Clear' and c.a[1].name == 'System.Array' and named(real(c.a[3][0]), '_items'):
                                b.term = ('jump', j)
                                for e in self.x.phis:
                                    if e.op == 'phi' and e.block is j:
                                        e.a['args'] = [(p, v) for p, v in e.a['args'] if p is not n]
                                break
                k = next(k for k in self.x.methods_of(owner) if self.m.string(self.m.methods[k].name) == 'Clear')
                q.op, q.a, q.w = 'call', (k, owner, (), (obj,), False), 0
                self.forget(b, owner, obj)

    def alive(self):
        """Leave out blocks nothing leads to any more."""
        live, todo = {self.blocks[0].index}, [self.blocks[0]]
        while todo:
            for n in self.x.targets(todo.pop()):
                if n.index not in live:
                    live.add(n.index)
                    todo.append(n)
        self.blocks = [b for b in self.blocks if b.index in live]

    def forget(self, b, owner, obj):
        """Drop the list's own bookkeeping, which the call does again; it may have been noted some way before."""
        seen = set()
        while b.index not in seen:
            seen.add(b.index)
            n = len(b.stmts)
            self.forget_in(b, owner, obj)
            ups = [q for q in self.blocks if b in self.x.targets(q)]
            if len(b.stmts) < n or len(ups) != 1:
                return
            b = ups[0]

    def forget_in(self, b, owner, obj):
        for q in list(b.stmts):
            if q.op == 'store' and q.a[0] == 'obj' and q.a[3] and q.a[3][-1][1] == owner and self.m.string(self.m.fields[q.a[3][-1][0]].name) == '_version' and self.x.equal(q.a[1], obj):
                b.stmts.remove(q)

    def merge_tests(self):
        """Two branches on one float comparison (it may be unordered) are one."""
        count = collections.Counter(n.index for b in self.blocks for n in set(self.x.targets(b)))
        for b in self.blocks:
            again = True
            while again and b.term[0] == 'if':
                again = False
                c, yes, no = b.term[1:]
                for flip in (False, True):
                    c1, out, on = (negate(c), no, yes) if flip else (c, yes, no)
                    if on.term[0] != 'if' or count[on.index] != 1 or [q for q in on.stmts if q.op != 'load'] or on is b:
                        continue
                    d, y2, n2 = on.term[1:]
                    for flip2 in (False, True):
                        c2, o2, r2 = (negate(d), n2, y2) if flip2 else (d, y2, n2)
                        if o2 is out:
                            both = mc.both('or', real(c1), real(c2))
                            if both.op == 'cmp':
                                b.term = ('if', both, out, r2)
                                for e in self.x.phis:
                                    if e.op == 'phi' and e.block is r2:
                                        e.a['args'] = [(b if q is on else q, v) for q, v in e.a['args']]
                                again = True
                                break
                    if again:
                        break

    def collapse(self):
        """Branches only the runtime takes notice of (looking up an interface's methods) lead to one place."""
        def reached():
            live, todo = set(), [self.blocks[0]]
            while todo:
                q = todo.pop()
                if q not in live:
                    live.add(q)
                    todo += self.x.targets(q)
            return live
        live = reached()
        for b in self.blocks:
            t = b.term
            if b not in live or t[0] != 'if' or not any(v.op in RUNTIME for v in self.inside(t[1])):
                continue
            ways = []
            for n in t[2:4]:
                seen, todo = [], [n]
                while todo:
                    q = todo.pop(0)
                    if q not in seen:
                        seen.append(q)
                        todo += self.x.targets(q)
                ways.append(seen)
            meet = [q for q in ways[0] if q in ways[1]]
            for j in meet:
                region, todo, ok = set(), list(t[2:4]), True
                while todo:
                    q = todo.pop()
                    if q is j or q in region:
                        continue
                    region.add(q)
                    if q is b or q.term[0] in ('return', 'throw', 'stop') or any(s.op in EFFECTS for s in q.stmts):
                        ok = False
                        break
                    todo += self.x.targets(q)
                if ok:
                    for e in self.x.phis:
                        if e.op == 'phi' and e.block is j:
                            vs = [self.settled(v, region, b) for q, v in e.a['args'] if q in region or q is b]
                            if vs and all(self.x.equal(v, vs[0]) for v in vs):
                                e.a['args'] = [(q, v) for q, v in e.a['args'] if q not in region and q is not b] + [(b, vs[0])]
                            else:
                                e.a['args'] = [(q, v) for q, v in e.a['args'] if q not in region and q is not b] + [(b, E('klass', None))]
                    b.term = ('jump', j)
                    live = reached()
                    break
            else:
                raise Unknown('a decision about the runtime\'s own data')

    def settled(self, v, region, b, seen=()):
        """A value that takes several ways through a region, as the one it is."""
        v = real(v)
        if v.op != 'phi' or v.block not in region or any(v is s for s in seen):
            return v
        vs = [self.settled(x, region, b, (*seen, v)) for q, x in v.a['args'] if q in region or q is b]
        vs = [x for x in vs if not any(x is s for s in (*seen, v))]
        return vs[0] if vs and all(self.x.equal(x, vs[0]) for x in vs) else v

    # ---- access --------------------------------------------------------------------------------
    def nested_in(self, i):
        me = self.x.d.declaring
        while me is not None:
            if me == i:
                return True
            me = self.p.outer.get(me)
        return False

    def near(self, t):
        """Open up the nested types this method names from outside the class they are private to."""
        if t.kind in ('array', 'ptr'):
            return self.near(t.of)
        for a in t.args:
            self.near(a)
        if t.kind in ('def', 'inst'):
            self.near_index(t.index)

    def near_index(self, i):
        up = self.p.outer.get(i)
        if self.m.image_of[i] is not self.m.image_of[self.x.d.declaring] or self.nested_in(i):
            return
        while up is not None and not self.nested_in(up):
            flags = self.m.types[i].flags & 7
            if flags == 3 or flags in (4, 6) and not self.descends(up):
                self.asm.opened.add(('TypeDef', i))
            i, up = up, self.p.outer.get(up)

    def reach(self, f):
        """True when this method may use a field by name; the field is opened up when it belongs to the same assembly."""
        i = self.p.field_owner(f)
        flags = self.p.type(self.m.fields[f].type).attrs & 7
        if not self.visible(i):
            return False
        if flags == 6 or self.nested_in(i):
            return True
        same = self.m.image_of[i] is self.m.image_of[self.x.d.declaring]
        if flags in (3, 5) and same:
            return True
        if flags in (4, 5) and self.descends(i) or flags in (3, 5) and self.friend(i):
            return True
        if same:
            self.asm.opened.add(('Field', f))
            return True
        if self.may_ask(i) and not self.m.string(self.m.fields[f].name).startswith('<'):
            self.asm.asked.add(('Field', f))
            return True
        return False

    def may_ask(self, i):
        """True when the library that has type `i` is written anew as well, so that it can let this one in; asked for only when nothing else was left."""
        return self.rec.pleading and self.m.image_of[i].i in self.rec.doors

    def visible(self, i):
        """True when this method may name a type of another assembly."""
        if self.m.image_of[i] is self.m.image_of[self.x.d.declaring]:
            self.near_index(i)
            return True
        while i is not None:
            flags = self.m.types[i].flags & 7
            if not (flags in (1, 2) or flags in (0, 5, 7) and self.friend(i) or flags in (4, 7) and self.p.outer.get(i) is not None and self.descends(self.p.outer[i])):
                if not self.may_ask(i):
                    return False
                self.asm.asked.add(('TypeDef', i))
            i = self.p.outer.get(i)
        return True

    def friend(self, i):
        """True when the other assembly lets this one in."""
        return self.m.string(self.m.image_of[self.x.d.declaring].name).removesuffix('.dll') in self.p.friends(self.m.image_of[i])

    def descends(self, i):
        t = self.x.me
        if self.p.full[i] == 'System.Object':
            return True
        while t is not None:
            if t.index == i:
                return True
            t = self.s.parent(t)
        return False

    def callable(self, k):
        d = self.m.methods[k]
        i, flags = d.declaring, d.flags & 7
        same = self.m.image_of[i] is self.m.image_of[self.x.d.declaring]
        if not self.visible(i):
            raise Unknown(f'a call to {self.p.full[i]}.{self.m.string(d.name)}, which is not public')
        if flags == 6 or self.nested_in(i) or flags in (3, 5) and (same or self.friend(i)) or flags in (4, 5) and self.descends(i):
            return
        if same:
            self.asm.opened.add(('MethodDef', k))
            return
        if self.may_ask(i) and not flags_virtual(d):
            self.asm.asked.add(('MethodDef', k))
            return
        raise Unknown(f'a call to {self.p.full[i]}.{self.m.string(d.name)}, which is not public')

    def getter(self, f, owner, static=False):
        name = self.m.string(self.m.fields[f].name)
        want = GETTERS.get(owner.name, {}).get(name)
        if not self.visible(owner.index):
            raise Unknown(f'the hidden field {owner.name}.{name}')
        for k in self.x.methods_of(owner):
            d = self.m.methods[k]
            if (d.flags & 7 == 6 or d.flags & 7 in (4, 5) and self.descends(owner.index)) and not d.parameterCount and bool(d.flags & 0x10) == static and (self.m.string(d.name) == want or want is None and self.rec.returns_field(k, f)):
                return k
        if owner.value and not static:                          # a conversion, such as the one from LayerMask to int
            for k in self.x.methods_of(owner):
                d = self.m.methods[k]
                if d.flags & 7 == 6 and d.flags & 0x10 and d.parameterCount == 1 and self.p.type(self.m.params[d.parameterStart].type) == owner and self.rec.returns_field(k, f):
                    return k
        raise Unknown(f'the hidden field {owner.name}.{name}')

    def setter(self, f, owner, static=False):
        """A public method that does nothing but set a field."""
        for k in self.x.methods_of(owner):
            d = self.m.methods[k]
            if (d.flags & 7 == 6 or d.flags & 7 in (4, 5) and self.descends(owner.index)) and d.parameterCount == 1 and bool(d.flags & 0x10) == static and self.rec.sets_field(k, f):
                return k
        return None

    def cover(self, f, owner):
        """[(field, first byte, bytes)] of accessible fields that lie exactly where a hidden one does."""
        rows = [(o, g, self.s.measure(x)[0], x) for o, g, x in self.s.fields(owner)]
        o, _, n, _ = next((r for r in rows if r[1] == f), (0, f, 0, None))
        out, at = [], o
        while at < o + n:
            r = next((r for r in rows if r[0] == at and r[1] != f and at + r[2] <= o + n and self.s.simple(r[3]) and self.reach(r[1])), None)
            if r is None:
                return None
            out.append((r[1], at - o, r[2]))
            at += r[2]
        return (out or None) if owner.value else None

    def hole(self, path, write=False):
        """(fields up to it, struct, offset, type) of a field inside a struct of plain numbers that there is no other way to than by its place in memory."""
        i = next((i for i, (f, owner) in enumerate(path) if not self.reach(f) and (write or not self.gives(f, owner))), None)
        if i is None:
            return None
        f, owner = path[i]
        rows = self.s.leaves(owner) if owner.kind == 'def' and owner.value else ()
        at = next((r for r in rows if r[2] == tuple(path[i:])), None)
        if at is None or not all(self.s.simple(r[3]) for r in rows) or not self.visible(owner.index):
            return None
        if write and i == len(path) - 1 and (self.setter(f, owner) is not None or self.property(f, owner, True)):
            return None
        return path[:i], owner, at[0], self.s.simple(at[3])

    def gives(self, f, owner):
        """True when a hidden field of a struct can be read through a public method or property."""
        try:
            self.getter(f, owner)
            return True
        except Unknown:
            return bool(self.property(f, owner))

    def number_at(self, at, t, write=False):
        """With the address of a struct variable pushed: read a number inside it (or have it ready for one to be written)."""
        self.op(0xe0)
        if at:
            self.number(at)
            self.op(0x58)
        if not write:
            self.op({'bool': 0x47, 'byte': 0x47, 'sbyte': 0x46, 'short': 0x48, 'char': 0x49, 'ushort': 0x49, 'int': 0x4a, 'uint': 0x4b, 'long': 0x4c, 'ulong': 0x4c, 'float': 0x4e, 'double': 0x4f}[t])

    def push_number(self, v, t):
        if real(v).t is not None and (self.s.reference(real(v).t) or self.s.pointer(real(v).t)):
            raise Unknown('an object where a number belongs')
        self.push_as(v, t)

    def write_number(self, t):
        self.op(0x56 if t == 'float' else 0x57 if t == 'double' else {1: 0x52, 2: 0x53, 4: 0x54, 8: 0x55}[BYTES[t]])

    def struct_in(self, n, t):
        """A value that sits in a variable already."""
        e = E('held', (), 0, False, t)
        self.home[id(e)] = n
        self.held.append(e)
        return e

    # ---- places --------------------------------------------------------------------------------
    def walk_to(self, kind, x, y, path, write=False):
        """Push what a load or store starts from; returns the fields still to follow."""
        if kind in ('obj', 'ref'):
            self.push(x)
            if kind == 'obj' and y is not None:
                self.token(0x74, self.asm.token(self.s.bound(y) if y.kind == 'var' else y))
        elif kind == 'unboxed':
            self.push(x.a[0])
            self.token(0x79, self.asm.token(y))
        elif kind == 'elem':
            self.push(x)
            self.push(y)
            if path:
                self.element(x, 0x8f)
        elif kind == 'local':
            if path:
                self.ldloca(y if isinstance(y, int) else x)
        for f, owner in path[:-1]:
            self.step_into(f, owner, True, kind == 'statics' and f == path[0][0], write)

    def element(self, x, code):
        """The instruction for an element of an array; one of several dimensions has methods for it."""
        t = real(x).t.plain()
        if t.rank == 1:
            return self.token(code, self.asm.token(t.of))
        name, back, last = {0x8f: ('Address', b'\x10' + self.asm.sig(t.of), b''), 0xa3: ('Get', self.asm.sig(t.of), b''), 0xa4: ('Set', b'\x01', self.asm.sig(t.of))}[code]
        self.of_array(t, 0x28, name, t.rank + bool(last), back + b'\x08' * t.rank + last)

    def of_array(self, t, code, name, n, signature):
        self.token(code, self.asm.member(self.asm.token(t), name, b'\x20' + packed(n) + signature))

    def one_index(self, e):
        """Refuses an index that still has the length of a dimension in it: a loop that counts places, not rows."""
        todo, seen = list(e.a), set()
        while todo:
            x = real(todo.pop())
            if id(x) in seen:
                continue
            seen.add(id(x))
            if x.op == 'len' and len(x.a) == 2:
                raise Unknown('a place in an array of several dimensions, counted by itself')
            if x.op == 'phi':
                todo += [v for _, v in x.a['args']]
            elif x.op not in STATEMENTS:
                todo += self.parts(x)

    def step_into(self, f, owner, address, static=False, write=False):
        if not self.reach(f):
            if write:                                                      # what a getter returns is a copy: writing into it would be lost
                raise Unknown(f'a write into the hidden field {owner.name}.{self.m.string(self.m.fields[f].name)}')
            name, up = KEPT_BY.get((owner.name, self.m.string(self.m.fields[f].name))), self.p.outer.get(owner.index)
            if static and name and up is not None and not address:
                k = next((k for k in self.x.methods_of(Type('def', self.p.full[up], up)) if self.m.string(self.m.methods[k].name) == name and not self.m.methods[k].parameterCount and self.m.methods[k].container >= 0), None)
                if k is not None:
                    return self.token(0x28, self.asm.method_token(k, None, owner.args))
            if owner.name == 'Unity.Collections.NativeArray`1' and self.m.string(self.m.fields[f].name) == 'm_Buffer' and not static and not address:
                return self.buffer(owner)
            if owner.name == 'System.Runtime.CompilerServices.TaskAwaiter' and self.m.string(self.m.fields[f].name) == 'm_task' and not address:      # all there is in it
                t = self.x.type_of_path(owner, ((f, owner),))
                self.token(0x28, self.asm.method_token(self.library('Unity.Collections.LowLevel.Unsafe.UnsafeUtility', 'As'), None, (owner, t)))
                return self.op(0x50)
            try:
                k = self.getter(f, owner, static)
            except Unknown:
                name = self.property(f, owner)
                if not name or static:
                    raise
                self.token(0x28, self.asm.member(self.asm.token(owner), 'get_' + name, b'\x20\x00' + self.asm.sig(self.x.type_of_path(owner, ((f, owner),)))))
                k = None
            if k is not None and not static and self.m.methods[k].flags & 0x10:
                self.token(0x71, self.asm.token(owner))
            if k is not None:
                self.token(0x28 if owner.value or static else 0x6f, self.asm.method_token(k, owner))
            if address:
                t = self.x.type_of_path(owner, ((f, owner),))
                n = self.local(t)
                self.stloc(n)
                self.ldloca(n)
            return
        self.token((0x7f if address else 0x7e) if static else 0x7c if address else 0x7b, self.asm.field_token(f, owner))

    def span_start(self, path):
        """True for the place a span starts at, which it keeps in a struct of its own."""
        return len(path) > 1 and path[-2][1].name in SPANS and path[-1][1].name == 'System.ByReference`1'

    def of_span(self, name, t):
        """A public method that takes a span, or that makes one out of a place and a length."""
        i = self.p.find.get('System.Runtime.InteropServices.MemoryMarshal')
        fits = lambda d: self.p.type(self.m.params[d.parameterStart].type).name == t.name if name == 'GetReference' else d.parameterCount == 2
        k = next((k for k in self.x.methods_of(Type('def', '', i)) if self.m.string(self.m.methods[k].name) == name and fits(self.m.methods[k])), None) if i is not None else None
        if k is None:
            raise Unknown(f'{name} for a span, which this build does not have')
        self.token(0x28, self.asm.method_token(k, None, t.args))

    def as_span(self):
        """MemoryExtensions.AsSpan(string)."""
        i = self.p.find.get('System.MemoryExtensions')
        for k in self.x.methods_of(Type('def', '', i)) if i is not None else ():
            d = self.m.methods[k]
            if self.m.string(d.name) == 'AsSpan' and d.parameterCount == 1 and self.p.type(self.m.params[d.parameterStart].type) == prim('string'):
                return k
        raise Unknown('AsSpan, which this build does not have')

    def make_span(self, t, rows):
        """A span out of the place it starts at and its length: what its own constructors do once they have checked both."""
        start = size = None
        for path, v in rows:
            v = real(v)
            if len(path) == 1 and v.op == 'make' and v.t is not None and v.t.name == 'System.ByReference`1' and len(v.a[1]) == 1:
                start = v.a[1][0][1]
            elif self.span_start(path):
                start = v
            elif len(path) == 1 and self.s.simple(self.x.type_of_path(t, path)):
                size = v
            else:
                raise Unknown('a span made of something else')
        if start is None or size is None:
            raise Unknown('half of a span')
        at = t.args[0]
        self.push_as(start, Type(at.kind, at.name, at.index, at.args, at.of, at.rank, True, at.value, at.attrs))
        self.push_as(size, prim('int'))
        self.of_span(SPANS[t.name], t)

    def buffer(self, owner, value=False):
        """The memory of a native array whose address (or itself) is pushed."""
        i = self.p.find.get('Unity.Collections.LowLevel.Unsafe.NativeArrayUnsafeUtility')
        k = next((k for k in self.x.methods_of(Type('def', '', i)) if self.m.string(self.m.methods[k].name) == 'GetUnsafeBufferPointerWithoutChecks'), None) if i is not None else None
        if k is None:
            raise Unknown('the memory of a native array')
        if not value:
            self.token(0x71, self.asm.token(owner))
        self.token(0x28, self.asm.method_token(k, None, owner.args))

    def write_load(self, e):
        kind, x, y, path = e.a
        if self.span_start(path):
            self.write_load(E('load', (kind, x, y, path[:-2]), 0, False, path[-2][1]))
            return self.of_span('GetReference', path[-2][1])
        if path and (kind != 'statics' or len(path) > 1) and not self.reach(path[-1][0]):
            rows = self.cover(*path[-1])
            hole = None if rows else self.hole(path)
            if hole:
                up, owner, at, t = hole
                self.write_load(E('load', (kind, x, y, up), 0, False, owner))
                return self.read_hole(owner, at, t)
            for i, (g, o, n) in enumerate(rows or ()):
                self.write_load(E('load', (kind, x, y, (*path[:-1], (g, path[-1][1]))), 8 * n))
                if o:
                    self.number(8 * o)
                    self.op(0x62)
                if i:
                    self.op(0x60)
            if rows:
                return
        if kind == 'unboxed' and not path:
            self.push(x.a[0])
            return self.token(0xa5, self.asm.token(y))
        self.walk_to(kind, x, y, path)
        if path:
            f, owner = path[-1]
            return self.step_into(f, owner, False, kind == 'statics' and len(path) == 1)
        if kind == 'elem':
            self.element(x, 0xa3)
        elif kind == 'local':
            self.ldloc(x)
        else:
            self.token(0x71, self.asm.token(y))

    def read_hole(self, owner, at, t):
        n = self.local(owner)
        self.stloc(n)
        self.ldloca(n)
        self.number_at(at, t)

    def write_store(self, e):
        kind, x, y, path, v = e.a
        w = real(v)
        if path and w.op == 'part' and w.a[1] and w.a[1][-1] == path[-1] and path[-1][1].value and len(self.s.leaves(path[-1][1])) == 1:      # all there is in it: the struct is copied
            whole = real(w.a[0]) if len(w.a[1]) == 1 else E('part', (w.a[0], w.a[1][:-1]), 0, False, path[-1][1])
            return self.write_store(E('store', (kind, x, y, path[:-1], whole), 0, False, path[-1][1]))
        hole = self.hole(path, True) if path and not all(self.reach(f) for f, _ in path) and not (self.reach(path[-1][0]) or self.cover(*path[-1])) else None
        if hole:
            up, owner, at, t = hole
            n = x if kind == 'local' and not up else self.local(owner)
            if n is not x:
                self.write_load(E('load', (kind, x, y, up), 0, False, owner))
                self.stloc(n)
            self.ldloca(n)
            self.number_at(at, t, True)
            self.push_number(v, e.t)
            self.write_number(t)
            return None if n is x else self.write_store(E('store', (kind, x, y, up, self.struct_in(n, owner)), 0, False, owner))
        hidden = path and not self.reach(path[-1][0])
        rows = self.cover(*path[-1]) if hidden and (kind != 'statics' or len(path) > 1) else None
        if rows:
            for g, o, n in rows:
                t = self.x.type_of_path(path[-1][1], ((g, path[-1][1]),))
                self.write_store(E('store', (kind, x, y, (*path[:-1], (g, path[-1][1])), tr(binary('shr', as_int(v), const(8 * o, 8)), 8 * n)), 0, False, t))
            return
        self.walk_to(kind, x, y, path, True)
        self.push_as(v, e.t)
        if path:
            f, owner = path[-1]
            if hidden:
                if kind != 'statics' or len(path) > 1:
                    return self.set_property(f, owner)
                k = self.setter(f, owner, True)
                if k is not None:
                    return self.token(0x28, self.asm.method_token(k, owner))
                raise Unknown(f'a write to the hidden field {owner.name}.{self.m.string(self.m.fields[f].name)}')
            self.token(0x80 if kind == 'statics' and len(path) == 1 else 0x7d, self.asm.field_token(f, owner))
        elif kind == 'elem':
            self.element(x, 0xa4)
        elif kind == 'local':
            self.stloc(x)
        else:
            self.token(0x81, self.asm.token(y))

    # ---- values --------------------------------------------------------------------------------
    def type_for(self, e):
        """The type of a variable that keeps a value."""
        t = e.t
        if e.op == 'boxed' or e.op == 'box' or e.op == 'as' and t.kind == 'var':
            return prim('object')
        if t is not None and (self.s.struct(t) or self.x.natural(t) == (e.w, e.f)):
            return t
        if e.f:
            return prim('float' if e.w == 32 else 'double')
        return prim({1: 'bool', 8: 'byte', 16: 'ushort', 32: 'int', 64: 'long'}[e.w])

    def push_open(self, e, t):
        """Push a value where one of a type parameter is wanted."""
        while e.op in ('zx', 'sx', 'tr', 'lo') and e.t is None and id(e) not in self.home and self.s.simple(t):
            e = real(e.a[0])
        if self.open(e) and e.t.plain() == t:
            return self.push(e, False)
        if self.s.reference(t) and not isc(e, 0):
            self.push(e)
            return self.token(0xa5, self.asm.token(t))
        if not self.nothing(e) or e.op == 'undef':
            raise Unknown('something else in place of a type parameter')
        n = self.local(t)
        self.ldloca(n)
        self.token(0xfe15, self.asm.token(t))
        self.ldloc(n)

    def push_as(self, e, t):
        e = real(e)
        if e.op == 'undef':
            raise Unknown('a value nobody set')
        if t.kind == 'var' and not t.byref:
            return self.push_open(e, t)
        if self.open(e) and e.t.of is not None and not self.s.reference(e.t):
            raise Unknown('a type parameter used as what it stands for')
        if self.s.struct(t):
            if e.op == 'const':
                raise Unknown('a number in place of a struct')
            return self.push(e)
        if self.s.reference(t):
            if e.op == 'cat':
                raise Unknown('an object in two halves')
            if isc(e) and e.a:
                raise Unknown('a number where an object is expected')
            if e.t is not None and not e.t.byref and not isc(e) and (self.s.pointer(e.t) or self.s.simple(e.t)):
                if not self.found_null(e):
                    raise Unknown('a number where an object is expected')
                return self.op(0x14)
            return self.op(0x14) if isc(e, 0) else self.push(e)
        if self.s.pointer(t):
            if self.object(e):
                if not self.found_null(e):
                    raise Unknown('an object where a number is expected')
                e = const(0, 64)
            if isc(e):
                self.number(0) if not e.a else self.op(0x21, struct.pack('<Q', e.a))
                return self.op(0xd3 if not t.byref else 0xe0)
            if e.op == 'usage' and e.a[0] == 'method':
                k, spec = e.a[1]
                d, cls, own = self.p.spec(spec) if spec is not None else (k, (), ())
                self.callable(k)
                owner = Type('inst' if cls else 'def', self.p.full[self.m.methods[k].declaring], self.m.methods[k].declaring, tuple(cls))
                return self.token(0xfe06, self.asm.method_token(k, owner, own))
            if e.op == 'kfield' and real(e.a[0]).op == 'objklass' and len(e.a) == 2:         # a delegate for a virtual method
                slot, odd = divmod(e.a[1] - self.x.at['virtual'], 2 * self.p.w)
                o = real(real(e.a[0]).a[0])
                if slot >= 0 and odd == self.p.w and o.t is not None:
                    k, cls, own = self.x.virtual(o.t, slot)
                    self.callable(k)
                    owner = Type('inst' if cls else 'def', self.p.full[self.m.methods[k].declaring], self.m.methods[k].declaring, tuple(cls))
                    self.push(o)
                    return self.token(0xfe07, self.asm.method_token(k, owner, own))
            if not t.byref and self.moved_pointer(e):
                return self.native(e)
            self.push(e)
            return self.op(0xd3) if e.op == 'bits' and not t.byref else None      # 64 bits of a float: a long until then
        w, f = self.x.natural(t)
        s = self.s.simple(t)
        whole = real(e.a[0]) if e.op == 'tr' and e.t is None else None
        if s and not f and whole is not None and whole.w == 64 and whole.op not in ('const', 'usage') and self.object(whole):
            e = whole                                                       # half of an object's address
        if s and (e.op == 'text' or not f and self.object(e)):
            if self.found_null(e):                                          # a register that was just found to be zero stands for the number
                e = const(0, w)
            else:
                raise Unknown('an object where a number is expected')        # what it is merged with only ever was null
        if s and e.op != 'is' and e.t is not None and self.s.empty(e.t):
            raise Unknown('an empty struct used as a number')
        if f:
            e = mc.as_float(e)
            if e.w != w:
                raise Unknown('a number of another size')
            return self.push(e)
        e = as_int(e)
        if e.w > w and not isc(e):
            e = tr(e, w)
        if isc(e):
            v = mc.SIGN(tr(e, w).a, w) if s in SIGNED or w >= 32 else tr(e, w).a
            return self.op(0x21, struct.pack('<q', mc.SIGN(v & mc.MASK[64], 64))) if w == 64 else self.number(v)
        if e.w < w and w == 64:
            raise Unknown('a number of another size')
        self.whole(e, s in SIGNED)

    def whole(self, e, signed):
        """Push a small number so that all 32 bits count."""
        e = real(e)
        if e.op != 'is' and e.t is not None and self.s.empty(e.t):
            raise Unknown('an empty struct used as a number')
        if e.w >= 32 or e.w == 1:
            return self.push(e)
        if isc(e):
            return self.number(mc.SIGN(e.a, e.w) if signed else e.a)
        self.push(e)
        s = self.s.simple(e.t) if e.t is not None else None
        if not signed and (e.op == 'and' and isc(real(e.a[1])) or e.op == 'zx'):
            return
        if e.op in ('load', 'param', 'call', 'phi') and s and BYTES[s] * 8 == e.w and (s in SIGNED) == signed:
            return
        self.op({(8, True): 0x67, (16, True): 0x68, (8, False): 0xd2, (16, False): 0xd1}[(e.w, signed)])

    def object(self, e):
        """True for a reference to an object, which is no number to IL."""
        return e.t is not None and not e.t.byref and e.op not in ('const', 'klass', 'usage', 'objklass', 'is') and self.s.reference(e.t)

    def open(self, e):
        """True for values of a type parameter: objects only once they are boxed."""
        return e.t is not None and e.t.kind == 'var' and not e.t.byref and e.op not in ('box', 'boxed', 'as')

    def push(self, e, whole=True):
        e = real(e)
        n = self.home.get(id(e))
        known = self.known_state(e)
        if known is not None:
            return self.number(known)
        self.ldloc(n) if n is not None else self.build(e)
        if whole and self.open(e):
            if not self.s.reference(e.t):
                raise Unknown('a type parameter used as what it stands for')
            self.token(0x8c, self.asm.token(e.t))

    def build(self, e):
        op, a = e.op, e.a
        if op == 'at':                                                  # an element of memory without bounds
            self.push(a[0])
            self.push(a[1])
            self.op(0xd3)
            self.token(0xfe1c, self.asm.token(a[2]))
            self.op(0x5a)
            return self.op(0x58)
        if op == 'indices':
            self.one_index(e)
            for x in a:
                self.push(x)
            return None
        if op == 'const':
            self.op(0x21, struct.pack('<Q', a)) if e.w == 64 else self.number(mc.SIGN(a, 32) if e.w == 32 else a)
        elif op == 'fconst':
            self.op(0x22, struct.pack('<f', a)) if e.w == 32 else self.op(0x23, struct.pack('<d', a))
        elif op == 'param':
            self.ldarg(a)
        elif op == 'text':
            self.op(0x72, struct.pack('<I', self.asm.user(a)))
        elif op == 'part':
            if not a[1]:
                return self.push(a[0])
            if self.span_start(a[1]):
                self.push(E('part', (a[0], a[1][:-2]), 0, False, a[1][-2][1]) if a[1][:-2] else a[0])
                return self.of_span('GetReference', a[1][-2][1])
            rows = None if self.reach(a[1][-1][0]) else self.cover(*a[1][-1])
            if rows:                                                       # a hidden number made of open ones
                f, owner = a[1][-1]
                v = None
                for g, o, n in rows:
                    p = E('part', (a[0], (*a[1][:-1], (g, owner))), 8 * n, False, self.x.type_of_path(owner, ((g, owner),)))
                    v = p if len(rows) == 1 else binary('or', v, binary('shl', zx(p, e.w), const(8 * o, 8))) if v is not None else zx(p, e.w)
                return self.push(v)
            hole = self.hole(a[1])
            if hole:
                up, owner, at, t = hole
                self.push(E('part', (a[0], up), 0, False, owner) if up else a[0])
                return self.read_hole(owner, at, t)
            self.push(a[0])
            for f, owner in a[1]:
                if self.reach(f):
                    self.token(0x7b, self.asm.field_token(f, owner))
                else:
                    n = self.local(owner)
                    self.stloc(n)
                    self.ldloca(n)
                    self.step_into(f, owner, False)
        elif op == 'local':
            self.ldloca(a[0])
        elif op == 'addr':
            kind, x, y, path = a
            self.walk_to(kind, x, y, path or ((None, None),) if kind == 'elem' else path)            # an element's own address, too, is one ldelema
            if path:
                f, owner = path[-1]
                if not self.reach(f):
                    raise Unknown('the address of a hidden field')
                self.token(0x7f if kind == 'statics' and len(path) == 1 else 0x7c, self.asm.field_token(f, owner))
            elif kind == 'local':
                self.ldloca(x)
        elif op == 'unbox':
            self.push(a[0])
            self.token(0x79, self.asm.token(a[1]))
        elif op == 'boxed':
            self.push(a[0])
        elif op == 'make':
            self.make(e)
        elif op == 'is':
            self.push(a[0])
            self.token(0x75, self.asm.token(e.t))
            self.op(0x14)
            self.op(0xfe03)
        elif op in ('cmp', 'not') or e.w == 1 and op in ('and', 'or', 'xor'):
            self.test(e)
        elif op == 'select':
            self.choice(e)
        elif op == 'zx':
            self.whole(a[0], False)
            if e.w == 64:
                self.op(0x6e)
        elif op == 'sx':
            x = real(a[0])
            if x.w == 1:
                self.push(x)
                self.op(0x65)
            else:
                self.whole(x, True)
            if e.w == 64:
                self.op(0x6a)
        elif op in ('tr', 'lo'):
            x = as_int(a[0])
            if op == 'tr' and x.op in ('ins', 'or', 'xor'):
                y = self.lowest(x, e.w)
                if y.op != 'tr':
                    return self.push(y)
            self.push(x)
            if x.w == 64 and e.w <= 32:
                self.op(0x69)
        elif op == 'hi':
            if a[0].t is not None and self.s.reference(a[0].t):
                raise Unknown('an object in two halves')
            self.push(as_int(a[0]))
            self.number(32)
            self.op(0x64)
            self.op(0x69)
        elif op == 'ins':
            self.push(binary('or', binary('and', a[0], const(~mc.MASK[a[1].w], e.w)), zx(a[1], e.w)))
        elif op == 'cat':
            self.push(binary('or', zx(as_int(a[0]), 64), binary('shl', zx(as_int(a[1]), 64), const(32, 8))))
        elif op == 'neg':
            self.push(a[0])
            self.op(0x65)
        elif op == 'fneg':
            self.push(a[0])
            self.op(0x65)
        elif op in ('fabs', 'sqrt'):
            x = real(a[0])
            self.push(x)
            single = e.w == 32
            if op == 'sqrt' and single:
                self.op(0x6c)
            code = b'\x0c' if single and op == 'fabs' else b'\x0d'
            self.token(0x28, self.asm.member(self.asm.named('System.Math'), 'Abs' if op == 'fabs' else 'Sqrt', b'\x00\x01' + code + code))
            if op == 'sqrt' and single:
                self.op(0x6b)
        elif op == 'math':
            for v in a[1:]:
                self.push(v)
                if e.w == 32 and a[0][0] != '%':
                    self.op(0x6c)
            if a[0][0] == '%':
                return self.op(0x5d)
            self.token(0x28, self.asm.member(self.asm.named('System.Math'), a[0], bytes([0, len(a) - 1, 0x0d]) + b'\x0d' * (len(a) - 1)))
            if e.w == 32:
                self.op(0x6b)
        elif op == 'i2f':
            self.whole(a[0], True)
            self.op(0x6b if e.w == 32 else 0x6c)
        elif op == 'f2i':
            self.push(a[0])
            self.op(0x69 if e.w == 32 else 0x6a)
        elif op == 'f2f':
            self.push(a[0])
            self.op(0x6b if e.w == 32 else 0x6c)
        elif op in ('bits', 'float'):
            x = real(a[0])
            n = self.local(prim({(32, True): 'float', (64, True): 'double', (32, False): 'int', (64, False): 'long'}[(x.w, x.f)]))
            self.push(x)
            self.stloc(n)
            self.ldloca(n)
            self.op({(32, True): 0x4e, (64, True): 0x4f, (32, False): 0x4a, (64, False): 0x4c}[(e.w, e.f)])
        elif op in ('rol', 'ror'):
            x, n = a
            n = as_int(n)
            back = const(e.w - n.a, 8) if isc(n) else E('neg', (n,), n.w)
            self.push(E('or', (E('shl', (x, n), e.w), E('shr', (x, back), e.w)) if op == 'rol' else (E('shr', (x, n), e.w), E('shl', (x, back), e.w)), e.w))
        elif op == 'long':
            self.push(a[3])
        elif op in BIN:
            self.arithmetic(e)
        elif op == 'usage':
            raise Unknown(f'a {a[0]} of the runtime as a value')
        elif op == 'undef':
            raise Unknown('a value nobody set')
        else:
            raise Unknown(f'a value of the kind {op}')

    def arithmetic(self, e):
        op, (x, y) = e.op, e.a[:2]
        x, y = real(x), real(y)
        if op in ('shr', 'sar', 'shl'):
            self.whole(x, op == 'sar') if op != 'shl' else self.push(x)
            if isc(y):
                self.number(y.a & (31 if e.w <= 32 else 63))
            else:
                self.push(y)
                self.number(31 if e.w <= 32 else 63)
                self.op(0x5f)
        elif op == 'add' and e.t is not None and e.t.byref and x.t == e.t:       # a place some elements further on
            self.push(x)
            self.push(y)
            self.op(0xd3)
        elif op == 'add' and isc(y) and mc.SIGN(y.a, y.w) < 0 and e.w in (32, 64):
            self.push(x)
            self.push(const(-y.a, y.w))
            return self.op(0x59)
        elif op in ('sdiv', 'srem', 'udiv', 'urem') and e.w < 32:
            raise Unknown('a division of small numbers')
        else:
            if self.moved_pointer(e):
                self.native(e)
                return self.op(0x6e)                                       # the number, as all code around it takes it
            for v in (x, y):
                if v.t is not None and v.w == 64 and not self.s.simple(v.t) and not self.raw(v):
                    raise Unknown('arithmetic with an address')
                self.push(v)
                if self.raw(v):
                    self.op(0x6e)
        self.op(BIN[op])

    def raw(self, v):
        return v.t is not None and v.w == 64 and v.t.kind == 'ptr' and not v.t.byref

    def nonempty(self, arr):
        """True where the only way here comes from checks that arr is neither null nor empty."""
        b, n = self.way if self.way[0] is not None else (self.here, None)
        not_null = not_empty = False
        for _ in range(40):
            if b is None:
                break
            t = b.term
            if n is not None and t[0] == 'if' and t[2] is not t[3] and real(t[1]).op == 'cmp':
                kind, x, y = real(t[1]).a
                x, y = real(x), real(y)
                if self.x.equal(x, arr) and isc(y, 0) and (kind == 'ne' and n is t[2] or kind == 'eq' and n is t[3]):
                    not_null = True
                while x.op in ('zx', 'tr'):
                    x = real(x.a[0])
                if x.op == 'len' and len(x.a) == 1 and self.x.equal(x.a[0], arr) and isc(y, 0):
                    if kind in ('ne', 'ugt', 'sgt') and n is t[2] or kind in ('eq', 'ule', 'sle') and n is t[3]:
                        not_empty = True
            if not_null and not_empty:
                return True
            ups = [q for q in self.blocks if b in self.x.targets(q)]
            if len(ups) != 1 or ups[0] is b:
                break
            b, n = ups[0], b
        return False

    def pinned_first(self, e):
        """True for the address of element 0 of a checked, non-empty 1D unmanaged array."""
        if e.op != 'add' or e.w != 64 or e.t is not None:
            return False
        x, y = map(real, e.a[:2])
        if not isc(y, 4 * self.p.w) or x.t is None or x.t.kind != 'array' or x.t.rank != 1 or x.t.byref:
            return False
        elem = x.t.of
        if self.s.reference(elem) or not all(self.s.empty(t) or self.s.simple(t) in BYTES for _, _, _, t in self.s.leaves(elem)):
            return False
        return self.nonempty(x)

    def moved_pointer(self, e):
        """True for an unsafe pointer that some bytes are added to or taken from."""
        return self.pinned_first(e) or e.op in ('add', 'sub') and e.w == 64 and e.t is None and any(self.raw(v) or self.moved_pointer(v) for v in map(real, e.a[:2]))

    def native(self, v):
        """Push a value as what pointer arithmetic takes."""
        v = real(v)
        if self.raw(v):
            return self.push(v)
        if self.pinned_first(v) and id(v) not in self.home:
            arr = real(v.a[0])
            elem = arr.t.of
            self.push(arr)
            self.number(0)
            self.token(0x8f, self.asm.token(elem))
            n = self.local(elem.ref(), pinned=True)
            self.stloc(n)
            self.ldloc(n)
            return self.op(0xe0)
        if self.moved_pointer(v) and id(v) not in self.home:
            x, y = map(real, v.a[:2])
            if v.op == 'add' and isc(y) and mc.SIGN(y.a, 64) < 0:
                self.native(x)
                self.native(const(-y.a, 64))
                return self.op(0x59)
            self.native(x)
            self.native(y)
            return self.op(BIN[v.op])
        if v.t is not None and v.w == 64 and not self.s.simple(v.t):
            raise Unknown('arithmetic with an address')
        self.push(v)
        self.op(0xd3)

    def sides(self, c):
        """Push both sides of a comparison."""
        op, x, y = c.a
        x, y = real(x), real(y)
        if any(v.op in RUNTIME for v in (x, y)):
            raise Unknown('a decision about the runtime\'s own data')
        if op[0] == 'f':
            self.push(x)
            return self.push(y)
        for v, o in ((x, y), (y, x)):
            if isc(v, 0) and o.t is not None and self.s.reference(o.t) and v.w == 64:
                self.op(0x14)
            elif isc(v, 0) and o.t is not None and self.s.pointer(o.t):
                self.number(0)
                self.op(0xd3)
            elif v.w < 32:
                self.whole(v, op[0] == 's')
            else:
                self.push(v)

    def test(self, c):
        """Push a condition as 0 or 1."""
        c = real(c)
        if id(c) in self.home:
            return self.ldloc(self.home[id(c)])
        if c.op == 'not':
            self.test(c.a[0])
            self.number(0)
            return self.op(0xfe01)
        if c.op in ('and', 'or', 'xor'):
            self.test(c.a[0])
            self.test(c.a[1])
            return self.op(BIN[c.op])
        if c.op != 'cmp':
            return self.push(c)
        op, x, y = c.a
        if op in ('ford', 'funo'):
            for v in (x, y):
                self.push(v)
                self.push(v)
                self.op(0xfe01)
            self.op(0x5f)
        elif op in ('fone', 'fueq'):
            self.push(x)
            self.push(y)
            self.op(0xfe04)
            self.push(x)
            self.push(y)
            self.op(0xfe02)
            self.op(0x60)
        else:
            self.sides(c)
            code, flip = TEST[op]
            self.op(0xfe00 | code)
            if flip:
                self.number(0)
                self.op(0xfe01)
            return
        if op in ('funo', 'fueq'):
            self.number(0)
            self.op(0xfe01)

    def branch(self, c, label):
        """Jump when a condition holds."""
        c = real(c)
        if id(c) not in self.home:
            if c.op == 'not':
                self.test(c.a[0])
                return self.jump(0x39, label)
            if c.op == 'is':
                self.push(c.a[0])
                self.token(0x75, self.asm.token(c.t))
                return self.jump(0x3a, label)
            if c.op == 'cmp' and c.a[0] in ('eq', 'ne') and isc(real(c.a[2]), 0):
                x = real(c.a[1])
                if x.op in RUNTIME:
                    raise Unknown('a decision about the runtime\'s own data')
                self.whole(x, False) if x.w < 32 else self.push(x)
                return self.jump(0x39 if c.a[0] == 'eq' else 0x3a, label)
            if c.op == 'cmp' and c.a[0] in JUMP:
                self.sides(c)
                return self.jump(JUMP[c.a[0]], label)
        self.test(c)
        self.jump(0x3a, label)

    def choice(self, e):
        c, x, y = (real(v) for v in e.a)
        if c.op == 'is' and isc(y, 0) and self.x.equal(x, c.a[0]) and not c.t.value:
            self.push(x)
            return self.token(0x75, self.asm.token(c.t))
        yes, end = self.label(), self.label()
        self.branch(c, yes)
        t = self.type_for(e)
        self.push_as(y, t)
        self.jump(0x38, end)
        self.mark(yes)
        self.push_as(x, t)
        self.mark(end)

    def make(self, e):
        t, rows = e.a
        if t.kind == 'var':
            raise Unknown('pieces of a type parameter')
        vals = [real(v) for _, v in rows]
        if len(vals) == 1 and vals[0].op == 'usage' and t.name in ('System.RuntimeFieldHandle', 'System.RuntimeTypeHandle', 'System.RuntimeMethodHandle'):
            kind, v = vals[0].a
            if kind == 'field':
                return self.token(0xd0, self.asm.field_token(v[1], v[0]) if isinstance(v, tuple) else self.asm.field_token(v))
            if kind == 'type':
                return self.token(0xd0, self.asm.token(v))
            raise Unknown('a handle of the runtime')
        more = []
        for path, v in rows:                                            # fields that lie on top of each other: the accessible ones say it all
            f, owner = path[-1]
            parts = None if self.reach(f) else self.cover(f, owner)
            if not parts:
                more.append((path, v))
            elif not all(any(p == (*path[:-1], (g, owner)) for p, _ in rows) for g, _, _ in parts):
                more += [((*path[:-1], (g, owner)), tr(binary('shr', as_int(v), const(8 * o, 8)), 8 * n)) for g, o, n in parts]
        rows = more
        if t.name in MAKERS:
            return self.make_known(t, rows)
        if t.name in SPANS and not all(self.nothing(v) for _, v in rows):
            return self.make_span(t, rows)
        k, order = self.rec.maker(t, [p for p, _ in rows])
        if k is None:
            rows = self.gathered(t, rows)
            k, order = self.rec.maker(t, [p for p, _ in rows])
        if k is not None:
            by = dict(rows)
            at = self.m.methods[k].parameterStart
            for i, path in enumerate(order):
                it = self.x.type_of_path(t, path)
                self.push_as(by[path], it)
                if self.p.type(self.m.params[at + i].type).byref:
                    n = self.local(it)
                    self.stloc(n)
                    self.ldloca(n)
            return self.token(0x28 if self.m.methods[k].flags & 0x10 else 0x73, self.asm.method_token(k, t))
        n = self.local(t)
        self.ldloca(n)
        self.token(0xfe15, self.asm.token(t))
        for path, v in rows:
            v = real(v)
            if self.nothing(v):
                continue
            self.ldloca(n)
            hole = self.hole(path, True)
            for f, owner in hole[0] if hole else path[:-1]:
                self.step_into(f, owner, True, write=True)
            f, owner = path[-1]
            if hole:
                _, _, at, x = hole
                self.number_at(at, x, True)
                self.push_number(v, self.x.type_of_path(t, path))
                self.write_number(x)
                continue
            self.push_as(v, self.x.type_of_path(t, path))
            if not self.reach(f):
                self.set_property(f, owner)
            else:
                self.token(0x7d, self.asm.field_token(f, owner))
        self.ldloc(n)

    def nothing(self, v):
        """True for zeros and values never set, structs of nothing else included."""
        v = real(v)
        return v.op == 'undef' or v.op == 'make' and all(self.nothing(x) for _, x in v.a[1]) or v.op != 'make' and isc(mc.as_c(v), 0)

    def gathered(self, t, rows):
        """Parts below a field this method cannot name, as one value of that field."""
        out, groups, heads = [], {}, set()
        for path, _ in rows:
            i = next((max(i, 1) for i, (f, _) in enumerate(path) if not self.reach(f)), len(path))
            if i < len(path):
                heads.add(path[:i])
        for path, v in rows:                        # its open siblings go along: that value is written over all of the field
            i = next((i for i in range(1, len(path)) if path[:i] in heads), None)
            if i is None:
                out.append((path, v))
            else:
                if path[:i] not in groups:
                    groups[path[:i]] = []
                    out.append((path[:i], groups[path[:i]]))
                groups[path[:i]].append((path[i:], v))
        return [(p, self.x.build(self.x.type_of_path(t, p), v) if isinstance(v, list) else v) for p, v in out]

    def field(self, owner, names):
        return next(g for _, g, _ in self.s.fields(owner) if self.m.string(self.m.fields[g].name) in names)

    def make_known(self, t, rows):
        """A struct of the class library out of the arguments of its constructor."""
        want = [self.field(t, names) for names in MAKERS[t.name]]
        by = {path[0][0]: v for path, v in self.gathered_by_field(t, rows)}
        args = [by.get(f) for f in want]
        zero = lambda v: v is None or self.nothing(v)
        k = next(k for k in self.x.methods_of(t) if self.m.string(self.m.methods[k].name) == '.ctor' and self.m.methods[k].parameterCount == (1 if t.name == 'System.Nullable`1' else len(want)))
        n = self.local(t)
        self.ldloca(n)
        self.token(0xfe15, self.asm.token(t))
        if t.name == 'System.Nullable`1':
            has, args, skip = args[1], args[:1], None
            if not zero(has):
                if not isc(mc.as_c(real(has))):
                    skip = self.label()
                    self.push(has)
                    self.jump(0x39, skip)
                self.push_as(args[0] if args[0] is not None else const(0, 32), t.args[0])
                self.token(0x73, self.asm.method_token(k, t))
                self.stloc(n)
                if skip is not None:
                    self.mark(skip)
        elif not all(zero(v) for v in args):
            if t.name == 'System.ArraySegment`1' and zero(args[0]) or any(v is None for v in args):
                raise Unknown(f'an unusual {t.name}')
            for v, f in zip(args, want):
                self.push_as(v, self.x.type_of_path(t, ((f, t),)))
            self.token(0x73, self.asm.method_token(k, t))
            self.stloc(n)
        self.ldloc(n)

    def gathered_by_field(self, t, rows):
        by = {}
        for path, v in rows:
            by.setdefault(path[:1], []).append((path[1:], v))
        return [(p, v[0][1] if len(v) == 1 and not v[0][0] else self.x.build(self.x.type_of_path(t, p), v)) for p, v in by.items()]

    def pass_through(self):
        """A block that does nothing but choose a value, for one that chooses again: the compiler made one end of several.
        Its ways go straight on to where the value is used, each with its own."""
        phis = collections.defaultdict(list)
        for e in self.x.phis:
            if e.op == 'phi':
                phis[e.block].append(e)
        if not any(not b.stmts and b.term[0] == 'jump' and b in phis and b.term[1] in phis for b in self.blocks):
            return
        up = guards.dominators(self.blocks[0], self.blocks, lambda b: list(dict.fromkeys(self.x.targets(b))))[0]
        ways = collections.defaultdict(list)
        for b in self.blocks:
            for n in dict.fromkeys(self.x.targets(b)):
                ways[n].append(b)
        gone = set()
        for m in self.blocks[1:]:
            n = m.term[1] if m.term[0] == 'jump' else None
            if n is None or n is m or m.stmts or m.check or not phis[m] or not phis[n] or up.get(n) is m or any(p.term[0] not in ('jump', 'if', 'switch') or n in self.x.targets(p) for p in ways[m]):
                continue
            mine = [(e, next((real(v) for q, v in e.a['args'] if q is m), None)) for e in phis[n]]
            own = {id(e): dict((q, v) for q, v in e.a['args']) for e in phis[m]}
            if any(v is None or id(v) not in own and any(w.block is m for w in self.inside(v)) for _, v in mine) or not any(id(v) in own for _, v in mine) or any(p not in row for row in own.values() for p in ways[m]):
                continue
            for e, v in mine:
                e.a['args'] = [(q, w) for q, w in e.a['args'] if q is not m] + [(p, own[id(v)][p] if id(v) in own else v) for p in ways[m]]
            for p in ways[m]:
                t = p.term
                swap = lambda q: n if q is m else q
                p.term = ('jump', n) if t[0] == 'jump' else ('if', t[1], swap(t[2]), swap(t[3])) if t[0] == 'if' else ('switch', t[1], [swap(q) for q in t[2]], swap(t[3]), *t[4:])
            ways[n] = [q for q in ways[n] if q is not m] + ways[m]
            gone.add(m)
        self.blocks = [b for b in self.blocks if b not in gone]

    def joined(self):
        """A vector that is stored number by number, all in one go, was one value in the source."""
        for b in self.blocks:
            out, k = [], 0
            while k < len(b.stmts):
                q = b.stmts[k]
                k += 1
                if q.op == 'store' and q.a[0] in ('obj', 'statics') and len(q.a[3]) > 1 and q.a[3][-1][1].name in VECTORS:
                    t, up = q.a[3][-1][1], q.a[3][:-1]
                    n = len(self.s.fields(t))
                    rows = [q, *b.stmts[k:k + n - 1]]
                    if len(rows) == n and all(r.op == 'store' and r.a[0] == q.a[0] and self.x.same_place(r.a[1:3], q.a[1:3]) and r.a[3][:-1] == up and r.a[3][-1][1] == t for r in rows) and len({r.a[3][-1][0] for r in rows}) == n:
                        v = E('make', (t, tuple((r.a[3][-1:], r.a[4]) for r in rows)), 0, False, t)
                        last, k = rows[-1], k + n - 1
                        q = E('store', (*q.a[:3], up, v, *q.a[5:]), 0, False, t)
                        q.block, q.seq = last.block, last.seq
                out.append(q)
            b.stmts = out

    def property(self, f, owner, write=False):
        name = PROPERTIES.get(owner.name, {}).get(self.m.string(self.m.fields[f].name))
        if isinstance(name, tuple):
            name = name[write]
        return name

    def set_property(self, f, owner):
        """With an address and a value pushed: set a field through the public way to it."""
        k = self.setter(f, owner)
        if k is not None:
            return self.token(0x28 if owner.value else 0x6f, self.asm.method_token(k, owner))
        name = self.property(f, owner, True)
        if not name:
            raise Unknown(f'a write to the hidden field {owner.name}.{self.m.string(self.m.fields[f].name)}')
        self.token(0x28, self.asm.member(self.asm.token(owner), 'set_' + name, b'\x20\x01\x01' + self.asm.sig(self.x.type_of_path(owner, ((f, owner),)))))

    # ---- statements ----------------------------------------------------------------------------
    def statement(self, e):
        op, a = e.op, e.a
        if op in ('helped', 'begin', 'caught') or op == 'boxed':
            return
        if op == 'either':
            yes, end = self.label(), self.label()
            for q in a[1:]:
                if id(e) in self.home:
                    self.home[id(q)] = self.home[id(e)]
            self.branch(a[0], yes)
            self.statement(a[2])
            self.jump(0x38, end)
            self.mark(yes)
            self.statement(a[1])
            return self.mark(end)
        if op == 'check' and a[1] == CAST:                                # the instruction that makes the same check, for nothing but its error
            c = real(a[0])
            self.push(c.a[0])
            self.token(0x79, self.asm.token(c.t))
            return self.op(0x26)
        if op == 'check':
            fine = self.label()
            self.branch(a[0], fine)
            self.fail(a[1])
            return self.mark(fine)
        if op == 'load':
            self.write_load(e)
        elif op == 'store':
            return self.write_store(e)
        elif op == 'call':
            k, owner, own, args, virtual = a
            if id(e) in getattr(self.x, 'awaits', ()):
                return self.await_ended(e)
            d = self.m.methods[k]
            _, ts, back = self.x.signature(k, owner.args, own)
            stand = STAND_INS.get((owner.name, self.m.string(d.name))) if d.flags & 7 != 6 else None
            if stand and self.m.image_of[owner.index] is not self.m.image_of[self.x.d.declaring]:      # older public methods that do just this
                name, static = stand
                self.push_as(args[0], ts[0])
                if not static:
                    n = self.local(ts[0])
                    self.stloc(n)
                    self.ldloca(n)
                self.token(0x28, self.asm.member(self.asm.token(owner), name, bytes([0 if static else 0x20, int(static)]) + self.asm.sig(back) + (self.asm.sig(ts[0]) if static else b'')))
                n = self.home.get(id(e))
                return self.stloc(n) if n is not None else self.op(0x26)
            if owner.name == 'System.Math' and self.m.string(d.name) == 'ThrowMinMaxException' and len(args) == 2 and self.m.image_of[owner.index] is not self.m.image_of[self.x.d.declaring]:
                for v in (args[0], *args):                                    # only Math.Clamp calls it, where min > max: with those two it ends in the same exception
                    self.push_as(v, ts[0])
                self.token(0x28, self.asm.member(self.asm.token(owner), 'Clamp', b'\x00\x03' + 4 * self.asm.sig(own[0])))
                return self.op(0x26)
            if owner.name == 'System.String' and self.m.string(d.name) == 'GetRawStringData' and self.m.image_of[owner.index] is not self.m.image_of[self.x.d.declaring]:
                self.push_as(args[0], ts[0])                                  # inside AsSpan: that gives the same place, and the length's getter the same error for null
                self.op(0x25)
                self.token(0x6f, self.asm.method_token(self.library('System.String', 'get_Length'), owner))
                self.op(0x26)
                span = Type('inst', 'System.ReadOnlySpan`1', self.p.find['System.ReadOnlySpan`1'], (prim('char'),), value=True)
                self.token(0x28, self.asm.method_token(self.as_span(), None))
                self.of_span('GetReference', span)
                n = self.home.get(id(e))
                return self.stloc(n) if n is not None else self.op(0x26)
            if self.m.string(d.name) == 'IsEqualUsingDot' and len(args) == 2:
                for v in args:
                    self.push_as(v, owner)
                self.token(0x28, self.asm.member(self.asm.token(owner), 'op_Equality', b'\x00\x02' + self.asm.sig(back) + 2 * self.asm.sig(owner)))
                n = self.home.get(id(e))
                return self.stloc(n) if n is not None else self.op(0x26)
            self.callable(k)
            within = None
            for i, (v, t) in enumerate(zip(args, ts)):
                if not i and not d.flags & 0x10 and (self.open(real(v)) or real(v).t is not None and real(v).t.byref and (real(v).t.kind == 'var' or real(v).t.value)) and not owner.value:
                    within = self.push_receiver(real(v), k)
                elif real(v).op == 'undef':                                   # the compiler saw that the method does not look at it
                    self.unused(k, i, t, d)
                else:
                    self.push_as(v, t)
            static, name = d.flags & 0x10, self.m.string(d.name)
            me = real(args[0]) if args and not static else None
            base = within is None and me is not None and me.op == 'param' and me.a == 0 and not self.x.static and d.flags & 0x40 and not virtual and owner.index != self.x.me.index
            if within is not None:
                self.token(0xfe16, within)
            self.token(0x28 if static or owner.value or name == '.ctor' or base else 0x6f, self.asm.method_token(k, owner, own))
            if e.w == 0 and not self.s.struct(back):
                return
        elif op == 'newobj':
            k, owner, args = a
            self.callable(k)
            _, ts, _ = self.x.signature(k, owner.args)
            for v, t in zip(args, ts[1:]):
                self.push_as(v, t)
            self.token(0x73, self.asm.method_token(k, owner))
        elif op == 'newarr':
            for x in a:
                self.push(x)
            if len(a) == 1:
                self.token(0x8d, self.asm.token(e.t.of))
            else:
                self.of_array(e.t.plain(), 0x73, '.ctor', len(a), b'\x01' + b'\x08' * len(a))
        elif op == 'len':
            self.push(a[0])
            if len(a) == 2:
                self.number(a[1])
                k, owner = self.x.library('System.Array', 'GetLength'), Type('def', 'System.Array', self.p.find['System.Array'])
                self.token(0x6f, self.asm.method_token(k, owner))
            else:
                self.op(0x8e)
                self.op(0x69)
        elif op == 'box':
            self.push_as(a[0], e.t)
            self.token(0x8c, self.asm.token(e.t))
        elif op == 'as':
            self.push(a[0])
            self.token(0x75, self.asm.token(a[1] if len(a) > 1 else e.t))
        elif op == 'cast':
            self.push(a[0])
            self.token(0xa5 if e.t.kind == 'var' or e.t.value else 0x74, self.asm.token(e.t))
        elif op == 'throw':
            if real(a[0]).op == 'caught' and self.inmost(e.block) is real(a[0]).a[0]:
                return self.op(0xfe1a)
            self.push(a[0])
            return self.op(0x7a)
        else:
            raise Unknown(f'a function of the runtime at {a[0]:#x}' if op == 'helper' else f'an unfinished {op}')
        n = self.home.get(id(e))
        self.stloc(n) if n is not None else self.op(0x26)

    def unused(self, k, i, t, d):
        if i == 0 and not d.flags & 0x10 and not self.x.static and self.descends(t.index):
            return self.ldarg(0)
        if t.byref and not (i == 0 and not d.flags & 0x10) and self.rec.ignores(k, i):
            n = self.local(t.plain())
            return self.ldloca(n)
        if self.s.struct(t) or t.byref or i == 0 and not d.flags & 0x10 or not self.rec.ignores(k, i):
            raise Unknown('a value nobody set')
        self.push_as(const(0, 64 if self.s.reference(t) else self.x.natural(t)[0]), t)

    def table(self, e, n):
        """A lookup in constant data, written out."""
        index, start, scale = e.a[:3]
        i = real(index)
        i = real(i.a[0]) if i.op in ('zx', 'sx') and i.a[0].w == 32 else tr(i, 32)
        size = self.length(e.block, i)
        end, by = self.label(), {}
        rows = []
        for k in range(size):
            v = int.from_bytes(self.p.l.bytes(start + k * scale, e.w // 8), 'little') if len(e.a) == 3 else self.p.usage(self.p.usages.get(self.p.l.fixed.get(start + k * scale), 0))
            if len(e.a) > 3 and (not v or v[0] != 'string'):
                raise Unknown('a table of strings that holds something else')
            rows.append(by.setdefault(v, self.label()))
        self.push(i)
        self.items.append(('switch', b'\x45', rows))
        done = list(by.items())
        made = lambda v: const(v, e.w) if len(e.a) == 3 else E('text', v[1], 64, False, e.t)
        self.push(made(done[0][0]))
        self.stloc(n)
        self.jump(0x38, end)
        for v, l in done:
            self.mark(l)
            self.push(made(v))
            self.stloc(n)
            self.jump(0x38, end)
        self.mark(end)

    def length(self, b, i):
        """How far an index can go, from the comparison that guards it."""
        if i.op == 'and' and isc(real(i.a[1])) and real(i.a[1]).a < 1024:
            return real(i.a[1]).a + 1
        if known_bits(i) <= 8:                                          # the answer of a comparison, say
            return 1 << known_bits(i)
        for _ in range(12):
            preds = [q for q in b.preds if q.index in self.live and b in self.x.targets(q)]
            if len(preds) != 1:
                break
            q = preds[0]
            if q.term[0] == 'if' and q.term[2] is not q.term[3]:
                c = real(q.term[1]) if q.term[2] is b else negate(q.term[1])
                if c.op == 'cmp' and c.a[0] in ('ult', 'ule') and isc(real(c.a[2])) and (real(c.a[1]) is i or repr(real(c.a[1])) == repr(i)):
                    n = real(c.a[2]).a + (c.a[0] == 'ule')
                    if n <= 1024:
                        return n
            b = q
        raise Unknown('a table of unknown length')

    # ---- the method ----------------------------------------------------------------------------
    def write(self):
        self.asm.near = self.near
        self.plan()
        x = self.x
        for t in x.vars:
            self.local(t)
        keep = collections.defaultdict(list)
        for e in self.need.values():
            if e.op == 'phi':
                if e.w == 0:
                    raise Unknown('structs that merge')
                self.home[id(e)] = self.local(self.type_for(e))
            elif e.op in STATEMENTS:
                if e.op == 'throw' and real(e.a[0]).op == 'caught' and self.inmost(e.block) is real(e.a[0]).a[0]:
                    self.uses[id(real(e.a[0]))] -= 1                    # passed on as it is
                if self.uses[id(e)] and e.op not in ('store', 'throw', 'begin', 'boxed', 'helped'):
                    self.home[id(e)] = self.local(self.type_for(e))
            elif e.block is not None and e.op not in RUNTIME and e.op not in ('local', 'sp', 'usage', 'text', 'unbox', 'addr', 'undef'):
                if e.op == 'table' or self.uses[id(e)] > 1 and e.op not in ('part', 'zx', 'sx', 'tr', 'lo', 'hi', 'indices') and not (e.op == 'select' and mc_mask(e)):
                    keep[e.block.index].append(e)
        self.present(keep)
        self.share()
        order = {b.index: i for i, b in enumerate(self.blocks)}
        marks = {b.index: self.label() for b in self.blocks}
        if self.m.string(x.d.name) == '.ctor' and not x.me.value:
            self.begin()
        self.over = self.last = None
        steps = self.sequence()
        for i, b in enumerate(steps):
            if callable(b):
                b(marks)
                continue
            self.mark(marks[b.index])
            self.here = b
            after = steps[i + 1] if i + 1 < len(steps) and not callable(steps[i + 1]) else None
            rows = keep.get(b.index, [])
            homes = {id(e): self.local(self.type_for(e)) for e in rows}
            for e in rows:
                self.home[id(e)] = homes[id(e)]
            fresh = {id(e): e for e in rows}

            def ready(e):
                """Write shared values that e needs and that are not there yet."""
                for v in self.inside(e):
                    if id(v) in fresh and v is not e:
                        settle(v)

            def settle(e):
                if fresh.pop(id(e), None) is None:
                    return
                ready(e)
                n = self.home.pop(id(e))
                self.table(e, n) if e.op == 'table' else (self.build(e), self.stloc(n))
                self.home[id(e)] = n
            for q in b.stmts:
                if id(q) not in self.need:
                    continue
                for v in self.parts(q):
                    for w in self.inside(v):
                        if id(w) in fresh:
                            settle(w)
                self.statement(q)
            for e in rows:
                settle(e)
            self.finish(b, after, marks)
        if self.over is not None:                                         # `return` is not possible inside a try block
            self.mark(self.over)
            if self.last is not None:
                self.ldloc(self.last)
            self.op(0x2a)
        return self.encode()

    def present(self, keep):
        """Every value has to be there wherever it is used, on every way. One that is only worked out can be worked out again."""
        up, _, _, at = guards.dominators(self.blocks[0], self.blocks, lambda b: list(dict.fromkeys(self.x.targets(b))))
        row = {id(q): i for b in self.blocks for i, q in enumerate(b.stmts)}
        shared = {id(e): e for rows in keep.values() for e in rows}

        def missing(e, b, i):
            if e.block is b:
                return e.op in STATEMENTS and row.get(id(e), -1) >= i
            while b is not e.block and up.get(b, b) is not b:
                b = up[b]
            return b is not e.block

        def look(roots, b, i):
            """Shared values below these that are not there yet at statement i of block b."""
            seen, todo, bad = set(), list(roots), []
            while todo:
                e = real(todo.pop())
                if id(e) in seen or e.op == 'undef':
                    continue
                seen.add(id(e))
                if id(e) in shared or id(e) in self.home:
                    if missing(e, b, i):
                        if id(e) not in shared or e.op == 'table':
                            raise Unknown('a value that is not there on every way')
                        bad.append(e)
                elif e.op not in STATEMENTS and e.op != 'phi':
                    todo += self.parts(e)
            return bad
        while True:
            bad = []
            for b in self.blocks:
                if b not in at:
                    continue
                for i, q in enumerate(b.stmts):
                    if id(q) in self.need:
                        bad += look(self.parts(q), b, i)
                bad += look([e for e in b.term[1:2] if isinstance(e, E) and b.term[0] in ('if', 'switch', 'return', 'throw')], b, len(b.stmts))
                for n in self.x.targets(b):
                    bad += look([v for e in self.phis.get(n.index, ()) for q, v in e.a['args'] if q is b and real(v) is not e], b, len(b.stmts))
                for e in shared.values():
                    if e.block is b:
                        bad += look(self.parts(e), b, len(b.stmts))
            if not bad:
                break
            for e in bad:
                shared.pop(id(e), None)
        for i, rows in keep.items():
            keep[i] = [e for e in rows if id(e) in shared]

    def fail(self, error):
        if error == NULL:
            return self.op(0x14), self.op(0x7a)                       # throwing null is that very error
        self.token(0x73, self.asm.member(self.asm.named(error), '.ctor', b'\x20\x00\x01'))
        self.op(0x7a)

    def begin(self):
        """Constructors call the one of their base class first; an empty one leaves no trace in the machine code."""
        for b in self.blocks:
            for q in b.stmts:
                if q.op == 'call' and self.m.string(self.m.methods[q.a[0]].name) == '.ctor' and real(q.a[3][0]).op == 'param' and real(q.a[3][0]).a == 0:
                    return
        up = self.s.parent(self.x.me)
        if up is None:
            return
        i = up.index if up.index >= 0 else self.p.find['System.Object']
        t = self.m.types[i]
        k = next((k for k in range(t.methodStart, t.methodStart + t.methodCount) if self.m.string(self.m.methods[k].name) == '.ctor' and not self.m.methods[k].parameterCount), None)
        if k is None or up.name not in ('object', 'System.Object', 'System.Attribute', 'System.ValueType'):
            raise Unknown('a constructor without that of its base class')
        self.ldarg(0)
        self.token(0x28, self.asm.method_token(k))

    def edge(self, b, n):
        """Values that merge at n, coming from b."""
        rows = []
        for e in self.phis.get(n.index, ()):
            v = next((v for q, v in e.a['args'] if q is b), None)
            if v is None:
                raise Unknown('a way the values do not cover')
            v = real(v)
            if v is e or v.op == 'undef' or id(v) in self.home and self.home[id(v)] == self.home.get(id(e)):
                continue
            if v.op == 'klass' and v.a is None:
                raise Unknown('a value from the runtime\'s own data')
            rows.append((e, v))
        if rows and self.finals:
            self.after_finally(b, n, {self.home[id(e)] for e, _ in rows if id(e) in self.home})
        self.way = b, n
        for e, v in rows:
            self.push_as(v, self.type_for(e))
        self.way = None, None
        for e, _ in rows[::-1]:
            self.stloc(self.home[id(e)])
        return bool(rows)

    def after_finally(self, b, n, written):
        """Variables get their new values before the try block is left, so before its finally block runs: that must not read the old ones."""
        inside = [t for t, part in self.place(b) if t in self.finals and not part and (t, 0) not in [(u, p) for u, p in self.place(n)]]
        todo, seen = [], set()
        for t in inside:
            for q in self.finals[t]:
                todo += [*q.stmts, *q.term[1:2], *(v for e in self.phis.get(q.index, ()) for _, v in e.a['args'])]
        while todo:
            x = todo.pop()
            if isinstance(x, E):
                x = real(x)
                if self.home.get(id(x)) in written:
                    raise Unknown('a finally block that reads what a variable was before')
                if x.op == 'phi' or id(x) in seen:
                    continue
                seen.add(id(x))
                todo.append(x.a)
            elif isinstance(x, (tuple, list)):
                todo += x

    @staticmethod
    def within(e, rows):
        """True when one of these is e or made of it."""
        seen, todo = set(), list(rows)
        while todo:
            x = todo.pop()
            if isinstance(x, E):
                x = real(x)
                if x is e:
                    return True
                if x.op == 'phi' or id(x) in seen:                       # one that merges elsewhere has a variable of its own
                    continue
                seen.add(id(x))
                todo.append(x.a)
            elif isinstance(x, (tuple, list)):
                todo += x
        return False

    def share(self):
        """One variable for a value and what it becomes when it is null: x = cache; if (x == null) x = cache = ... The compiler
        writes lambdas so, and only so a decompiler knows them."""
        ways = collections.defaultdict(list)
        for b in self.blocks:
            for n in dict.fromkeys(self.x.targets(b)):
                ways[n].append(b)
        for n in self.blocks:
            phis = self.phis.get(n.index, ())
            for e in phis:
                if id(e) not in self.home:
                    continue
                for q, v in e.a['args']:
                    v, b = real(v), q
                    if v is e or v.block is None or v.op == 'phi' or id(v) not in self.home or self.uses[id(v)] != 2 or self.home[id(v)] == self.home[id(e)]:
                        continue
                    if b is not v.block and not b.stmts and b.term[0] == 'jump' and len(ways[b]) == 1:
                        b = ways[b][0]                                   # nothing happens on this way
                    c = real(b.term[1]) if b.term[0] == 'if' and b.term[2] is not b.term[3] else None
                    if b is not v.block or c is None or c.op != 'cmp' or c.a[0] not in ('eq', 'ne') or real(c.a[1]) is not v or not isc(real(c.a[2]), 0) or self.type_for(v) != self.type_for(e):
                        continue
                    other = next((t for t in b.term[2:4] if t is not n and t is not q), None)
                    way, todo = [], [other]                              # all there is on the other way to the same place
                    while todo and None not in todo and len(way) < 16:
                        at = todo.pop()
                        if at is not n and at not in way:
                            way.append(at)
                            todo += self.x.targets(at)
                    if other is None or todo or b in way or any(w.kind == 'hand' or w.term[0] == 'try' or any(u is not b and u not in way for u in ways[w]) for w in way):
                        continue
                    met = [*phis, *(p for w in way for p in self.phis.get(w.index, ()))]
                    if not self.within(e, [s for w in (b, *way) for s in (*w.stmts, *w.term[1:2])] + [u for p in met for _, u in p.a['args']]):
                        self.home[id(v)] = self.home[id(e)]

    way = None, None                                                     # the block whose end is written, and the one it goes on to
    here = None                                                          # the block that is written

    def known_state(self, e):
        """The state of an iterator or async method where only one way leads from the test of it. The compiler takes the register for
        any number of that value, but a decompiler that turns the class into a method again has no state left to show."""
        if e.op != 'load' or e.w != 32 or not e.a[3] or self.m.string(self.m.fields[e.a[3][-1][0]].name) != '<>1__state':
            return None
        b, n = self.way if self.way[0] is not None else (self.here, None)
        for _ in range(60):
            if b is None:
                return None
            t = b.term
            if n is not None and t[0] == 'if' and t[2] is not t[3] and real(t[1]).op == 'cmp':
                kind, x, y = real(t[1]).a
                if real(x) is e and isc(real(y)) and (kind == 'eq' and n is t[2] or kind == 'ne' and n is t[3]):
                    return mc.SIGN(real(y).a, 32)
            elif n is not None and t[0] == 'switch' and real(t[1]) is e and n is not t[3] and t[2].count(n) == 1:
                return t[2].index(n)
            ups = [q for q in self.blocks if b in self.x.targets(q)]
            if len(ups) != 1 or ups[0] is b:
                return None
            b, n = ups[0], b
        return None

    def found_null(self, e):
        """True where the only way to the place that is written comes from a test that found this object to be null."""
        b, n = self.way if self.way[0] is not None else (self.here, None)
        for _ in range(40):
            if b is None:
                return False
            t = b.term
            if n is not None and t[0] == 'if' and t[2] is not t[3] and real(t[1]).op == 'cmp':
                kind, x, y = real(t[1]).a
                if real(x) is e and isc(real(y), 0) and (kind == 'eq' and n is t[2] or kind == 'ne' and n is t[3]):
                    return True
            ups = [q for q in self.blocks if b in self.x.targets(q)]
            if len(ups) != 1 or ups[0] is b:
                return False
            b, n = ups[0], b
        return False

    # ---- try blocks ----------------------------------------------------------------------------
    def enclose(self):
        """Which try blocks and handlers each block belongs to; IL wants each of them in one piece."""
        self.clauses, self.places, self.handlers, self.hidden = [], {}, {}, set()
        live = {b.index: b for b in self.blocks}
        self.trys = [t for t in self.x.trys if t.begin.index in live and t.begin.term[0] == 'try']
        for t, body in self.finals.items():
            if body is None:                                             # a finally block that does nothing is not written at all
                self.blocks = [b for b in self.blocks if b is not t.hand]
        if not self.trys:
            return
        ups = {b: [] for b in self.blocks}
        for b in self.blocks:
            for n in self.x.targets(b):
                ups[n].append(b)
        gone, ways_in = [], {}
        areas = []                                                       # (try block, number of its part, blocks)
        for t in self.trys:
            areas.append((t, 0, {b for b in t.body if b.index in live}))
        def silent(q):
            """True for a block of the way into a handler that need not be written: it does nothing, and nothing made in it is asked for."""
            return not any(s.op in EFFECTS or s.op != 'caught' and id(s) in self.need for s in q.stmts)
        for t in self.trys:
            if t in self.finals:
                self.handlers[t] = [(FINALLY, None, t.hand)]
                areas.append((t, 1, {b for b in self.finals[t] if b.index in live}))
                continue
            rows, b = [], t.hand
            chain = [b]
            ways = list(dict.fromkeys(b.term[1])) if b.term[0] == 'landing' else [b.term[1]]
            if any(self.moves(b, n) for n in ways):
                raise Unknown('a handler that depends on where the exception came from')
            while len(ways) > 1:                                         # landing places that lead to the same handler
                ways.sort(key=lambda q: q.index)
                q = ways.pop(0)
                if q.term[0] != 'jump' or not silent(q) or self.moves(q, q.term[1]):
                    raise Unknown('a handler that depends on where the exception came from')
                chain.append(q)
                ways = list(dict.fromkeys([*ways, q.term[1]]))
            b = ways[0]
            while True:
                plain = all(q in chain for q in ups[b]) and silent(b)
                if plain and b.term[0] == 'jump' and not self.moves(b, b.term[1]) and b.term[1].term[0] in ('jump', 'if') and all(q is b for q in ups[b.term[1]]):
                    chain.append(b)
                    b = b.term[1]
                    continue
                if plain and b.term[0] == 'rethrow':
                    chain.append(b)
                    break
                if plain and b.term[0] == 'if':
                    c, yes, no = b.term[1:]
                    c = real(c)
                    if c.op == 'not':
                        c, yes, no = real(c.a[0]), no, yes
                    if c.op == 'is' and real(c.a[0]).op == 'caught' and real(c.a[0]).a[0] is t and not self.moves(b, no):
                        chain.append(b)
                        rows.append((c.t, b, yes))
                        self.uses[id(real(c.a[0]))] -= 1
                        b = no
                        continue
                rows.append((None, chain[-1], b))
                break
            if not rows and not any(s.op == 'caught' and self.uses[id(s)] for s in t.hand.stmts):      # it only passes everything on
                t.begin.term = ('jump', t.first)
                gone.append((t, chain))
                continue
            if not rows:
                rows = [(None, chain[-1], None)]
            self.hidden |= {b.index for b in chain}
            self.handlers[t] = rows
            ways_in[t] = chain
            e = next((s for s in t.hand.stmts if s.op == 'caught'), None)
            if e is not None and len(rows) == 1 and rows[0][0] is not None and self.s.derives(rows[0][0], e.t):
                e.t = rows[0][0]
            for n, (_, before, b) in enumerate(rows):
                if b is None or any(q not in chain for q in ups[b]):
                    continue
                mine, todo = {b}, [b]
                while todo:                                              # what can only be reached through the handler
                    for q in self.x.targets(todo.pop()):
                        if q not in mine and q not in chain:
                            mine.add(q)
                            todo.append(q)
                areas.append((t, n + 1, mine))
        for t, chain in gone:
            self.trys.remove(t)
            areas = [a for a in areas if a[0] is not t]
            self.blocks = [b for b in self.blocks if b not in chain]
        for _ in range(len(self.trys)):                                  # a try block in a handler: its own handlers are in there, too
            for t, n, mine in areas:
                for u, k, a in areas:
                    if n and k and u is not t and t in ways_in and u in ways_in and t.begin in a:
                        a |= {*ways_in[t], *mine}
        for _ in range(60):
            again = False
            for t, n, mine in areas:
                if not n:
                    continue
                around = [a for u, k, a in areas if t.begin in a and a is not mine]
                first = self.handlers[t][n - 1][2]
                for b in list(mine):
                    if b is not first and (any(b not in a for a in around) or any(q not in mine for q in ups[b])):
                        mine.discard(b)
                        again = True
            if not again:
                break
        areas.sort(key=lambda a: -len(a[2]))
        for b in self.blocks:
            self.places[b.index] = tuple((t, n) for t, n, mine in areas if b in mine)
        for t, n, mine in areas:                                          # each in one piece: all its blocks have the same around it
            around = self.places[t.begin.index]
            for b in mine:
                if self.places[b.index][:len(around) + 1] != (*around, (t, n)) and b.index not in self.hidden:
                    raise Unknown('try blocks that cross each other')
        for b in self.blocks:
            if b.index in self.hidden or b.term[0] == 'try':
                continue
            for n in self.x.targets(b):
                if self.places[b.index][:len(self.places[n.index])] != self.places[n.index]:
                    raise Unknown('a jump into a try block')

    def place(self, b):
        return self.places.get(b.index, ())

    def inmost(self, b):
        """The try block whose handler a block is in."""
        return next((t for t, n in reversed(self.place(b)) if n), None)

    def go(self, b, n, marks):
        """Jump to another block, out of try blocks where necessary."""
        self.jump(0x38 if self.place(b) == self.place(n) else 0xdd, marks[n.index])

    def sequence(self):
        """The blocks in the order they are written, with what has to happen where try blocks and handlers begin and end."""
        out = []

        def add(around):
            for b in self.blocks:
                if self.place(b) == around and b.index not in self.hidden:
                    out.append(b)
                    if b.term[0] == 'try':
                        guard(b.term[1], next(t for t in self.trys if t.begin is b), around)

        def guard(first, t, around):
            a, z = self.label(), self.label()
            out.append(lambda marks: (self.op(0x00), self.mark(a)))              # a loop back to here starts the try block again; without room before it, it would stay inside
            add((*around, (t, 0)))
            out.append(lambda marks: self.mark(z))
            rows = []
            for n, (kind, before, b) in enumerate(self.handlers[t]):
                c, d = self.label(), self.label()
                out.append(lambda marks, kind=kind, before=before, b=b, c=c: self.arrive(t, kind, before, b, c, marks, around, n))
                if b is not None and (t, n + 1) in self.place(b):
                    add((*around, (t, n + 1)))
                out.append(lambda marks, d=d: self.mark(d))
                rows.append((kind, c, d))
            out.append(lambda marks: self.clauses.extend((2, a, z, c, d, 0) if kind is FINALLY else (0, a, z, c, d, self.asm.number(self.asm.token(self.kind(t, kind)))) for kind, c, d in rows))
        add(())
        return out

    def kind(self, t, kind):
        if kind is not None:
            return kind
        e = next((s for s in t.hand.stmts if s.op == 'caught'), None)
        return e.t if e is not None and id(e) in self.home else prim('object')

    def arrive(self, t, kind, before, b, label, marks, around, n):
        """The start of a handler: the exception is on the stack."""
        self.mark(label)
        if kind is FINALLY:
            self.jump(0x38, marks[b.index])                             # its blocks need not be written in the order they run
            return
        e = next((s for s in t.hand.stmts if s.op == 'caught'), None)
        if e is not None and id(e) in self.home:
            self.stloc(self.home[id(e)])
        else:
            self.op(0x26)
        if b is None:
            self.op(0xfe1a)
            return
        self.edge(before, b)
        if not any(q == (t, k + 1) for q in self.place(b) for k in range(len(self.handlers[t]))):
            self.jump(0xdd, marks[b.index])

    def moves(self, b, n):
        return any(real(v) is not e and real(v).op != 'undef' for e in self.phis.get(n.index, ()) for q, v in e.a['args'] if q is b)

    def finish(self, b, after, marks):
        t = b.term
        if t[0] == 'try':
            self.edge(b, t[1])                                            # the try block itself follows
        elif t[0] == 'jump':
            self.edge(b, t[1])
            if t[1] is not after:
                self.go(b, t[1], marks)
        elif t[0] == 'if':
            c, yes, no = t[1:]
            if yes is after and not self.moves(b, yes):
                c, yes, no = negate(c), no, yes
            if self.moves(b, yes) or self.place(b) != self.place(yes):
                way = self.label()
                self.branch(c, way)
                self.edge(b, no)
                self.go(b, no, marks)
                self.mark(way)
                self.edge(b, yes)
                self.go(b, yes, marks)
            else:
                self.branch(c, marks[yes.index])
                self.edge(b, no)
                if no is not after:
                    self.go(b, no, marks)
        elif t[0] == 'switch':
            i, rows, last = t[1:]
            self.push(i)
            ways = {n.index: self.label() if self.moves(b, n) or self.place(b) != self.place(n) else marks[n.index] for n in rows}
            self.items.append(('switch', b'\x45', [ways[n.index] for n in rows]))
            self.edge(b, rows[0])
            self.go(b, rows[0], marks)
            for n in dict.fromkeys(rows):
                if ways[n.index] != marks[n.index]:
                    self.mark(ways[n.index])
                    self.edge(b, n)
                    self.go(b, n, marks)
        elif t[0] == 'return':
            if t[1] is not None:
                self.way = b, None
                self.push_as(t[1], self.x.back)
                self.way = None, None
            if self.place(b):
                self.over = self.over or self.label()
                if t[1] is not None:
                    self.last = self.local(self.x.back) if self.last is None else self.last
                    self.stloc(self.last)
                self.jump(0xdd, self.over)
            else:
                self.op(0x2a)
        elif t[0] == 'endfinally':
            if not self.place(b) or self.place(b)[-1][0] not in self.finals or not self.place(b)[-1][1]:
                raise Unknown('the end of a finally block inside another block')
            self.op(0xdc)
        elif t[0] == 'rethrow':
            if self.inmost(b) is None:
                raise Unknown('an exception passed on outside of its handler')
            self.op(0xfe1a)
        elif t[0] == 'fail':
            self.fail(t[1])
        elif t[0] == 'stop':
            if any(q.op == 'helper' for q in b.stmts):                  # it ends in a function that is not known: what that raises is not null's error
                raise Unknown('an end in a function of the runtime')
            if not any(q.op == 'throw' for q in b.stmts):
                self.op(0x14)
                self.op(0x7a)
        elif t[0] != 'throw':
            raise Unknown('an end that is none')

    def straight(self):
        """An object that is stored and loaded once, right after: it can stay where it is. A decompiler takes a lambda for one only so."""
        def variable(it):
            if it[0] != 'op':
                return None, None
            code = int.from_bytes(it[1], 'big')
            for kind, first, short, long in ('load', 0x06, 0x11, 0xfe0c), ('store', 0x0a, 0x13, 0xfe0e), ('address', None, 0x12, 0xfe0d):
                if first is not None and first <= code < first + 4:
                    return kind, code - first
                if code in (short, long):
                    return kind, int.from_bytes(it[2], 'little')
            return None, None
        rows = [variable(it) for it in self.items]
        count = collections.Counter(rows)
        out, i = [], 0
        while i < len(rows):
            kind, n = rows[i]
            if kind == 'store' and i + 1 < len(rows) and rows[i + 1] == ('load', n) and count['load', n] == count['store', n] == 1 and not count['address', n] and n not in getattr(self, 'pinned', ()) and self.locals[n].kind != 'var' and self.s.reference(self.locals[n]):
                i += 2
                continue
            out.append(self.items[i])
            i += 1
        self.items = out

    def encode(self):
        self.straight()
        at, where = 0, {}
        for it in self.items:
            if it[0] == 'mark':
                where[it[1]] = at
            else:
                at += len(it[1]) + (len(it[2]) if it[0] == 'op' else 4 if it[0] == 'jump' else 4 + 4 * len(it[2]))
        out = bytearray()
        for it in self.items:
            if it[0] == 'op':
                out += it[1] + it[2]
            elif it[0] == 'jump':
                out += it[1] + struct.pack('<i', where[it[2]] - len(out) - 5)
            elif it[0] == 'switch':
                end = len(out) + 5 + 4 * len(it[2])
                out += it[1] + struct.pack('<I', len(it[2])) + b''.join(struct.pack('<i', where[l] - end) for l in it[2])
        sig = b'\x07' + packed(len(self.locals)) + b''.join((b'\x45' if i in self.pinned else b'') + self.asm.sig(t) for i, t in enumerate(self.locals)) if self.locals else b''
        rows = tuple((kind, where[a], where[b] - where[a], where[c], where[d] - where[c], token) for kind, a, b, c, d, token in self.clauses)
        return bytes(out), 32, sig, rows


NOT_BUILT = 'the build lists no code for it, mostly because nothing in the game used it'


def mc_mask(e):
    return isc(real(e.a[1]), 0xffffffff) and isc(real(e.a[2]), 0)


def flags_virtual(d):
    return bool(d.flags & 0x40)


def one_end(x):
    """Only for comparing: a method that returns nothing has one end, where it has one that does nothing before."""
    blocks = [b for b in x.blocks if b.index in x.reached]
    ends = [b for b in blocks if b.term == ('return', None) and not b.stmts and not b.check]
    if not ends or x.trys:
        return
    for b in blocks:
        if b.term == ('return', None) and b not in ends:
            b.term = ('jump', ends[0])
    to = lambda b: ends[0] if b in ends else b
    for b in blocks:
        t = b.term
        b.term = ('jump', to(t[1])) if t[0] == 'jump' else ('if', t[1], to(t[2]), to(t[3])) if t[0] == 'if' else ('switch', t[1], [to(q) for q in t[2]], to(t[3])) if t[0] == 'switch' else t
    x.reached = x.reached - {b.index for b in ends[1:]}


def in_order(x):
    """Fields read one right after the other from one place are read in the order they lie in: only to compare two copies of a method."""
    def place(s):
        s = real(s)
        if s.op != 'load' or s.a[0] not in ('ref', 'obj') or not isinstance(s.a[1], E):
            return None
        return s.a[0], id(real(s.a[1]))
    for b in x.blocks:
        out, i = [], 0
        while i < len(b.stmts):
            j = i + 1
            if place(b.stmts[i]) is not None:
                while j < len(b.stmts) and place(b.stmts[j]) == place(b.stmts[i]):
                    j += 1
            out += sorted(b.stmts[i:j], key=lambda s: repr([f for f, *_ in real(s).a[3]])) if j - i > 1 else b.stmts[i:j]
            i = j
        b.stmts[:] = out


class Recovery:
    """Bodies for the assemblies of one program."""
    def __init__(self, program):
        from lift import Runtime
        from shapes import Shapes
        self.p, self.m = program, program.m
        self.s = Shapes(program)
        self.r = Runtime(program, self.s)
        if program.l.arch == 'x64':
            from x64 import X64 as Machine
        else:
            Machine = None                                  # declarations only
        self.machine, self.lifted, self.makers, self.fields, self.heirs = Machine, {}, {}, {}, None
        if Machine:
            from attributes import Values
            self.r.does_the_same = self.does_the_same
            self.scales, self.own = {}, {}                      # what other copies of a method are compared with
            program.values = lambda image: Values(self).of(image, 0x20000001)
        self.good, self.bad, self.reasons = 0, {}, collections.Counter()
        self.border, self.unclear = Border(self), {}

    def does_the_same(self, a, k):
        """Whether the code at `a`, which belongs to no method, is another copy of method `k`: read as that method it says exactly the same."""
        d = self.m.methods[k]
        if k not in self.p.code_of or self.p.code_of[k] == a:
            return False
        kept = self.last, self.first, self.stead, self.comparing
        i = self.m.image_of[d.declaring]
        if i not in self.scales:
            self.scales[i] = Assembly(self.p, i, None)                          # one for all, so the same number always names the same thing
        asm = self.scales[i]
        try:
            self.stead, self.comparing = None, True
            if k not in self.own:
                self.own[k] = None
                self.own[k] = self.version(asm, k, 0)
            if self.own[k] is None:
                return False
            self.stead = a
            return self.version(asm, k, 0) == self.own[k]
        except (Unknown, RecursionError):
            return False
        finally:
            self.last, self.first, self.stead, self.comparing = kept

    last = first = stead = None
    comparing = False

    def prepare(self):
        """Find out now what every method asks for, so that worker processes share it."""
        if self.machine:
            self.r.endings, self.r.behind, self.p.usages, self.p.shared, self.border.keeper, self.border.spellers
        gc.collect()
        if hasattr(gc, 'freeze'):
            gc.freeze()

    def extern(self, k):
        """The declaration of a method that lives in another library, or None: then it gets a body that says why."""
        try:
            got = self.border.extern(k)
            self.good += 1
            return got
        except Unknown as e:
            self.unclear[k] = str(e)
            return None

    def attributes(self, image):
        """{token: [(constructor, values, named values)]} of everything in an assembly."""
        from attributes import Values
        return Values(self).of(image) if self.machine else self.p.attributes_of(image)

    def room(self, i):
        """The size a type was given on purpose, larger than its fields need; else 0."""
        try:
            size = self.p.size(i)[1]
            return size if size > self.border.shape(i)[0] else 0
        except Unknown:
            return 0

    def field(self, i, f):
        """How a field looks in other libraries: empty when that needs no words, None when it is not known."""
        try:
            return self.border.field(i, f) or b''
        except Unknown:
            return None

    def lift(self, k):
        if k not in self.lifted:
            try:
                self.lifted[k] = self.machine(self.p, self.s, self.r).lift(k)
            except Unknown as e:
                self.lifted[k] = e
        got = self.lifted[k]
        if isinstance(got, Unknown):
            raise got
        return got

    def __call__(self, asm, k):
        if k not in self.p.code_of and k not in self.p.shared:
            reason = NOT_BUILT
        elif k in self.unclear:
            reason = self.unclear[k]
        else:
            try:
                got = self.body(asm, k)
                self.good += 1
                return got
            except Unknown as e:
                reason = str(e)
            except RecursionError:
                reason = 'an expression of extraordinary size'
        return self.give_up(asm, k, reason)

    doors = frozenset()                     # the libraries (images) that are written anew and can let others in
    pleading = False

    def body(self, asm, k):
        try:
            return self.one_body(asm, k)
        except Unknown as e:
            if not self.doors or self.pleading or 'hidden field' not in str(e) and 'which is not public' not in str(e):
                raise
            kept, self.pleading = set(asm.asked), True
            try:
                return self.one_body(asm, k)
            except (Unknown, RecursionError):
                asm.asked = kept
                raise e from None
            finally:
                self.pleading = False

    def one_body(self, asm, k):
        if k in self.p.code_of:
            try:
                return self.version(asm, k, 0)
            finally:
                asm.near = None
        first, seen, rows, shared = None, {}, self.p.shared[k], None
        structs = sum(any(self.s.struct(t) for t in (*r[1], *r[2])) for r in rows)
        for i in range(min(len(rows), 8)):                              # generic code: one version may be clearer than another
            try:
                got = self.version(asm, k, i)
                solid, torn = self.last.solid, self.last.torn
            except Unknown as e:
                first = first or e
                continue
            finally:
                asm.banned, asm.near = (), None
            if not solid and torn and structs:                          # what was copied is seen in the code for a struct only
                shared = got
                if got not in seen:
                    continue
            if not solid or got in seen or got == shared:               # made for all types at once, or the same from two types: nothing of these types is left in it
                return got
            seen[got] = {self.s.measure(t)[0] for v in (*rows[i][1], *rows[i][2]) for t in [v] if self.s.struct(t)}
        if not seen:
            raise first if shared is None else Unknown('a copy that only the code for a struct shows')
        if len(rows) == 1 or shared is not None and structs == 1:
            (got, sizes), = seen.items()
            if not sizes & self.last.numbers:                           # the only thing such code can hide is how large the type is
                return got
        raise Unknown('code that differs from type to type')

    def version(self, asm, k, i):
        first, homes, opaque, insist = None, False, False, False
        for again, plain, opening in ((a, p, o) for a in (False, True) for p, o in ((False, False), (True, False), (False, True), (True, True))):
            if plain and not homes or opening and not opaque or again and not insist:    # again: only when nothing else was left to try
                continue
            try:
                return self.written(asm, k, i, plain, opening, again)
            except TooLong:
                raise
            except Unknown as e:
                if first is None or str(first).startswith('a function of the runtime') and opening and 'of the runtime' not in str(e):
                    first = e
                homes, opaque = bool(self.last.homes) if not plain else homes, opaque or bool(self.last.opaque)
                insist = insist or hasattr(e, 'ways')
        raise first

    def written(self, asm, k, i, plain, opening, again):
        first = None
        for door, pieces in ((True, False), (True, True), (False, False)):
            if first is not None and not (self.first.doubled if not door else 'the hidden field' in str(first)):
                continue
            try:
                return self.read(asm, k, i, plain, opening, again, door, pieces)
            except TooLong:
                raise
            except Unknown as e:
                if first is None:
                    first, self.first = e, self.last
        self.last = self.first
        raise first

    def read(self, asm, k, i, plain, opening, again, door, pieces):
        for seek in (True, False):                                      # a finally block that cannot be written is a handler as before
            x = self.last = self.machine(self.p, self.s, self.r)
            x.insist, x.pieces, x.one_door, x.stead = again, pieces, door, self.stead
            try:
                x.lift(k, i, plain, opening)
            except NoWay:
                x = self.last = self.machine(self.p, self.s, self.r)
                x.insist, x.pieces, x.one_door, x.stead = again, pieces, not door, self.stead
                x.lift(k, i, plain, opening)
            if self.comparing:
                in_order(x)
                one_end(x)
            # plain: a place on the stack is only sometimes a struct; opening: helpers without a name are read in place
            asm.banned = {t.name for t in x.solid}
            w = Writer(asm, x, self)
            w.seek_finals = seek
            try:
                got, x.numbers = w.write(), w.numbers
                return got
            except Unknown:
                if not w.rewritten:
                    raise

    def give_up(self, asm, k, reason):
        self.bad[k] = reason
        self.reasons[reason] += 1
        text = struct.pack('<I', asm.user('Not recovered from Il2Cpp: ' + reason))
        ref = asm.member(asm.named('System.NotImplementedException'), '.ctor', b'\x20\x01\x01\x0e')
        return b'\x72' + text + b'\x73' + struct.pack('<I', asm.number(ref)) + b'\x7a', 8, b'', ()

    def inert(self, image):
        """Base classes of this assembly's classes whose constructor does nothing that anybody could notice running earlier."""
        out = set()
        if self.machine is None:
            return out
        for i in range(image.typeStart, image.typeStart + image.typeCount):
            up = self.s.parent(Type('def', self.p.full[i], i))
            if up is None or up.index < 0:
                continue
            t = self.m.types[up.index]
            k = next((k for k in range(t.methodStart, t.methodStart + t.methodCount) if self.m.string(self.m.methods[k].name) == '.ctor' and not self.m.methods[k].parameterCount), None)
            if k is not None and self.machine(self.p, self.s, self.r).inert(k):
                out.add(self.p.full[up.index])
        return out

    def not_built(self):
        """Methods the build left out: only their names are still there."""
        named = lambda t: t.name + (f"<{', '.join(map(named, t.args))}>" if t.args else '') if t.of is None or t.kind == 'var' else named(t.of) + '[]'
        rows = []
        for k in (k for k, why in self.bad.items() if why == NOT_BUILT):
            d = self.m.methods[k]
            args = ', '.join(named(self.p.type(self.m.params[d.parameterStart + j].type)) for j in range(d.parameterCount))
            rows.append(f'{self.p.full[d.declaring]}.{self.m.string(d.name)}({args})')
        return sorted(rows)

    def returns_field(self, k, f):
        """True when a method does nothing but return a field of its object: all of it, as what it is, and never anything else."""
        d = self.m.methods[k]
        if not self.same(self.p.type(self.m.fields[f].type), self.p.type(d.returns)) or self.overridable(k):
            return False
        try:
            x = self.lift(k)
        except Unknown:
            return False
        dropped = []
        e = self.result(x, dropped)
        t = self.p.type(self.m.fields[f].type)
        if self.s.simple(t) and any(w < 8 * self.s.measure(t)[0] for w in (*dropped, *([e.w] if e is not None and e.op in ('load', 'part') else ()))):
            return False                                                # only some of its bits
        if e is not None and e.op == 'make':                          # a large struct, copied piece by piece
            rows = [(p, real(v)) for p, v in e.a[1]]
            return all(sum(leaf[2][:len(p)] == p for p, _ in rows) == 1 for leaf in self.s.leaves(e.a[0])) and all(v.op == 'load' and v.a[0] in ('obj', 'ref', 'statics') and (v.a[0] == 'statics' or real(v.a[1]).op == 'param') and v.a[3][:1] and v.a[3][0][0] == f and v.a[3][1:] == p for p, v in rows)
        return e is not None and (e.op == 'load' and (e.a[0] in ('obj', 'ref') and real(e.a[1]).op == 'param' or e.a[0] == 'statics') and [p[0] for p in e.a[3]] == [f]
                                  or e.op == 'part' and real(e.a[0]).op == 'param' and [p[0] for p in e.a[1]] == [f])

    def same(self, give, take):
        """True when what is declared as `give` is, unchanged, a value of the type `take`."""
        give, take = self.s.regular(give), self.s.regular(take)
        return give == take or self.s.reference(give) and self.s.reference(take) and self.s.derives(give, take)

    def overridable(self, k):
        """True when a call of this method through an object may run another one."""
        d = self.m.methods[k]
        if not d.flags & 0x40 or d.flags & 0x20 or self.m.types[d.declaring].flags & 0x100:
            return False
        if self.heirs is None:
            self.heirs = collections.defaultdict(list)
            for i in range(len(self.m.types)):
                up = self.p.type(self.m.types[i].parent) if self.m.types[i].parent >= 0 else None
                if up is not None and up.kind in ('def', 'inst'):
                    self.heirs[up.index].append(i)
        name, todo, seen = self.m.string(d.name), [d.declaring], set()
        while todo:
            for i in self.heirs.get(todo.pop(), ()):
                if i in seen:
                    continue
                seen.add(i)
                todo.append(i)
                t = self.m.types[i]
                for q in (self.m.methods[n] for n in range(t.methodStart, t.methodStart + t.methodCount)):
                    if q.flags & 0x40 and not q.flags & 0x100 and self.m.string(q.name) == name and q.parameterCount == d.parameterCount:
                        return True
        return False

    @staticmethod
    def result(x, dropped=None):
        """What a method returns that goes straight to its end and changes nothing on the way. The widths of the
        conversions taken off it are added to `dropped`."""
        b, kept, parts = x.blocks[0], {}, {}
        for _ in range(8):
            for q in b.stmts:
                if q.op == 'store' and q.a[0] == 'local' and not q.a[3] and q.a[1] not in kept and q.a[1] not in parts:      # a large struct is returned in a variable of the caller
                    kept[q.a[1]] = q.a[4]
                elif q.op == 'store' and q.a[0] == 'local' and q.a[3] and q.a[1] not in kept and all(p != q.a[3] for p, _ in parts.get(q.a[1], ())):
                    parts.setdefault(q.a[1], []).append((q.a[3], q.a[4]))                            # or field by field
                elif q.op != 'load':
                    return None
            if b.term[0] != 'jump':
                break
            b = b.term[1]
        e = real(b.term[1]) if b.term[0] == 'return' and b.term[1] is not None else None
        if e is not None and e.op == 'load' and e.a[0] == 'local' and not e.a[3]:
            e = real(kept[e.a[1]]) if e.a[1] in kept else E('make', (e.a[2], parts[e.a[1]]), 0, False, e.a[2]) if e.a[1] in parts else None
        elif kept or parts:
            return None
        while e is not None and e.op in ('zx', 'sx', 'tr'):
            if dropped is not None:
                dropped.append(e.w)
            e = real(e.a[0])
        return e

    def sets_field(self, k, f):
        """True when a method does nothing but keep its argument in a field, the whole of it."""
        d = self.m.methods[k]
        given = self.p.type(self.m.params[d.parameterStart].type)
        if not self.same(self.p.type(self.m.fields[f].type), given) or not self.same(given, self.p.type(self.m.fields[f].type)) or self.overridable(k):
            return False
        try:
            x = self.lift(k)
        except Unknown:
            return False
        rows = [q for q in x.blocks[0].stmts if q.op != 'load'] if len(x.reached) == 1 else ()
        if d.flags & 0x10:                                                      # with a jump over what sets the class up
            some = [b for b in x.blocks if b.index in x.reached]
            rows = [q for b in some for q in b.stmts if q.op != 'load'] if not x.trys and all(b.term and b.term[0] in ('jump', 'return') for b in some) else ()
            return len(rows) == 1 and rows[0].op == 'store' and rows[0].a[0] == 'statics' and [p[0] for p in rows[0].a[3]] == [f] and real(rows[0].a[4]).op == 'param' and real(rows[0].a[4]).a == 0
        return len(rows) == 1 and rows[0].op == 'store' and rows[0].a[0] in ('obj', 'ref') and real(rows[0].a[1]).op == 'param' and real(rows[0].a[1]).a == 0 and [p[0] for p in rows[0].a[3]] == [f] and real(rows[0].a[4]).op == 'param' and real(rows[0].a[4]).a == 1

    def ignores(self, k, i):
        """True when a method does not look at one of its arguments."""
        try:
            x = self.lift(k)
            w = Writer(None, x, self)
            w.plan()
        except Unknown:
            return False
        return not any(e.op == 'param' and e.a == i for e in w.need.values())

    def maker(self, t, paths):
        """(constructor, order of the parts) of a struct whose constructor only keeps its arguments."""
        if t.kind != 'def':
            return None, None
        if t not in self.makers:
            self.makers[t] = []
            d = self.m.types[t.index]
            for k in range(d.methodStart, d.methodStart + d.methodCount):
                q = self.m.methods[k]
                fixed = q.flags & 0x10 and self.p.type(q.returns) == t
                if self.m.string(q.name) != '.ctor' and not fixed or not q.parameterCount or q.flags & 7 != 6:
                    continue
                try:
                    x = self.lift(k)
                except Unknown:
                    continue
                table = {}
                if fixed:                                        # a static method that puts its arguments into a new one
                    e = self.result(x)
                    rows = [(p, real(v)) for p, v in e.a[1]] if e is not None and e.op == 'make' else ()
                    if len(rows) == q.parameterCount and all(v.op == 'param' for _, v in rows) and {v.a for _, v in rows} == set(range(len(rows))):
                        self.makers[t].append((k, [p for p, _ in sorted(rows, key=lambda r: r[1].a)]))
                    continue
                for s in (s for b in x.blocks if b.index in x.reached for s in b.stmts if s.op != 'load'):
                    v = real(s.a[4]) if s.op == 'store' else None
                    if v is not None and not s.a[3]:
                        break
                    if v is not None and isc(v, 0) and self.p.type(self.m.fields[s.a[3][-1][0]].type).attrs & 7 == 1:
                        continue                                            # clears the place of the fields it sets next
                    if v is not None and v.op == 'load' and v.a[0] == 'ref' and not v.a[3] and real(v.a[1]).op == 'param' and x.types[real(v.a[1]).a].byref:
                        v = real(v.a[1])                                    # it is told where the value is
                    if v is None or s.a[0] != 'ref' or real(s.a[1]).op != 'param' or real(s.a[1]).a or v.op != 'param' or not v.a or v.a in table:
                        break
                    table[v.a] = s.a[3]
                else:
                    if len(table) == q.parameterCount and len(x.reached) == 1:
                        self.makers[t].append((k, [table[i + 1] for i in range(len(table))]))
        for k, order in self.makers[t]:
            if set(order) == set(paths):
                return k, order
        return None, None
