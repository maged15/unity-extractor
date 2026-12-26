"""Machine code of real compilers, recovered and run: it must return what the processor returned. `il2cpp_fuzz/run.py --record` writes the methods."""
import base64, functools, json, sys, tempfile, unittest, zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import forged  # noqa: E402


@functools.cache
def builds():
    """[(what the file says of a build, {method: what came back})]"""
    out = []
    for build in json.loads(Path(__file__).with_name('il2cpp_code.json').read_text(encoding='utf-8')):
        parts = [(a, zlib.decompress(base64.b64decode(b)), code) for a, b, code in build['parts']]
        with tempfile.TemporaryDirectory() as d:
            out.append((build, forged.recovered([m[:4] for m in build['methods']], parts, d)))
    return out


def bodies():
    return [(m[4], build['compiler'], got[m[0]]) for build, got in builds() for m in build['methods']]


class SameNumbers(unittest.TestCase):
    def test_recorded_methods(self):
        for build, bodies in builds():
            for name, returns, args, _, source, rows in build['methods']:
                with self.subTest(compiler=build['compiler'], method=f'{returns} ({", ".join(args)}) {source[:300]}'):
                    self.assertIsInstance(bodies[name], tuple)
                    for given, want in rows:
                        got = forged.run(bodies[name], returns, args, given)
                        self.assertTrue(forged.same(returns, got, want), f'{[hex(x) for x in given]}: {got:#x} instead of {want:#x}')


class Readable(unittest.TestCase):
    PLAIN = ('return a / 7;', 'return a % 360;', 'return a / 2;', 'return a % 2;', 'return a / 8;', 'return a % 8;', 'return a / -7;', 'return a / 3;', 'return (a % 3600) / 60;', 'return a / 60 % 60;',
             'return (int32_t)(a / 14);', 'return a % 1000 / 100;', 'return a / 10;', 'return a / 100;', 'return a % 60;', 'return (int32_t)(a / 10000000 % 60);', 'return a % 7 == 0;', 'return a % 12 == 0;')

    def test_divisions_come_back_as_divisions(self):
        """Compilers write them as products with large numbers and shifts; so much of it is in games that few would read the code."""
        seen = set()
        for source, compiler, body in bodies():
            if source in self.PLAIN and compiler in ('clang -O2', 'gcc -O2'):
                seen.add(source)
                with self.subTest(compiler=compiler, source=source):
                    self.assertLessEqual({op for op in forged.operations(body[0])} & {0x5a, 0x62, 0x63, 0x64}, set())
        self.assertEqual(seen, set(self.PLAIN))

    def test_floats_are_not_read_through_pointers(self):
        for source, compiler, body in bodies():
            if source.startswith(('float x = b;', 'switch (a) { case 0: return 1.5f')):
                with self.subTest(compiler=compiler, source=source):
                    self.assertFalse(set(forged.operations(body[0])) & set(forged.LOAD))


class Processor(unittest.TestCase):
    """The small processor that runs the recovered code is as strict as .NET."""
    def test_what_dotnet_refuses(self):
        for code, stack in (('1a1b2a', 32), ('1a212c01000000000000582a', 32), ('1a1b582a', 1), ('22000000006a1b582a', 32)):
            with self.assertRaises(forged.Wrong):
                forged.run((bytes.fromhex(code), stack, []), 'int', [], [])

    def test_numbers(self):
        run = lambda code, returns='int', types=(), args=(): forged.run((bytes.fromhex(code), 8, []), returns, types, args)
        self.assertEqual(run('1a1b582a'), 9)
        self.assertEqual(run('02185b2a', args=[0xfffffff9], types=['int']), 0xfffffffd)                 # -7 / 2
        self.assertEqual(run('02185c2a', args=[0xfffffff9], types=['int']), 0x7ffffffc)
        self.assertEqual(run('026b2a', 'float', ['long'], [0x1000001]), 0x4b800000)                     # halfway goes to the even one
        self.assertEqual(run('0202fe012a', 'bool', ['float'], [0x7fc00000]), 0)


if __name__ == '__main__':
    unittest.main()
