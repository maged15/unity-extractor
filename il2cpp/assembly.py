"""Write .NET assemblies (ECMA-335) for the program found in an Il2Cpp build.

Every type, field, method, property, event, attribute and constant comes back under its own name; method code is handed
in as IL by `bodies`. The result opens in any .NET decompiler and is used exactly like the DLLs of a Mono build.
"""
import collections, struct

from interfaces import MEMBERS, PARENTS
from program import Type, prim

CODE = {'void': 1, 'bool': 2, 'char': 3, 'sbyte': 4, 'byte': 5, 'short': 6, 'ushort': 7, 'int': 8, 'uint': 9, 'long': 10, 'ulong': 11, 'float': 12, 'double': 13, 'string': 14,
        'System.TypedReference': 0x16, 'System.IntPtr': 0x18, 'System.UIntPtr': 0x19, 'object': 0x1c}
PRIMITIVE = {'System.Void': 'void', 'System.Boolean': 'bool', 'System.Char': 'char', 'System.SByte': 'sbyte', 'System.Byte': 'byte', 'System.Int16': 'short', 'System.UInt16': 'ushort', 'System.Int32': 'int',
             'System.UInt32': 'uint', 'System.Int64': 'long', 'System.UInt64': 'ulong', 'System.Single': 'float', 'System.Double': 'double', 'System.String': 'string', 'System.Object': 'object',
             'System.IntPtr': 'System.IntPtr', 'System.UIntPtr': 'System.UIntPtr', 'System.TypedReference': 'System.TypedReference'}
FULL = {v: k for k, v in PRIMITIVE.items()}
TABLES = {'Module': 0, 'TypeRef': 1, 'TypeDef': 2, 'Field': 4, 'MethodDef': 6, 'Param': 8, 'InterfaceImpl': 9, 'MemberRef': 10, 'Constant': 11, 'CustomAttribute': 12, 'FieldMarshal': 13, 'ClassLayout': 15, 'FieldLayout': 16,
          'StandAloneSig': 17, 'EventMap': 18, 'Event': 20, 'PropertyMap': 21, 'Property': 23, 'MethodSemantics': 24, 'MethodImpl': 25, 'ModuleRef': 26, 'TypeSpec': 27, 'ImplMap': 28, 'FieldRVA': 29, 'Assembly': 32, 'AssemblyRef': 35,
          'NestedClass': 41, 'GenericParam': 42, 'MethodSpec': 43, 'GenericParamConstraint': 44}
CODED = {'HasFieldMarshal': (1, ('Field', 'Param')), 'MemberForwarded': (1, ('Field', 'MethodDef')), 'TypeDefOrRef': (2, ('TypeDef', 'TypeRef', 'TypeSpec')), 'HasConstant': (2, ('Field', 'Param', 'Property')),
         'HasCustomAttribute': (5, ('MethodDef', 'Field', 'TypeRef', 'TypeDef', 'Param', 'InterfaceImpl', 'MemberRef', 'Module', None, 'Property', 'Event', 'StandAloneSig', None, 'TypeSpec', 'Assembly', 'AssemblyRef', None, None, None, 'GenericParam')),
         'MemberRefParent': (3, ('TypeDef', 'TypeRef', None, 'MethodDef', 'TypeSpec')), 'HasSemantics': (1, ('Event', 'Property')), 'MethodDefOrRef': (1, ('MethodDef', 'MemberRef')),
         'CustomAttributeType': (3, (None, None, 'MethodDef', 'MemberRef')), 'ResolutionScope': (2, ('Module', 'ModuleRef', 'AssemblyRef', 'TypeRef')), 'TypeOrMethodDef': (1, ('TypeDef', 'MethodDef'))}
SHAPE = {'FieldMarshal': ('HasFieldMarshal', 'b'), 'ModuleRef': ('s',), 'ImplMap': ('H', 'MemberForwarded', 's', '>ModuleRef'), 'Module': ('H', 's', 'g', 'g', 'g'), 'TypeRef': ('ResolutionScope', 's', 's'), 'TypeDef': ('I', 's', 's', 'TypeDefOrRef', '>Field', '>MethodDef'), 'Field': ('H', 's', 'b'),
         'MethodDef': ('I', 'H', 'H', 's', 'b', '>Param'), 'Param': ('H', 'H', 's'), 'InterfaceImpl': ('>TypeDef', 'TypeDefOrRef'), 'MemberRef': ('MemberRefParent', 's', 'b'), 'Constant': ('H', 'HasConstant', 'b'),
         'CustomAttribute': ('HasCustomAttribute', 'CustomAttributeType', 'b'), 'ClassLayout': ('H', 'I', '>TypeDef'), 'FieldLayout': ('I', '>Field'), 'StandAloneSig': ('b',), 'EventMap': ('>TypeDef', '>Event'),
         'Event': ('H', 's', 'TypeDefOrRef'), 'PropertyMap': ('>TypeDef', '>Property'), 'Property': ('H', 's', 'b'), 'MethodSemantics': ('H', '>MethodDef', 'HasSemantics'), 'MethodImpl': ('>TypeDef', 'MethodDefOrRef', 'MethodDefOrRef'),
         'TypeSpec': ('b',), 'FieldRVA': ('I', '>Field'), 'Assembly': ('I', 'H', 'H', 'H', 'H', 'I', 'b', 's', 's'), 'AssemblyRef': ('H', 'H', 'H', 'H', 'I', 'b', 's', 's', 'b'), 'NestedClass': ('>TypeDef', '>TypeDef'),
         'GenericParam': ('H', 'H', 'TypeOrMethodDef', 's'), 'MethodSpec': ('MethodDefOrRef', 'b'), 'GenericParamConstraint': ('>GenericParam', 'TypeDefOrRef')}
SORT = {'FieldMarshal': 0, 'ImplMap': 1, 'InterfaceImpl': 0, 'Constant': 1, 'CustomAttribute': 0, 'ClassLayout': 2, 'FieldLayout': 1, 'MethodSemantics': 2, 'MethodImpl': 0, 'FieldRVA': 1, 'NestedClass': 0, 'GenericParam': 2, 'GenericParamConstraint': 0}
# properties of the engine that do nothing but read and write a field; games often ship without them, the engine always has them
PROPERTIES = {'UnityEngine.Plane': {'m_Normal': 'normal', 'm_Distance': 'distance'}, 'UnityEngine.Ray': {'m_Origin': 'origin', 'm_Direction': 'direction'}, 'UnityEngine.Bounds': {'m_Center': 'center', 'm_Extents': 'extents'},
              'UnityEngine.Rect': {'m_XMin': 'x', 'm_YMin': 'y', 'm_Width': 'width', 'm_Height': 'height'}, 'UnityEngine.Vector3Int': {'m_X': 'x', 'm_Y': 'y', 'm_Z': 'z'}, 'UnityEngine.Vector2Int': {'m_X': 'x', 'm_Y': 'y'},
              'UnityEngine.LayerMask': {'m_Mask': 'value'}, 'UnityEngine.Keyframe': {'m_Time': 'time', 'm_Value': 'value', 'm_InTangent': 'inTangent', 'm_OutTangent': 'outTangent'}, 'UnityEngine.RaycastHit': {'m_Point': 'point', 'm_Normal': 'normal', 'm_Distance': 'distance'},
              'UnityEngine.RaycastHit2D': {'m_Centroid': 'centroid', 'm_Point': 'point', 'm_Normal': 'normal', 'm_Distance': 'distance', 'm_Fraction': 'fraction'}, 'UnityEngine.SceneManagement.Scene': {'m_Handle': ('handle', None)},
              'UnityEngine.RectInt': {'m_XMin': 'x', 'm_YMin': 'y', 'm_Width': 'width', 'm_Height': 'height'}, 'UnityEngine.BoundsInt': {'m_Position': 'position', 'm_Size': 'size'}}
THROW = b'\x14\x7a'                                    # ldnull, throw


def packed(n):
    return bytes([n]) if n < 0x80 else struct.pack('>H', n | 0x8000) if n < 0x4000 else struct.pack('>I', n | 0xC0000000)


def unpack(b, at):
    c = b[at]
    if c < 0x80:
        return c, at + 1
    if c < 0xc0:
        return struct.unpack_from('>H', b, at)[0] & 0x3fff, at + 2
    if c < 0xe0:
        return struct.unpack_from('>I', b, at)[0] & 0x1fffffff, at + 4
    if c == 0xf0:
        return struct.unpack_from('<I', b, at + 1)[0], at + 5
    return {0xfe: 0xfffffffe, 0xff: 0xffffffff}[c], at + 1


def signed(n):
    if n == 0xffffffff:
        return -(1 << 31)
    return -(n >> 1) - 1 if n & 1 else n >> 1


def reachable(flags):
    """A type's flags once the whole assembly may use it: a type outside every other is that already."""
    return flags if flags & 7 < 2 else flags & ~7 | (7 if flags & 7 in (4, 7) else 5)


class Assembly:
    def __init__(self, program, image, bodies=None, attributes=None):
        self.p, self.m, self.image, self.bodies = program, program.m, image, bodies
        self.rows = collections.defaultdict(list)
        self.strings, self.blobs, self.users = {'': 0}, {b'': 0}, {}
        self.string_heap, self.blob_heap, self.user_heap = bytearray(1), bytearray(1), bytearray(1)
        self.memo, self.code, self.data = {}, bytearray(), bytearray()
        self.lost = {}                                                  # what dropped() found
        self.notes, self.opened = collections.Counter(), set()          # opened: members other classes reach because their code was folded in
        self.asked, self.friends = set(), ()                            # asked: members of other assemblies this one needs opened; friends: assemblies to let in
        self.known = attributes or getattr(bodies, 'attributes', None) or program.attributes
        self.build()

    # ---- heaps ---------------------------------------------------------------------------------
    def s(self, text):
        if text not in self.strings:
            self.strings[text] = len(self.string_heap)
            self.string_heap += text.encode('utf-8', 'surrogateescape') + b'\0'
        return self.strings[text]

    def b(self, blob):
        blob = bytes(blob)
        if blob not in self.blobs:
            self.blobs[blob] = len(self.blob_heap)
            self.blob_heap += packed(len(blob)) + blob
        return self.blobs[blob]

    def user(self, text):
        if text not in self.users:
            raw = text.encode('utf-16-le', 'surrogatepass')
            self.users[text] = len(self.user_heap)
            self.user_heap += packed(len(raw) + 1) + raw + bytes([any(ord(c) > 0x7e or ord(c) < 0x20 and c not in '\t\n\r' or c in "'-" for c in text)])
        return 0x70000000 | self.users[text]

    def row(self, table, *v):
        self.rows[table].append(v)
        return len(self.rows[table])

    def once(self, table, *v):
        k = (table, v)
        if k not in self.memo:
            self.memo[k] = self.row(table, *v)
        return self.memo[k]

    # ---- references ----------------------------------------------------------------------------
    def assembly_ref(self, image):
        a = image.assembly
        name = self.p.assembly(a)
        n = name
        return self.once('AssemblyRef', *n['version'], 0, self.b(n['token']), self.s(n['name']), self.s(n['culture']), 0)

    def type_token(self, i):
        """(table, row) of a type definition."""
        if i in self.mine:
            return 'TypeDef', self.mine[i]
        t = self.m.types[i]
        up = self.p.outer.get(i)
        scope = self.type_token(up) if up is not None else ('AssemblyRef', self.assembly_ref(self.m.image_of[i]))
        return 'TypeRef', self.once('TypeRef', scope, self.s(self.m.string(t.name)), self.s(self.m.string(t.namespace)))

    def named(self, full):
        """A type by its name, whether or not the build kept it."""
        i = self.p.find.get(full)
        if i is not None:
            return self.type_token(i)
        ns, _, name = full.rpartition('.')
        return 'TypeRef', self.once('TypeRef', ('AssemblyRef', self.assembly_ref(self.corlib())), self.s(name), self.s(ns))

    def corlib(self):
        return self.m.image_of[self.p.find['System.Object']]

    def token(self, t):
        """TypeDefOrRef of any type: signatures too complex for a name become a TypeSpec."""
        if self.banned:
            self.vet(t)
        if self.near:
            self.near(t)
        if t.kind == 'def':
            return self.type_token(t.index)
        if t.kind == 'prim':
            return self.named(FULL[t.name])
        return 'TypeSpec', self.once('TypeSpec', self.b(self.sig(t.plain())))

    near = None                                                             # told of every type a method body names
    banned = ()                                                             # what a method body must not name: see Writer.write

    def vet(self, t):
        if t.kind in ('array', 'ptr'):
            return self.vet(t.of)
        if t.kind != 'var' and (t.name in self.banned or PRIMITIVE.get(t.name) in self.banned):
            from shapes import Unknown
            raise Unknown('a type that may or may not be the type parameter')
        for a in t.args:
            self.vet(a)

    def sig(self, t):
        out = b'\x10' if t.byref else b''
        if t.kind == 'prim':
            return out + bytes([CODE[t.name]])
        if t.kind == 'def':
            if PRIMITIVE.get(t.name) and self.p.outer.get(t.index) is None:
                return out + bytes([CODE[PRIMITIVE[t.name]]])
            return out + bytes([0x11 if t.value else 0x12]) + packed(self.coded('TypeDefOrRef', self.type_token(t.index)))
        if t.kind == 'inst':
            return out + bytes([0x15, 0x11 if t.value else 0x12]) + packed(self.coded('TypeDefOrRef', self.type_token(t.index))) + packed(len(t.args)) + b''.join(self.sig(a) for a in t.args)
        if t.kind == 'array':
            return out + (b'\x1d' + self.sig(t.of) if t.rank == 1 else b'\x14' + self.sig(t.of) + packed(t.rank) + b'\0\0')
        if t.kind == 'ptr':
            return out + b'\x0f' + self.sig(t.of)
        if t.kind == 'var':
            g = self.m.generics[t.index]
            return out + bytes([0x1e if self.m.containers[g.container].isMethod else 0x13]) + packed(g.number)
        raise ValueError(t.kind)

    @staticmethod
    def coded(kind, ref):
        bits, tables = CODED[kind]
        return ref[1] << bits | tables.index(ref[0]) if ref else 0

    def method_sig(self, k):
        m = self.m.methods[k]
        n = self.m.containers[m.container].count if m.container >= 0 else 0
        out = bytes([(0 if m.flags & 0x10 else 0x20) | (0x10 if n else 0)]) + (packed(n) if n else b'') + packed(m.parameterCount) + self.sig(self.p.type(m.returns))
        return out + b''.join(self.sig(self.p.type(self.m.params[m.parameterStart + j].type)) for j in range(m.parameterCount))

    def method_token(self, k, owner=None, args=()):
        """(table, row) of a method; `owner` is its type with arguments, `args` its own type arguments."""
        m = self.m.methods[k]
        if self.banned:
            for t in (*(owner.args if owner is not None and owner.kind == 'inst' else ()), *args, Type('def', self.p.full[m.declaring], m.declaring)):
                self.vet(t)
        if k in self.my_methods and not (owner is not None and owner.kind == 'inst'):
            ref = 'MethodDef', self.my_methods[k]
        else:
            parent = self.token(owner) if owner is not None and owner.kind in ('inst', 'array') else self.type_token(m.declaring)
            ref = 'MemberRef', self.once('MemberRef', parent, self.s(self.m.string(m.name)), self.b(self.method_sig(k)))
        if args:
            ref = 'MethodSpec', self.once('MethodSpec', ref, self.b(b'\x0a' + packed(len(args)) + b''.join(self.sig(a) for a in args)))
        return ref

    def member(self, parent, name, signature):
        """A method known only by name and signature, such as one of the class library."""
        return 'MemberRef', self.once('MemberRef', parent, self.s(name), self.b(signature))

    def field_token(self, f, owner=None):
        d = self.p.field_owner(f)
        if self.banned:
            for t in (*(owner.args if owner is not None and owner.kind == 'inst' else ()), Type('def', self.p.full[d], d)):
                self.vet(t)
        if f in self.my_fields and not (owner is not None and owner.kind == 'inst'):
            return 'Field', self.my_fields[f]
        parent = self.token(owner) if owner is not None and owner.kind == 'inst' else self.type_token(d)
        return 'MemberRef', self.once('MemberRef', parent, self.s(self.m.string(self.m.fields[f].name)), self.b(b'\x06' + self.sig(self.p.type(self.m.fields[f].type))))

    @staticmethod
    def number(ref):
        return TABLES[ref[0]] << 24 | ref[1]

    # ---- contents ------------------------------------------------------------------------------
    def build(self):
        p, m = self.p, self.m
        mine = range(self.image.typeStart, self.image.typeStart + self.image.typeCount)
        order = sorted((i for i in mine if m.string(m.types[i].name) != '<Module>'), key=lambda i: m.types[i].token)
        depth = lambda i: 0 if p.outer.get(i) is None else 1 + depth(p.outer[i])
        order.sort(key=depth)                                                    # enclosing types come before the types inside them
        self.mine = {i: k + 2 for k, i in enumerate(order)}
        self.my_fields, self.my_methods, self.my_params = {}, {}, {}
        for i in order:
            t = m.types[i]
            for f in range(t.fieldStart, t.fieldStart + t.fieldCount):
                self.my_fields[f] = len(self.my_fields) + 1
            for k in range(t.methodStart, t.methodStart + t.methodCount):
                self.my_methods[k] = len(self.my_methods) + 1
                for j in range(m.methods[k].parameterCount):
                    self.my_params[m.methods[k].parameterStart + j] = len(self.my_params) + 1
            for x in self.trimmed(i) + [(i, x) for x in self.dropped(i)]:
                self.my_methods[x] = len(self.my_methods) + 1
        n = p.assembly(self.image.assembly)
        self.row('Module', 0, self.s(m.string(self.image.name)), 1, 0, 0)
        self.row('Assembly', 0x8004, *n['version'], 0, 0, self.s(n['name']), self.s(n['culture']))
        self.row('TypeDef', 0, self.s('<Module>'), 0, None, 1, 1)
        fields = methods = params = 1
        for i in order:
            t = m.types[i]
            parent = p.type(t.parent)
            self.row('TypeDef', t.flags, self.s(m.string(t.name)), self.s(m.string(t.namespace)), self.token(parent) if parent is not None else None, fields, methods)
            fields, methods = fields + t.fieldCount, methods + t.methodCount + len(self.trimmed(i)) + len(self.dropped(i))
            up = p.outer.get(i)
            if up is not None:
                self.row('NestedClass', self.mine[i], self.mine[up])
            for x in range(t.interfacesStart, t.interfacesStart + t.interfacesCount):
                self.row('InterfaceImpl', self.mine[i], self.token(p.type(m.interfaces[x])))
            self.layout(i, t)
            self.generic(t.container, ('TypeDef', self.mine[i]))
        self.pending, self.natives = [], set()
        for i in order:
            t = m.types[i]
            for f in range(t.fieldStart, t.fieldStart + t.fieldCount):
                self.field(i, t, f)
            for k in range(t.methodStart, t.methodStart + t.methodCount):
                params = self.method(k, params)
            for what, j in self.trimmed(i):                            # public, by its name only, special to the compiler
                q = m.properties[j]
                if what == 'set':
                    signature = b'\x20\x01\x01' + self.sig(p.type(m.methods[t.methodStart + q.get].returns))
                else:
                    signature = b'\x20\x00' + self.sig(p.type(m.params[m.methods[t.methodStart + q.set].parameterStart].type))
                self.row('MethodDef', None, 0, 0x886, self.s(f'{what}_' + m.string(q.name)), self.b(signature), params)
                self.pending.append((what, j))
            for x in self.dropped(i):
                _, sort, name, method, parts, args = x
                self.row('MethodDef', None, 0, 0x1e1, self.s(name + '.' + method), self.b(b'\x20' + packed(len(parts) - 1) + b''.join(self.spelled(q, args) for q in parts)), params)
                self.row('MethodImpl', self.mine[i], ('MethodDef', self.my_methods[i, x]),                                        # private, final, for the interface alone
                         self.member(('TypeSpec', self.once('TypeSpec', self.b(sort))) if args else self.named(name), method, b'\x20' + packed(len(parts) - 1) + b''.join(map(self.spelled, parts))))
                self.pending.append(x)
            self.semantics(i, t)
            self.overrides(i, t)
        self.attributes(order)

    def trimmed(self, i):
        """Properties of a type whose setter the build left out, as nothing in the game calls it. Inlined code of the engine does
        what they do, so recovered methods call them, and the engine itself always has them.
        And those of an attribute whose getter it left out: C# lets [A(X = 1)] only name what can be read too."""
        t, names = self.m.types[i], {n[1] if isinstance(n, tuple) else n for n in PROPERTIES.get(self.p.full[i], {}).values()}
        rows = [(j, self.m.properties[j]) for j in range(t.propertyStart, t.propertyStart + t.propertyCount)]
        out = [('set', j) for j, q in rows if names and self.m.string(q.name) in names and q.set < 0 <= q.get]
        if any(q.get < 0 <= q.set for _, q in rows) and self.attribute_class(i):
            out += [('get', j) for j, q in rows if q.get < 0 <= q.set and self.m.methods[t.methodStart + q.set].flags & 0x17 == 6 and self.m.methods[t.methodStart + q.set].parameterCount == 1]
        return out

    def dropped(self, i):
        """What a class lacks of .NET's own interfaces, because nothing in the game calls it: [('dropped', interface, its name, method, its types, arguments)].
        The class library a project is built with has these interfaces in full."""
        if i not in self.lost:
            self.lost[i] = rows = []
            t = self.m.types[i]
            up = self.p.type(t.parent)
            if not t.flags & 0x20 and self.image.name != self.corlib().name:
                has = self.wanted(up) if up is not None else {}
                mine = {(self.m.string(w.name), w.parameterCount) for w in self.m.methods[t.methodStart:t.methodStart + t.methodCount] if w.flags & 0x47 == 0x46}
                for sort, (name, args, it) in self.wanted(Type('def', self.p.full[i], i)).items():
                    kept = set()
                    if it is not None:
                        d = self.m.types[it.index]
                        kept = {(self.m.string(self.m.methods[k].name), self.m.methods[k].parameterCount) for k in range(d.methodStart, d.methodStart + d.methodCount)}
                    for method, parts in MEMBERS.get(name, ()) if sort not in has else ():
                        if not {(method, len(parts) - 1)} & (kept | mine):
                            rows.append(('dropped', sort, name, method, tuple(parts), args))
        return self.lost[i]

    def wanted(self, t):
        """{signature: (name, arguments, type or None)} of the interfaces the class library sees on a type: the build may have lost that one brings another."""
        out = {}
        for it in self.has(t):
            args = tuple(map(self.sig, it.args))
            out[self.sig(it)] = it.name, args, it
            for text in PARENTS.get(it.name, ()):
                name, parts = self.taken(text)
                if name not in self.p.find and name.startswith(('System.ComponentModel.', 'System.Linq.')):
                    continue                                                      # not of the core library: nothing says where it is
                out.setdefault(self.spelled(text, args), (name, tuple(self.spelled(q, args) for q in parts), None))
        return out

    def has(self, t):
        """The interfaces of a type, with those its base types and the interfaces themselves bring."""
        from shapes import Shapes                                       # it reads this module itself
        out, todo, put = [], [t], Shapes(self.p).put
        while todo:
            t = todo.pop()
            if t.kind not in ('def', 'inst'):
                continue
            d = self.m.types[t.index]
            up = self.p.type(d.parent) if not d.flags & 0x20 else None
            if up is not None:
                todo.append(put(up, t.args))
            for x in range(d.interfacesStart, d.interfacesStart + d.interfacesCount):
                it = put(self.p.type(self.m.interfaces[x]), t.args)
                if it not in out:
                    out.append(it)
                    todo.append(it)
        return out

    def spelled(self, text, args=()):
        """The signature of a type written as in `interfaces`, with the signatures of what stands for its parameters."""
        if text[0] == '&':
            return b'\x10' + self.spelled(text[1:], args)
        if text.endswith('[]'):
            return b'\x1d' + self.spelled(text[:-2], args)
        if text[0] == '!':
            return args[int(text[1:])] if args else b'\x13' + packed(int(text[1:]))
        name, parts = self.taken(text.lstrip('#'))
        if name in PRIMITIVE:
            return bytes([CODE[PRIMITIVE[name]]])
        if name in CODE:
            return bytes([CODE[name]])
        ref = bytes([0x11 if text[0] == '#' else 0x12]) + packed(self.coded('TypeDefOrRef', self.named(name)))
        return b'\x15' + ref + packed(len(parts)) + b''.join(self.spelled(q, args) for q in parts) if parts else ref

    @staticmethod
    def taken(text):
        """The name and the arguments of a type written as in `interfaces`."""
        name, _, rest = text.partition('<')
        parts, depth = [''], 0
        for c in rest[:-1]:
            depth += (c == '<') - (c == '>')
            if c == ',' and not depth:
                parts.append('')
            else:
                parts[-1] += c
        return name, parts if rest else []

    def attribute_class(self, i):
        for _ in range(20):
            if self.p.full[i] == 'System.Attribute':
                return True
            up = self.p.type(self.m.types[i].parent)
            if up is None or up.index < 0:
                return False
            i = up.index
        return False

    def layout(self, i, t):
        kind = t.flags & 0x18
        pack = t.bits >> 6 & 15
        size = 0
        if t.bits & 1 and not t.fieldCount or kind == 0x10 and t.bits & 1:
            size = max(self.p.size(i)[0] - 2 * self.p.w, 0) if self.p.p_sizes else 0
        elif kind == 8 and not t.bits >> 11 & 1 and self.bodies:
            size = self.bodies.room(i)
        if pack or size:
            self.row('ClassLayout', 1 << (pack - 1) if pack and not t.bits >> 10 & 1 else 0, size if not t.bits >> 11 & 1 or not t.fieldCount else 0, self.mine[i])

    def generic(self, c, owner):
        if c < 0:
            return
        c = self.m.containers[c]
        for j in range(c.start, c.start + c.count):
            g = self.m.generics[j]
            r = self.row('GenericParam', g.number, g.flags, owner, self.s(self.m.string(g.name)))
            for x in range(g.constraintStart, g.constraintStart + g.constraintCount):
                self.row('GenericParamConstraint', ('GenericParam', r), self.token(self.p.type(self.m.constraints[x])))

    def field(self, i, t, f):
        d, ty = self.m.fields[f], self.p.type(self.m.fields[f].type)
        flags = ty.attrs & ~0x1000
        r = self.my_fields[f]
        if ty.attrs & 0x1000 and self.bodies:
            spec = self.bodies.field(i, f)
            if spec:
                self.row('FieldMarshal', ('Field', r), self.b(spec))
                flags |= 0x1000
            elif spec is None:
                self.notes['fields whose form in other libraries is not known'] += 1
        if flags & 0x100 and f not in self.m.field_defaults:
            flags &= ~0x100
        self.row('Field', flags, self.s(self.m.string(d.name)), self.b(b'\x06' + self.sig(ty)))
        if t.flags & 0x18 == 0x10 and not flags & 0x10:
            self.row('FieldLayout', self.p.offsets(i).get(f, 0) - (0 if t.bits & 1 else 2 * self.p.w), r)
        v = self.m.field_defaults.get(f)
        if v is None:
            return
        if flags & 0x100:
            size = max(self.p.size(ty.index)[0] - 2 * self.p.w, 0) if ty.kind == 'def' else {'byte': 1, 'sbyte': 1, 'short': 2, 'ushort': 2, 'int': 4, 'uint': 4, 'float': 4}.get(ty.name, 8)
            self.data += bytes(-len(self.data) % 8)
            self.row('FieldRVA', len(self.data), r)
            at = self.m.at['defaultValueData'][0] + v.data
            self.data += self.m.data[at:at + size]
        elif flags & 0x40:
            self.constant(('Field', r), v)

    def constant(self, owner, v):
        code, raw = self.p.default(v)
        if code:
            self.row('Constant', code, owner, self.b(raw))
        return bool(code)

    def runtime(self, d):
        """True for the methods of delegates: they have no code of their own."""
        up = self.m.types[d.declaring].parent
        return d.iflags & 3 == 3 or up >= 0 and self.p.type(up).name == 'System.MulticastDelegate'

    def method(self, k, params):
        d = self.m.methods[k]
        native = self.bodies.extern(k) if d.flags & 0x2000 and self.bodies else None
        if native:
            got, how, specs = native
            self.natives.add(k)
            self.row('ImplMap', how, ('MethodDef', self.my_methods[k]), self.s(got.name), self.once('ModuleRef', self.s(got.library)))
        marshal = native[2] if native else {}
        self.row('MethodDef', None, d.iflags | 3 if self.runtime(d) else d.iflags & ~0x1003 & 0xffff, d.flags if native else d.flags & ~0x2000, self.s(self.m.string(d.name)), self.b(self.method_sig(k)), params)
        self.pending.append(k)
        if marshal.get(0):                                              # the answer has a row of its own, before the arguments'
            r = self.row('Param', 0x2000, 0, self.s(''))
            self.row('FieldMarshal', ('Param', r), self.b(marshal[0]))
            params += 1
        for j in range(d.parameterCount):
            q = self.m.params[d.parameterStart + j]
            v = self.m.param_defaults.get(q.i)
            flags = self.p.type(q.type).attrs & ~0x3000
            if marshal.get(j + 1):
                flags |= 0x2000
                self.row('FieldMarshal', ('Param', len(self.rows['Param']) + 1), self.b(marshal[j + 1]))
            r = self.row('Param', flags & ~0x1000 | (0x1000 if v is not None and self.constant(('Param', len(self.rows['Param']) + 1), v) else 0), j + 1, self.s(self.m.string(q.name)))
            assert r == params + j
            self.my_params[q.i] = r
        self.generic(d.container, ('MethodDef', self.my_methods[k]))
        return params + d.parameterCount

    def semantics(self, i, t):
        m, start = self.m, t.methodStart
        if t.propertyCount:
            self.row('PropertyMap', self.mine[i], len(self.rows['Property']) + 1)
            for j in range(t.propertyStart, t.propertyStart + t.propertyCount):
                q = m.properties[j]
                get, put = (start + q.get if q.get >= 0 else None), (start + q.set if q.set >= 0 else None)
                k = get if get is not None else put
                if k is None:
                    self.row('Property', q.flags, self.s(m.string(q.name)), self.b(b'\x08\x00\x1c'))
                    continue
                d = m.methods[k]
                ps = [self.p.type(m.params[d.parameterStart + x].type) for x in range(d.parameterCount)]
                ty = self.p.type(d.returns) if get is not None else ps.pop()
                r = self.row('Property', q.flags & ~0x1000, self.s(m.string(q.name)), self.b(bytes([0x08 if d.flags & 0x10 else 0x28]) + packed(len(ps)) + self.sig(ty) + b''.join(map(self.sig, ps))))
                for x, code in ((get, 2), (put, 1)):
                    if x is not None:
                        self.row('MethodSemantics', code, self.my_methods[x], ('Property', r))
                for what, code in ('set', 1), ('get', 2):
                    if (what, j) in self.my_methods:
                        self.row('MethodSemantics', code, self.my_methods[what, j], ('Property', r))
        if t.eventCount:
            self.row('EventMap', self.mine[i], len(self.rows['Event']) + 1)
            for j in range(t.eventStart, t.eventStart + t.eventCount):
                q = m.events[j]
                ty = self.p.type(q.type)
                r = self.row('Event', 0, self.s(m.string(q.name)), self.token(ty))
                for x, code in ((q.add, 8), (q.remove, 16), (q.raised, 32)):
                    if x >= 0:
                        self.row('MethodSemantics', code, self.my_methods[start + x], ('Event', r))

    def overrides(self, i, t):
        """Explicit implementations: methods in an interface's slots that do not carry its method's name, or are not public."""
        if t.flags & 0x20:                                      # an interface that brings the code for a method of another one
            for k in range(t.methodStart, t.methodStart + t.methodCount):
                d = self.m.methods[k]
                owner, _, name = self.m.string(d.name).rpartition('.')
                if owner and d.flags & 0x40 and not d.flags & 0x400:
                    for x in range(t.interfacesStart, t.interfacesStart + t.interfacesCount):
                        it = self.p.type(self.m.interfaces[x])
                        q = self.m.types[it.index]
                        if it.name.replace('/', '.').split('`')[0] == owner.split('<')[0]:
                            for j in range(q.methodStart, q.methodStart + q.methodCount):
                                if self.m.string(self.m.methods[j].name) == name and self.m.methods[j].parameterCount == d.parameterCount:
                                    self.once('MethodImpl', self.mine[i], ('MethodDef', self.my_methods[k]), self.method_token(j, it))
            return
        for x in range(t.offsetsStart, t.offsetsStart + t.offsetsCount):
            ti, off = self.m.interface_offsets[x]
            it = self.p.type(ti)
            if it.index < 0:
                continue
            d = self.m.types[it.index]
            for k in range(d.methodStart, d.methodStart + d.methodCount):
                w = self.m.methods[k]
                if w.slot == 0xffff or off + w.slot >= t.vtableCount:
                    continue
                e = self.m.vtable[t.vtableStart + off + w.slot] & 0xffffffff
                got = self.p.usage(e) if e else None
                if got and got[0] == 'method' and got[1][0] in self.my_methods and self.m.methods[got[1][0]].declaring == i and (self.m.string(self.m.methods[got[1][0]].name) != self.m.string(w.name) or self.m.methods[got[1][0]].flags & 7 != 6):
                    self.once('MethodImpl', self.mine[i], ('MethodDef', self.my_methods[got[1][0]]), self.method_token(k, it))

    # ---- attributes ----------------------------------------------------------------------------
    def attributes(self, order):
        table = {}
        for i in order:
            t = self.m.types[i]
            table[t.token] = ('TypeDef', self.mine[i])
            for f in range(t.fieldStart, t.fieldStart + t.fieldCount):
                table[self.m.fields[f].token] = ('Field', self.my_fields[f])
            for k in range(t.methodStart, t.methodStart + t.methodCount):
                table[self.m.methods[k].token] = ('MethodDef', self.my_methods[k])
                d = self.m.methods[k]
                for j in range(d.parameterStart, d.parameterStart + d.parameterCount):
                    table[self.m.params[j].token] = ('Param', self.my_params[j])
            for name, start, count in (('properties', t.propertyStart, t.propertyCount), ('events', t.eventStart, t.eventCount)):
                for j in range(start, start + count):
                    table[getattr(self.m, name)[j].token] = ('Property' if name == 'properties' else 'Event', None)
        rank = {}
        for i in order:                                       # properties and events are numbered as they were written
            t = self.m.types[i]
            for j in range(t.propertyStart, t.propertyStart + t.propertyCount):
                rank[self.m.properties[j].token] = ('Property', len([r for r in rank.values() if r[0] == 'Property']) + 1) if False else None
        prop = event = 0
        for i in order:
            t = self.m.types[i]
            for j in range(t.propertyStart, t.propertyStart + t.propertyCount):
                prop += 1
                table[self.m.properties[j].token] = ('Property', prop)
            for j in range(t.eventStart, t.eventStart + t.eventCount):
                event += 1
                table[self.m.events[j].token] = ('Event', event)
        table[0x20000001] = ('Assembly', 1)
        for token, found in self.known(self.image).items():
            owner = table.get(token)
            if owner is None:
                continue
            for ctor, fixed, named in found:
                blob = self.attribute_blob(ctor, fixed, named)
                if blob is None:
                    self.notes['attribute values not kept by the build'] += 1
                    continue
                self.row('CustomAttribute', owner, self.method_token(ctor), self.b(blob))

    def attribute_blob(self, ctor, fixed, named):
        d = self.m.methods[ctor]
        types = [self.p.type(self.m.params[d.parameterStart + j].type) for j in range(d.parameterCount)]
        if fixed is None:                                    # known to be there, but not with which values
            if types:
                return None
            fixed, named = [], []
        try:
            out = b'\x01\x00' + b''.join(self.value(t, v) for t, v in zip(types, fixed)) + struct.pack('<H', len(named))
            for is_field, name, t, v in named:
                raw = name.encode()
                out += bytes([0x53 if is_field else 0x54]) + self.value_type(t) + packed(len(raw)) + raw + self.value(t, v)
            return out
        except (ValueError, struct.error):
            return None

    def value_type(self, t):
        if t.kind == 'prim':
            return {'object': b'\x51'}.get(t.name) or bytes([CODE[t.name]])
        if t.kind == 'array':
            return b'\x1d' + self.value_type(t.of)
        if t.name == 'System.Type':
            return b'\x50'
        raw = self.p.assembly_name(t).encode()
        return b'\x55' + packed(len(raw)) + raw

    def value(self, t, v):
        def text(x):
            if x is None:
                return b'\xff'
            raw = x.encode('utf-8', 'surrogatepass')
            return packed(len(raw)) + raw
        if t.name == 'object' and t.kind == 'prim':
            if v is None or v[1] is None:
                return b'\x0e\xff'
            return self.value_type(v[0]) + self.value(*v)
        if isinstance(v, tuple):                              # values arrive with the type they were stored with
            v = v[1]
        if t.kind == 'array':
            return b'\xff\xff\xff\xff' if v is None else struct.pack('<I', len(v)) + b''.join(self.value(t.of, x) for x in v)
        if t.name == 'string':
            return text(v)
        if t.name == 'System.Type':
            return text(None if v is None else self.p.assembly_name(v))
        if t.kind == 'def':
            t = self.p.enum_type(t.index)
            if t is None:
                raise ValueError
        return struct.pack('<' + {'bool': '?', 'char': 'H', 'sbyte': 'b', 'byte': 'B', 'short': 'h', 'ushort': 'H', 'int': 'i', 'uint': 'I', 'long': 'q', 'ulong': 'Q', 'float': 'f', 'double': 'd'}[t.name], v)

    # ---- file ----------------------------------------------------------------------------------
    def finish(self):
        """The DLL's bytes."""
        starts = []
        base = 0x2000
        head = 72
        for k in self.pending:
            if isinstance(k, tuple):
                il = THROW
                if k[0] == 'dropped':
                    il = (b'\x72' + struct.pack('<I', self.user('Not in the build: nothing in the game calls this')) +
                          b'\x73' + struct.pack('<I', self.number(self.member(self.named('System.NotImplementedException'), '.ctor', b'\x20\x01\x01\x0e'))) + b'\x7a')
                self.code += bytes(-len(self.code) % 4)
                starts.append(base + head + len(self.code))
                self.code += bytes([len(il) << 2 | 2]) + il
                continue
            d = self.m.methods[k]
            if d.flags & 0x400 or self.runtime(d) or k in self.natives:          # abstract, or supplied by the runtime or by another library
                starts.append(0)
                continue
            got = self.bodies(self, k) if self.bodies else None
            il, stack, local, handlers = got or (THROW, 8, b'', ())
            self.code += bytes(-len(self.code) % 4)
            starts.append(base + head + len(self.code))
            if len(il) < 64 and stack <= 8 and not local and not handlers:
                self.code += bytes([len(il) << 2 | 2]) + il
            else:
                sig = self.number(('StandAloneSig', self.once('StandAloneSig', self.b(local)))) if local else 0
                self.code += struct.pack('<HHII', 0x3013 | (8 if handlers else 0), max(stack, 1), len(il), sig) + il
                if handlers:
                    self.code += bytes(-len(self.code) % 4) + struct.pack('<I', 0x41 | (24 * len(handlers) + 4) << 8) + b''.join(struct.pack('<6I', *h) for h in handlers)
        self.rows['MethodDef'] = [(a, *r[1:]) for a, r in zip(starts, self.rows['MethodDef'])]
        for name in self.friends:
            ctor = self.member(self.named('System.Runtime.CompilerServices.InternalsVisibleToAttribute'), '.ctor', b'\x20\x01\x01\x0e')
            text = name.encode()
            self.row('CustomAttribute', ('Assembly', 1), ctor, self.b(b'\x01\0' + packed(len(text)) + text + b'\0\0'))
        family = collections.defaultdict(list)
        for k in [k for k in self.my_methods if not isinstance(k, tuple)] if any(table == 'MethodDef' and self.m.methods[k].flags & 0x40 for table, k in self.opened) else ():
            if self.m.methods[k].flags & 0x40:
                family[self.m.methods[k].name, self.m.methods[k].slot].append(k)
        for table, k in [x for x in self.opened if x[0] == 'MethodDef' and self.m.methods[x[1]].flags & 0x40]:              # an override may not be harder to reach than what it overrides
            self.opened |= {('MethodDef', q) for q in family[self.m.methods[k].name, self.m.methods[k].slot] if self.m.methods[q].flags & 7 == self.m.methods[k].flags & 7}
        for i in [i for table, i in self.opened if table == 'TypeDef']:
            r = self.rows['TypeDef'][self.mine[i] - 1]
            self.rows['TypeDef'][self.mine[i] - 1] = (reachable(r[0]), *r[1:])
        for table, k in [x for x in self.opened if x[0] != 'TypeDef']:  # private becomes internal, protected becomes protected internal: Unity saves the same fields as before
            at, column = (self.my_fields[k], 0) if table == 'Field' else (self.my_methods[k], 2)
            r = list(self.rows[table][at - 1])
            r[column] = r[column] & ~7 | (5 if r[column] & 7 in (4, 5) else 3)
            self.rows[table][at - 1] = tuple(r)
        self.code += bytes(-len(self.code) % 8)
        data_at = base + head + len(self.code)
        self.rows['FieldRVA'] = [(data_at + a, r) for a, r in self.rows['FieldRVA']]
        body = bytes(self.code) + bytes(self.data)
        body += bytes(-len(body) % 8)
        meta = self.metadata()
        cor = struct.pack('<IHHIIIIII', 72, 2, 5, base + head + len(body), len(meta), 1, 0, 0, 0) + bytes(40)
        text = cor + body + meta
        size = lambda n, a: (n + a - 1) // a * a
        pe = bytearray(b'MZ' + bytes(58) + struct.pack('<I', 128) + bytes(64))
        pe += b'PE\0\0' + struct.pack('<HHIIIHH', 0x14c, 1, 0, 0, 0, 224, 0x2102)
        pe += struct.pack('<HBBIIIIII', 0x10b, 48, 0, size(len(text), 512), 0, 0, 0, base, 0) + struct.pack('<IIIHHHHHHIIIIHHIIIIII', 0x10000000, 0x2000, 0x200, 4, 0, 0, 0, 4, 0, 0, base + size(len(text), 0x2000), 0x200, 0, 3, 0x8540, 0x100000, 0x1000, 0x100000, 0x1000, 0, 16)
        dirs = [(0, 0)] * 16
        dirs[14] = (base, 72)
        pe += b''.join(struct.pack('<II', *d) for d in dirs)
        pe += b'.text\0\0\0' + struct.pack('<IIIIIIHHI', len(text), base, size(len(text), 512), 0x200, 0, 0, 0, 0, 0x60000020)
        pe += bytes(0x200 - len(pe))
        return bytes(pe) + text + bytes(-len(text) % 512)

    def metadata(self):
        count = {t: len(self.rows[t]) for t in TABLES}
        wide = lambda n: n >= 0x10000
        big_s, big_b = wide(len(self.string_heap)), wide(len(self.blob_heap))
        big = {k: wide(max(count[t] for t in ts if t) << bits) for k, (bits, ts) in CODED.items()}
        order = {}
        for t, by in SORT.items():
            rows = self.rows[t]
            shape = SHAPE[t][by]
            key = (lambda r: self.coded(shape, r[by])) if shape in CODED else (lambda r: r[by][1] if isinstance(r[by], tuple) else r[by])
            if t == 'InterfaceImpl':
                key = lambda r: (r[0], self.coded('TypeDefOrRef', r[1]))
            if t == 'GenericParam':
                key = lambda r: (self.coded('TypeOrMethodDef', r[2]), r[0])
            at = sorted(range(len(rows)), key=lambda k: key(rows[k]))
            if t == 'GenericParam':
                order[t] = {old + 1: new + 1 for new, old in enumerate(at)}
                self.rows['GenericParamConstraint'] = [(('GenericParam', order[t][r[0][1]]), r[1]) for r in self.rows['GenericParamConstraint']]
            self.rows[t] = [rows[k] for k in at]
        out = bytearray()
        for t in sorted(TABLES, key=TABLES.get):
            shape = SHAPE[t]
            code, get = '<', []
            for c in shape:
                if c in ('H', 'I'):
                    code += c
                elif c == 's':
                    code += 'I' if big_s else 'H'
                elif c == 'g':
                    code += 'H'
                elif c == 'b':
                    code += 'I' if big_b else 'H'
                elif c[0] == '>':
                    code += 'I' if wide(count[c[1:]]) else 'H'
                else:
                    code += 'I' if big[c] else 'H'
            pack = struct.Struct(code).pack
            for r in self.rows[t]:
                out += pack(*[self.coded(c, v) if c in CODED else v[1] if isinstance(v, tuple) else v for c, v in zip(shape, r)])
        have = [t for t in sorted(TABLES, key=TABLES.get) if count[t]]
        heads = struct.pack('<IBBBBQQ', 0, 2, 0, (1 if big_s else 0) | (4 if big_b else 0), 1, sum(1 << TABLES[t] for t in have), sum(1 << TABLES[t] for t in SORT)) + b''.join(struct.pack('<I', count[t]) for t in have)
        guid = b'\x5b\x1d\x7c\x20\x26\x11\x4e\x0a\x8f\x3a' + struct.pack('<IH', len(self.blob_heap), count['TypeDef'] & 0xffff)
        streams = [('#~', heads + bytes(out)), ('#Strings', bytes(self.string_heap)), ('#US', bytes(self.user_heap)), ('#GUID', guid), ('#Blob', bytes(self.blob_heap))]
        streams = [(n, d + bytes(-len(d) % 4)) for n, d in streams]
        version = b'v4.0.30319\0\0'
        at = 16 + len(version) + 4 + sum(8 + (len(n) // 4 + 1) * 4 for n, _ in streams)
        head = struct.pack('<IHHII', 0x424A5342, 1, 1, 0, len(version)) + version + struct.pack('<HH', 0, len(streams))
        for n, d in streams:
            raw = n.encode()
            head += struct.pack('<II', at, len(d)) + raw + bytes((len(raw) // 4 + 1) * 4 - len(raw))
            at += len(d)
        return head + b''.join(d for _, d in streams)
