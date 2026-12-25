"""Original releases in place of library DLLs. Everything here is made up on the spot."""
import io, json, sys, tarfile, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import libraries as L  # noqa: E402
import project_files as pf  # noqa: E402
import scripts  # noqa: E402


def method(name, *body, returns='void', flags='public'):
    head = f'.method {flags} hidebysig \n instance {returns} {name} () cil managed \n'
    return head + '{\n' + ''.join(f'IL_{n:04x}: {x}\n' for n, x in enumerate((*body, 'ret'))) + f'}} // end of method C::{name}\n'


def cls(name, *members, base='[mscorlib]System.Object', kind=''):
    return f'.class public auto ansi {kind}{name}\n extends {base}\n{{\n' + ''.join(members) + f'}} // end of class {name}\n'


FIELD = '.field private int32 count\n'
STORE = ('ldarg.0', 'ldc.i4.5', 'stfld int32 Toy.C::count')
SAY = ('ldstr "hello"', 'call void [UnityEngine]UnityEngine.Debug::Log(object)')


def compare(game, built, exact=False, woven=None):
    game, built = L.parse(game), L.parse(built)
    bodies = L.Bodies([built])
    if woven:
        woven.learn(game, bodies)
    return L.differences(game, built, bodies, exact, woven)


class Comparison(unittest.TestCase):
    def test_the_same_code_has_no_differences(self):
        a = cls('Toy.C', FIELD, method('Run', *STORE, *SAY))
        self.assertEqual(compare(a, a, True)[0], [])

    def test_what_the_build_dropped_is_only_counted(self):
        wrong, _, count = compare(cls('Toy.C', method('Run', *SAY)), cls('Toy.C', FIELD, method('Run', *SAY), method('Unused')))
        self.assertEqual((wrong, count['missing methods'], count['missing fields']), ([], 1, 1))

    def test_what_the_release_lacks_is_named(self):
        game = cls('Toy.C', FIELD, '.field public string extra\n', method('Run'), method('More')) + cls('Toy.D')
        wrong = '; '.join(compare(game, cls('Toy.C', FIELD, method('Run')))[0])
        for name in ('field Toy.C::extra', 'method Toy.C::More', 'type Toy.D'):
            self.assertIn(name, wrong)

    def test_order_of_saved_fields_and_values_of_constants_count(self):
        a, b = '.field public int32 a\n', '.field public int32 b\n'
        self.assertIn('another order', compare(cls('Toy.C', a, b), cls('Toy.C', b, a))[0][0])
        constant = '.field public static literal int32 Size = int32({})\n'
        self.assertIn('Size', compare(cls('Toy.C', constant.format(2)), cls('Toy.C', constant.format(3)))[0][0])

    def test_another_string_is_a_difference(self):
        wrong = compare(cls('Toy.C', method('Run', 'ldstr "new"')), cls('Toy.C', method('Run', 'ldstr "old"')))[0]
        self.assertEqual(len(wrong), 2)

    def test_a_method_put_into_its_caller_is_followed(self):
        built = cls('Toy.C', FIELD, method('Run', 'ldarg.0', 'call instance void Toy.C::Set()'), method('Set', *STORE))
        self.assertEqual(compare(cls('Toy.C', FIELD, method('Run', *STORE), method('Set', *STORE)), built)[0], [])
        self.assertTrue(compare(cls('Toy.C', FIELD, method('Run', *STORE), method('Set', *STORE)), built, True)[0])

    def test_numbers_from_machine_code_decide_nothing(self):
        wrong, open_, _ = compare(cls('Toy.C', method('Run', 'ldc.i4.7')), cls('Toy.C', method('Run', 'ldc.i4.8')))
        self.assertEqual(wrong, [])
        self.assertEqual(len(open_['numbers']), 2)
        self.assertTrue(compare(cls('Toy.C', method('Run', 'ldc.i4.7')), cls('Toy.C', method('Run', 'ldc.i4.8')), True)[0])

    def test_a_body_that_was_not_recovered_is_not_compared(self):
        wrong, _, count = compare(cls('Toy.C', method('Run', f'ldstr "{L.UNREAD}: no"')), cls('Toy.C', method('Run', *SAY)))
        self.assertEqual((wrong, count['bodies not recovered']), ([], 1))

    def test_lambdas_belong_to_the_method_that_makes_them(self):
        def lambdas(text):
            inner = cls("nested private auto ansi '<>c'", method("'<Run>b__0'", f'ldstr "{text}"')).replace('public auto ansi ', '')
            return cls('Toy.C', inner, method('Run', "ldftn instance void Toy.C/'<>c'::'<Run>b__0'()"))
        self.assertEqual(compare(lambdas('a'), lambdas('a'))[0], [])
        self.assertTrue(compare(lambdas('a'), lambdas('b'))[0])

    def test_added_code_is_told_by_the_generators_own_names(self):
        woven = L.Woven(['var a = "UserCode_"; var b = $"Added{x}"; var c = "MadeByGenerator";'])
        built = cls('Toy.C', method('Fire', *SAY))
        game = cls('Toy.C', method('Fire', 'ldstr "stub"'), method('UserCode_Fire', *SAY), method('MadeByGenerator'))
        wrong, _, count = compare(game, built, woven=woven)
        self.assertEqual((wrong, count['woven methods']), ([], 2))
        self.assertTrue(compare(game, built)[0])
        self.assertTrue(compare(cls('Toy.C', method('Fire', *SAY), method('Other')), built, woven=woven)[0])


def against(game, built, *outside):
    """compare() with an engine whose types are found by name, as for a game compiled to machine code."""
    game, built = L.parse(game), L.parse(built)
    engine = L.parse(''.join(outside))
    bodies = L.Bodies([built], lambda name: [engine[name]] if name in engine else ())
    return L.differences(game, built, bodies, False, None)


def engine(name, *members):
    return cls(name, *members)


def icall(name, flags='public'):
    return f'.method {flags} hidebysig \n instance void {name} () cil managed internalcall \n{{\n}} // end of method E::{name}\n'


def run(*calls, name='Run'):
    return cls('Toy.C', method(name, *(f'call instance void Toy.E::{c}()' for c in calls)))


class Outside(unittest.TestCase):
    def test_another_call_into_the_engine_is_a_difference(self):
        e = engine('Toy.E', icall('Get'), icall('TryGet'))
        wrong = '; '.join(against(run('Get'), run('TryGet'), e)[0])
        self.assertIn('only the game calls Toy.E::Get', wrong)
        self.assertIn('only the release calls Toy.E::TryGet', wrong)

    def test_an_engine_method_put_into_the_library_is_followed(self):
        e = engine('Toy.E', method('Helper', 'ldarg.0', 'call instance void Toy.E::Native()'), icall('Native'))
        self.assertEqual(against(run('Native'), run('Helper'), e)[:2], ([], {}))

    def test_what_cannot_be_decided_is_named(self):
        e = engine('Toy.E', icall('Draw', 'public virtual'))
        wrong, open_, _ = against(run(), run('Draw'), e)
        self.assertEqual(wrong, [])
        self.assertIn('Toy.E::Draw only in the release (virtual)', open_['calls'][0])

    def test_another_number_for_the_same_field_is_a_difference(self):
        def store(n):
            return cls('Toy.C', FIELD, method('Run', 'ldarg.0', f'ldc.i4.s {n}', 'stfld int32 Toy.C::count'))
        self.assertIn('is given 40 in the game, 30 in the release', compare(store(40), store(30))[0][0])

    def test_members_that_cannot_have_been_dropped(self):
        def write(name):
            return (f'.method public hidebysig static \n void {name} (\n class Toy.W w,\n int32 v\n ) cil managed \n'
                    f'{{\nIL_0000: ret\n}} // end of method E::{name}\n')
        game = cls('Toy.E', write('A'), write('B'), write('C'))
        built = cls('Toy.E', write('A'), write('B'), write('C'), write('D'))
        registered = {('Toy.E', n, 2) for n in 'ABC'}
        woven = L.Woven([])
        bodies = L.Bodies([L.parse(built)])
        needed, rest = L.stripped(L.parse(game), L.parse(built), bodies, woven, registered)
        self.assertEqual((list(needed), rest), (['Toy.E::D'], []))
        needed, rest = L.stripped(L.parse(game), L.parse(built), bodies, woven, set())
        self.assertEqual((needed, rest), ({}, ['Toy.E::D']))

    def test_what_the_releases_own_code_calls_is_there(self):
        game = cls('Toy.C', method('Run'))
        built = cls('Toy.C', method('Run', 'call void Toy.C::New()'), method('New', *SAY))
        needed, _ = L.stripped(L.parse(game), L.parse(built), L.Bodies([L.parse(built)]), None, set())
        self.assertIn('Toy.C::Run calls it', needed['Toy.C::New'])

    def test_of_several_releases_the_one_with_fewest_open_points_is_taken(self):
        class Choice(L.Originals):
            def __init__(self):
                self.definitions = [L.Definition.__new__(L.Definition) for _ in 'ab']
                for d, r in zip(self.definitions, ('a.zip', 'b.zip')):
                    d.name, d.release = 'Toy', r

            def evaluate(self, candidates):
                d, = self.definitions
                self.result = {'Toy': (d, None, [])}
                self.details = {'Toy': {'undecided calls': ['x'] * (3 if d.release == 'a.zip' else 1)}}
                return self.result
        d, _, notes = Choice().choose(['Toy'])['Toy']
        self.assertEqual(d.release, 'b.zip')
        self.assertIn('b.zip: 1 pass, 1 open points (a.zip: 1 pass, 3 open points)', notes[0])


class Releases(unittest.TestCase):
    def test_unitypackage_zip_and_folder_give_project_paths(self):
        with tempfile.TemporaryDirectory() as d:
            with tarfile.open(Path(d, 'toy.unitypackage'), 'w:gz') as t:
                for name, data in (('pathname', b'Assets/Toy/A.cs\n00'), ('asset', b'class A {}'), ('asset.meta', b'guid: ' + b'1' * 32)):
                    info = tarfile.TarInfo(f'aaaa/{name}')
                    info.size = len(data)
                    t.addfile(info, io.BytesIO(data))
            files = L.read(Path(d, 'toy.unitypackage'))
            self.assertEqual(L.meta_guid(files, 'Assets/Toy/A.cs'), '1' * 32)
            Path(d, 'folder', 'Toy-1.0', 'lib').mkdir(parents=True)
            Path(d, 'folder', 'Toy-1.0', 'lib', 'B.cs').write_text('class B {}')
            self.assertEqual(list(L.read(Path(d, 'folder'))), ['Assets/lib/B.cs'])

    def test_paths_that_leave_the_project_are_refused(self):
        with tempfile.TemporaryDirectory() as d:
            with tarfile.open(Path(d, 'bad.unitypackage'), 'w:gz') as t:
                for name, data in (('pathname', b'Assets/../../x'), ('asset', b'')):
                    info = tarfile.TarInfo(f'aaaa/{name}')
                    info.size = len(data)
                    t.addfile(info, io.BytesIO(data))
            with self.assertRaises(SystemExit):
                L.read(Path(d, 'bad.unitypackage'))

    def test_symbols_and_version_ranges_of_unity(self):
        have = L.defines('2020.3.18f1', True)
        self.assertIn('UNITY_2020_3_OR_NEWER', have)
        self.assertNotIn('UNITY_2021_1_OR_NEWER', have)
        self.assertNotIn('UNITY_EDITOR', have)
        self.assertTrue(L.in_range('2020.3.18f1', '2019.1'))
        self.assertFalse(L.in_range('1.5.0', '[2.0,3.0)'))
        self.assertTrue(L.holds('!A || B', {'A', 'B'}))

    def test_the_release_goes_into_the_project_with_its_guids(self):
        asmdef = json.dumps({'name': 'Toy', 'references': ['Missing', 'GUID:' + '9' * 32]}).encode()
        meta = lambda c: f'fileFormatVersion: 2\nguid: {c * 32}\nMonoImporter:\n  executionOrder: 0\n'.encode()
        files = {'Assets/Toy/Toy.asmdef': asmdef, 'Assets/Toy/Toy.asmdef.meta': meta('2'), 'Assets/Toy/Thing.cs': b'namespace Toy\n{\n\tpublic class Thing\n\t{\n\t\tconst string Library = "other";\n\t}\n}\n', 'Assets/Toy/Thing.cs.meta': meta('3'),
                 'Assets/Toy/LICENSE': b'free', 'Assets/Toy/Plugins/toy.dll': b'MZ native',
                 'Assets/Toy/Plugins/libtoy.so': b'ELF', 'Assets/Toy/Plugins/toy.bundle/Contents/MacOS/toy': b'mach',
                 'Assets/Beside/libother.so': b'ELF', 'Assets/Beside/libunnamed.so': b'ELF'}
        with tempfile.TemporaryDirectory() as d:
            code = object.__new__(scripts.Scripts)
            code.managed, code.w, code.refs, code.fate, code.monos = Path(d), pf.Writer(Path(d, 'project')), {}, {}, [('Toy', 'Toy', 'Thing', -5)]
            originals = object.__new__(L.Originals)
            originals.code, originals.definitions, originals.weavers = code, L.definitions('toy.zip', files), {}
            toy = originals.definitions[0]
            originals.result = {'Toy': (toy, None, [])}
            originals.install(native_files={'toy.dll'})
            self.assertEqual(code.refs['Toy', 'Toy', 'Thing'], '{fileID: 11500000, guid: %s, type: 3}' % ('3' * 32))
            self.assertIn('executionOrder: -5', (code.w.root / 'Assets/Toy/Thing.cs.meta').read_text())
            self.assertEqual(json.loads((code.w.root / 'Assets/Toy/Toy.asmdef').read_text())['references'], ['GUID:' + '9' * 32])
            self.assertTrue((code.w.root / 'Assets/Toy/LICENSE').exists())
            self.assertFalse((code.w.root / 'Assets/Toy/Plugins/toy.dll').exists())
            self.assertTrue((code.w.root / 'Assets/Toy/Plugins/libtoy.so').exists())                      # the game's build is for Windows and has none
            self.assertTrue((code.w.root / 'Assets/Toy/Plugins/toy.bundle/Contents/MacOS/toy').exists())
            self.assertTrue((code.w.root / 'Assets/Beside/libother.so').exists())
            self.assertFalse((code.w.root / 'Assets/Beside/libunnamed.so').exists())
            self.assertEqual(originals.native, ['libother.so', 'libtoy.so', 'toy'])
        for given in ((), {'toy.dll'}):                                         # left out by the user, whether the game has it as well or not
            with tempfile.TemporaryDirectory() as d:
                code.w, code.refs, code.fate = pf.Writer(Path(d, 'project')), {}, {}
                originals.install(skip_plugins={'toy.dll', 'toy.bundle'}, native_files=given)
                self.assertFalse((code.w.root / 'Assets/Toy/Plugins/toy.dll').exists())
                self.assertFalse((code.w.root / 'Assets/Toy/Plugins/toy.bundle/Contents/MacOS/toy').exists())
                self.assertTrue((code.w.root / 'Assets/Toy/Plugins/libtoy.so').exists())
            self.assertEqual(originals.about(toy), (None, 'Assets/Toy/LICENSE'))


if __name__ == '__main__':
    unittest.main()
