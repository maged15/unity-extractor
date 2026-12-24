"""Read what an Il2Cpp build keeps of its managed code: global-metadata.dat and the registration tables in the native library.

The tables changed with almost every Unity version, often without a new version number. So the layout is not looked up by
version: every layout that existed is tried, and the one whose records are consistent is used (each record carries a
token of its own kind, and each table has to be a whole number of records long). A file that fits none is refused.
"""
import functools, itertools, mmap, re, struct
from pathlib import Path

MAGIC = 0xFAB11BAF
KINDS = ('void', 'end')
READS = '24 to 31'        # the metadata versions whose layouts are below
ELEMENT = {0x01: 'void', 0x02: 'bool', 0x03: 'char', 0x04: 'sbyte', 0x05: 'byte', 0x06: 'short', 0x07: 'ushort', 0x08: 'int', 0x09: 'uint', 0x0a: 'long', 0x0b: 'ulong',
           0x0c: 'float', 0x0d: 'double', 0x0e: 'string', 0x16: 'System.TypedReference', 0x18: 'System.IntPtr', 0x19: 'System.UIntPtr', 0x1c: 'object'}
PTR, BYREF, VALUETYPE, CLASS, VAR, ARRAY, GENERICINST, SZARRAY, MVAR = 0x0f, 0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x1d, 0x1e
USAGE = {1: 'class', 2: 'type', 3: 'method', 4: 'field', 5: 'string', 6: 'method', 7: 'rva'}

# header sections in file order; a condition names the layouts that have them
SECTIONS = (('stringLiteral', ''), ('stringLiteralData', ''), ('string', ''), ('events', ''), ('properties', ''), ('methods', ''), ('parameterDefaultValues', ''), ('fieldDefaultValues', ''),
            ('defaultValueData', ''), ('fieldMarshaledSizes', ''), ('parameters', ''), ('fields', ''), ('genericParameters', ''), ('genericParameterConstraints', ''), ('genericContainers', ''),
            ('nestedTypes', ''), ('interfaces', ''), ('vtableMethods', ''), ('interfaceOffsets', ''), ('typeDefinitions', ''), ('rgctxEntries', 'rgctx'), ('images', ''), ('assemblies', ''),
            ('metadataUsageLists', 'usages'), ('metadataUsagePairs', 'usages'), ('fieldRefs', ''), ('referencedAssemblies', ''), ('attributesInfo', 'attrtypes'), ('attributeTypes', 'attrtypes'),
            ('attributeData', 'attrdata'), ('attributeDataRange', 'attrdata'), ('unresolvedParameterTypes', ''), ('unresolvedParameterRanges', ''), ('windowsRuntimeTypeNames', ''),
            ('windowsRuntimeStrings', 'wrstrings'), ('exportedTypeDefinitions', ''))
# name, struct code, layout condition
TYPE = (('name', 'i', ''), ('namespace', 'i', ''), ('attributes', 'i', 'attrindex'), ('byval', 'i', ''), ('byref', 'i', 'byref'), ('declaring', 'i', ''), ('parent', 'i', ''), ('element', 'i', ''), ('rgctxStart', 'i', 'rgctx'),
        ('rgctxCount', 'i', 'rgctx'), ('container', 'i', ''), ('flags', 'I', ''), ('fieldStart', 'i', ''), ('methodStart', 'i', ''), ('eventStart', 'i', ''), ('propertyStart', 'i', ''), ('nestedStart', 'i', ''),
        ('interfacesStart', 'i', ''), ('vtableStart', 'i', ''), ('offsetsStart', 'i', ''), ('methodCount', 'H', ''), ('propertyCount', 'H', ''), ('fieldCount', 'H', ''), ('eventCount', 'H', ''),
        ('nestedCount', 'H', ''), ('vtableCount', 'H', ''), ('interfacesCount', 'H', ''), ('offsetsCount', 'H', ''), ('bits', 'I', ''), ('token', 'I', ''))
METHOD = (('name', 'i', ''), ('declaring', 'i', ''), ('returns', 'i', ''), ('returnToken', 'I', 'returntoken'), ('parameterStart', 'i', ''), ('attributes', 'i', 'attrindex'), ('container', 'i', ''), ('index', 'i', 'rgctx'), ('invoker', 'i', 'rgctx'),
          ('wrapper', 'i', 'rgctx'), ('rgctxStart', 'i', 'rgctx'), ('rgctxCount', 'i', 'rgctx'), ('token', 'I', ''), ('flags', 'H', ''), ('iflags', 'H', ''), ('slot', 'H', ''), ('parameterCount', 'H', ''))
PARAMETER = (('name', 'i', ''), ('token', 'I', ''), ('attributes', 'i', 'attrindex'), ('type', 'i', ''))
FIELD = (('name', 'i', ''), ('type', 'i', ''), ('attributes', 'i', 'attrindex'), ('token', 'I', ''))
PROPERTY = (('name', 'i', ''), ('get', 'i', ''), ('set', 'i', ''), ('flags', 'I', ''), ('attributes', 'i', 'attrindex'), ('token', 'I', ''))
EVENT = (('name', 'i', ''), ('type', 'i', ''), ('add', 'i', ''), ('remove', 'i', ''), ('raised', 'i', ''), ('attributes', 'i', 'attrindex'), ('token', 'I', ''))
IMAGE = (('name', 'i', ''), ('assembly', 'i', ''), ('typeStart', 'i', ''), ('typeCount', 'I', ''), ('exportedStart', 'i', ''), ('exportedCount', 'I', ''), ('entry', 'i', ''), ('token', 'I', ''),
         ('attributeStart', 'i', 'imageattrs'), ('attributeCount', 'I', 'imageattrs'))
CONTAINER = (('owner', 'i', ''), ('count', 'i', ''), ('isMethod', 'i', ''), ('start', 'i', ''))
GENERIC = (('container', 'i', ''), ('name', 'i', ''), ('constraintStart', 'h', ''), ('constraintCount', 'h', ''), ('number', 'H', ''), ('flags', 'H', ''))
DEFAULT = (('owner', 'i', ''), ('type', 'i', ''), ('data', 'i', ''))
# every combination Unity shipped, newest first
LAYOUTS = ({'attrdata', 'wrstrings', 'imageattrs', 'returntoken'}, {'attrdata', 'wrstrings', 'imageattrs'}, {'attrtypes', 'wrstrings', 'imageattrs'}, {'attrtypes', 'wrstrings', 'imageattrs', 'byref'},
           {'attrtypes', 'usages', 'imageattrs', 'byref'}, {'attrtypes', 'usages', 'imageattrs', 'byref', 'attrindex'}, {'attrtypes', 'usages', 'imageattrs', 'byref', 'rgctx'},
           {'attrtypes', 'usages', 'imageattrs', 'byref', 'rgctx', 'attrindex'}, {'attrtypes', 'usages', 'byref', 'rgctx', 'attrindex'})


class Row:
    """One record; attributes by the names above."""
    __slots__ = ('_', 'i')

    def __init__(self, values, names, i):
        self._, self.i = dict(zip(names, values)), i

    def __getattr__(self, name):
        try:
            return self._[name]
        except KeyError:
            raise AttributeError(name) from None


class Metadata:
    def __init__(self, data):
        self.data = data
        magic, self.version = struct.unpack_from('<Ii', data)
        if magic != MAGIC:
            raise ValueError('global-metadata.dat is encrypted or damaged: its first bytes are not those of Unity\'s format')
        self.tried = []
        for has in LAYOUTS:
            why = self.fits(has)
            if why is None:
                break
            self.tried.append((sorted(has), why))
        else:
            raise ValueError(f'metadata version {self.version} has a layout this tool does not know ({self.tried[0][1]})')
        self.types = self.table('typeDefinitions', TYPE)
        self.methods, self.params, self.fields = self.table('methods', METHOD), self.table('parameters', PARAMETER), self.table('fields', FIELD)
        self.properties, self.events, self.images = self.table('properties', PROPERTY), self.table('events', EVENT), self.table('images', IMAGE)
        self.containers, self.generics = self.table('genericContainers', CONTAINER), self.table('genericParameters', GENERIC)
        ints = lambda n: struct.unpack_from(f'<{self.at[n][1] // 4}i', data, self.at[n][0])
        self.constraints, self.nested, self.interfaces, self.vtable = ints('genericParameterConstraints'), ints('nestedTypes'), ints('interfaces'), ints('vtableMethods')
        self.interface_offsets = [struct.unpack_from('<ii', data, self.at['interfaceOffsets'][0] + 8 * k) for k in range(self.at['interfaceOffsets'][1] // 8)]
        self.field_defaults = {r.owner: r for r in self.table('fieldDefaultValues', DEFAULT)}
        self.param_defaults = {r.owner: r for r in self.table('parameterDefaultValues', DEFAULT)}
        self.references = ints('referencedAssemblies')
        rows = ints('fieldMarshaledSizes')
        self.marshaled = {rows[k]: rows[k + 2] for k in range(0, len(rows) - 2, 3)}                # {field: its size on the other side of the border to native code}
        self.field_refs = [struct.unpack_from('<ii', data, self.at['fieldRefs'][0] + 8 * k) for k in range(self.at['fieldRefs'][1] // 8)]
        self.image_of = {}
        for m in self.images:
            for t in range(m.typeStart, m.typeStart + m.typeCount):
                self.image_of[t] = m

    def sections(self, has):
        at, out = 8, {}
        for name, need in SECTIONS:
            if not need or need in has:
                out[name] = struct.unpack_from('<ii', self.data, at)
                at += 8
        return out, at

    def fits(self, has):
        """None, or why this layout cannot be right."""
        self.has = has
        if ('attrdata' in has) != (self.version >= 29):                     # both ways of keeping attributes can fit the same sizes
            return 'attributes are kept another way in this version'
        self.at, end = self.sections(has)
        if min((o for o, n in self.at.values() if n), default=0) != end and self.at['stringLiteral'][0] != end:
            return f'the header is not {end} bytes long'
        if any(o < 0 or n < 0 or o + n > len(self.data) for o, n in self.at.values()):
            return 'a table lies outside the file'
        for name, spec, kind in (('typeDefinitions', TYPE, 0x02), ('methods', METHOD, 0x06), ('parameters', PARAMETER, 0x08), ('fields', FIELD, 0x04), ('properties', PROPERTY, 0x17), ('events', EVENT, 0x14), ('images', IMAGE, 0x00)):
            size = struct.calcsize(self.code(spec)[0])
            if self.at[name][1] % size:
                return f'{name} is not a whole number of records'
            rows = self.table(name, spec, 400)
            if any(r.token >> 24 != kind for r in rows if name != 'images'):
                return f'{name}: wrong tokens'
            if name == 'images' and [r.typeStart for r in rows[1:]] != [r.typeStart + r.typeCount for r in rows[:-1]] and len(rows) < 400:
                return 'images: their types do not follow each other'
        return None

    @functools.lru_cache(None)
    def code_of(self, spec, has):
        rows = [r for r in spec if not r[2] or r[2] in has]
        return '<' + ''.join(r[1] for r in rows), [r[0] for r in rows]

    def code(self, spec):
        return self.code_of(spec, frozenset(self.has))

    def table(self, name, spec, limit=None):
        off, size = self.at[name]
        code, names = self.code(spec)
        n = struct.calcsize(code)
        count = size // n
        if limit and count > limit:
            return [Row(struct.unpack_from(code, self.data, off + n * k), names, k) for k in (*range(limit // 2), *range(count - limit // 2, count))]
        return [Row(v, names, k) for k, v in enumerate(struct.iter_unpack(code, self.data[off:off + count * n]))]

    def string(self, i):
        s = self.at['string'][0] + i
        return bytes(self.data[s:self.data.find(b'\0', s)]).decode('utf-8', 'surrogateescape')

    def literal(self, i):
        n, at = struct.unpack_from('<Ii', self.data, self.at['stringLiteral'][0] + 8 * i)
        s = self.at['stringLiteralData'][0] + at
        return bytes(self.data[s:s + n]).decode('utf-8', 'surrogatepass')

    @property
    def literals(self):
        return self.at['stringLiteral'][1] // 8


# ---- the native library --------------------------------------------------------------------------
class Library:
    """A PE, ELF or Mach-O file as it is once loaded: `read(address)` with relocations applied."""

    def __init__(self, path):
        self.path = Path(path)
        with open(path, 'rb') as f:
            self.raw = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        self.imports, self.handlers, self.pieces = {}, {}, {}
        self.segments, self.fixed, self.symbols, self.base, self.writes = [], {}, {}, 0, []          # (address, size, file offset, executable)
        head = self.raw[:4]
        if head[:2] == b'MZ':
            self.pe()
        elif head == b'\x7fELF':
            self.elf()
        elif head in (b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe'):
            self.macho()
        else:
            raise ValueError(f'{self.path.name} is not a Windows, Linux, Android or Apple library')
        self.segments.sort()
        self.word, self.code = (8, '<Q') if self.wide else (4, '<I')

    def pe(self):
        r = self.raw
        at = struct.unpack_from('<I', r, 60)[0]
        machine, count = struct.unpack_from('<HH', r, at + 4)
        opt = struct.unpack_from('<H', r, at + 20)[0]
        self.wide = struct.unpack_from('<H', r, at + 24)[0] == 0x20b
        self.arch = {0x8664: 'x64', 0x14c: 'x86', 0xaa64: 'arm64', 0x1c4: 'arm'}.get(machine, hex(machine))
        self.base = struct.unpack_from('<Q' if self.wide else '<I', r, at + (48 if self.wide else 52))[0]
        self.windows = True
        for k in range(count):
            s = at + 24 + opt + 40 * k
            vsize, va, rsize, raw = struct.unpack_from('<4I', r, s + 8)
            flags = struct.unpack_from('<I', r, s + 36)[0]
            self.segments.append((self.base + va, min(vsize or rsize, rsize), raw, bool(flags & 0x20000000)))
            if flags & 0x80000000:
                self.writes.append((self.base + va, vsize))
        dirs = at + 24 + (112 if self.wide else 96)
        exp = struct.unpack_from('<I', r, dirs)[0]
        if exp:
            e = self.offset(self.base + exp)
            names, funcs, tab, ords = struct.unpack_from('<I', r, e + 24)[0], *struct.unpack_from('<3I', r, e + 28)
            for k in range(names):
                nm = self.offset(self.base + struct.unpack_from('<I', r, self.offset(self.base + tab) + 4 * k)[0])
                o = struct.unpack_from('<H', r, self.offset(self.base + ords) + 2 * k)[0]
                self.symbols[r[nm:r.find(b'\0', nm)].decode('latin1')] = self.base + struct.unpack_from('<I', r, self.offset(self.base + funcs) + 4 * o)[0]
        self.imported(dirs)
        self.unwind = []
        if self.wide:                                         # .pdata lists where every function starts and ends
            va, n = struct.unpack_from('<II', r, dirs + 8 * 3)
            if va and self.arch == 'x64':
                o = self.offset(self.base + va)
                self.functions([row for row in struct.iter_unpack('<3I', r[o:o + n - n % 12]) if row[0]])

    def imported(self, dirs):
        """{address of the pointer: name} of functions of other libraries."""
        r, w = self.raw, 8 if self.wide else 4
        at = struct.unpack_from('<I', r, dirs + 8)[0]
        while at:
            names, _, _, lib, slots = struct.unpack_from('<5I', r, self.offset(self.base + at))
            if not lib:
                break
            for k in range(1 << 16):
                v = struct.unpack_from('<Q' if self.wide else '<I', r, self.offset(self.base + (names or slots)) + w * k)[0]
                if not v:
                    break
                if not v >> 8 * w - 1:
                    self.imports[self.base + slots + w * k] = self.text(self.base + v + 2)
            at += 20

    def functions(self, rows):
        """Compilers list one function in several pieces when parts of it save more registers; pieces name the one they belong to."""
        r, root = self.raw, {}
        for a, b, u in rows:
            seen = 0
            while seen < 32:
                o = self.offset(self.base + (u & ~3))
                flags, codes = r[o] >> 3, r[o + 2]
                after = o + 4 + 2 * (codes + codes % 2)
                if not flags & 4:
                    break
                a, _, u = struct.unpack_from('<3I', r, after)
                seen += 1
            root.setdefault(self.base + a, []).append((self.base + b, flags, after))
        rows = [(self.base + a, self.base + b) for a, b, _ in rows]
        starts = {a: b for a, b in rows}
        owner = {}
        for first, ends in root.items():
            for b, flags, after in ends:
                owner[b] = first
                if flags & 3 and first not in self.handlers:                # what runs when an exception passes through: a handler and its table
                    self.handlers[first] = (self.base + struct.unpack_from('<I', r, after)[0], self.base + struct.unpack_from('<I', r, after + 4)[0])
        self.pieces, run = {}, None
        for a, b in sorted(rows):
            first = owner.get(b, a)
            mine = self.pieces.setdefault(first, [])
            if mine and mine[-1][1] == a:
                mine[-1] = (mine[-1][0], b)
            else:
                mine.append((a, b))
        self.unwind = [piece for mine in self.pieces.values() for piece in mine]

    def elf(self):
        r = self.raw
        self.wide, self.windows = r[4] == 2, False
        machine = struct.unpack_from('<H', r, 18)[0]
        self.arch = {62: 'x64', 3: 'x86', 183: 'arm64', 40: 'arm'}.get(machine, str(machine))
        phoff = struct.unpack_from('<Q', r, 32)[0] if self.wide else struct.unpack_from('<I', r, 28)[0]
        size, count = struct.unpack_from('<HH', r, 54 if self.wide else 42)
        dynamic = None
        for k in range(count):
            p = phoff + size * k
            if self.wide:
                kind, flags, off, va, _, fs, ms, _ = struct.unpack_from('<IIQQQQQQ', r, p)
            else:
                kind, off, va, _, fs, ms, flags, _ = struct.unpack_from('<8I', r, p)
            if kind == 1:
                self.segments.append((va, fs, off, bool(flags & 1)))
                if flags & 2:
                    self.writes.append((va, ms))
            elif kind == 2:
                dynamic = (off, fs)
            elif kind == 0x6474e550:                                        # an index of all functions, for exceptions to find their way
                self.frames_at = va
        self.unwind = []
        if not dynamic:
            return
        d = dict(struct.iter_unpack('<QQ' if self.wide else '<II', r[dynamic[0]:dynamic[0] + dynamic[1] - dynamic[1] % (16 if self.wide else 8)]))
        syms, names = [], []
        if 6 in d:
            s, strs, step = self.offset(d[6]), self.offset(d[5]), 24 if self.wide else 16
            end = strs if strs > s else s
            for k in range((end - s) // step):
                if self.wide:
                    nm, _, _, _, val, _ = struct.unpack_from('<IBBHQQ', r, s + step * k)
                else:
                    nm, val = struct.unpack_from('<II', r, s + step * k)
                name = r[strs + nm:r.find(b'\0', strs + nm)].decode('latin1')
                syms.append(val)
                names.append(name)
                if val and name:
                    self.symbols[name] = val
        rel = {62: 8, 183: 1027, 3: 8, 40: 23}.get(machine)
        glob = {62: (1, 6), 183: (257, 1025), 3: (1, 6), 40: (2, 21)}.get(machine, ())
        plt = ((23, 2, '<QQq' if self.wide else '<IIi') if d.get(20) == 7 else (23, 2, '<QQ' if self.wide else '<II'),)
        slot = {62: 7, 183: 1026, 3: 7, 40: 22}.get(machine)
        for tag, size_tag, code in ((7, 8, '<QQq' if self.wide else '<IIi'), (17, 18, '<QQ' if self.wide else '<II'), *plt):
            if tag in d:
                o = self.offset(d[tag])
                step = struct.calcsize(code)
                for row in struct.iter_unpack(code, r[o:o + d[size_tag] - d[size_tag] % step]):
                    where, info = row[0], row[1]
                    kind, sym = (info & 0xffffffff, info >> 32) if self.wide else (info & 0xff, info >> 8)
                    if sym < len(syms) and sym and not syms[sym]:
                        self.imports[where] = names[sym]
                    elif kind == slot and sym < len(syms):
                        self.fixed[where] = syms[sym]
                    elif kind == rel:
                        self.fixed[where] = row[2] if len(row) > 2 else self.stored(where)
                    elif kind in glob and sym < len(syms) and syms[sym]:
                        self.fixed[where] = syms[sym] + (row[2] if len(row) > 2 else 0)
        for tag, size_tag in ((36, 35), (0x6fffe000, 0x6fffe001)):          # RELR: runs of relative relocations as bitmaps
            if tag in d and size_tag in d:
                w = 8 if self.wide else 4
                o, where = self.offset(d[tag]), 0
                for (e,) in struct.iter_unpack('<Q' if self.wide else '<I', r[o:o + d[size_tag]]):
                    if not e & 1:
                        self.fixed[e] = self.stored(e)
                        where = e + w
                    else:
                        for b in range(1, 8 * w):
                            if e >> b & 1:
                                self.fixed[where + (b - 1) * w] = self.stored(where + (b - 1) * w)
                        where += (8 * w - 1) * w
        self.packed_relocations(d, rel, syms, glob)

    def packed_relocations(self, d, rel, syms, glob):
        """Android's APS2 relocation format."""
        for tag, size_tag in ((0x60000011, 0x60000012), (0x6000000f, 0x60000010)):
            if tag not in d:
                continue
            o = self.offset(d[tag])
            b = self.raw[o:o + d[size_tag]]
            if b[:4] != b'APS2':
                continue
            at = 4

            def num():
                nonlocal at
                v = s = 0
                while True:
                    c = b[at]
                    at += 1
                    v |= (c & 127) << s
                    s += 7
                    if c < 128:
                        return v - (1 << s) if c & 64 else v
            total, where, add, done = num(), num(), 0, 0
            while done < total:
                n, fl = num(), num()
                step = num() if fl & 2 else None
                info = num() if fl & 1 else None
                if fl & 8 and fl & 4:
                    add += num()
                elif not fl & 8:
                    add = 0
                for _ in range(n):
                    where += step if step is not None else num()
                    i = info if info is not None else num()
                    if fl & 8 and not fl & 4:
                        add += num()
                    kind, sym = (i & 0xffffffff, i >> 32) if self.wide else (i & 0xff, i >> 8)
                    if kind == rel:
                        self.fixed[where] = add if fl & 8 else self.stored(where)
                    elif kind in glob and sym < len(syms) and syms[sym]:
                        self.fixed[where] = syms[sym] + add
                done += n

    def macho(self):
        r, start = self.raw, 0
        if r[:4] == b'\xca\xfe\xba\xbe':                       # several processors in one file: ARM64 first, else x64
            n = struct.unpack_from('>I', r, 4)[0]
            arches = [struct.unpack_from('>iiIII', r, 8 + 20 * k) for k in range(n)]
            start = next((a[2] for want in (0x0100000c, 0x01000007) for a in arches if a[0] & 0xffffffff == want), arches[0][2])
        self.wide, self.windows, self.unwind = True, False, []
        cpu = struct.unpack_from('<i', r, start + 4)[0]
        self.arch = {0x0100000c: 'arm64', 0x01000007: 'x64'}.get(cpu, hex(cpu))
        at, chained = start + 32, None
        for _ in range(struct.unpack_from('<I', r, start + 16)[0]):
            cmd, size = struct.unpack_from('<II', r, at)
            if cmd == 0x19:
                va, vs, off, fs, _, prot = struct.unpack_from('<4Qii', r, at + 24)
                if fs:
                    self.segments.append((va, fs, start + off, bool(prot & 4)))
                if prot & 2:
                    self.writes.append((va, vs))
                if off == 0 and fs:
                    self.base = va
            elif cmd == 0x80000034:
                chained = struct.unpack_from('<I', r, at + 8)[0] + start
            elif cmd == 2:
                so, n, st, _ = struct.unpack_from('<4I', r, at + 8)
                for k in range(n):
                    nm, kind, _, _, val = struct.unpack_from('<IBBHQ', r, start + so + 16 * k)
                    if val and not kind & 0xe0:
                        s = start + st + nm
                        self.symbols[r[s:r.find(b'\0', s)].decode('latin1').lstrip('_')] = val
            at += size
        if chained:
            starts = chained + struct.unpack_from('<I', r, chained + 4)[0]
            for k in range(struct.unpack_from('<I', r, starts)[0]):
                o = struct.unpack_from('<I', r, starts + 4 + 4 * k)[0]
                if not o:
                    continue
                s = starts + o
                page, fmt, seg = struct.unpack_from('<HHQ', r, s + 4)
                stride = {1: 8, 9: 8, 12: 8, 2: 4, 6: 4}.get(fmt, 4)
                for j in range(struct.unpack_from('<H', r, s + 20)[0]):
                    first = struct.unpack_from('<H', r, s + 22 + 2 * j)[0]
                    a = self.base + seg + page * j + first
                    while first != 0xffff:
                        v = self.stored(a)
                        if fmt in (1, 9, 12):
                            bind, nxt = v >> 62 & 1, v >> 51 & 0x7ff
                            to = (v & 0xffffffff) + (self.base if v >> 63 or fmt in (9, 12) else 0) if v >> 63 else (v & 0x7ffffffffff) + (self.base if fmt in (9, 12) else 0)
                        else:
                            bind, nxt, to = v >> 63, v >> 51 & 0xfff, (v & 0xfffffffff) + (self.base if fmt == 6 else 0)
                        self.fixed[a] = 0 if bind else to
                        if not nxt:
                            break
                        a += nxt * stride

    def offset(self, address):
        for va, n, off, _ in self.segments:
            if va <= address < va + n:
                return off + address - va
        raise KeyError(hex(address))

    def writable(self, address):
        return any(a <= address < a + n for a, n in self.writes)

    @functools.cached_property
    def frames(self):
        """Where functions start and end and what they do about exceptions, in ELF libraries."""
        from guards import Frames
        at = getattr(self, 'frames_at', None)
        try:
            return Frames(self, at) if at else None
        except (KeyError, struct.error):
            return None

    def inside(self, address, executable=None):
        return any(va <= address < va + n and (executable is None or x == executable) for va, n, _, x in self.segments)

    def empty(self, a):
        """True where memory starts out as zeros and the file therefore holds nothing."""
        return self.writable(a) and not self.inside(a)

    def stored(self, a):
        try:
            return struct.unpack_from('<Q' if self.wide else '<I', self.raw, self.offset(a))[0]
        except KeyError:
            if self.empty(a):
                return 0
            raise

    def ptr(self, a):
        v = self.fixed.get(a)
        return self.stored(a) if v is None else v

    def ptrs(self, a, n):
        if not self.fixed and not self.empty(a):
            return list(struct.unpack_from(f'<{n}{self.code[1]}', self.raw, self.offset(a)))
        return [self.ptr(a + self.word * k) for k in range(n)]

    def bytes(self, a, n):
        if self.empty(a):
            return bytes(n)
        o = self.offset(a)
        return self.raw[o:o + n]

    def u32(self, a):
        return struct.unpack('<I', self.bytes(a, 4))[0]

    def text(self, a):
        o = self.offset(a)
        return self.raw[o:self.raw.find(b'\0', o)].decode('utf-8', 'replace')

    def data_words(self):
        """(address, value) of every pointer-sized value outside code, in order of address."""
        for va, n, off, x in self.segments:
            if x and not self.windows and len(self.segments) > 2:
                continue
            w = self.word
            skip = -va % w
            vals = struct.unpack_from(f'<{(n - skip) // w}{self.code[1]}', self.raw, off + skip)
            if self.fixed:
                fx = self.fixed
                for k, v in enumerate(vals):
                    a = va + skip + w * k
                    yield a, fx.get(a, v)
            else:
                yield from zip(range(va + skip, va + n, w), vals)
