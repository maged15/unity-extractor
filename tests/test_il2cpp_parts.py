"""Unit tests for small parts of the Il2Cpp pipeline and package table scripts."""
import collections, json, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for p in (ROOT, ROOT / 'il2cpp', HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import assembly, guards, il, lift, machine, package_table, package_versions, x64  # noqa: E401,E402
from machine import Block, E, const, fconst, join, tr, zx  # noqa: E402
from program import Type, prim  # noqa: E402
from shapes import BYTES, Shapes, Unknown  # noqa: E402
from test_il2cpp import lines  # noqa: E402


def fake_type(name='T', namespace='', flags=0, parent=-1, fields=(0, 0), methods=(0, 0), interfaces=(0, 0), container=-1, bits=0):
    return SimpleNamespace(
        name=name, namespace=namespace, flags=flags, parent=parent,
        fieldStart=fields[0], fieldCount=fields[1],
        methodStart=methods[0], methodCount=methods[1],
        interfacesStart=interfaces[0], interfacesCount=interfaces[1],
        container=container, bits=bits,
    )


def fake_method(name, parameterCount=0, flags=0x46, declaring=0, returns=0, parameterStart=0, container=-1):
    return SimpleNamespace(
        name=name, parameterCount=parameterCount, flags=flags, declaring=declaring,
        returns=returns, parameterStart=parameterStart, container=container,
    )


def fake_assembly(types, type_refs, methods=(), interfaces=(), image_name='Game.dll', generics=(), containers=()):
    """Build an Assembly instance with just enough metadata for taken/spelled/wanted/dropped."""
    corlib_img = SimpleNamespace(i=0, assembly=0, name='mscorlib.dll')
    game_img = SimpleNamespace(i=1, assembly=1, name=image_name)
    full = [f'{t.namespace}.{t.name}' if t.namespace else t.name for t in types]
    find = {name: i for i, name in enumerate(full)}
    image_of = {i: (corlib_img if n.startswith('System.') else game_img) for i, n in enumerate(full)}
    m = SimpleNamespace(
        types=list(types), methods=list(methods), interfaces=list(interfaces),
        generics=list(generics), containers=list(containers), string=lambda s: s,
        image_of=image_of,
    )
    asm_info = {
        0: {'name': 'mscorlib', 'version': (4, 0, 0, 0), 'token': b'', 'culture': ''},
        1: {'name': 'Game', 'version': (1, 0, 0, 0), 'token': b'', 'culture': ''},
    }
    p = SimpleNamespace(
        m=m, w=8, find=find, full=full, outer={},
        type=lambda i: type_refs[i] if i is not None and i >= 0 else None,
        assembly=lambda a: asm_info[a],
        enum_type=lambda i: None,
    )
    a = object.__new__(assembly.Assembly)
    a.p, a.m, a.image = p, m, game_img if image_name != 'mscorlib.dll' else corlib_img
    a.rows = collections.defaultdict(list)
    a.strings, a.blobs, a.memo = {'': 0}, {b'': 0}, {}
    a.string_heap, a.blob_heap = bytearray(1), bytearray(1)
    a.mine, a.lost = {}, {}
    return a


class DroppedInterfaces(unittest.TestCase):
    def test_taken_splits_names_and_nested_arguments(self):
        self.assertEqual(assembly.Assembly.taken('System.IDisposable'), ('System.IDisposable', []))
        self.assertEqual(assembly.Assembly.taken('System.Collections.Generic.IEnumerable`1<!0>'), ('System.Collections.Generic.IEnumerable`1', ['!0']))
        self.assertEqual(assembly.Assembly.taken('System.Collections.Generic.KeyValuePair`2<!0,!1>'), ('System.Collections.Generic.KeyValuePair`2', ['!0', '!1']))
        nested = 'System.Collections.Generic.IEnumerable`1<#System.Collections.Generic.KeyValuePair`2<!0,!1>>'
        self.assertEqual(assembly.Assembly.taken(nested), ('System.Collections.Generic.IEnumerable`1', ['#System.Collections.Generic.KeyValuePair`2<!0,!1>']))

    def test_spelled_encodes_primitives_generics_arrays_byrefs_and_value_types(self):
        types = [fake_type('Object', 'System')]
        a = fake_assembly(types, [])
        self.assertEqual(a.spelled('System.Void'), b'\x01')
        self.assertEqual(a.spelled('System.Int32'), b'\x08')
        self.assertEqual(a.spelled('System.String'), b'\x0e')
        self.assertEqual(a.spelled('System.Object'), b'\x1c')
        self.assertEqual(a.spelled('!0'), b'\x13\x00')
        self.assertEqual(a.spelled('!1'), b'\x13\x01')
        self.assertEqual(a.spelled('!0', (b'\x08', b'\x0e')), b'\x08')
        self.assertEqual(a.spelled('&!1', (b'\x08', b'\x0e')), b'\x10\x0e')
        self.assertEqual(a.spelled('&System.Boolean'), b'\x10\x02')
        self.assertEqual(a.spelled('!0[]', (b'\x08',)), b'\x1d\x08')
        self.assertEqual(a.spelled('System.Object[]'), b'\x1d\x1c')

        ref_sig = a.spelled('System.IDisposable')
        val_sig = a.spelled('#System.Collections.DictionaryEntry')
        self.assertEqual(ref_sig[0], 0x12)
        self.assertEqual(val_sig[0], 0x11)
        self.assertNotEqual(ref_sig[1:], val_sig[1:])

        gen_sig = a.spelled('System.Collections.Generic.IEnumerable`1<#System.Collections.Generic.KeyValuePair`2<!0,!1>>', (b'\x0e', b'\x08'))
        self.assertEqual(gen_sig[:2], b'\x15\x12')
        kvp_sig = a.spelled('#System.Collections.Generic.KeyValuePair`2<!0,!1>', (b'\x0e', b'\x08'))
        self.assertEqual(kvp_sig[:2], b'\x15\x11')
        self.assertTrue(gen_sig.endswith(kvp_sig))
        self.assertTrue(kvp_sig.endswith(b'\x02\x0e\x08'))

    def test_wanted_adds_missing_parent_interfaces(self):
        # IEnumerator`1<int> with IEnumerator and IDisposable dropped from metadata
        g0 = SimpleNamespace(container=0, number=0)
        types = [
            fake_type('Object', 'System'),
            fake_type('IEnumerator`1', 'System.Collections.Generic', flags=0x20, container=0),
            fake_type('IDictionary`2', 'System.Collections.Generic', flags=0x20, container=0),
            fake_type('IEnumerator', 'System.Collections', flags=0x20),
            fake_type('Cursor', interfaces=(0, 1)),
            fake_type('Map', interfaces=(1, 1)),
            fake_type('Both', interfaces=(2, 2)),
        ]
        enum_int = Type('inst', 'System.Collections.Generic.IEnumerator`1', 1, (prim('int'),))
        dict_si = Type('inst', 'System.Collections.Generic.IDictionary`2', 2, (prim('string'), prim('int')))
        enum_ng = Type('def', 'System.Collections.IEnumerator', 3)
        a = fake_assembly(types, [enum_int, dict_si, enum_ng], interfaces=[0, 1, 0, 2], generics=[g0], containers=[SimpleNamespace(isMethod=False)])

        w_cursor = a.wanted(Type('def', 'Cursor', 4))
        by_name = {name: (args, it) for name, args, it in w_cursor.values()}
        self.assertEqual(set(by_name), {'System.Collections.Generic.IEnumerator`1', 'System.Collections.IEnumerator', 'System.IDisposable'})
        self.assertEqual(by_name['System.Collections.Generic.IEnumerator`1'], ((b'\x08',), enum_int))
        self.assertEqual(by_name['System.Collections.IEnumerator'], ((), None))
        self.assertEqual(by_name['System.IDisposable'], ((), None))

        w_map = a.wanted(Type('def', 'Map', 5))
        map_names = {name: args for name, args, _ in w_map.values()}
        kvp = a.spelled('#System.Collections.Generic.KeyValuePair`2<!0,!1>', (b'\x0e', b'\x08'))
        self.assertEqual(map_names['System.Collections.Generic.IEnumerable`1'], (kvp,))
        self.assertEqual(map_names['System.Collections.Generic.ICollection`1'], (kvp,))
        self.assertEqual(map_names['System.Collections.IEnumerable'], ())

        # If a parent interface is also explicitly present, keep its Type instead of None
        w_both = a.wanted(Type('def', 'Both', 6))
        both_names = {name: it for name, _, it in w_both.values()}
        self.assertEqual(both_names['System.Collections.IEnumerator'], enum_ng)

    def test_dropped_finds_missing_methods_and_skips_present_ones(self):
        # IEnumerator keeps MoveNext and get_Current, drops Reset
        types = [
            fake_type('Object', 'System'),
            fake_type('IEnumerator', 'System.Collections', flags=0x20, methods=(0, 2)),
            fake_type('Plain', interfaces=(0, 1)),
            fake_type('WithVirtualReset', methods=(2, 1), interfaces=(0, 1)),
            fake_type('WithNonVirtualReset', methods=(3, 1), interfaces=(0, 1)),
            fake_type('IEnumerator`1', 'System.Collections.Generic', flags=0x20, container=0),
            fake_type('GenericCursor', interfaces=(1, 1)),
        ]
        methods = [
            fake_method('MoveNext', 0, 0x46, declaring=1),
            fake_method('get_Current', 0, 0x46, declaring=1),
            fake_method('Reset', 0, 0x46, declaring=3),
            fake_method('Reset', 0, 0x06, declaring=4),
        ]
        enum_ng = Type('def', 'System.Collections.IEnumerator', 1)
        enum_int = Type('inst', 'System.Collections.Generic.IEnumerator`1', 5, (prim('int'),))
        a = fake_assembly(types, [enum_ng, enum_int], methods=methods, interfaces=[0, 1])

        got = a.dropped(2)
        self.assertEqual(got, [('dropped', a.sig(enum_ng), 'System.Collections.IEnumerator', 'Reset', ('System.Void',), ())])
        self.assertEqual(a.dropped(3), [])
        self.assertEqual([(r[2], r[3]) for r in a.dropped(4)], [('System.Collections.IEnumerator', 'Reset')])

        gen_dropped = {(r[2], r[3]) for r in a.dropped(6)}
        self.assertEqual(gen_dropped, {
            ('System.Collections.Generic.IEnumerator`1', 'get_Current'),
            ('System.Collections.IEnumerator', 'MoveNext'),
            ('System.Collections.IEnumerator', 'get_Current'),
            ('System.Collections.IEnumerator', 'Reset'),
            ('System.IDisposable', 'Dispose'),
        })

    def test_dropped_skips_inherited_interfaces_interfaces_and_corlib(self):
        types = [
            fake_type('Object', 'System'),
            fake_type('IEnumerator', 'System.Collections', flags=0x20),
            fake_type('Base', interfaces=(0, 1)),
            fake_type('Sub', parent=1, interfaces=(0, 1)),
            fake_type('DerivedIface', flags=0x20, interfaces=(0, 1)),
        ]
        enum_ng = Type('def', 'System.Collections.IEnumerator', 1)
        base_t = Type('def', 'Base', 2)
        a = fake_assembly(types, [enum_ng, base_t], interfaces=[0])
        self.assertEqual(a.dropped(3), [])
        self.assertEqual(a.dropped(4), [])

        corlib_a = fake_assembly(types, [enum_ng, base_t], interfaces=[0], image_name='mscorlib.dll')
        self.assertEqual(corlib_a.dropped(2), [])


class ConstrainedCalls(unittest.TestCase):
    def make_lifter(self, types, methods, image_of, vtable=(), interface_offsets=(), type_refs=(), specs=()):
        p = SimpleNamespace(
            m=SimpleNamespace(
                types=list(types), methods=list(methods), image_of=dict(image_of),
                vtable=list(vtable), interface_offsets=list(interface_offsets),
                string=lambda s: s,
            ),
            find={f'{t.namespace}.{t.name}' if t.namespace else t.name: i for i, t in enumerate(types)},
            type=lambda i: type_refs[i],
            usage=lambda e: ('method', (e - 1, None)) if e else None,
            spec=lambda s: specs[s],
        )
        p.enum_type = lambda i: None
        p.w = 8
        x = object.__new__(lift.Lifter)
        x.p, x.m, x.s = p, p.m, Shapes(p)
        x.d = methods[0]
        return x

    def test_constrained_returns_usage_for_type_parameter_and_open_generic_struct(self):
        img_a, img_b = SimpleNamespace(i=0), SimpleNamespace(i=1)
        iface = fake_type('IFace', flags=0x20, methods=(0, 1))
        box = fake_type('Box`1', flags=0x01, bits=1, methods=(1, 1), container=0)
        box_priv = fake_type('HiddenBox`1', flags=0x01, bits=1, methods=(2, 1), container=0)
        cls_t = fake_type('RefThing', methods=(3, 1))
        types = [iface, box, box_priv, cls_t]
        methods = [
            fake_method('Act', flags=0x46, declaring=0),
            fake_method('Act', flags=0x46, declaring=1),
            fake_method('IFace.Act', flags=0x41, declaring=2),
            fake_method('Act', flags=0x46, declaring=3),
        ]
        methods[0].slot = 0
        box.offsetsStart = box.offsetsCount = 0
        box.vtableStart, box.vtableCount = 0, 1
        box_priv.offsetsStart = box_priv.offsetsCount = 0
        box_priv.vtableStart, box_priv.vtableCount = 1, 1
        iface_t = Type('def', 'IFace', 0)
        box.offsetsStart, box.offsetsCount = 0, 1
        box_priv.offsetsStart, box_priv.offsetsCount = 0, 1
        box_t = Type('inst', 'Box`1', 1, (Type('var', 'T', 0),), value=True)
        box_priv_t = Type('inst', 'HiddenBox`1', 2, (Type('var', 'T', 0),), value=True)
        ref_t = Type('def', 'RefThing', 3)
        tvar = Type('var', 'T', 0)
        tvar_u = Type('var', 'U', 1)
        tvar_struct = Type('var', 'S', 0, of=Type('def', 'Item', 1, value=True))
        x = self.make_lifter(
            types, methods, {0: img_a, 1: img_a, 2: img_b, 3: img_a},
            vtable=[2, 3], interface_offsets=[(0, 0)], type_refs=[iface_t],
        )

        # Open and concrete-bound type parameters become constrained usages carrying their type parameter.
        for tv in (tvar, tvar_struct):
            got = x.constrained(tv, 0, (), ())
            self.assertEqual(got, ('constrained', (tv, 0, (0, (), ()))))
            u = x.reference(got)
            self.assertEqual((u.op, u.a, u.t), ('usage', ('method', (0, (0, (), ()))), tv))

        # Generic struct with a public override in the same assembly resolves directly.
        self.assertEqual(x.constrained(box_t, 0, (), ()), ('method', (1, (1, (tvar,), ()))))
        # Generic struct with a non-public override in another assembly stays constrained.
        self.assertEqual(x.constrained(box_priv_t, 0, (), ()), ('constrained', (box_priv_t, 0, (0, (), ()))))
        # Reference type is still refused.
        with self.assertRaises(Unknown):
            x.constrained(ref_t, 0, (), ())
        # Distinct constrained type parameters are not treated as alike.
        u1 = x.reference(x.constrained(tvar, 0, (), ()))
        u2 = x.reference(x.constrained(tvar_u, 0, (), ()))
        self.assertFalse(lift.same(u1, u2))
        self.assertTrue(lift.same(u1, x.reference(x.constrained(tvar, 0, (), ()))))

    def test_push_receiver_and_call_emit_constrained_callvirt_for_byref_and_struct_tvar(self):
        tvar = Type('var', 'T', 0)
        tvar_struct = Type('var', 'S', 0, of=Type('def', 'Item', 1, value=True))
        iface = fake_type('IFace', flags=0x20, methods=(0, 1))
        m_act = fake_method('Act', flags=0x46, declaring=0)
        m_act.slot = 0
        p = SimpleNamespace(
            enum_type=lambda i: None, w=8, full=['IFace'], outer={},
            m=SimpleNamespace(types=[iface], methods=[m_act], image_of={0: SimpleNamespace(i=0)}, string=lambda s: s),
            type=lambda i: prim('void'),
        )
        w = object.__new__(il.Writer)
        w.s, w.p, w.m = Shapes(p), p, p.m
        w.items, w.locals, w.home, w.numbers = [], [], {}, set()
        w.need, w.uses, w.near = {}, {}, lambda t: None
        w.asm = SimpleNamespace(
            banned=(), token=lambda t: ('TypeSpec', 1), method_token=lambda k, owner=None, own=(): ('MemberRef', 2),
            number=lambda ref: 0x0a000001 if ref[0] == 'MemberRef' else 0x1b000001,
        )
        w.x = SimpleNamespace(
            d=m_act, static=True, me=Type('def', 'IFace', 0), torn=False,
            signature=lambda k, cls=(), own=(): (Type('def', 'IFace', 0), [tvar], prim('void')),
        )
        w.callable = lambda k: None

        # byref T emits ldarg.0 and returns T token
        tok = w.push_receiver(E('param', 0, 64, False, tvar.ref()), 0)
        self.assertEqual(tok, ('TypeSpec', 1))
        self.assertEqual([it[1] for it in w.items], [b'\x02'])

        # value struct-bound type parameter emits ldarga.s 0
        w.items = []
        tok = w.push_receiver(E('param', 0, 64, False, tvar_struct), 0)
        self.assertEqual(tok, ('TypeSpec', 1))
        self.assertEqual([(it[1], it[2]) for it in w.items], [(b'\x0f', b'\x00')])

        self.assertFalse(w.x.torn)

        # a value read through ref T: called on a copy, and marked, since only the code for a struct shows whether it was one
        w.items, w.push = [], lambda e, boxed=True: w.op(0x14)
        loaded = E('load', ('ref', E('param', 0, 64, False, tvar.ref()), tvar, ()), 64, False, tvar)
        self.assertEqual(w.push_receiver(loaded, 0), ('TypeSpec', 1))
        self.assertEqual([it[1] for it in w.items], [b'\x14', b'\x0a', b'\x12'])
        self.assertTrue(w.x.torn)
        del w.push

        # so is an argument that is used once more elsewhere
        w.x.torn = False
        again = E('param', 0, 64, False, tvar_struct)
        w.need, w.uses = {id(again): again}, {id(again): 2}
        w.push_receiver(again, 0)
        self.assertTrue(w.x.torn)

        # statement() emits constrained. followed by callvirt for a byref T receiver
        w.items = []
        call = E('call', (0, Type('def', 'IFace', 0), (), (E('param', 0, 64, False, tvar.ref()),), True), 0, False, prim('void'))
        w.statement(call)
        self.assertEqual([it[1] for it in w.items], [b'\x02', b'\xfe\x16', b'\x6f'])


class SharedRethrow(unittest.TestCase):
    def test_spread_and_store_separate_exceptions_from_multiple_try_blocks(self):
        x = object.__new__(lift.Lifter)
        x.b = Block(3)
        b1, b2 = Block(1), Block(2)
        c1, c2 = E('caught', ('t1',), 64), E('caught', ('t2',), 64)
        w1, w2 = E('wrapper', (c1,), 64), E('wrapper', (c2,), 64)
        phi_w = E('phi', {'at': (3, 'rbx'), 'of': (), 'kind': 'whole', 'args': [(b1, w1), (b2, w2)]}, 64)
        phi_w.block = x.b
        with self.assertRaises(lift.Ways) as cm:
            x.spread(phi_w, 0, 8)
        self.assertEqual(cm.exception.block, x.b)
        self.assertEqual(cm.exception.groups, [[b1], [b2]])

        phi_c = E('phi', {'at': (3, 'rcx'), 'of': (), 'kind': 'whole', 'args': [(b1, c1), (b2, c2)]}, 64)
        phi_c.block = x.b
        with self.assertRaises(lift.Ways) as cm:
            x.store(E('thrown', (), 64), phi_c, 8)
        self.assertEqual(cm.exception.block, x.b)
        self.assertEqual(cm.exception.groups, [[b1], [b2]])

        self.assertIsNone(x.store(E('thrown', (), 64), c1, 8))

    def test_writes_before_throw_and_thrown_keep_late_exit_register_writes(self):
        x = object.__new__(x64.X64)
        x.volatile = ('rax', 'rcx', 'rdx', 'rsi', 'rdi', 'r8', 'r9', 'r10', 'r11')
        x.width = lambda v: 64
        begin, inside, exit_ok, exit_mem, exit_call, exit_div, exit_tail = (Block(i) for i in range(7))
        out = Block(7)
        val = E('param', 0, 64)
        begin.defs = {'r15': val}
        for b in (inside, exit_ok, exit_mem, exit_call, exit_div, exit_tail):
            b.part, b.kind, b.end = None, None, ('jump', out.at)
            b.next = [out]
        exit_ok.code = [(1, 4, 'mov', 'dword ptr [rbx + r12*4 + 0x20], eax'), (5, 4, 'add', 'r15d, 1')]
        exit_mem.code = [(1, 4, 'add', 'r15d, 1'), (5, 4, 'mov', 'dword ptr [rbx], eax')]
        exit_call.code = [(1, 4, 'add', 'r15d, 1'), (5, 5, 'call', '0x1000')]
        exit_div.code = [(1, 4, 'add', 'r15d, 1'), (5, 2, 'idiv', 'ecx')]
        exit_tail.code = [(1, 4, 'add', 'r15d, 1')]
        exit_tail.end = ('tail', 0x2000)
        inside.code = [(1, 4, 'add', 'r15d, 1')]
        inside.next = [exit_ok]
        for b in (inside, exit_ok, exit_mem, exit_call, exit_div, exit_tail):
            b.writes = x.written(b)
        x.get = lambda v, b: b.defs[v]

        self.assertFalse(x.writes_before_throw(exit_ok, 'r15'))
        self.assertTrue(x.writes_before_throw(exit_mem, 'r15'))
        self.assertTrue(x.writes_before_throw(exit_call, 'r15'))
        self.assertTrue(x.writes_before_throw(exit_div, 'r15'))

        t_ok = SimpleNamespace(begin=begin, body={exit_ok})
        self.assertIs(x.thrown(t_ok, 'r15'), val)
        for bad in (exit_mem, exit_call, exit_div, exit_tail):
            t_bad = SimpleNamespace(begin=begin, body={bad})
            self.assertEqual(x.thrown(t_bad, 'r15').op, 'lost')
        t_in = SimpleNamespace(begin=begin, body={inside, exit_ok})
        self.assertEqual(x.thrown(t_in, 'r15').op, 'lost')


class LoopsAroundFinally(unittest.TestCase):
    """A loop goes on with a new value: it is written before the try block is left, so before the finally block runs."""
    def edge(self, says, same_try=False):
        t = Block(0)
        inside, after, last = Block(1), Block(2), Block(3)
        for i, b in enumerate((inside, after, last)):
            b.index = i
        phi, other = (E('phi', {'at': (2, r), 'of': (), 'kind': 'whole', 'args': []}, 64) for r in ('rbx', 'rsi'))
        last.stmts, last.term = [E('store', ('local', 0, prim('long'), (), says(phi, other)), 0)], ('endfinally',)
        w = object.__new__(il.Writer)
        w.finals, w.phis, w.home = {t: {last}}, {}, {id(phi): 4, id(other): 5}
        w.place = lambda b: ((t, 0),) if b is inside or same_try else ()
        w.after_finally(inside, after, {4})

    def test_the_old_value_is_still_read(self):
        with self.assertRaisesRegex(Unknown, 'what a variable was before'):
            self.edge(lambda phi, other: E('mul', (phi, E('const', 3, 64)), 64))

    def test_nothing_is_lost(self):
        self.edge(lambda phi, other: E('mul', (other, E('const', 3, 64)), 64))
        self.edge(lambda phi, other: E('mul', (phi, E('const', 3, 64)), 64), same_try=True)


class ObjectsAndNumbers(unittest.TestCase):
    def writer(self):
        w = object.__new__(il.Writer)
        p = SimpleNamespace(enum_type=lambda i: None, w=8, m=SimpleNamespace(types=[]))
        w.s = Shapes(p)
        w.p = p
        w.m = p.m
        w.x = SimpleNamespace(natural=lambda t: (BYTES[w.s.simple(t)] * 8, w.s.simple(t) in ('float', 'double')) if w.s.simple(t) else (64, False))
        w.items, w.locals, w.home, w.numbers = [], [], {}, set()
        w.way, w.here, w.blocks = (None, None), None, []
        w.asm = SimpleNamespace(banned=(), user=lambda s: 0x70000001)
        return w

    def checked_null(self, w, e, is_null):
        b0, b1, b2 = Block(0), Block(1), Block(2)
        b0.term = ('if', E('cmp', ('eq', e, const(0, e.w)), 1), b1, b2)
        b1.term, b2.term = ('return', None), ('return', None)
        w.blocks = [b0, b1, b2]
        w.x.targets = lambda b: [q for q in b.term[2:4]] if b.term[0] == 'if' else []
        w.here = b1 if is_null else b2

    def test_object_distinguishes_references_from_numbers_and_constants(self):
        w = self.writer()
        cls = Type('def', 'Thing', 0)
        val = Type('def', 'Pair', 1, value=True)
        arr = Type('array', of=prim('int'))
        iptr = Type('def', 'System.IntPtr', 2, value=True)
        for e in (E('param', 0, 64, False, prim('object')), E('load', (), 64, False, prim('string')), E('param', 0, 64, False, cls), E('param', 0, 64, False, arr)):
            self.assertTrue(w.object(e), e)
        for e in (
            E('param', 0, 64),
            E('param', 0, 64, False, prim('string').ref()),
            E('const', 0, 64, False, prim('object')),
            E('klass', (), 64, False, prim('object')),
            E('usage', (), 64, False, prim('object')),
            E('objklass', (), 64, False, prim('object')),
            E('param', 0, 32, False, prim('int')),
            E('param', 0, 64, False, prim('long')),
            E('param', 0, 64, False, val),
            E('param', 0, 64, False, iptr),
        ):
            self.assertFalse(w.object(e), e)

    def test_a_number_where_an_object_is_expected_is_refused_unless_known_null(self):
        iptr = Type('def', 'System.IntPtr', 0, value=True)
        for e in (E('param', 0, 32, False, prim('int')), E('param', 0, 64, False, iptr)):
            w = self.writer()
            with self.assertRaises(Unknown):
                w.push_as(e, prim('object'))
            self.checked_null(w, e, True)
            w.push_as(e, prim('object'))
            self.assertEqual([it[1] for it in w.items], [b'\x14'])
            w2 = self.writer()
            self.checked_null(w2, e, False)
            with self.assertRaises(Unknown):
                w2.push_as(e, prim('object'))

        w = self.writer()
        w.push_as(const(0, 64), prim('object'))
        self.assertEqual([it[1] for it in w.items], [b'\x14'])

    def test_an_object_where_a_number_or_pointer_is_expected_is_refused_unless_known_null(self):
        obj = E('param', 0, 64, False, prim('object'))
        iptr = Type('def', 'System.IntPtr', 0, value=True)
        for target in (prim('long'), iptr):
            w = self.writer()
            with self.assertRaises(Unknown):
                w.push_as(obj, target)
            self.checked_null(w, obj, True)
            w.push_as(obj, target)
            self.assertTrue(w.items)

        trunc = tr(obj, 32)
        w = self.writer()
        with self.assertRaises(Unknown):
            w.push_as(trunc, prim('int'))
        self.checked_null(w, obj, True)
        w.push_as(trunc, prim('int'))
        self.assertEqual([it[1] for it in w.items], [b'\x16'])

        w = self.writer()
        with self.assertRaises(Unknown):
            w.push_as(E('text', 'hi', 64), prim('int'))

    def test_an_untruncated_object_where_a_32bit_int_is_expected_is_refused(self):
        w = self.writer()
        obj = E('param', 0, 64, False, prim('object'))
        with self.assertRaises(Unknown):
            w.push_as(obj, prim('int'))

    def test_a_nonzero_constant_where_an_object_is_expected_is_refused(self):
        w = self.writer()
        with self.assertRaises(Unknown):
            w.push_as(const(5, 64), prim('object'))


class RepeatedChecks(unittest.TestCase):
    def kept_in_try(self, check, after, jump='je 0x28'):
        rows = {0: [('nop', '')], 10: [check, tuple(jump.split(' ', 1))], 20: [(op, args) for _, _, op, args in lines(after)], 30: [('ret', '')], 40: [('call', '0x300')], 50: [('ret', '')]}
        ways = {0: [10], 10: [40, 20], 20: [30], 30: [], 40: [], 50: []}
        t = guards.Try([50])
        blocks = {at: Block(at) for at in ways}
        for at, b in blocks.items():
            b.code = [(at + i, 1, op, args) for i, (op, args) in enumerate(rows[at])]
            b.next = [blocks[k] for k in ways[at]]
            b.end = ('ret',) if not b.next else ('if', 'e') if len(b.next) == 2 else ('jump', ways[at][0])
        x = object.__new__(x64.X64)
        x.trys, x.conv = [], SimpleNamespace(ints=('rdi', 'rsi'))
        x.guard = SimpleNamespace(tries=[t], parts={0: None}, chain=lambda pc: {20: (t,), 40: (t,)}.get(pc), begins=lambda c, a, i: a)
        x.r = SimpleNamespace(name=lambda a: None, what=lambda a: {0x300: 'raise'}.get(a))
        x.only_throws, x.raises_itself = lambda b: b.at == 40, lambda c: False
        x.enclose(lambda: blocks, blocks, set(blocks), 0)
        return blocks[40] in t.body

    def test_a_comparison_with_a_nonzero_number_is_not_a_null_check(self):
        self.assertTrue(self.kept_in_try(('cmp', 'edi, 0x18'), 'call 0x500'))
        self.assertTrue(self.kept_in_try(('cmp', 'edi, 0x18'), 'mov eax, dword ptr [rdi + 0x10]'))
        self.assertTrue(self.kept_in_try(('cmp', 'edi, 5'), 'call 0x500', 'jne 0x28'))

    def test_a_comparison_with_zero_is_repeated_by_a_call_or_read(self):
        self.assertFalse(self.kept_in_try(('cmp', 'rdi, 0'), 'call 0x500'))
        self.assertFalse(self.kept_in_try(('test', 'rdi, rdi'), 'mov eax, dword ptr [rdi + 0x10]'))
        self.assertFalse(self.kept_in_try(('test', 'rdi, rdi'), 'mov rsi, rdi\nmov eax, dword ptr [rsi + 0x10]'))

    def test_an_overwritten_register_or_other_argument_is_not_repeated(self):
        self.assertTrue(self.kept_in_try(('test', 'rdi, rdi'), 'mov rdi, rbx\nmov eax, dword ptr [rdi + 0x10]'))
        self.assertTrue(self.kept_in_try(('test', 'rsi, rsi'), 'call 0x500'))

    def test_a_range_comparison_with_a_number_is_still_repeated_by_indexing(self):
        self.assertFalse(self.kept_in_try(('cmp', 'edi, 4'), 'mov eax, dword ptr [rsi + rdi*4]', 'jae 0x28'))


class RoomOnTheStack(unittest.TestCase):
    def test_parts_of_a_register_that_holds_nothing(self):
        empty = E('undef', 'rax', 32)
        self.assertTrue(lift.room(empty))
        self.assertTrue(lift.room(E('tr', (E('shr', (empty, E('const', 24, 8)), 32),), 8)))
        self.assertFalse(lift.room(E('tr', (E('param', 0, 32),), 8)))
        self.assertFalse(lift.room(E('const', 0, 32)))
        self.assertFalse(lift.room(E('shr', (empty, E('param', 0, 8)), 32)))


class ConstructorsAndWidening(unittest.TestCase):
    def lifter(self, methods, full, code_of, contents_map):
        x = object.__new__(lift.Lifter)
        x.m = SimpleNamespace(methods=methods, string=lambda s: s)
        x.p = SimpleNamespace(full=full, code_of=code_of)
        x.r = SimpleNamespace()
        x.contents = lambda k: contents_map.get(k)
        return x

    def test_only_calls_follows_empty_constructor_chains_and_shared_code(self):
        methods = {i: fake_method('.ctor', 0, declaring=i) for i in range(4)}
        code_of = {0: 0x100, 1: 0x200, 2: 0x300, 3: 0x300}
        contents = {
            0: [E('call', (1, None, (), (E('param', 0, 64),), False), 0)],
            1: [E('call', (2, None, (), (E('param', 0, 64),), False), 0)],
        }
        x = self.lifter(methods, ['A', 'B', 'C', 'D'], code_of, contents)
        self.assertTrue(x.only_calls(2, 3))
        self.assertTrue(x.only_calls(0, 2))
        self.assertTrue(x.only_calls(0, 3))

    def test_only_calls_rejects_extra_work_parameters_non_ctors_and_cycles(self):
        methods = {
            0: fake_method('.ctor', 1, declaring=0),
            1: fake_method('Init', 0, declaring=1),
            2: fake_method('.ctor', 0, declaring=2),
            3: fake_method('.ctor', 0, declaring=3),
            4: fake_method('.ctor', 0, declaring=4),
            5: fake_method('.ctor', 0, declaring=5),
            6: fake_method('.ctor', 0, declaring=6),
            7: fake_method('.ctor', 0, declaring=7),
        }
        code_of = {0: 0x10, 1: 0x20, 2: 0x30, 4: 0x40, 5: 0x50, 6: 0x60, 7: 0x70}
        p0 = E('param', 0, 64)
        contents = {
            2: [E('store', ('obj', p0, None, (), const(1, 32)), 0), E('call', (7, None, (), (p0,), False), 0)],
            4: [E('call', (4, None, (), (p0,), False), 0)],
            5: [E('call', (6, None, (), (p0,), False), 0)],
            6: [E('call', (5, None, (), (p0,), False), 0)],
        }
        x = self.lifter(methods, [f'T{i}' for i in range(8)], code_of, contents)
        self.assertFalse(x.only_calls(0, 7))
        self.assertFalse(x.only_calls(1, 7))
        self.assertFalse(x.only_calls(3, 7))
        self.assertFalse(x.only_calls(2, 7))
        self.assertFalse(x.only_calls(4, 7))
        self.assertFalse(x.only_calls(5, 7))
        self.assertFalse(x.only_calls(2, 1))

    def test_inert_recognizes_object_collections_and_fixed_field_writes(self):
        methods = {
            0: fake_method('.ctor', 0, declaring=0),
            1: fake_method('.ctor', 0, declaring=1),
            2: fake_method('.ctor', 0, declaring=2),
            3: fake_method('.ctor', 0, declaring=3),
        }
        full = ['System.Object', 'System.Collections.Generic.List`1', 'Fixed', 'CallsBase']
        p0 = E('param', 0, 64)
        contents = {
            2: [
                E('store', ('obj', p0, None, ((0, None),), const(1, 32)), 0),
                E('store', ('obj', p0, None, ((1, None),), fconst(1.5, 32)), 0),
                E('store', ('obj', p0, None, ((2, None),), E('text', 'ok', 64)), 0),
                E('call', (0, None, (), (p0,), False), 0),
            ],
            3: [E('begin', (E('new', (), 64), 2, None, (), ()), 0), E('begin', (E('new', (), 64),), 0)],
        }
        x = self.lifter(methods, full, {}, contents)
        self.assertTrue(x.inert(0))
        self.assertTrue(x.inert(1))
        self.assertTrue(x.inert(2))
        self.assertTrue(x.inert(3))

    def test_inert_rejects_side_effects_parameters_other_targets_and_cycles(self):
        methods = {
            0: fake_method('.ctor', 1, declaring=0),
            1: fake_method('Reset', 0, declaring=1),
            2: fake_method('.ctor', 0, declaring=2),
            3: fake_method('.ctor', 0, declaring=3),
            4: fake_method('.ctor', 0, declaring=4),
            5: fake_method('.ctor', 0, declaring=5),
            6: fake_method('.ctor', 0, declaring=6),
            7: fake_method('.ctor', 0, declaring=7),
        }
        p0, p1 = E('param', 0, 64), E('param', 1, 64)
        contents = {
            2: [E('store', ('obj', p0, None, ((0, None),), E('load', ('obj', p0, None, ()), 32)), 0)],
            3: [E('store', ('statics', None, None, ((0, None),), const(1, 32)), 0)],
            4: [E('store', ('obj', p1, None, ((0, None),), const(1, 32)), 0)],
            5: [E('call', (2, None, (), (p0,), False), 0)],
            6: None,
            7: [E('call', (7, None, (), (p0,), False), 0)],
        }
        x = self.lifter(methods, [f'T{i}' for i in range(8)], {}, contents)
        for k in range(8):
            self.assertFalse(x.inert(k), k)

    def widener(self, solid, twins, specs):
        x = object.__new__(lift.Lifter)
        x.s = Shapes(SimpleNamespace(enum_type=lambda i: None, w=8, m=None))
        x.p = SimpleNamespace(spec=lambda s: specs[s])
        x.solid = set(solid)
        x.twins = dict(twins)
        return x

    def test_widen_leaves_unrelated_references_and_maps_solid_types_fields_and_methods(self):
        item = Type('def', 'Item', 1, value=True)
        other = Type('def', 'Other', 2, value=True)
        tvar = Type('var', 'T', 0)
        m_open = ('method', (5, 'open_spec'))
        specs = {'conc': (5, (item,), ()), 'plain': (5, (other,), ())}
        x = self.widener([item], {('type', item): ('class', tvar), ('method', 5, (item,), ()): m_open}, specs)

        self.assertIsNone(x.widen(None))
        self.assertEqual(x.widen(('class', other)), ('class', other))
        self.assertEqual(x.widen(('method', (5, 'plain'))), ('method', (5, 'plain')))
        self.assertEqual(x.widen(('class', item)), ('class', tvar))
        self.assertEqual(x.widen(('type', item)), ('type', tvar))
        self.assertEqual(x.widen(('field', (item, 3))), ('field', (tvar, 3)))
        self.assertEqual(x.widen(('method', (5, 'conc'))), m_open)

        empty = self.widener([], {}, specs)
        self.assertEqual(empty.widen(('class', item)), ('class', item))

    def test_widen_resolves_shared_object_method_when_unique_and_refuses_ambiguity(self):
        obj = prim('object')
        ref_a = Type('def', 'RefA', 1)
        ref_b = Type('def', 'RefB', 2)
        val_i = prim('int')
        specs = {'s': (5, (obj,), ())}
        m_open = ('method', (5, 'open'))

        x = self.widener([obj], {('method', 5, (ref_a,), ()): m_open}, specs)
        self.assertEqual(x.widen(('method', (5, 's'))), m_open)

        for twins in (
            {('method', 5, (ref_a,), ()): m_open, ('method', 5, (ref_b,), ()): ('method', (5, 'other'))},
            {('method', 5, (val_i,), ()): m_open},
            {('method', 5, (obj,), ()): None},
            {},
        ):
            with self.assertRaises(Unknown):
                self.widener([obj], twins, specs).widen(('method', (5, 's')))


class KnownState(unittest.TestCase):
    def writer(self, blocks, edges):
        w = object.__new__(il.Writer)
        w.m = SimpleNamespace(fields=[SimpleNamespace(name='<>1__state'), SimpleNamespace(name='other')], string=lambda s: s)
        w.blocks = blocks
        w.way, w.here = (None, None), None
        w.x = SimpleNamespace(targets=lambda b: list(edges.get(b, ())))
        return w

    def test_known_state_reads_branch_and_switch_values_along_unique_paths(self):
        state = E('load', ('obj', E('param', 0, 64), None, ((0, None),)), 32)
        other = E('load', ('obj', E('param', 0, 64), None, ((1, None),)), 32)
        wide = E('load', ('obj', E('param', 0, 64), None, ((0, None),)), 64)

        b0, b1, b2, b3, join = (Block(i) for i in range(5))
        b0.term = ('if', E('cmp', ('eq', state, const(0xffffffff, 32)), 1), b1, b2)
        b1.term, b2.term, b3.term, join.term = ('jump', b3), ('jump', join), ('jump', join), ('return', None)
        w = self.writer([b0, b1, b2, b3, join], {b0: [b1, b2], b1: [b3], b2: [join], b3: [join]})

        w.here = b1
        self.assertEqual(w.known_state(state), -1)
        w.here = b3
        self.assertEqual(w.known_state(state), -1)
        w.here = b2
        self.assertIsNone(w.known_state(state))
        self.assertIsNone(w.known_state(other))
        self.assertIsNone(w.known_state(wide))
        w.here = join
        self.assertIsNone(w.known_state(state))
        w.way = (b3, join)
        self.assertEqual(w.known_state(state), -1)
        w.way = (None, None)

        b0.term = ('if', E('cmp', ('ne', state, const(2, 32)), 1), b1, b2)
        w.here = b2
        self.assertEqual(w.known_state(state), 2)
        w.here = b1
        self.assertIsNone(w.known_state(state))

        c0, c1, c2, dflt = (Block(i) for i in range(4))
        c0.term = ('switch', state, [c1, c2, c2], dflt)
        sw = self.writer([c0, c1, c2, dflt], {c0: [c1, c2, dflt]})
        sw.here = c1
        self.assertEqual(sw.known_state(state), 0)
        sw.here = c2
        self.assertIsNone(sw.known_state(state))
        sw.here = dflt
        self.assertIsNone(sw.known_state(state))


class PackageTables(unittest.TestCase):
    def test_best_picks_newest_stable_per_unity_version_and_defaults_missing(self):
        answer = {
            'versions': {
                '1.0.0': {},
                '1.1.0-preview.1': {'unity': ''},
                '2.0.0': {'unity': '2022.3'},
                '2.1.0-preview.1': {'unity': '2022.3'},
                '3.0.0-preview.2': {'unity': '6000.0'},
                '3.0.0-preview.10': {'unity': '6000.0'},
                '1.5.0': {'unity': '2020.3'},
            }
        }
        got = package_versions.best(answer)
        self.assertEqual(list(got.items()), [
            ('2017.1', '1.0.0'),
            ('2020.3', '1.5.0'),
            ('2022.3', '2.0.0'),
            ('6000.0', '3.0.0-preview.10'),
        ])

    def test_choose_picks_best_fitting_version_for_unity_release(self):
        rows = {'2019.4': '1.2.0', '2021.3': '2.0.0-preview.5', '2022.3': '3.0.0'}
        self.assertIsNone(package_versions.choose(rows, '2018.4'))
        self.assertIsNone(package_versions.choose({}, '2022.3'))
        self.assertEqual(package_versions.choose(rows, '2019.4'), '1.2.0')
        self.assertEqual(package_versions.choose(rows, '2021.3.10f1'), '1.2.0')
        self.assertEqual(package_versions.choose(rows, '2022.3.1f1'), '3.0.0')
        self.assertEqual(package_versions.choose({'2020.3': '1.0.0-preview.2', '2021.3': '1.0.0-preview.10'}, '2022.3'), '1.0.0-preview.10')

    def test_package_reads_asmdef_asmref_dlls_ignores_editor_and_tilde_and_prefers_matching_stem(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            def put(rel, content, guid=None):
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
                if guid:
                    Path(f'{p}.meta').write_text(f'fileFormatVersion: 2\nguid: {guid}\n', encoding='utf-8')

            g_alpha, g_extra, g_ref, g_dll = 'a' * 32, 'b' * 32, 'c' * 32, 'd' * 32
            put('Runtime/Pkg.Runtime.asmdef', json.dumps({'name': 'Pkg.Runtime'}))
            put('Runtime/Alpha.cs', '\ufeff/* namespace Fake { class Ignored {} } */\nnamespace Pkg.Core\n{\n    [Serializable]\n    public partial class Alpha<T> {}\n    internal readonly struct Helper {}\n}\n', g_alpha)
            put('Runtime/Alpha.Extra.cs', 'namespace Pkg.Core\n{\n    public partial class Alpha {}\n}\n', g_extra)
            put('Runtime/NoMeta.cs', 'namespace Pkg.Core { class Skip {} }\n')
            put('Runtime/Editor/Pkg.Editor.asmdef', json.dumps({'name': 'Pkg.Editor', 'includePlatforms': ['Editor']}))
            put('Runtime/Editor/EditorTool.cs', 'namespace Pkg.Editor { class Tool {} }\n', 'e' * 32)
            put('Sub/Sub.asmref', json.dumps({'reference': 'Pkg.Runtime'}))
            put('Sub/Refd.cs', 'public class Refd {}\n', g_ref)
            put('Plugins/Native.dll', b'MZ', g_dll)
            put('Plugins/NoMeta.dll', b'MZ')
            put('Samples~/Samples.asmdef', json.dumps({'name': 'Pkg.Samples'}))
            put('Samples~/Demo.cs', 'public class Demo {}\n', 'f' * 32)
            put('Samples~/Sample.dll', b'MZ', '0' * 32)

            sources, dlls = package_table.package(root)
            self.assertEqual(sources, {'Pkg.Runtime': {'Pkg.Core.Alpha': g_alpha, 'Pkg.Core.Helper': g_alpha, 'Refd': g_ref}})
            self.assertEqual(dlls, {'Native.dll': g_dll})


class IndexAndHomeStoreTests(unittest.TestCase):
    def test_choice_of_complete_offsets_keeps_the_coordinates_together(self):
        x = object.__new__(lift.Lifter)
        x.phis = []
        a = E('param', 0, 64, False, Type('array', '', of=prim('int'), rank=2))
        width = zx(E('len', (a, 1), 32), 64)
        def place(i, j):
            return E('add', (E('mul', (width, const(i)), 64), const(j)), 64)
        left, right, join = Block(0), Block(1), Block(2)
        join.index, join.loop = 2, None
        args = [(left, place(2, 3)), (right, place(4, 1))]
        offset = E('phi', {'kind': 'whole', 'at': (2, 'rax'), 'args': args}, 64)
        offset.block = join
        indices = x.indices(a, [(offset, 4)], 0, 4)
        self.assertEqual(indices.a, tuple(x.phis))
        self.assertEqual([[(q, v.a) for q, v in i.a['args']] for i in indices.a],
                         [[(left, 2), (right, 4)], [(left, 3), (right, 1)]])
        self.assertTrue(all(i.block is join and i.w == 32 for i in indices.a))

    def test_one_index_refuses_wrapped_dimension_length(self):
        arr = E('param', 0, 64, False, Type('array', '', of=prim('int'), rank=2))
        ln = zx(E('len', (arr, 1), 32), 64)
        e = E('indices', (const(0, 32), tr(ln, 32)), 32)
        w = object.__new__(il.Writer)
        w.parts = lambda x: list(x.a) if isinstance(x.a, tuple) else []
        with self.assertRaisesRegex(Unknown, 'several dimensions'):
            w.one_index(e)

    def test_indices_splits_on_phi_carrying_dimension_length(self):
        arr_t = Type('array', '', of=prim('int'), rank=2)
        arr = E('param', 0, 64, False, arr_t)
        ln = zx(E('len', (arr, 1), 32), 64)
        phi = E('phi', {'kind': 'whole', 'args': [(None, ln), (None, E('mul', (ln, const(2, 64)), 64))]}, 64)
        x = object.__new__(lift.Lifter)
        x.equal = lambda a, b: a is b
        x.split = lambda e: ([(e, 1)], 0)
        called = []
        def fake_by_ways(items, reason, force=False):
            called.append((items, reason, force))
            raise Unknown(reason)
        x.by_ways = fake_by_ways
        with self.assertRaisesRegex(Unknown, 'several dimensions'):
            x.indices(arr, [(phi, 4)], 1, 4)
        self.assertEqual(len(called), 1)
        self.assertIs(called[0][0][0][0], phi)

    def test_running_offset_is_not_a_choice_of_coordinates(self):
        x = object.__new__(lift.Lifter)
        x.phis = []
        a = E('param', 0, 64, False, Type('array', '', of=prim('int'), rank=2))
        width = zx(E('len', (a, 1), 32), 64)
        start, head = Block(0), Block(1)
        head.index, head.loop = 1, {head}
        offset = E('phi', {'kind': 'whole', 'at': (1, 'rax')}, 64)
        offset.block = head
        offset.a['args'] = [(start, const(0)), (head, E('add', (offset, width), 64))]
        x.b = head
        with self.assertRaisesRegex(lift.Ways, 'several dimensions'):
            x.indices(a, [(offset, 4)], 0, 4)
        self.assertFalse(x.phis)

    def test_home_store_vacates_on_half_undef_cat(self):
        st = Type('def', 'Pair', 0, value=True)
        shapes = object.__new__(Shapes)
        shapes.leaves = lambda t: [(0, 8, ((0, st),), prim('long'))]
        shapes.measure = lambda t: (8, 8)
        shapes.reference = lambda t: False
        x = object.__new__(lift.Lifter)
        x.s = shapes
        x.natural = lambda t: (64, False)
        x.cut_off = lambda leaves, at, v, n: False
        x.typed = lambda e, t: e
        x.join_stores = lambda: None
        vacated = []
        x.vacate = lambda o: vacated.append(o)
        emitted = []
        x.emit = lambda e: emitted.append(e)
        half = join(zx(E('param', 0, 8, False, prim('byte')), 32), E('undef', 'x', 32))
        x.home_store((0x10, st, 0), 0x10, half, 8)
        self.assertEqual(vacated, [0x10])
        self.assertEqual(len(emitted), 1)


class VarStructTests(unittest.TestCase):
    def _lifter(self, st_size=16, leaves=((0, 8), (8, 4))):
        rep = Type('def', 'Rep', 1, value=True)
        tv = Type('var', 'T', 0, of=rep, value=True)
        shapes = object.__new__(Shapes)
        shapes.struct = lambda t: t in (tv, rep)
        shapes.measure = lambda t: (st_size, 8) if t in (tv, rep) else (8, 8)
        shapes.leaves = lambda t: [(o, n, (), prim('long' if n == 8 else 'int')) for o, n in leaves] if t is rep else [(0, st_size, (), t)]
        x = object.__new__(lift.Lifter)
        x.s = shapes
        x.b = Block(0)
        x.b.stmts = []
        x.seq = 0
        x.equal = lambda a, b: a is b or a == b
        x.at_place = lambda q, kind, a, b: q.a[0] == kind and q.a[1] is a and q.a[2] is b
        x.emit = lambda e: (setattr(x, 'seq', x.seq + 1), setattr(e, 'seq', x.seq), setattr(e, 'block', x.b), x.b.stmts.append(e), e)[-1]
        return x, tv, rep

    def test_wide_field_is_read_in_words_with_padding_in_the_last_word(self):
        x, tv, _ = self._lifter(24, ((0, 8), (8, 8), (16, 4)))
        def read(off, n):
            self.assertEqual(n, 8)
            v = E('pparam', (1, off - 8, n, tv), 64, False, tv)
            return zx(tr(v, 32), 64) if off == 24 else v
        got = x.read_leaf(read, 8, 24, tv)
        self.assertEqual((got.op, got.a, got.t), ('param', 1, tv))
        with self.assertRaisesRegex(Unknown, 'part of a type parameter'):
            x.read_leaf(lambda o, n: const(0) if o == 16 else read(o, n), 8, 24, tv)

    def test_interleaved_accesses_must_be_disjoint(self):
        for op, offset in (('store', 8), ('store', 16), ('load', 8), ('load', 16)):
            x, tv, _ = self._lifter()
            obj = E('param', 0, 64, False, Type('def', 'Holder', 2))
            path, other = ((10, obj.t),), ((11, obj.t),)
            x.cells = lambda *args: [(0, 16, path, tv), (offset, 4, other, prim('int'))]
            x.emit(E('pstore', ('obj', obj, None, path, 8, 4, const(0, 32)), 0, False, tv))
            args = ('obj', obj, None, other)
            x.emit(E(op, args if op == 'load' else (*args, const(4, 32)), 32 if op == 'load' else 0, False, prim('int')))
            x.emit(E('pstore', ('obj', obj, None, path, 0, 8, const(0)), 0, False, tv))
            x.join_var('obj', obj, None, path, tv, 16)
            self.assertEqual([q.op for q in x.b.stmts], [op, 'store'] if offset == 16 else ['pstore', op, 'pstore'])

    def test_unknown_bits_cannot_fill_a_field(self):
        x, tv, _ = self._lifter()
        lo = E('pparam', (1, 0, 8, tv), 64, False, tv)
        hi = E('pparam', (1, 8, 4, tv), 32, False, tv)
        mixed = E('or', (lo, E('undef', 'missing', 64)), 64)
        self.assertIsNone(x.assemble_var_parts([(0, 8, mixed), (8, 4, hi)], tv, 16))

    def test_join_load_stays_at_the_source_and_cannot_span_a_call(self):
        for changed in (False, True):
            x, tv, _ = self._lifter()
            src = E('param', 0, 64, False, Type('def', 'Holder', 2))
            place = ('obj', src, None, ((10, src.t),))
            first = x.emit(E('pload', (*place, 0, 8, 16), 64, False, tv))
            if changed:
                x.emit(E('call', (), 0))
            last = x.emit(E('pload', (*place, 8, 4, 16), 32, False, tv))
            before, x.b = x.b, Block(1)
            v = x.assemble_var_parts([(0, 8, first), (8, 4, last)], tv, 16)
            if changed:
                self.assertIsNone(v)
            else:
                self.assertIs(v.block, before)
                self.assertIs(before.stmts[0], v)
                self.assertEqual(v.a, place)

    def test_interleaved_copy_between_local_and_heap_in_both_directions(self):
        x, tv, _ = self._lifter()
        obj = E('param', 0, 64, False, Type('def', 'Holder', 2))
        field = ('obj', obj, None, ((10, obj.t),))
        local = ('local', 0, tv, ())
        ref = ('ref', E('param', 1, 64, False, tv.ref()), tv, ())
        for src, dst in ((local, field), (field, local), (ref, local), (local, ref)):
            x.b.stmts.clear()
            lo = x.emit(E('pload', (*src, 0, 8, 16), 64, False, tv))
            x.emit(E('pstore', (*dst, 0, 8, lo), 0, False, tv))
            hi = x.emit(E('pload', (*src, 8, 4, 16), 32, False, tv))
            x.emit(E('pstore', (*dst, 8, 4, hi), 0, False, tv))
            x.join_var(*dst, tv, 16)
            stores = [s for s in x.b.stmts if s.op in ('store', 'pstore')]
            if ref in (src, dst):
                self.assertEqual([s.op for s in stores], ['pstore', 'pstore'])
            else:
                self.assertEqual([s.op for s in stores], ['store'])
                self.assertEqual(stores[0].a[:4], dst)
                self.assertEqual(stores[0].a[4].a, src)

    def test_join_var_joins_full_copy_and_clear_with_padding(self):
        x, tv, _ = self._lifter()
        dst = E('param', 0, 64, False, Type('def', 'Box', 2))
        src = E('param', 1, 64, False, Type('def', 'Box', 2))
        p0 = x.emit(E('pload', ('obj', src, None, ((10, tv),), 0, 8, 16), 64, False, tv))
        p1 = x.emit(E('pload', ('obj', src, None, ((10, tv),), 8, 4, 16), 32, False, tv))
        x.emit(E('pstore', ('obj', dst, None, ((11, tv),), 0, 8, p0), 0, False, tv))
        x.emit(E('pstore', ('obj', dst, None, ((11, tv),), 8, 4, p1), 0, False, tv))
        x.join_var('obj', dst, None, ((11, tv),), tv, 16)
        stores = [q for q in x.b.stmts if q.op == 'store']
        self.assertEqual(len(stores), 1)
        self.assertEqual(real_val := stores[0].a[4], stores[0].a[4])
        self.assertEqual(real_val.op, 'load')
        self.assertIs(real_val.a[1], src)

        x.b.stmts.clear()
        x.emit(E('pstore', ('obj', dst, None, ((11, tv),), 0, 8, const(0, 64)), 0, False, tv))
        x.emit(E('pstore', ('obj', dst, None, ((11, tv),), 8, 4, const(0, 32)), 0, False, tv))
        x.join_var('obj', dst, None, ((11, tv),), tv, 16)
        self.assertEqual([q.op for q in x.b.stmts], ['store'])
        self.assertEqual(x.b.stmts[0].a[4].op, 'const')
        self.assertEqual(x.b.stmts[0].a[4].a, 0)

    def test_join_var_refuses_partial_copy_and_interleaved_call(self):
        x, tv, _ = self._lifter()
        dst = E('param', 0, 64, False, Type('def', 'Box', 2))
        src = E('param', 1, 64, False, Type('def', 'Box', 2))
        p0 = x.emit(E('pload', ('obj', src, None, ((10, tv),), 0, 8, 16), 64, False, tv))
        x.emit(E('pstore', ('obj', dst, None, ((11, tv),), 0, 8, p0), 0, False, tv))
        x.join_var('obj', dst, None, ((11, tv),), tv, 16)
        self.assertEqual([q.op for q in x.b.stmts if q.op == 'store'], [])

        x.b.stmts.clear()
        p0 = x.emit(E('pload', ('obj', src, None, ((10, tv),), 0, 8, 16), 64, False, tv))
        p1 = x.emit(E('pload', ('obj', src, None, ((10, tv),), 8, 4, 16), 32, False, tv))
        x.emit(E('pstore', ('obj', dst, None, ((11, tv),), 0, 8, p0), 0, False, tv))
        x.emit(E('call', (0, None, (), (), False), 0, False, prim('void')))
        x.emit(E('pstore', ('obj', dst, None, ((11, tv),), 8, 4, p1), 0, False, tv))
        x.join_var('obj', dst, None, ((11, tv),), tv, 16)
        self.assertEqual([q.op for q in x.b.stmts if q.op == 'store'], [])

    def test_fold_var_locals_drops_initial_zero_and_forwards_param(self):
        tv = Type('var', 'T', 0, value=True)
        x = object.__new__(lift.Lifter)
        x.vars = [tv, tv]
        x.result = None
        x.types = [tv]
        b0 = Block(0)
        b0.index = 0
        b0.kind = None
        b0.loop = None
        p = E('param', 0, 0, False, tv)
        z = E('store', ('local', 1, tv, (), const(0, 64)), 0, False, tv)
        st = E('store', ('local', 0, tv, (), p), 0, False, tv)
        ld = E('load', ('local', 0, tv, ()), 0, False, tv)
        use = E('store', ('local', 1, tv, (), ld), 0, False, tv)
        b0.stmts = [z, st, ld, use]
        b0.term = ('return', None)
        x.blocks = [b0]
        x.reached = {0}
        x.targets = lambda b: []
        x.fold_var_locals()
        self.assertNotIn(z, b0.stmts)
        self.assertNotIn(ld, b0.stmts)
        self.assertEqual(ld.op, 'same')
        self.assertIs(ld.a, p)


class SplitRegionTests(unittest.TestCase):
    def _block(self, idx, *nexts):
        b = Block(idx)
        b.next = list(nexts)
        return b

    def test_split_handlers_have_private_landing_paths_and_one_continuation(self):
        # Two landing pads feed a common catch, with both a loop and a way to rethrow.
        ways = {0: [1], 1: [2], 2: [3], 3: [], 4: [6], 5: [6], 6: [7, 8], 7: [6, 3], 8: []}
        blocks = {i: Block(i) for i in ways}
        for i, targets in ways.items():
            b = blocks[i]
            b.next = [blocks[j] for j in targets]
            b.end = ('ret',) if not targets else ('jump', *targets) if len(targets) == 1 else ('if', *targets)
            b.code = [(i, 1, 'call', 'rax')] if i < 3 or i == 6 else [(i, 1, 'jmp' if targets else 'ret', '')]
        t = guards.Try([4, 5], low=6)
        x = object.__new__(x64.X64)
        x.trys = []
        x.guard = SimpleNamespace(tries=[t], parts={}, chain=lambda pc: {0: (t,), 1: (), 2: (t,)}.get(pc),
                                  begins=lambda c, a, i: i, entries_of=lambda pcs, entries: [4] if 0 in pcs else [5])
        x.only_throws = lambda b: False
        x.enclose(lambda: blocks, blocks, set(blocks), 0)
        left, right = x.trys
        self.assertIs(t.at_check(blocks[0], blocks[8]), left)
        self.assertIs(t.at_check(blocks[2], blocks[8]), right)
        self.assertEqual([u.hand.next[0].at for u in x.trys], [4, 5])
        a, b = [u.hand.next[0].next[0] for u in x.trys]
        self.assertIsNot(a, b)
        self.assertIsNot(a.next[1], b.next[1])
        for catch in (a, b):
            self.assertEqual(catch.code, blocks[6].code)
            self.assertEqual(catch.next[0].next, [catch, blocks[3]])
        self.assertEqual(blocks[0].next, [blocks[1]])
        self.assertEqual(blocks[1].next, [right.begin])

    def test_splits_two_regions_separated_by_non_try_code(self):
        b6 = self._block(6)
        b5 = self._block(5, b6)
        b4 = self._block(4, b5)
        b3 = self._block(3, b4)
        b2 = self._block(2, b3)
        b1 = self._block(1, b2)
        b0 = self._block(0, b1)
        t = guards.Try([b6], 0, 10, None, None)
        chains = {b1: (t,), b3: (), b5: (t,)}
        parts = guards.split_region(t, {b1, b5}, b0, {'0': b0, '1': b1, '2': b2, '3': b3, '4': b4, '5': b5, '6': b6}, chains, [])
        self.assertEqual(len(parts), 2)
        self.assertEqual([d for _, d, _ in parts], [b1, b5])
        self.assertFalse(parts[0][2] & parts[1][2])

    def test_splits_branches_with_tail_block_after_bad_dominator(self):
        end = self._block(9)
        b_left = self._block(4, end)
        tail_left = self._block(3, b_left)
        b_right = self._block(6, end)
        tail_right = self._block(5, b_right)
        bad = self._block(1, tail_left, tail_right)
        b0 = self._block(0, bad)
        t = guards.Try([end], 0, 10, None, None)
        blocks = {'0': b0, '1': bad, '3': tail_left, '4': b_left, '5': tail_right, '6': b_right, '9': end}
        chains = {bad: (), b_left: (t,), b_right: (t,)}
        parts = guards.split_region(t, {b_left, b_right}, b0, blocks, chains, [])
        self.assertEqual(len(parts), 2)
        self.assertEqual({d for _, d, _ in parts}, {b_left, b_right})
        self.assertFalse(parts[0][2] & parts[1][2])

    def test_refuses_single_mixed_region(self):
        b2 = self._block(2)
        b1 = self._block(1, b2)
        bad = self._block(3, b1)
        h = self._block(4)
        b0 = self._block(0, bad, h)
        inner = guards.Try([h], 0, 10, None, None)
        inner.begin, inner.hand, inner.body = b0, h, {b0, bad, b1}
        t = guards.Try([b2], 0, 10, None, None)
        blocks = {'0': b0, '1': b1, '2': b2, '3': bad, '4': h}
        chains = {b1: (t,), bad: ()}
        with self.assertRaisesRegex(Unknown, 'a try block mixed with other code'):
            guards.split_region(t, {b1}, b0, blocks, chains, [inner])


class EmptyStructTests(unittest.TestCase):
    def _shapes(self):
        unit = Type('def', 'Unit', 0, value=True)
        holder = Type('def', 'Holder', 1, value=True)
        cls = Type('def', 'Box', 2, value=False)
        tv = Type('var', 'T', 0, of=unit, value=True)
        shapes = object.__new__(Shapes)
        shapes.simple = lambda t: None
        shapes.pointer = lambda t: False
        shapes.fields = lambda t: [(0, 10, unit)] if t is holder else []
        return shapes, unit, holder, cls, tv

    def test_empty_and_leaves(self):
        s, unit, holder, cls, tv = self._shapes()
        self.assertTrue(s.empty(unit))
        self.assertFalse(s.empty(holder))
        self.assertFalse(s.empty(cls))
        self.assertFalse(s.empty(tv))
        self.assertEqual(s.leaves(unit), [(0, 1, (), unit)])
        self.assertEqual(s.leaves(holder), [(0, 1, ((10, holder),), unit)])

    def test_lifter_and_writer_handle_empty_struct(self):
        s, unit, _, _, _ = self._shapes()
        x = object.__new__(lift.Lifter)
        x.s = s
        self.assertEqual(x.natural(unit), (8, False))
        p = E('param', 0, 8, False, unit)
        self.assertIs(x.typed(zx(p, 64), unit), p)
        m = x.typed(const(0, 8), unit)
        self.assertEqual(m.op, 'make')
        self.assertEqual(m.a, (unit, ()))
        self.assertIs(x.build(unit, [((), p)]), p)
        self.assertEqual(x.build(unit, [((), const(0, 8))]).op, 'make')
        w = object.__new__(il.Writer)
        w.s = s
        with self.assertRaisesRegex(Unknown, 'an empty struct used as a number'):
            w.whole(p, False)
        pushed = []
        w.push = pushed.append
        w.build(E('part', (p, ()), 8, False, unit))
        self.assertEqual(pushed, [p])
        test = E('is', (E('param', 1, 64, False, prim('object')),), 1, False, unit)
        w.whole(test, False)
        self.assertIs(pushed[-1], test)


class LeftoverTests(unittest.TestCase):
    def test_only_an_object_where_a_number_goes_is_left_over(self):
        x = object.__new__(lift.Lifter)
        x.s = object.__new__(Shapes)
        text, number, address = Type('prim', 'string'), Type('prim', 'ulong'), Type('def', 'System.IntPtr', 3, value=True)
        x.s.simple = lambda t: 'ulong' if t is not text else None
        held, count, unknown = (E('param', 0, 64, False, t) for t in (text, number, None))
        self.assertTrue(x.leftover(held, number))
        self.assertFalse(x.leftover(held, text))
        self.assertFalse(x.leftover(held, address))
        self.assertFalse(x.leftover(count, number))
        self.assertFalse(x.leftover(unknown, number))


class PinnedArrayTests(unittest.TestCase):
    def _writer(self, elem, with_null=True, with_len=True):
        arr_t = Type('array', '', of=elem, rank=1)
        arr = E('param', 0, 64, False, arr_t)
        shapes = object.__new__(Shapes)
        shapes.reference = lambda t: t.kind == 'def' and not t.value
        shapes.empty = lambda t: False
        shapes.simple = lambda t: t.name if t.kind == 'prim' else None
        shapes.leaves = lambda t: [(0, 1, (), t)]
        shapes.pointer = lambda t: False
        shapes.struct = lambda t: False
        b2 = Block(2)
        b1 = Block(1)
        b0 = Block(0)
        b_bad = Block(3)
        b0.term = ('if', E('cmp', ('ne', arr, const(0, 64)), 1), b1, b_bad) if with_null else ('jump', b1)
        b1.term = ('if', E('cmp', ('ugt', E('len', (arr,), 32, False, prim('int')), const(0, 32)), 1), b2, b_bad) if with_len else ('jump', b2)
        b2.term = ('return', None)
        b_bad.term = ('return', None)
        x = object.__new__(lift.Lifter)
        x.equal = lambda a, b: a is b or a == b
        x.targets = lambda b: [b.term[1]] if b.term[0] == 'jump' else [b.term[2], b.term[3]] if b.term[0] == 'if' else []
        w = object.__new__(il.Writer)
        w.p = SimpleNamespace(w=8)
        w.s = shapes
        w.x = x
        w.blocks = [b0, b1, b2, b_bad]
        w.way = (None, None)
        w.here = b2
        w.locals = []
        w.pinned = set()
        w.items = []
        w.home = {}
        w.numbers = set()
        w.clauses = []
        w.asm = SimpleNamespace(banned=False, number=lambda r: r, token=lambda t: 1, sig=lambda t: b'\x10\x05' if t.byref else b'\x05')
        w.near = lambda t: None
        return w, arr

    def test_pinned_first_requires_checks_and_unmanaged_1d_array(self):
        w, arr = self._writer(prim('byte'))
        e = E('add', (arr, const(32, 64)), 64)
        self.assertTrue(w.pinned_first(e))
        self.assertTrue(w.moved_pointer(e))
        w_nonull, arr2 = self._writer(prim('byte'), with_null=False)
        self.assertFalse(w_nonull.pinned_first(E('add', (arr2, const(32, 64)), 64)))
        w_nolen, arr3 = self._writer(prim('byte'), with_len=False)
        self.assertFalse(w_nolen.pinned_first(E('add', (arr3, const(32, 64)), 64)))
        w_obj, arr4 = self._writer(Type('def', 'Obj', 0, value=False))
        self.assertFalse(w_obj.pinned_first(E('add', (arr4, const(32, 64)), 64)))

    def test_encode_emits_pinned_modifier_and_straight_keeps_it(self):
        w, arr = self._writer(prim('byte'))
        n = w.local(prim('byte').ref(), pinned=True)
        w.stloc(n)
        w.ldloc(n)
        code, _, sig, _ = w.encode()
        self.assertTrue(code)
        self.assertEqual(sig, b'\x07\x01\x45\x10\x05')


class ForkAndChooseTests(unittest.TestCase):
    def test_choose_value_does_not_type_select_with_untyped_add(self):
        cls = Type('def', 'Holder', 0, value=False)
        shapes = object.__new__(Shapes)
        shapes.reference = lambda t: t is cls
        x = object.__new__(x64.X64)
        x.s = shapes
        cond = E('cmp', ('ne', E('param', 1, 32, False, prim('int')), const(0, 32)), 1)
        left = E('add', (E('param', 0, 64, False, cls), const(72, 64)), 64)
        right = E('statics', (E('klass', None, 64, False, cls),), 64, False, cls)
        sel = x.choose_value(cond, left, right)
        self.assertEqual(sel.op, 'select')
        self.assertIsNone(sel.t)

    def test_fork_accepts_non_null_fixed_offset_roots_and_rejects_nullable(self):
        cls = Type('def', 'Holder', 0, value=False)
        shapes = object.__new__(Shapes)
        shapes.reference = lambda t: t is cls
        x = object.__new__(lift.Lifter)
        x.s = shapes
        x.static = False
        x.equal = lambda a, b: a is b or a == b
        cond = E('cmp', ('ne', E('param', 1, 32, False, prim('int')), const(0, 32)), 1)
        this_field = E('add', (E('param', 0, 64, False, cls), const(72, 64)), 64)
        stat = E('statics', (E('klass', None, 64, False, cls),), 64, False, cls)
        got = x.fork(E('select', (cond, this_field, stat), 64))
        self.assertIsNotNone(got)
        self.assertIs(got[0], cond)
        other_field = E('add', (E('param', 2, 64, False, cls), const(72, 64)), 64)
        self.assertIsNone(x.fork(E('select', (cond, other_field, stat), 64)))
        dyn = E('add', (E('select', (cond, this_field, stat), 64), E('param', 3, 64, False, prim('long'))), 64)
        self.assertIsNone(x.fork(dyn))


class MergedShiftedTests(unittest.TestCase):
    def test_trying_a_merge_does_not_force_two_halves_to_be_a_double(self):
        t = Type('def', 'Sample', 0, value=True)
        q, b = Block(0), Block(1)
        q.index, b.index = 0, 1
        q.done, q.live, b.preds = True, {1}, [q]
        pair = E('cat', (E('param', 0, 32), E('param', 1, 32)), 64)
        phi = E('phi', {'kind': 'whole', 'args': [(q, pair)]}, 64)
        phi.block = b
        value = E('float', (phi,), 64, True)
        made = E('make', (t, ((((0, t),), value),)), 0, False, t)
        b.term = ('return', made)
        x = object.__new__(lift.Lifter)
        x.b, x.blocks, x.reached = b, [b], {1}
        x.s, x.late, x.seq = SimpleNamespace(regular=lambda u: u), float('inf'), 0
        x.merged()
        self.assertEqual(made.op, 'make')
        self.assertEqual(q.stmts, [])

    def test_merged_joins_byte_slices_of_phi_into_local(self):
        st = Type('def', 'Bytes4', 0, value=True)
        byte_t = prim('byte')
        shapes = object.__new__(Shapes)
        shapes.regular = lambda t: t
        shapes.simple = lambda t: t.name if t.kind == 'prim' else None
        shapes.reference = lambda t: False
        shapes.struct = lambda t: t is st
        shapes.empty = lambda t: False
        shapes.leaves = lambda t: [(i, 1, ((i, st),), byte_t) for i in range(4)] if t is st else [(0, 1, (), t)]
        shapes.measure = lambda t: (4, 1) if t is st else (1, 1)
        q0, q1, b = Block(0), Block(1), Block(2)
        for bl in (q0, q1, b):
            bl.index = bl.at
            bl.stmts = []
            bl.term = ('return', None)
        q0.done = q1.done = True
        q0.live = q1.live = {2}
        b.preds = [q0, q1]
        v0 = E('param', 0, 32, False, st)
        v1 = E('param', 1, 32, False, st)
        phi = E('phi', {'kind': 'whole', 'args': [(q0, v0), (q1, v1)]}, 32)
        phi.block = b
        rows = tuple((((i, st),), tr(phi if i == 0 else E('shr', (phi, const(8 * i, 8)), 32), 8)) for i in range(4))
        mk = E('make', (st, rows), 0, False, st)
        mk.block, mk.seq = b, 1
        use = E('store', ('local', 99, st, (), mk), 0, False, st)
        use.block, use.seq = b, 2
        b.stmts = [use]
        x = object.__new__(lift.Lifter)
        x.s = shapes
        x.b = b
        x.seq = 0
        x.blocks = [q0, q1, b]
        x.reached = {0, 1, 2}
        x.vars = []
        x.late = float('inf')
        x.var_struct = lambda t: False
        x.type_of_path = lambda t, p: byte_t
        x.natural = lambda t: (8, False)
        x.copied_whole = lambda t, rs: v0 if all(r[1].a[0] is v0 or (r[1].op == 'tr' and r[1].a[0] is v0) or (r[1].op == 'tr' and r[1].a[0].op == 'shr' and r[1].a[0].a[0] is v0) for r in rs) else v1
        x.merged()
        self.assertEqual(real_val := use.a[4], use.a[4])
        self.assertEqual(real_val.op, 'same')
        self.assertEqual(real_val.a.op, 'load')
        self.assertEqual(real_val.a.a[0], 'local')
        self.assertEqual(len(x.vars), 1)
        self.assertEqual([s.op for s in q0.stmts], ['store'])
        self.assertEqual([s.op for s in q1.stmts], ['store'])


class SafeHandleAndIsTests(unittest.TestCase):
    def test_writer_object_excludes_is_result(self):
        cls = Type('def', 'Item', 0, value=False)
        shapes = object.__new__(Shapes)
        shapes.reference = lambda t: t is cls
        w = object.__new__(il.Writer)
        w.s = shapes
        e_is = E('is', (E('param', 0, 64, False, cls),), 1, False, cls)
        e_param = E('param', 0, 64, False, cls)
        self.assertFalse(w.object(e_is))
        self.assertTrue(w.object(e_param))

    def test_managed_form_unwraps_safehandle_handle_field(self):
        safe = Type('def', 'System.Runtime.InteropServices.SafeHandle', 0, value=False)
        sub = Type('def', 'NativeHandle', 1, value=False)
        other = Type('def', 'Other', 2, value=False)
        shapes = object.__new__(Shapes)
        shapes.derives = lambda a, b: a == b or (a == sub and b.name == 'System.Runtime.InteropServices.SafeHandle')
        x = object.__new__(lift.Lifter)
        x.s = shapes
        x.p = SimpleNamespace(find={'System.Runtime.InteropServices.SafeHandle': 0}, w=8)
        x.m = SimpleNamespace(fields=[SimpleNamespace(name='handle')], string=lambda s: s)
        x.equal = lambda a, b: a is b or a == b
        h = E('param', 0, 64, False, sub)
        ld = E('load', ('obj', h, None, ((0, safe),)), 64, False, prim('System.IntPtr'))
        self.assertIs(x.managed_form(ld, sub), h)
        self.assertIs(x.managed_form(ld, safe), h)
        self.assertIs(x.managed_form(ld, other), ld)


class SpillVarTests(unittest.TestCase):
    def _lifter(self):
        tv = Type('var', 'T', 0)
        inst = Type('inst', 'Box`1', 0, args=(prim('int'),), value=True)
        shapes = object.__new__(Shapes)
        shapes.struct = lambda t: t is inst
        shapes.measure = lambda t: (8, 8)
        shapes.leaves = lambda t: [(0, 8, (), prim('long'))]
        x = object.__new__(lift.Lifter)
        x.s = shapes
        x.wanted = set()
        x.homes = {}
        x.homeless = set()
        x.housed = {}
        x.changed = False
        x.lent = []
        x.trys = []
        x.vars = []
        x.b = Block(0)
        x.b.stmts = []
        x.seq = 0
        x.var_struct = lambda t: False
        x.stack_load = lambda off, n: E('undef', 'x', 8 * n)
        x.emit = lambda e: e
        return x, tv, inst

    def test_spill_narrows_non_struct_var_and_avoids_inst_collision(self):
        x, tv, inst = self._lifter()
        x.spill(0x20, tv)
        self.assertNotIn(0x20, x.homes)
        x.spill(0x20, tv, keep=True)
        self.assertEqual(x.homes.get(0x20), tv)
        x.homes[0x20] = tv
        x.leave_home = lambda o: x.homes.pop(o, None)
        x.spill(0x20, inst)
        self.assertEqual(x.homes.get(0x20), inst)

    def test_two_halves_of_a_double_are_reported_and_what_is_unknown_is_left_out(self):
        x, _, _ = self._lifter()
        double = prim('double')
        x.s.struct, x.s.empty, x.s.reference = (lambda t: False), (lambda t: False), (lambda t: False)
        x.s.leaves = lambda t: [(0, 8, (), double)]
        x.natural = lambda t: (64, True)
        x.leftover = lambda v, t: False
        low, high = E('param', 0, 32), E('param', 1, 32)
        x.stack_load = lambda off, n: E('cat', (low, high), 64)
        with self.assertRaises(machine.Halves):                              # the next pass joins them; a 0 in their place would be wrong
            x.spill(0x20, double)

        def unknown(off, n):
            raise lift.Unknown('nothing there')
        x.stack_load = unknown
        x.spill(0x20, double)
        self.assertEqual(x.b.stmts, [])


class ProvenRaiseTests(unittest.TestCase):
    def _lifter(self):
        exc = Type('def', 'System.Exception', 0, value=False)
        op_exc = Type('def', 'System.OperationCanceledException', 1, value=False)
        arg_exc = Type('def', 'System.ArgumentException', 2, value=False)
        other = Type('def', 'Holder', 3, value=False)
        shapes = object.__new__(Shapes)
        shapes.reference = lambda t: True
        def derives(a, b):
            if a == b:
                return True
            return a in (op_exc, arg_exc) and b == exc
        shapes.derives = derives
        shapes.common = lambda a, b: a if a == b else (exc if derives(a, exc) and derives(b, exc) else prim('object'))
        x = object.__new__(lift.Lifter)
        x.s = shapes
        x.equal = lambda a, b: a is b or a == b
        x.known_reached = lambda dst, q: (q.index,)
        return x, exc, op_exc, arg_exc, other

    def test_proven_type_single_and_multi_way_and_refuses_unproven(self):
        x, exc, op_exc, arg_exc, other = self._lifter()
        err = E('load', ('obj', E('param', 0, 64, False, other), None, ((0, other),)), 64, False, prim('object'))
        b0, b1, b_throw = Block(0), Block(1), Block(2)
        for i, bl in enumerate((b0, b1, b_throw)):
            bl.index = i
            bl.done = True
            bl.sure = []
            bl.preds = []
        b0.term = ('if', E('is', (err,), 1, False, op_exc), b_throw, Block(3))
        b1.term = ('if', E('is', (err,), 1, False, arg_exc), b_throw, Block(4))
        b_throw.term = ('stop',)
        b_throw.preds = [b0]
        x.b = b_throw
        x.facts = lambda b: []
        self.assertEqual(x.proven_type(err, exc), op_exc)
        b_throw.preds = [b0, b1]
        self.assertEqual(x.proven_type(err, exc), exc)
        # Negated check does not prove System.Exception.
        b0.term = ('if', E('is', (err,), 1, False, op_exc), Block(5), b_throw)
        b_throw.preds = [b0]
        self.assertIsNone(x.proven_type(err, exc))
        # A phi combining an is-proven load and a newobj Exception proves common Exception.
        inv_exc = E('newobj', (0, arg_exc, ()), 64, False, arg_exc)
        b_phi = Block(7)
        b_phi.index = 7
        b_phi.done = True
        b_phi.sure = []
        b_phi.preds = [b0, b1]
        b0.term = ('if', E('is', (err,), 1, False, op_exc), b_phi, Block(6))
        b1.term = ('jump', b_phi)
        phi = E('phi', {'kind': 'whole', 'args': [(b0, err), (b1, inv_exc)]}, 64)
        phi.block = b_phi
        self.assertEqual(x.proven_type(phi, exc, b_phi), exc)
        bad_phi = E('phi', {'kind': 'whole', 'args': [(b0, err), (b1, E('param', 1, 64, False, prim('object')))]}, 64)
        bad_phi.block = b_phi
        self.assertIsNone(x.proven_type(bad_phi, exc, b_phi))


class ArrangeLoopTests(unittest.TestCase):
    def test_irreducible_loop_excludes_unreachable_preheader(self):
        b0, pre, b1, b2, end = (Block(i) for i in range(5))
        b0.next = [pre, b2]
        pre.next = [b1]
        b1.next = [b2, end]
        b2.next = [b1]
        end.next = []
        for bl in (b0, pre, b1, b2, end):
            bl.code = []
            bl.end = ('ret',) if not bl.next else ('jump', bl.next[0].at)
            bl.kind = None
            bl.part = None
        x = object.__new__(x64.X64)
        x.one_door = False
        x.trys = []
        x.quiet = set()
        x.written = lambda b: set()
        x.whole_numbers = lambda: None
        x.whole_again = lambda: None
        x.this_aside = lambda: None
        x.read_at_once = lambda: None
        x.arrange(b0)
        # Walk from b2 back to b1 must stay inside blocks reachable from b1/b2.
        loop = b1.loop or b2.loop
        self.assertIsNotNone(loop)
        self.assertNotIn(b0, loop)
        self.assertNotIn(pre, loop)

    def test_single_entry_distinguishes_live_and_dead_second_entry(self):
        b_out, b1, b2 = Block(0), Block(1), Block(2)
        b_out.index, b1.index, b2.index = 0, 1, 2
        b1.loop = {b1, b2}
        b1.preds = [b_out, b2]
        b2.preds = [b_out, b1]
        b_out.done = True
        b_out.live = {1, 2}
        x = object.__new__(lift.Lifter)
        self.assertFalse(x.single_entry(b1))
        b_out.live = {1}
        self.assertTrue(x.single_entry(b1))

    def test_inner_irreducible_loop_excludes_outer_header(self):
        outer, pre, inner, other, end = (Block(i) for i in range(5))
        outer.next = [pre, other]
        pre.next = [inner]
        inner.next = [other, end]
        other.next = [inner, outer]
        end.next = []
        for bl in (outer, pre, inner, other, end):
            bl.code = []
            bl.end = ('ret',) if not bl.next else ('jump', bl.next[0].at)
            bl.kind = None
            bl.part = None
        x = object.__new__(x64.X64)
        x.one_door = False
        x.trys = []
        x.quiet = set()
        x.written = lambda b: set()
        x.whole_numbers = lambda: None
        x.whole_again = lambda: None
        x.this_aside = lambda: None
        x.read_at_once = lambda: None
        x.arrange(outer)
        self.assertIsNotNone(inner.loop)
        self.assertNotIn(outer, inner.loop)
        self.assertNotIn(pre, inner.loop)


if __name__ == '__main__':
    unittest.main()
