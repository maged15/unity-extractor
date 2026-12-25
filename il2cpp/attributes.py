"""Attribute values from builds that keep them as code.

Before metadata version 29 a build lists only the types of the attributes something has. Their values are in small
functions, one per attributed thing, that call the constructors and set the properties. Those are read like any method.
"""
import struct

from machine import real
from program import Type, prim
from shapes import Unknown


class Values:
    def __init__(self, recovery):
        self.rec, self.p, self.m, self.s = recovery, recovery.p, recovery.p.m, recovery.s
        self.setters = {}

    def of(self, image, only=None):
        """{token: [(constructor, values, named values)]}, as Program.attributes gives it for newer builds."""
        rows, code = self.p.attributes_of(image), self.p.attribute_code(image)
        k = next((k for t in range(image.typeStart, image.typeStart + image.typeCount) for k in range(self.m.types[t].methodStart, self.m.types[t].methodStart + self.m.types[t].methodCount)), None)
        out = {}
        for token, found in rows.items():
            if only is not None and token != only:
                continue
            out[token] = found
            if k is not None and token in code and any(fixed is None and self.m.methods[c].parameterCount or self.named(c) for c, fixed, _ in found):
                try:
                    out[token] = self.read(code[token], found, k)
                except Unknown as e:
                    self.rec.unclear['attributes', token] = str(e)
        return out

    def named(self, ctor):
        """Whether an attribute has anything beside its constructor that a use of it can set."""
        t = self.m.types[self.m.methods[ctor].declaring]
        return any(self.m.properties[j].set >= 0 for j in range(t.propertyStart, t.propertyStart + t.propertyCount)) or any(
            self.p.type(self.m.fields[f].type).attrs & 0x17 == 6 for f in range(t.fieldStart, t.fieldStart + t.fieldCount))

    def read(self, start, found, k):
        kinds = [Type('def', self.p.full[i], i) for c, _, _ in found for i in [self.m.methods[c].declaring]]
        x = self.rec.machine(self.p, self.s, self.rec.r).filled(start, kinds, k)
        order, b = [], x.blocks[0]
        while b is not None:
            order += b.stmts
            if b.term[0] not in ('jump', 'return'):
                raise Unknown('attributes that depend on something')
            b = next(q for q in x.blocks if q is b.next[0]) if b.term[0] == 'jump' and len(order) < 100000 else None
        lists, rows = {}, [[None, [], []] for _ in found]
        slot = lambda v: v.a - 1 if v.op == 'param' and v.a else None
        for q in order:
            if q.op == 'store' and q.a[0] == 'elem':
                lists.setdefault(id(real(q.a[1])), []).append((real(q.a[2]), q.a[4]))
        for q in order:
            try:
                if q.op == 'call':
                    i = slot(real(q.a[3][0])) if q.a[3] else None
                    if i is None:
                        continue
                    c, name = q.a[0], self.m.string(self.m.methods[q.a[0]].name)
                    ts = [self.p.type(self.m.params[self.m.methods[c].parameterStart + j].type) for j in range(self.m.methods[c].parameterCount)]
                    if name == '.ctor' and rows[i][0] is None and self.m.methods[c].declaring == kinds[i].index:
                        rows[i][0] = c
                        rows[i][1] = [self.value(v, t, lists) for v, t in zip(q.a[3][1:], ts)]
                    elif name.startswith('set_') and len(ts) == 1:
                        rows[i][2].append((False, name[4:], ts[0], self.value(q.a[3][1], ts[0], lists)))
                    else:
                        raise Unknown('an attribute made in an unusual way')
                elif q.op == 'store' and q.a[0] == 'obj' and slot(real(q.a[1])) is not None:
                    i = slot(real(q.a[1]))
                    if len(q.a[3]) != 1:
                        raise Unknown('a part of a value')
                    f = q.a[3][0][0]
                    shown, name, t = self.member(f, q.a[3][0][1])
                    rows[i][2].append((shown, name, t, self.value(q.a[4], t, lists)))
            except Unknown:
                i = slot(real(q.a[3][0])) if q.op == 'call' else slot(real(q.a[1]))
                rows[i][1] = None
        return [(c, fixed, named) if c is not None and fixed is not None else (old[0], None, None) for (c, fixed, named), old in zip(rows, found)]

    def member(self, f, owner):
        """(is a field, name, type) of what sets a field: itself, or the property in front of it."""
        t = self.p.type(self.m.fields[f].type)
        if t.attrs & 7 == 6:
            return True, self.m.string(self.m.fields[f].name), t
        if f not in self.setters:
            self.setters[f] = None
            d = self.m.types[owner.index]
            for j in range(d.propertyStart, d.propertyStart + d.propertyCount):
                k = d.methodStart + self.m.properties[j].set
                if self.m.properties[j].set >= 0 and self.m.methods[k].parameterCount == 1:
                    try:
                        body = [q for b in self.rec.lift(k).blocks for q in b.stmts]
                    except Unknown:
                        continue
                    if len(body) == 1 and body[0].op == 'store' and body[0].a[0] == 'obj' and body[0].a[3][0][0] == f and len(body[0].a[3]) == 1 and real(body[0].a[4]).op == 'param':
                        self.setters[f] = False, self.m.string(self.m.properties[j].name), self.p.type(self.m.params[self.m.methods[k].parameterStart].type)
        if self.setters[f] is None:
            raise Unknown('a field that no property sets')
        return self.setters[f]

    def value(self, v, t, lists):
        """(type, value) of a constant that an attribute is given."""
        v = real(v)
        if t.kind == 'array':
            if v.op == 'const' and not v.a:
                return t, None
            n = real(v.a[0]) if v.op == 'newarr' else None
            if n is None or n.op != 'const' or n.a > 4096:
                raise Unknown('a list of unknown length')
            of, out = t.of, {}
            for i, x in lists.get(id(v), ()):
                if i.op != 'const' or i.a in out:
                    raise Unknown('a list filled in an unusual way')
                out[i.a] = self.value(x, of, lists)
            return t, [out[i] if i in out else self.nothing(of) for i in range(n.a)]
        if t.name in ('object', 'System.Object') and t.kind in ('prim', 'def'):
            if v.op == 'boxed':
                b = real(v.a[0])
                return self.value(b.a[0], b.t, lists)
            if v.op == 'text':
                return prim('string'), v.a
            if v.op == 'const' and not v.a:
                return prim('string'), None
            return self.value(v, Type('def', 'System.Type', self.p.find['System.Type']), lists)
        if t.name in ('string', 'System.String'):
            if v.op == 'text' or v.op == 'const' and not v.a:
                return prim('string'), v.a if v.op == 'text' else None
            raise Unknown('text that is not constant')
        if t.name == 'System.Type':
            if v.op == 'const' and not v.a:
                return t, None
            if v.op == 'call' and self.m.string(self.m.methods[v.a[0]].name) == 'GetTypeFromHandle':
                h = real(v.a[3][0])
                rows = h.a[1] if h.op == 'make' else ()
                u = real(rows[0][1]) if len(rows) == 1 else h
                if u.op == 'usage' and u.a[0] == 'type':
                    return t, u.a[1]
            if v.op == 'helper' and real(v.a[1][0]).op == 'usage' and real(v.a[1][0]).a[0] == 'type':      # the runtime's own typeof
                return t, real(v.a[1][0]).a[1]
            raise Unknown('a type that is not constant')
        base = (self.p.enum_type(t.index) if t.kind == 'def' else t) or t
        while v.op in ('tr', 'zx', 'sx', 'bits', 'as'):
            v = real(v.a[0])
        size = {'bool': '?', 'char': 'H', 'sbyte': 'b', 'byte': 'B', 'short': 'h', 'ushort': 'H', 'int': 'i', 'uint': 'I', 'long': 'q', 'ulong': 'Q', 'float': 'f', 'double': 'd'}.get(base.name)
        if v.op == 'fconst' and size in 'fd':
            return t, v.a
        if v.op != 'const' or size is None:
            raise Unknown('a number that is not constant')
        n = struct.calcsize(size)
        return t, struct.unpack('<' + size, (v.a & (1 << 8 * n) - 1).to_bytes(n, 'little'))[0]

    def nothing(self, t):
        if t.kind == 'array' or t.name in ('string', 'object', 'System.String', 'System.Object', 'System.Type'):
            return prim('string') if t.name == 'object' else t, None
        return t, 0
