"""Unit tests for small parts of the Il2Cpp pipeline and package table scripts."""
import collections, json, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for p in (ROOT, ROOT / 'il2cpp', HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import assembly, guards, il, lift, package_table, package_versions, x64  # noqa: E401,E402
from machine import Block, E, const, fconst, tr  # noqa: E402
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


if __name__ == '__main__':
    unittest.main()
