"""How types lie in memory, and in which registers and stack slots calls pass them."""
import bisect, functools

from assembly import FULL
from program import Type, prim

BYTES = {'bool': 1, 'char': 2, 'sbyte': 1, 'byte': 1, 'short': 2, 'ushort': 2, 'int': 4, 'uint': 4, 'long': 8, 'ulong': 8, 'float': 4, 'double': 8}
NULL, RANGE, CAST = 'System.NullReferenceException', 'System.IndexOutOfRangeException', 'System.InvalidCastException'
SIGNED = {'sbyte', 'short', 'int', 'long'}
REGULAR = {'System.Boolean': 'bool', 'System.Char': 'char', 'System.SByte': 'sbyte', 'System.Byte': 'byte', 'System.Int16': 'short', 'System.UInt16': 'ushort', 'System.Int32': 'int', 'System.UInt32': 'uint',
           'System.Int64': 'long', 'System.UInt64': 'ulong', 'System.Single': 'float', 'System.Double': 'double', 'System.String': 'string', 'System.Object': 'object', 'System.IntPtr': 'System.IntPtr', 'System.UIntPtr': 'System.UIntPtr'}


class Unknown(Exception):
    """Something the reconstruction does not understand: the method keeps no body rather than a wrong one."""


class NoWay(Unknown):
    """A loop that is entered at more than one place."""


PER_THREAD = -1 << 31                  # static fields that every thread has for itself are counted from here


class TooLong(Unknown):
    pass


class Native(Exception):
    """What the runtime is told when it has to find a function of another library."""
    def __init__(self, library, name, form, chars, size, exact):
        super().__init__(name)
        self.library, self.name, self.form, self.chars, self.size, self.exact = library, name, form, chars, size, exact


class Shapes:
    def __init__(self, program):
        self.p, self.m, self.w = program, program.m, program.w
        self.sorted = {}                                                 # for near()

    # ---- types ---------------------------------------------------------------------------------
    def put(self, t, cls=(), own=()):
        """t with type parameters replaced by the arguments of its class and method."""
        if t.kind == 'var':
            g = self.m.generics[t.index]
            args = own if self.m.containers[g.container].isMethod else cls
            if g.number < len(args):
                r = args[g.number]
                return r.ref() if t.byref else r
            return t
        if t.kind == 'inst':
            return Type('inst', t.name, t.index, tuple(self.put(a, cls, own) for a in t.args), byref=t.byref, value=t.value, attrs=t.attrs)
        if t.kind in ('array', 'ptr'):
            return Type(t.kind, of=self.put(t.of, cls, own), rank=t.rank, byref=t.byref, value=t.value, attrs=t.attrs)
        return t

    def regular(self, t):
        """The plain type, with the short name where it has one."""
        t = t.plain()
        return prim(REGULAR[t.name]) if t.kind == 'def' and t.name in REGULAR else t

    def simple(self, t):
        """The number type behind a type (enums included), or None."""
        if t.byref:
            return None
        if t.kind == 'var' and t.of is not None:
            return self.simple(t.of)
        if t.kind == 'prim' and t.name in BYTES:
            return t.name
        if t.kind == 'def':
            if REGULAR.get(t.name) in BYTES:
                return REGULAR[t.name]
            e = self.p.enum_type(t.index)
            return e.name if e else None
        return None

    def reference(self, t):
        """True for objects."""
        if t.byref or t.kind == 'ptr':
            return False
        if t.kind == 'prim':
            return t.name in ('string', 'object')
        if t.kind == 'var' and t.of is not None:
            return self.reference(t.of)
        return t.kind == 'array' or t.kind in ('def', 'inst') and not t.value or t.kind == 'var'

    def pointer(self, t):
        return t.byref or t.kind == 'ptr' or t.name in ('System.IntPtr', 'System.UIntPtr')

    def struct(self, t):
        if t.kind == 'var' and t.of is not None and not t.byref:
            return self.struct(t.of)
        return not t.byref and t.kind in ('def', 'inst') and t.value and self.simple(t) is None and not self.pointer(t)

    def empty(self, t):
        return self.struct(t) and t.kind != 'var' and not self.fields(t)

    def parent(self, t):
        """The base type of a class, with its arguments."""
        if t.kind == 'array':
            return Type('def', 'System.Array', self.p.find.get('System.Array', -1))
        if t.kind == 'prim':
            i = self.p.find.get({'string': 'System.String', 'object': 'System.Object'}.get(t.name, ''))
            return None if t.name == 'object' or i is None else prim('object')
        if t.kind == 'var':
            return self.bound(t)
        if t.kind not in ('def', 'inst'):
            return prim('object')
        q = self.p.type(self.m.types[t.index].parent)
        return None if q is None else self.put(q, t.args)

    @functools.lru_cache(None)
    def bound(self, t):
        """The class a type parameter must descend from."""
        if t.of is not None:
            return t.of
        g = self.m.generics[t.index]
        for j in range(g.constraintStart, g.constraintStart + g.constraintCount):
            q = self.p.type(self.m.constraints[j])
            if q.kind in ('def', 'inst') and not self.m.types[q.index].flags & 0x20 and q.name != 'System.ValueType':
                return q
            if q.kind == 'var' and q != t:
                return self.bound(q)
        return prim('object')

    @functools.lru_cache(None)
    def measure(self, t):
        """(size, alignment) of a value of this type."""
        s = self.simple(t)
        if s:
            return BYTES[s], BYTES[s]
        if not self.struct(t):
            return self.w, self.w
        if t.kind == 'var':
            return self.measure(t.of)
        rows = self.fields(t)
        d = self.m.types[t.index]
        if t.kind == 'def' and self.p.p_sizes:
            size = self.p.size(t.index)[0] - 2 * self.w
            return max(size, 1), min(max([self.measure(x)[1] for _, _, x in rows], default=1), 1 << ((d.bits >> 6 & 15) - 1) if d.bits >> 6 & 15 and not d.bits >> 10 & 1 else 64)
        align = max([self.measure(x)[1] for _, _, x in rows], default=1)
        end = max([o + self.measure(x)[0] for o, _, x in rows], default=1)
        return -(-end // align) * align, align

    @functools.lru_cache(None)
    def fields(self, t):
        """[(offset, field, type)] of the instance fields, base classes included; for structs from their first byte."""
        if t.kind == 'prim':
            t = Type('def', {'string': 'System.String', 'object': 'System.Object'}.get(t.name, ''), self.p.find.get({'string': 'System.String', 'object': 'System.Object'}.get(t.name, ''), -1))
        if t.kind == 'var':
            return self.fields(self.bound(t) if t.of is None else t.of)
        if t.kind not in ('def', 'inst') or t.index < 0:
            return []
        d = self.m.types[t.index]
        rows = list(self.fields(self.parent(t))) if not t.value and self.parent(t) is not None else []
        mine = [(f, self.put(self.p.type(self.m.fields[f].type), t.args)) for f in range(d.fieldStart, d.fieldStart + d.fieldCount) if not self.p.type(self.m.fields[f].type).attrs & 0x10]
        if t.kind == 'def' and d.container < 0:
            at = self.p.offsets(t.index)
            return rows + [(at.get(f, 0), f, x) for f, x in mine]
        end = 0 if t.value else max([o + self.measure(x)[0] for o, _, x in rows], default=2 * self.w)
        if self.p.l.windows and rows:                              # there a class starts after the whole of its parent, not in the room that one leaves
            wide = max([self.w, *(self.measure(x)[1] for _, _, x in rows)])
            end = -(-end // wide) * wide
        for f, x in mine:                                         # generic types are laid out when they are first used, in order of declaration
            size, align = self.measure(x)
            end = -(-end // align) * align
            rows.append((end, f, x))
            end += size
        return rows

    @functools.lru_cache(None)
    def leaves(self, t):
        """[(offset, size, path, type)] of the simple values inside a type; path is a tuple of (field, owner)."""
        if not self.struct(t) or t.kind == 'var':
            return [(0, self.measure(t)[0], (), t)]
        out = []
        for o, f, x in self.fields(t):
            out += [(o + a, n, ((f, t), *path), y) for a, n, path, y in self.leaves(x)]
        return out or [(0, 1, (), t)]

    @functools.lru_cache(None)
    def below(self, t):
        """({path of a value or a struct in a struct: the paths of the simple values in it}, the fields those end with)"""
        out = {}
        for _, _, p, _ in self.leaves(t):
            for n in range(len(p) + 1):
                out.setdefault(p[:n], []).append(p)
        return out, {p[-1][0] for p in out[()]}

    def near(self, rows, off, n):
        """Those of leaves(), inside() or statics() that n bytes at an offset touch, in the same order. A struct can have thousands."""
        if len(rows) < 50:
            return [r for r in rows if r[0] < off + n and off < r[0] + r[1]]
        known = self.sorted.get(id(rows))
        if known is None or known[0] is not rows:
            order = sorted(range(len(rows)), key=lambda i: rows[i][0])
            known = self.sorted[id(rows)] = rows, order, [rows[i][0] for i in order], max(r[1] for r in rows)
        _, order, starts, most = known
        found = order[bisect.bisect_right(starts, off - most):bisect.bisect_left(starts, off + n)]
        return [rows[i] for i in sorted(found) if off < rows[i][0] + rows[i][1]]

    @functools.lru_cache(None)
    def padding(self, t, off, n, value=True):
        """True for bytes that no field uses, between the fields of a struct or class or at a struct's end. A gap as large
        as the alignment is none: that is room that code reaches by address, as in a fixed size buffer."""
        rows = self.fields(t)
        for o, _, x in rows:
            if self.struct(x) and o <= off and off + n <= o + self.measure(x)[0]:
                return self.padding(x, off - o, n)
        spans = [(o, o + self.measure(x)[0]) for o, _, x in rows]
        if any(a < off + n and off < b for a, b in spans):
            return False
        size, align = self.measure(t) if value else (0, self.w)
        before, after = max((b for _, b in spans if b <= off), default=None), min((a for a, _ in spans if a >= off + n), default=size if value and off + n <= size else None)
        return before is not None and after is not None and after - before < align

    @functools.lru_cache(None)
    def inside(self, t):
        """The same for the fields of an object, counted from the object's start."""
        out = []
        for o, f, x in self.fields(t):
            owner = self.owner(t, f)
            out += [(o + a, n, ((f, owner), *path), y) for a, n, path, y in self.leaves(x)]
        return out

    def owner(self, t, f):
        """The class in t's ancestry that declares a field."""
        i = self.p.field_owner(f)
        while t is not None:
            if t.kind in ('def', 'inst') and t.index == i:
                return t
            t = self.parent(t)
        return Type('def', self.p.full[i], i, value=bool(self.m.types[i].bits & 1))

    @functools.lru_cache(None)
    def statics(self, t):
        if t.kind == 'prim':
            t = Type('def', FULL[t.name], self.p.find[FULL[t.name]], value=t.name not in ('string', 'object'))
        d = self.m.types[t.index]
        at = self.p.offsets(t.index)
        out, end, own = [], 0, PER_THREAD
        for f in range(d.fieldStart, d.fieldStart + d.fieldCount):
            x = self.p.type(self.m.fields[f].type)
            if x.attrs & 0x10 and not x.attrs & 0x40:
                if t.kind == 'inst':                                 # laid out when the type is first used, one after the other
                    x = self.put(x, t.args)
                    size, align = self.measure(x)
                    if at.get(f, 0) < 0:
                        own = -(-own // align) * align
                        at, own = {**at, f: own}, own + size
                    else:
                        end = -(-end // align) * align
                        at, end = {**at, f: end}, end + size
                out += [(at.get(f, 0) + a, n, ((f, t), *path), y) for a, n, path, y in self.leaves(x)]
        return out

    def derives(self, t, base):
        """True when an object of type t is also a base."""
        seen = 0
        while t is not None and seen < 40:
            if t.plain() == base.plain() or base.kind == 'prim' and base.name == 'object':
                return True
            if t.kind in ('def', 'inst'):
                d = self.m.types[t.index]
                if any(self.put(self.p.type(self.m.interfaces[x]), t.args) == base for x in range(d.interfacesStart, d.interfacesStart + d.interfacesCount)):
                    return True
            t, seen = self.parent(t), seen + 1
        return False

    def common(self, a, b):
        """The closest type both are."""
        if a == b:
            return a
        if self.derives(a, b):
            return b
        t = a
        while t is not None:
            if self.derives(b, t):
                return t
            t = self.parent(t)
        return prim('object')

    # ---- calls ---------------------------------------------------------------------------------
    def convention(self):
        if self.p.l.arch == 'arm64':
            return Arm64(self)
        if self.p.l.arch == 'x64':
            return Win64(self) if self.p.l.windows else SysV(self)
        raise Unknown(f'code for {self.p.l.arch} processors')


class Convention:
    """Where arguments and results are. A place is ('r', register), ('x', vector register, lane, width) or ('s', offset, width)."""
    def __init__(self, shapes):
        self.s = shapes

    def pieces(self, t):
        u = t.of if t.kind == 'var' and t.of is not None else t
        return [(o, n, self.s.simple(x) in ('float', 'double')) for o, n, _, x in self.s.leaves(u)]


class SysV(Convention):
    ints, vecs = ('rdi', 'rsi', 'rdx', 'rcx', 'r8', 'r9'), tuple(f'xmm{i}' for i in range(8))
    result, saved, stack, slots = ('rax', 'rdx'), ('rbx', 'rbp', 'r12', 'r13', 'r14', 'r15', 'rsp'), 'rsp', 8

    def classify(self, t):
        """[(offset, 'i' or 'f')] per eight bytes, or None when the value goes through memory."""
        size = self.s.measure(t)[0]
        if size > 16:
            return None
        rows = self.pieces(t)
        return [(k, 'f' if all(f for o, n, f in rows if o // 8 == k // 8) and any(o // 8 == k // 8 for o, n, f in rows) else 'i') for k in range(0, size, 8)]

    def arguments(self, types, back):
        """(places per argument, whether the result is written through a pointer passed first)"""
        i, v, s, out = 0, 0, 8, []
        hidden = self.s.struct(back) and self.classify(back) is None
        i += hidden
        for t in types:
            if self.s.struct(t):
                kinds = self.classify(t)
                need_i, need_v = (sum(k == 'i' for _, k in kinds), sum(k == 'f' for _, k in kinds)) if kinds else (99, 99)
                if i + need_i <= 6 and v + need_v <= 8:
                    row = []
                    for o, k in kinds:
                        if k == 'i':
                            row.append((o, 8, ('r', self.ints[i])))
                            i += 1
                        else:
                            row.append((o, 8, ('x', self.vecs[v], 0)))
                            v += 1
                    out.append(row)
                else:
                    size = self.s.measure(t)[0]
                    out.append([(o, 8, ('s', s + o)) for o in range(0, size, 8)])
                    s += -(-size // 8) * 8
            elif self.s.simple(t) in ('float', 'double'):
                if v < 8:
                    out.append([(0, 8, ('x', self.vecs[v], 0))])
                    v += 1
                else:
                    out.append([(0, 8, ('s', s))])
                    s += 8
            elif i < 6:
                out.append([(0, 8, ('r', self.ints[i]))])
                i += 1
            else:
                out.append([(0, 8, ('s', s))])
                s += 8
        return out, ('r', self.ints[0]) if hidden else None

    def results(self, t):
        """Where the parts of a returned value are, or None when it is written to memory."""
        if not self.s.struct(t):
            return [(0, 8, ('x', 'xmm0', 0) if self.s.simple(t) in ('float', 'double') else ('r', 'rax'))]
        kinds = self.classify(t)
        if kinds is None:
            return None
        i, v, out = 0, 0, []
        for o, k in kinds:
            out.append((o, 8, ('r', self.result[i]) if k == 'i' else ('x', f'xmm{v}', 0)))
            i, v = i + (k == 'i'), v + (k == 'f')
        return out


class Win64(Convention):
    ints, vecs = ('rcx', 'rdx', 'r8', 'r9'), ('xmm0', 'xmm1', 'xmm2', 'xmm3')
    result, saved, stack = ('rax',), ('rbx', 'rbp', 'rsi', 'rdi', 'r12', 'r13', 'r14', 'r15', 'rsp', *(f'xmm{i}' for i in range(6, 16))), 'rsp'

    def direct(self, t):
        return not self.s.struct(t) or self.s.measure(t)[0] in (1, 2, 4, 8)

    def arguments(self, types, back):
        hidden = not self.direct(back)
        out, k = [], int(hidden)
        for t in types:
            single = self.s.simple(t) in ('float', 'double')
            where = ('s', 8 + 8 * k) if k >= 4 else ('x', self.vecs[k], 0) if single else ('r', self.ints[k])
            out.append([(0, 8, where)] if self.direct(t) else [('by', 8, where)])            # larger structs: the address of a copy
            k += 1
        return out, ('r', 'rcx') if hidden else None

    def results(self, t):
        if not self.direct(t):
            return None
        return [(0, 8, ('x', 'xmm0', 0) if self.s.simple(t) in ('float', 'double') else ('r', 'rax'))]


class Arm64(Convention):
    ints, vecs = tuple(f'x{i}' for i in range(8)), tuple(f'v{i}' for i in range(8))
    result, saved, stack = ('x0', 'x1'), (*(f'x{i}' for i in range(19, 30)), 'sp', *(f'v{i}' for i in range(8, 16))), 'sp'

    def even(self, t):
        """The parts of a struct of up to four equal floats, each in a register of its own."""
        rows = self.pieces(t)
        return rows if 1 <= len(rows) <= 4 and all(f for _, _, f in rows) and len({n for _, n, _ in rows}) == 1 else None

    def arguments(self, types, back):
        i, v, s, out = 0, 0, 0, []
        for t in types:
            if self.s.struct(t):
                size, flat = self.s.measure(t)[0], self.even(t)
                if flat and v + len(flat) <= 8:
                    out.append([(o, n, ('x', self.vecs[v + k], 0)) for k, (o, n, _) in enumerate(flat)])
                    v += len(flat)
                elif flat:
                    v = 8
                    out.append([(o, 8, ('s', s + o)) for o in range(0, size, 8)])
                    s += -(-size // 8) * 8
                elif size > 16:
                    out.append([('by', 8, ('r', self.ints[i]) if i < 8 else ('s', s))])
                    i, s = min(i + 1, 8), s + 8 * (i >= 8)
                elif i + -(-size // 8) <= 8:
                    out.append([(o, 8, ('r', self.ints[i + o // 8])) for o in range(0, size, 8)])
                    i += -(-size // 8)
                else:
                    i = 8
                    out.append([(o, 8, ('s', s + o)) for o in range(0, size, 8)])
                    s += -(-size // 8) * 8
            elif self.s.simple(t) in ('float', 'double') and v < 8:
                out.append([(0, 8, ('x', self.vecs[v], 0))])
                v += 1
            elif self.s.simple(t) not in ('float', 'double') and i < 8:
                out.append([(0, 8, ('r', self.ints[i]))])
                i += 1
            else:
                out.append([(0, 8, ('s', s))])
                s += 8
        return out, ('r', 'x8') if self.results(back) is None else None

    def results(self, t):
        if not self.s.struct(t):
            return [(0, 8, ('x', 'v0', 0) if self.s.simple(t) in ('float', 'double') else ('r', 'x0'))]
        flat = self.even(t)
        if flat:
            return [(o, n, ('x', f'v{k}', 0)) for k, (o, n, _) in enumerate(flat)]
        size = self.s.measure(t)[0]
        return None if size > 16 else [(o, 8, ('r', f'x{o // 8}')) for o in range(0, size, 8)]
