"""The managed program inside an Il2Cpp build: metadata and native library joined.

Finds the registration tables without symbols, by what they must contain, and gives every type its name and field
offsets, every method the address of its code, and every address in the data what it stands for.
"""
import bisect, collections, functools, struct
from pathlib import Path

import metadata as md
from metadata import ARRAY, BYREF, CLASS, ELEMENT, GENERICINST, MVAR, PTR, SZARRAY, VALUETYPE, VAR


class Key(tuple):
    """A tuple that knows its hash."""
    def __hash__(self):
        return self.hash


class Type:
    """A type as the program refers to it. kind is one of prim, def, inst, var, array, ptr."""
    __slots__ = ('kind', 'name', 'index', 'args', 'of', 'rank', 'byref', 'value', 'attrs', 'known')

    def __init__(self, kind, name='', index=-1, args=(), of=None, rank=1, byref=False, value=False, attrs=0):
        self.kind, self.name, self.index, self.args, self.of, self.rank, self.byref, self.value, self.attrs = kind, name, index, args, of, rank, byref, value, attrs
        self.known = None                                            # what key() gave: nothing in it changes after this

    def key(self):
        if self.known is None:
            k = self.known = Key(self.whole_key())
            k.hash = tuple.__hash__(k)
        return self.known

    def whole_key(self):
        return (self.kind, self.name, self.index, tuple(a.key() for a in self.args), self.of.key() if self.of else None, self.rank, self.byref)

    def __eq__(self, o):
        return self is o or isinstance(o, Type) and self.key() == o.key()

    def __hash__(self):
        return self.key().hash

    def plain(self):
        return self if not self.byref else Type(self.kind, self.name, self.index, self.args, self.of, self.rank, False, self.value)

    def ref(self):
        return Type(self.kind, self.name, self.index, self.args, self.of, self.rank, True, self.value)


def prim(name):
    return Type('prim', name, value=name not in ('string', 'object', 'void'))


def characters(data, at, n):
    """Where n characters of UTF-8 end, counted as C# does: those outside the basic plane are two."""
    while n > 0 and at < len(data):
        c = data[at]
        at += 1 if c < 0xc0 else 2 if c < 0xe0 else 3 if c < 0xf0 else 4
        n -= 2 if c >= 0xf0 else 1
    return at


class Program:
    def __init__(self, metadata, library):
        self.m = metadata if isinstance(metadata, md.Metadata) else md.Metadata(Path(metadata).read_bytes())
        self.l = library if isinstance(library, md.Library) else md.Library(library)
        self.w = self.l.word
        self.assemblies_at, self.seen, self.friendly = {}, {}, {}
        self.register()
        self.name_types()
        self.map_methods()

    # ---- finding the tables --------------------------------------------------------------------
    def register(self):
        l, m, w = self.l, self.m, self.w
        words = list(l.data_words())
        self.words = words
        where = collections.defaultdict(list)
        n = len(m.types)
        images = {m.string(i.name).encode() for i in m.images}
        text = {}
        for va, size, off, _ in l.segments:                    # the module names, as strings of the library
            for name in images:
                at = off - 1
                while True:
                    at = l.raw.find(name + b'\0', at + 1, off + size)
                    if at < 0:
                        break
                    text[va + at - off] = name.decode()            # also at the end of a longer name: linkers keep "Drawing.dll" inside "System.Drawing.dll"
        for a, v in words:
            if v in text:
                where['name'].append((a, text[v]))
        # MetadataRegistration: ..., typeDefinitionCount, fieldOffsets, typeDefinitionCount, typeDefinitionSizes, ...
        self.meta = None
        val = dict(words)
        for a, v in words:
            if v == n and val.get(a + 2 * w) == n and l.inside(val.get(a + w, 0)) and l.inside(val.get(a + 3 * w, 0)):
                start = a - 10 * w
                f = [val.get(start + w * k, -1) for k in range(16)]
                if all(0 <= f[k] < 1 << 28 for k in range(0, 16, 2)) and all(l.inside(f[k]) or f[k - 1] == 0 for k in (1, 3, 5, 7, 9)):
                    self.meta = start
                    break
        if self.meta is None:
            raise ValueError('the type tables were not found in the library: it may be packed or protected')
        (self.n_classes, self.p_classes, self.n_insts, self.p_insts, self.n_generic_methods, self.p_generic_methods, self.n_types, self.p_types, self.n_specs, self.p_specs, _, self.p_offsets, _, self.p_sizes) = f[:14]
        # one code module per image, reached from an array of pointers with its length in front
        at = {}
        for a, name in where['name']:
            count = val.get(a + w)
            if count is not None and count < 1 << 24 and (count == 0 or l.inside(val.get(a + 2 * w, 0))):
                at.setdefault(a, name)
        lists = [(a, at[v]) for a, v in words if v in at]
        self.modules, self.code = {}, None
        for a, _ in lists:
            run = []
            b = a
            while val.get(b) in at:
                run.append(val[b])
                b += w
            if len({at[x] for x in run}) >= min(len(images), len(m.images)) - 1 and len(run) >= 1 and (not self.modules or len(run) > len(self.modules)):
                self.modules, first = {at[x]: x for x in run}, a
                self.codes = [p for p, v in words if v == first and val.get(p - w) == len(run)]       # with 8 modules a relocation (what to write, kind 8) looks the same
                self.code = next(iter(self.codes), None)
        if self.modules and self.code is None:
            pass
        self.pointers = {}
        for name, a in self.modules.items():
            count, table = l.ptr(a + w), l.ptr(a + 2 * w)
            self.pointers[name] = l.ptrs(table, count) if count else []
        self.val = val

    @functools.cached_property
    def generic_pointers(self):
        """Code of the generic instances: the table is as long as the highest index used in the method table."""
        l, w = self.l, self.w
        rows = self.generic_rows
        if not rows or self.code is None:
            return []
        top = max(r[1] for r in rows) + 1
        for code in self.codes:
            for k in range(1, 24):                            # the count stands in front of its pointer, both before the module list
                a = code - w * k
                if top <= self.val.get(a - w, 0) < top + 64 and l.inside(self.val.get(a, 0)):
                    self.code = code
                    return l.ptrs(self.val[a], self.val[a - w])
        return []

    @functools.cached_property
    def generic_rows(self):
        """(method spec, pointer index, invoker, thunk)"""
        l = self.l
        size = 16
        raw = l.bytes(self.p_generic_methods, self.n_generic_methods * size) if self.n_generic_methods else b''
        rows = list(struct.iter_unpack('<4i', raw))
        if rows and any(not 0 <= r[0] < self.n_specs for r in rows):          # before 2021 there was no thunk index
            raw = l.bytes(self.p_generic_methods, self.n_generic_methods * 12)
            rows = [(*r, -1) for r in struct.iter_unpack('<3i', raw)]
        return rows

    # ---- types ---------------------------------------------------------------------------------
    def name_types(self):
        m = self.m
        self.type_pointers = self.l.ptrs(self.p_types, self.n_types)
        self.by_pointer = {}
        self.outer, self.full = {}, {}
        for t in m.types:
            for k in range(t.nestedStart, t.nestedStart + t.nestedCount):
                self.outer[m.nested[k]] = t.i

        def full(i):
            if i not in self.full:
                t = m.types[i]
                name, up = m.string(t.name), self.outer.get(i)
                ns = m.string(t.namespace)
                self.full[i] = full(up) + '/' + name if up is not None else (ns + '.' if ns else '') + name
            return self.full[i]
        for t in m.types:
            full(t.i)
        self.find = {}
        for i, n in self.full.items():
            self.find.setdefault(n, i)

    def type_at(self, address):
        got = self.by_pointer.get(address)
        if got is None:
            got = self.by_pointer[address] = self.parse_type(address)
        return got

    def parse_type(self, a):
        l = self.l
        data, bits = l.ptr(a), l.u32(a + self.w)
        kind, attrs = bits >> 16 & 0xff, bits & 0xffff
        byref = bool(bits >> (29 if self.m.has & {'attrdata', 'wrstrings'} and self.m.version >= 27.2 or self.m.version >= 29 else 30) & 1)
        if kind in ELEMENT:
            return Type('prim', ELEMENT[kind], byref=byref, value=kind not in (0x0e, 0x1c, 0x01), attrs=attrs)
        if kind in (CLASS, VALUETYPE):
            return Type('def', self.full.get(data & 0xffffffff, '?'), data & 0xffffffff, byref=byref, value=kind == VALUETYPE, attrs=attrs)
        if kind == PTR:
            return Type('ptr', of=self.type_at(data), byref=byref, value=True, attrs=attrs)
        if kind == SZARRAY:
            return Type('array', of=self.type_at(data), byref=byref, attrs=attrs)
        if kind == ARRAY:
            return Type('array', of=self.type_at(l.ptr(data)), rank=l.bytes(data + self.w, 1)[0], byref=byref, attrs=attrs)
        if kind in (VAR, MVAR):
            g = self.m.generics[data & 0xffffffff]
            return Type('var', self.m.string(g.name), data & 0xffffffff, byref=byref, attrs=attrs)
        if kind == GENERICINST:
            return self.instance(data, byref, attrs)
        raise ValueError(f'type kind {kind:#x} at {a:#x}')

    def instance(self, a, byref=False, attrs=0):
        """Il2CppGenericClass: the open type and its arguments."""
        first = self.l.ptr(a)
        if self.m.version >= 27 and self.l.inside(first):
            open_type = self.type_at(first)
        else:
            open_type = Type('def', self.full[first & 0xffffffff], first & 0xffffffff, value=bool(self.m.types[first & 0xffffffff].bits & 1))
        inst = self.l.ptr(a + self.w)
        return Type('inst', open_type.name, open_type.index, self.arguments(inst) if inst else (), byref=byref, value=open_type.value, attrs=attrs)

    def arguments(self, a):
        n = self.l.u32(a)
        return tuple(self.type_at(p) for p in self.l.ptrs(self.l.ptr(a + self.w), n))

    def type(self, index):
        return self.type_at(self.type_pointers[index]) if index >= 0 else None

    @functools.lru_cache(None)
    def offsets(self, i):
        """{field index: offset from the object's start} (of static fields: from the static block's start)."""
        t = self.m.types[i]
        p = self.l.ptr(self.p_offsets + self.w * i)
        if not p or not t.fieldCount:
            return {}
        raw = struct.unpack_from(f'<{t.fieldCount}i', self.l.bytes(p, 4 * t.fieldCount))
        head = 2 * self.w if t.bits & 1 else 0
        out = {}
        for k, o in enumerate(raw):
            static = self.type(self.m.fields[t.fieldStart + k].type).attrs & 0x10
            out[t.fieldStart + k] = o - head if head and not static else o       # structs are counted with an object header
        return out

    def size(self, i):
        """(instance size with header, native size, static size, thread static size)"""
        return struct.unpack_from('<IiII', self.l.bytes(self.l.ptr(self.p_sizes + self.w * i), 16))

    def takes(self, k):
        """The types of a method's arguments, without the object."""
        d = self.m.methods[k]
        return [self.type(self.m.params[d.parameterStart + j].type) for j in range(d.parameterCount)]

    # ---- methods -------------------------------------------------------------------------------
    def map_methods(self):
        m = self.m
        self.code_of, self.at_code = {}, collections.defaultdict(list)
        for image in m.images:
            table = self.pointers.get(m.string(image.name))
            if table is None:
                continue
            for t in range(image.typeStart, image.typeStart + image.typeCount):
                ty = m.types[t]
                for k in range(ty.methodStart, ty.methodStart + ty.methodCount):
                    row = (m.methods[k].token & 0xffffff) - 1
                    a = table[row] if 0 <= row < len(table) else 0
                    if a:
                        self.code_of[k] = a
                        self.at_code[a].append((k, None))
        self.specs = list(struct.iter_unpack('<3i', self.l.bytes(self.p_specs, 12 * self.n_specs))) if self.n_specs else []
        g = self.generic_pointers
        for spec, index, *_ in self.generic_rows:
            if 0 <= index < len(g) and g[index]:
                self.at_code[g[index]].append((self.specs[spec][0], spec))
        self.starts = sorted(self.at_code)

    def end_of(self, a):
        """Where the function at an address must have ended."""
        if self.l.unwind:
            if not hasattr(self, 'runs'):
                self.runs = sorted(self.l.unwind)
            k = bisect.bisect_right(self.runs, (a, 1 << 62)) - 1
            if k >= 0 and self.runs[k][0] <= a < self.runs[k][1]:
                return self.runs[k][1]
            after = self.runs[k + 1][0] if k + 1 < len(self.runs) else a + 0x4000
        elif self.l.frames and (row := self.l.frames.around(a)):
            return row[1]
        else:
            after = 1 << 62 if self.at_code.get(a) else a + 0x4000             # methods end where the next one starts; others say nothing
        k = bisect.bisect_right(self.starts, a)
        end = min(after, self.starts[k]) if k < len(self.starts) else min(after, a + 0x4000)
        for va, n, _, x in self.l.segments:
            if x and va <= a < va + n:
                return min(end, va + n)
        return end

    @functools.cached_property
    def insts(self):
        return self.l.ptrs(self.p_insts, self.n_insts)

    @functools.cached_property
    def contexts(self):
        """{image name: ({token: (first, count)}, table)} of what shared generic code looks up at run time."""
        l, w, out = self.l, self.w, {}
        for name, a in self.modules.items():
            try:
                n, ranges, m, table = (l.ptr(a + w * i) for i in (8, 9, 10, 11)) if self.m.version >= 24.5 else (0, 0, 0, 0)
                n, m = n & 0xffffffff, m & 0xffffffff
                rows = {t: (s, c) for t, s, c in struct.iter_unpack('<3I', l.bytes(ranges, 12 * n))} if n and l.inside(ranges) else {}
                if all(s + c <= m for s, c in rows.values()):
                    out[name] = rows, table
            except (KeyError, struct.error):
                pass
        return out

    def context(self, image, token, i, cls, own, put):
        """Entry i of the table of a generic class or method: (kind, value), as `usage` gives it."""
        rows, table = self.contexts.get(self.m.string(image.name), ({}, 0))
        first, count = rows.get(token, (0, 0))
        if not 0 <= i < count:
            return None
        l, new = self.l, self.m.version >= 27.2
        a = table + (2 * self.w if new else 8) * (first + i)
        kind, v = l.u32(a), l.u32(l.ptr(a + self.w)) if new else l.u32(a + 4)
        if kind in (1, 2, 4):
            t = put(self.type(v), cls, own)
            return 'type' if kind == 1 else 'class', t if kind != 4 or t.kind == 'array' else Type('array', of=t)
        if kind == 3 and v < len(self.specs):
            d, c, o = self.spec(v)
            return 'method', (d, (d, tuple(put(x, cls, own) for x in c), tuple(put(x, cls, own) for x in o)))
        if kind == 5 and new:                                              # what a type has in place of a method of an interface or a base class
            at = l.ptr(a + self.w)
            got = self.usage(l.u32(at + 4))
            if got and got[0] == 'method':
                d, spec = got[1]
                d, c, o = self.spec(spec) if spec is not None else (d, (), ())
                return 'constrained', (put(self.type(l.u32(at)), cls, own), d, tuple(put(x, cls, own) for x in c), tuple(put(x, cls, own) for x in o))
        return None

    def unbound(self, c):
        """The type parameters of a generic class or method, as its own arguments."""
        if c < 0:
            return ()
        c = self.m.containers[c]
        return tuple(Type('var', self.m.string(self.m.generics[j].name), j) for j in range(c.start, c.start + c.count))

    @functools.cached_property
    def shared(self):
        """{generic method: [(where code for it is, class arguments, method arguments)]}, the most telling first.

        Code for all reference types names what it works with by its type parameters; so does the one for all enums of a size.
        Other code was made for one set of types: the stranger these are, the less they can be mistaken for something the source says."""
        out, top = collections.defaultdict(list), prim('object')

        def rank(t):
            if t == top:
                return 0
            if t.name.startswith('System.') and t.name.endswith('Enum') and t.name != 'System.Enum':
                return 1
            if t.kind in ('prim', 'array'):
                return 5
            return (4 if t.name.startswith('System.') else 2 if t.value else 3) + (t.kind != 'def')
        for a, rows in self.at_code.items():
            for k, spec in rows:
                if spec is not None:
                    _, cls, own = self.spec(spec)
                    if not any('FullyShared' in t.name for t in (*cls, *own)):
                        out[k].append((sum(map(rank, (*cls, *own))), a, cls, own))
        return {k: [r[1:] for r in sorted(rows, key=lambda r: r[:2])] for k, rows in out.items()}

    def spec(self, k):
        """(method, class arguments, method arguments) of a generic instance."""
        if isinstance(k, tuple):
            return k
        d, c, x = self.specs[k]
        return d, self.arguments(self.insts[c]) if c >= 0 else (), self.arguments(self.insts[x]) if x >= 0 else ()

    def usage(self, encoded):
        """What an encoded metadata reference stands for: (kind, value)."""
        kind, i = md.USAGE.get(encoded >> 29), (encoded & 0x1fffffff) >> 1 if self.m.version >= 27 else encoded & 0x1fffffff
        try:
            if kind in ('class', 'type'):
                return kind, self.type(i)
            if encoded >> 29 == 3:
                return ('method', (i, None)) if i < len(self.m.methods) else None
            if encoded >> 29 == 6:
                return ('method', (self.specs[i][0], i)) if i < len(self.specs) else None
            if kind in ('field', 'rva'):
                t, f = self.m.field_refs[i]
                t = self.type(t)
                return kind, (t, self.m.types[t.index].fieldStart + f)          # counted within its class
            if kind == 'string':
                return ('string', self.m.literal(i)) if i < self.m.literals else None
        except (IndexError, KeyError, struct.error):
            pass
        return None

    @functools.cached_property
    def usages(self):
        """{address: encoded reference} of the slots that code reads its types, methods and strings from."""
        if self.m.version >= 27:
            limit = {1: self.n_types, 2: self.n_types, 3: len(self.m.methods), 4: len(self.m.field_refs), 5: self.m.literals, 6: self.n_specs, 7: len(self.m.field_refs)}
            fixed = self.l.fixed
            return {a: v for a, v in self.words if v & 1 and v < 1 << 32 and v >> 29 and (v & 0x1fffffff) >> 1 < limit[v >> 29] and a not in fixed}
        pairs = [struct.unpack_from('<II', self.m.data, self.m.at['metadataUsagePairs'][0] + 8 * k) for k in range(self.m.at['metadataUsagePairs'][1] // 8)]
        table = self.val.get(self.meta + 15 * self.w)
        slots = self.l.ptrs(table, self.val[self.meta + 14 * self.w]) if table else []
        return {slots[d]: e for d, e in pairs if d < len(slots)}

    # ---- what the assemblies need ----------------------------------------------------------------
    @functools.lru_cache(None)
    def assembly(self, i):
        """Name, version, culture and key token of an assembly."""
        m = self.m
        off, size = m.at['assemblies']
        # image, token, references (2), name, culture, [hash value,] public key, hash kind and length, flags, version (4), key token
        n = next(n for n in (64, 68, 60, 72) if size % n == 0 and all(self.assembly_row(n, k) is not None for k in range(size // n)))
        row = off + n * i
        name, at = self.assembly_row(n, i)
        self.assemblies_at[i] = at
        culture = struct.unpack_from('<i', m.data, at + 4)[0]
        culture = m.string(culture) if 0 <= culture < m.at['string'][1] else ''
        major, minor, build, revision = struct.unpack_from('<4i', m.data, row + n - 24)
        token = bytes(m.data[row + n - 8:row + n])
        return {'name': name, 'version': (major & 0xffff, minor & 0xffff, build & 0xffff, revision & 0xffff), 'culture': '' if culture == 'neutral' else culture, 'token': token if any(token) else b''}

    def referenced(self, i):
        """The assemblies that assembly i names; one that has no types of its own only passes on to those it names."""
        if i not in self.assemblies_at:
            self.assembly(i)
        start, count = struct.unpack_from('<ii', self.m.data, self.assemblies_at[i] - 8)     # the two numbers before the name
        if not (0 <= start and 0 <= count and start + count <= len(self.m.references)):
            return None
        return set(self.m.references[start:start + count])

    def sees(self, i):
        """The assemblies whose types a source file of assembly i can name, or None when the metadata does not tell."""
        if i not in self.seen:
            types = collections.Counter()
            for image in self.m.images:
                types[image.assembly] += image.typeCount
            out, left = set(), [i]
            while left:
                got = self.referenced(left.pop())
                if got is None:
                    out = None
                    break
                left += [j for j in got - out if types[j] <= 1]
                out |= got
            self.seen[i] = out
        return self.seen[i]

    values = None                    # reads the attributes of builds that keep their values as code only

    def friends(self, image):
        """The names of the assemblies that an assembly lets at its internal names."""
        if image.i not in self.friendly:
            self.friendly[image.i] = set()                                 # while they are read
            rows = (self.values or self.attributes_of)(image).get(0x20000001, ())
            for k, v, *_ in rows:
                if v and self.full[self.m.methods[k].declaring].endswith('InternalsVisibleToAttribute'):
                    name = v[0][1] if isinstance(v[0], tuple) else v[0]
                    if isinstance(name, str):
                        self.friendly[image.i].add(name.split(',')[0].strip())
        return self.friendly[image.i]

    def assembly_row(self, n, k):
        """(name, position of the name) of assembly record k if records are n bytes long, else None."""
        m = self.m
        row = m.at['assemblies'][0] + n * k
        image = struct.unpack_from('<i', m.data, row)[0]
        if not 0 <= image < len(m.images):
            return None
        want = m.string(m.images[image].name).removesuffix('.dll')
        found = None
        for at in range(row + 8, row + 24, 4):                       # the last one: a count of zero before it may look like the first name
            v = struct.unpack_from('<i', m.data, at)[0]
            if 0 <= v < m.at['string'][1] and m.string(v) == want:
                found = want, at
        return found

    @functools.cached_property
    def owners(self):
        t = [(t.fieldStart, t.i) for t in self.m.types if t.fieldCount]
        return sorted(t)

    def field_owner(self, f):
        return self.owners[bisect.bisect_right(self.owners, (f, 1 << 40)) - 1][1]

    def enum_type(self, i):
        """The number type behind an enum, or None."""
        t = self.m.types[i]
        if not t.bits & 2:
            return None
        for f in range(t.fieldStart, t.fieldStart + t.fieldCount):
            ty = self.type(self.m.fields[f].type)
            if not ty.attrs & 0x10:
                return prim(ty.name)
        return None

    def assembly_name(self, t):
        """Type name as reflection writes it, with the assembly."""
        def name(t, qualified=True):
            if t.kind == 'prim':
                from assembly import FULL
                n, i = FULL[t.name], self.find.get(FULL[t.name])
            elif t.kind == 'array':
                inner, _, rest = name(t.of).partition(', ')
                return f"{inner}[{',' * (t.rank - 1)}]" + (', ' + rest if rest else '')
            else:
                n, i = t.name.replace('/', '+'), t.index
                if t.kind == 'inst':
                    n += '[' + ','.join(f'[{name(a)}]' for a in t.args) + ']'
            if i is None or i < 0:
                return n
            a = self.assembly(self.m.image_of[i].assembly)
            return f"{n}, {a['name']}"
        return name(t)

    @functools.cached_property
    def in_characters(self):
        """Older metadata can note the length of a constant string in characters, though it is stored as UTF-8 (Unity 2020.3 does). Which it is shows in where the next constant starts."""
        m, base, votes = self.m, self.m.at['defaultValueData'][0], [0, 0]
        rows = [v for t in (m.field_defaults, m.param_defaults) for v in t.values() if v.data >= 0]
        starts = {v.data for v in rows}
        for v in rows:
            if self.type(v.type).name == 'string':
                at = base + v.data + 4
                n = struct.unpack_from('<i', m.data, at - 4)[0]
                if n > 0:
                    ends = at + n - base, characters(m.data, at, n) - base
                    if ends[0] != ends[1]:
                        for i in 0, 1:
                            votes[i] += ends[i] in starts
        return votes[1] > votes[0]

    def default(self, v):
        """(element code, bytes) of a constant."""
        if v.data < 0:
            return 0x12, bytes(4)
        ty = self.type(v.type)
        if ty.kind == 'def':
            ty = self.enum_type(ty.index) or prim(ty.name)
        d, at = self.m.data, self.m.at['defaultValueData'][0] + v.data
        size = {'bool': (2, 1), 'char': (3, 2), 'sbyte': (4, 1), 'byte': (5, 1), 'short': (6, 2), 'ushort': (7, 2), 'int': (8, 4), 'uint': (9, 4), 'long': (10, 8), 'ulong': (11, 8), 'float': (12, 4), 'double': (13, 8)}
        if ty.name in ('int', 'uint') and self.m.version >= 29:
            from assembly import signed, unpack
            n = unpack(d, at)[0]
            return (8, struct.pack('<i', signed(n))) if ty.name == 'int' else (9, struct.pack('<I', n))
        if ty.name in size:
            code, n = size[ty.name]
            return code, bytes(d[at:at + n])
        if ty.name == 'string':
            if self.m.version >= 29:
                from assembly import signed, unpack
                n, at = unpack(d, at)
                n = signed(n)
            else:
                n, at = struct.unpack_from('<i', d, at)[0], at + 4
                if n > 0 and self.in_characters:
                    n = characters(d, at, n) - at
            return (0x12, bytes(4)) if n < 0 else (14, bytes(d[at:at + n]).decode('utf-8', 'surrogatepass').encode('utf-16-le', 'surrogatepass'))
        return 0, b''

    def attributes_of(self, image):
        if not hasattr(self, 'attribute_cache'):
            self.attribute_cache = {}
        if image.i not in self.attribute_cache:
            self.attribute_cache[image.i] = self.attributes(image)
        return self.attribute_cache[image.i]

    def attributes(self, image):
        """{token: [(constructor, values, named values)]}; values are None where the build does not keep them."""
        m, out = self.m, {}
        if 'attrdata' in m.has:
            base, _ = m.at['attributeDataRange']
            start = m.at['attributeData'][0]
            rows = [struct.unpack_from('<Ii', m.data, base + 8 * k) for k in range(image.attributeStart, image.attributeStart + image.attributeCount + 1) if 8 * k < m.at['attributeDataRange'][1]]
            for (token, a), (_, b) in zip(rows, rows[1:]):
                try:
                    out[token] = self.read_attributes(start + a)
                except (ValueError, IndexError, KeyError, struct.error, UnicodeDecodeError):
                    self.unread = getattr(self, 'unread', 0) + 1
            return out
        base, size = m.at['attributesInfo']                          # before 2021.2 only the attributes' types are listed
        types = struct.unpack_from(f"<{m.at['attributeTypes'][1] // 4}i", m.data, m.at['attributeTypes'][0])
        rows = range(image.attributeStart, image.attributeStart + image.attributeCount) if 'imageattrs' in m.has else range(0)
        for k in rows:
            token, first, count = struct.unpack_from('<Iii', m.data, base + 12 * k)
            found = []
            for x in types[first:first + count]:
                t = m.types[self.type(x).index]
                ctors = [c for c in range(t.methodStart, t.methodStart + t.methodCount) if m.string(m.methods[c].name) == '.ctor']
                if ctors:
                    found.append((min(ctors, key=lambda c: m.methods[c].parameterCount), None, None))
            out[token] = found
        return out

    def attribute_code(self, image):
        """{token: the function that makes its attributes}, in builds that keep them as code."""
        m, l, w = self.m, self.l, self.w
        if 'attributesInfo' not in m.at or 'imageattrs' not in m.has:
            return {}
        base, size = m.at['attributesInfo']
        total, first = size // 12, 0
        table = None
        module = self.modules.get(m.string(image.name))
        if m.version >= 27:                                               # each module has its own table
            table = l.ptr(module + 13 * w) if module else None
        elif self.code is not None:                                       # one for all, with its length in front
            first = image.attributeStart
            table = next((l.ptr(a) for a in range(self.code - 24 * w, self.code, w) if l.inside(a - w) and l.ptr(a - w) == total), None)
        if not table or not l.inside(table) or not image.attributeCount:
            return {}
        rows = l.ptrs(table, first + image.attributeCount)[first:]
        if not all(l.inside(a, True) for a in rows):
            return {}
        return {struct.unpack_from('<I', m.data, base + 12 * (image.attributeStart + k))[0]: a for k, a in enumerate(rows)}

    def read_attributes(self, at):
        from assembly import signed, unpack
        d, m = self.m.data, self.m
        n, at = unpack(d, at)
        ctors = struct.unpack_from(f'<{n}i', d, at)
        at += 4 * n

        def value(at):
            ty, at = kind(at)
            return raw(ty, at)

        def kind(at):
            c = d[at]
            at += 1
            if c == 0x55:                                            # an enum: its type follows
                i, at = unpack(d, at)
                return self.type(signed(i)), at
            if c == 0xff:
                return Type('def', 'System.Type', self.find.get('System.Type', -1)), at
            if c == SZARRAY:
                return Type('array', of=None), at
            return prim(ELEMENT[c]), at

        def raw(ty, at):
            if ty.kind == 'array':
                n, at = unpack(d, at)
                n = signed(n)
                if n < 0:
                    return (Type('array', of=prim('object')), None), at
                mixed = d[at]
                of, at = kind(at + 1)
                out = []
                for _ in range(n):
                    v, at = value(at) if mixed else raw(of, at)
                    out.append(v)
                return (Type('array', of=prim('object') if mixed else of), out), at
            if ty.name == 'System.Type':
                i, at = unpack(d, at)
                i = signed(i)
                return (ty, self.type(i) if i >= 0 else None), at
            if ty.name == 'string':
                n, at = unpack(d, at)
                n = signed(n)
                return ((ty, None), at) if n < 0 else ((ty, bytes(d[at:at + n]).decode('utf-8', 'surrogatepass')), at + n)
            base = self.enum_type(ty.index) if ty.kind == 'def' else ty
            if base.name == 'int':
                v, at = unpack(d, at)
                return (ty, signed(v)), at
            if base.name == 'uint':
                v, at = unpack(d, at)
                return (ty, v), at
            if base.name == 'object':
                return (ty, None), at
            code = {'bool': '?', 'char': 'H', 'sbyte': 'b', 'byte': 'B', 'short': 'h', 'ushort': 'H', 'long': 'q', 'ulong': 'Q', 'float': 'f', 'double': 'd'}[base.name]
            return (ty, struct.unpack_from('<' + code, d, at)[0]), at + struct.calcsize(code)
        out = []
        for c in ctors:
            (a, at), = (unpack(d, at),)
            f, at = unpack(d, at)
            q, at = unpack(d, at)
            fixed, named = [], []
            for _ in range(a):
                v, at = value(at)
                fixed.append(v)
            for k in range(f + q):
                v, at = value(at)
                i, at = unpack(d, at)
                i = signed(i)
                owner = m.methods[c].declaring
                if i < 0:
                    owner, at = unpack(d, at)
                    i = -(i + 1)
                t = m.types[owner]
                if k < f:
                    x = m.fields[t.fieldStart + i]
                    named.append((True, m.string(x.name), self.type(x.type).plain(), v))
                else:
                    x = m.properties[t.propertyStart + i]
                    g = m.methods[t.methodStart + (x.set if x.set >= 0 else x.get)]
                    named.append((False, m.string(x.name), self.type(m.params[g.parameterStart + g.parameterCount - 1].type) if x.set >= 0 else self.type(g.returns), v))
            out.append((c, fixed, named))
        return out
