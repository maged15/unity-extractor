"""Builds small C# cases with Il2Cpp, recovers them with a given version of the tool and runs original and recovered
beside each other. Needs a Unity editor with Linux Il2Cpp support, clang and dotnet, so it is not part of the unit tests.
"""
import argparse, concurrent.futures, functools, glob, hashlib, json, os, shutil, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENV = dict(os.environ, DOTNET_ROLL_FORWARD='Major', DOTNET_CLI_TELEMETRY_OPTOUT='1')
INPUTS = [*range(40), *range(100, 125), -1, -2, 255, 1000, 2147483647, -2147483648]


class Failed(Exception):
    pass


def call(args, log=None, cwd=None):
    p = subprocess.run([str(a) for a in args], capture_output=True, text=True, errors='replace', env=ENV, cwd=cwd)
    out = p.stdout + p.stderr
    if log:
        log.write_text(out)
    if p.returncode:
        raise Failed(f'{Path(str(args[0])).name} exit {p.returncode}' + (f', see {log}' if log else f': {out[-2000:]}'))
    return out


def editor(given):
    """The Data folder of an editor that can build Il2Cpp for Linux."""
    fits = lambda d: (d / 'il2cpp/build/deploy/il2cpp').exists() and (d / 'MonoBleedingEdge/lib/mono/unityaot-linux').is_dir()
    given = given or os.environ.get('UNITY_EDITOR')
    if given:
        found = [d for d in (Path(given), Path(given) / 'Data', Path(given) / 'Editor/Data') if fits(d)]
    else:
        places = ('~/Unity/Hub/Editor/*/Editor/Data', '/opt/unity*/Editor/Data', '/opt/Unity*/Editor/Data', '/opt/unity*/editors/*/Editor/Data')
        found = [Path(d) for p in places for d in sorted(glob.glob(os.path.expanduser(p)), reverse=True) if fits(Path(d))]
    if not found:
        raise Failed('no Unity editor with Linux Il2Cpp support found; give --editor or set UNITY_EDITOR')
    return found[0]


@functools.cache
def runner(work):
    """Runner.cs compiled against the installed .NET runtime, again only when it changes."""
    if not shutil.which('dotnet'):
        raise Failed('dotnet is not installed')
    name, version, at = max((l.split(' ', 2) for l in call(['dotnet', '--list-runtimes']).splitlines() if l.startswith('Microsoft.NETCore.App ')),
                            key=lambda r: [int(x) for x in r[1].split('-')[0].split('.')])
    at = Path(at.strip('[]'))
    out = work / f'runner-{digest_of(HERE / "Runner.cs")}-{version}'
    sdk = sorted(glob.glob(str(at.parent.parent / 'sdk/*/Roslyn/bincore/csc.dll')))
    csc = ['dotnet', sdk[-1] if sdk else editor(None) / 'DotNetSdkRoslyn/csc.dll', '-nologo', '-nostdlib', '-noconfig', '-optimize+',
           *(f'-r:{f}' for f in (at / version).glob('*.dll') if f.name.startswith(('System.', 'netstandard', 'mscorlib')))]
    if not (out / 'Runner.runtimeconfig.json').exists():
        out.mkdir(parents=True, exist_ok=True)
        call([*csc, f'-out:{out / "Runner.dll"}', HERE / 'Runner.cs'])
        options = {'tfm': f'net{version.split(".")[0]}.0', 'framework': {'name': name, 'version': version}}
        (out / 'Runner.runtimeconfig.json').write_text(json.dumps({'runtimeOptions': options}))
    return out / 'Runner.dll', csc


def digest_of(*files):
    h = hashlib.sha256()
    for f in files:
        h.update(f.name.encode() + b'\0' + f.read_bytes())
    return h.hexdigest()[:12]


def compile_native(jobs, sources, objects, flags, include):
    """Objects named after their source and the command; those already there are kept."""
    objects.mkdir(parents=True, exist_ok=True)

    def one(src):
        compiler = ['clang', '-std=c11'] if src.suffix == '.c' else ['clang++', '-std=c++11']
        command = [*compiler, '-O2', '-fwrapv', '-fPIC', '-fvisibility=hidden', '-fno-strict-aliasing', '-ffunction-sections', '-w', '-c', *flags, *include, src]
        o = objects / f'{hashlib.md5(" ".join(map(str, command)).encode()).hexdigest()[:12]}_{src.name}.o'
        if not o.exists():
            call([*command, '-o', o.with_suffix('.part')])
            o.with_suffix('.part').rename(o)
        return o

    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        return list(pool.map(one, sources))


def stamp_of_editor(data):
    """Path, and size and time of the converter: an editor updated in place builds anew."""
    s = (data / 'il2cpp/build/deploy/il2cpp').stat()
    return f'{data} {s.st_size} {s.st_mtime_ns}'


def build(case, work, data, jobs, keep=False):
    """case/{Lib,T}.cs -> original DLLs, GameAssembly.so and global-metadata.dat."""
    sources = [p for p in (case / 'Lib.cs', case / 'T.cs') if p.exists()]
    out = work / 'cases' / case.name
    stamp = digest_of(*sources, HERE / 'run.py') + ' ' + stamp_of_editor(data)
    if not keep and (out / 'stamp').exists() and (out / 'stamp').read_text() == stamp:
        return out
    for tool in ('clang', 'clang++', 'strip', 'dotnet'):
        if not shutil.which(tool):
            raise Failed(f'{tool} is not installed')
    shutil.rmtree(out, ignore_errors=True)
    orig = out / 'orig'
    orig.mkdir(parents=True)
    mono, il2cpp = data / 'MonoBleedingEdge/lib/mono/unityaot-linux', data / 'il2cpp'
    dlls = []
    for src in sources:
        dll = orig / ('Lib.dll' if src.name == 'Lib.cs' else 'Assembly-CSharp.dll')
        call(['dotnet', data / 'DotNetSdkRoslyn/csc.dll', '-nologo', '-nostdlib', '-noconfig', '-target:library', '-optimize+', '-deterministic',
              '-nowarn:0162,0219,0168,0414,0649,0169', *(f'-r:{mono / n}' for n in ('mscorlib.dll', 'System.dll', 'System.Core.dll')), *(f'-r:{d}' for d in dlls), f'-out:{dll}', src],
             log=out / f'csc-{dll.stem}.log')
        dlls.append(dll)
    (out / 'link.xml').write_text('<linker>' + ''.join(f'<assembly fullname="{d.stem}" preserve="all"/>' for d in dlls) + '</linker>')
    deploy = il2cpp / 'build/deploy'
    call([deploy / 'UnityLinker', *(f'--include-assembly={d}' for d in dlls), f'--include-link-xml={out / "link.xml"}',
          *(f'--allowed-assembly={f}' for f in (*dlls, *mono.glob('*.dll'), *mono.glob('Facades/*.dll'))), f'--out={out / "il"}',
          '--dotnetruntime=il2cpp', '--dotnetprofile=unityaot-linux', '--rule-set=Conservative', '--platform=LinuxDesktop',
          '--architecture=x64', '--use-editor-options'], log=out / 'linker.log')
    call([deploy / 'il2cpp', '--convert-to-cpp', f'--directory={out / "il"}', f'--generatedcppdir={out / "cpp"}', f'--data-folder={out / "data"}',
          '--emit-null-checks', '--enable-array-bounds-check', '--dotnetprofile=unityaot-linux', f'--jobs={jobs}'], log=out / 'convert.log')
    flags = ['-DBASELIB_INLINE_NAMESPACE=il2cpp_baselib', '-DRUNTIME_IL2CPP', '-DGC_NOT_DLL', '-DHAVE_BDWGC_GC=1', '-DIL2CPP_DEFAULT_DATA_DIR_PATH=Data',
             '-DNDEBUG', '-DIL2CPP_MONO_DEBUGGER_DISABLED', '-DIL2CPP_ENABLE_WRITE_BARRIERS=1', '-DIL2CPP_INCREMENTAL_TIME_SLICE=3', '-DNET_4_0']
    include = [f'-I{il2cpp / d}' for d in ('libil2cpp', 'libil2cpp/pch', 'external/baselib/Include', 'external/bdwgc/include', 'external/xxHash',
                                          'external/zlib', 'external/google', 'external/baselib/Platforms/Linux/Include')]
    runtime = sorted(f for f in (il2cpp / 'libil2cpp').rglob('*.cpp') if not {'Win32', 'OSX', 'Android'} & set(f.parts))
    objects = compile_native(jobs, runtime, work / f'runtime-{hashlib.md5(stamp_of_editor(data).encode()).hexdigest()[:8]}', flags, include)
    generated = sorted([*(out / 'cpp').glob('*.cpp'), *(out / 'cpp').glob('*.c')])
    objects += compile_native(jobs, generated, out / 'obj', flags, [f'-I{out / "cpp"}', *include])
    # never run, only read: what the engine would supply stays unresolved
    call(['clang++', '-shared', '-o', out / 'full.so', *objects, '-Wl,--gc-sections', '-Wl,--unresolved-symbols=ignore-all', '-lpthread', '-ldl', '-lrt'])
    call(['strip', '--strip-all', '-o', out / 'GameAssembly.so', out / 'full.so'])
    if not keep:
        (out / 'full.so').unlink()
        for d in ('il', 'obj', 'cpp'):
            shutil.rmtree(out / d)
    (out / 'stamp').write_text(stamp)
    return out


def recover(built, tool, jobs):
    """The built case through that version of the tool; the folder with the recovered DLLs."""
    script = tool.resolve() / 'il2cpp/managed.py'
    if not script.exists():
        raise Failed(f'{tool} holds no il2cpp/managed.py')
    out = built / f'rec-{hashlib.md5(str(tool.resolve()).encode()).hexdigest()[:8]}'
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir()
    names = sorted(f.name for f in (built / 'orig').glob('*.dll'))
    said = call([sys.executable, '-I', '-B', script, built / 'data/Metadata/global-metadata.dat', built / 'GameAssembly.so', out, jobs, *names],
                log=out / 'recover.log', cwd=out)
    _, listed, tail = said.partition('\nproblems\n')
    if not listed or tail.strip().splitlines()[:-1] or any(not (out / n).exists() for n in names):
        raise Failed(f'the tool reports problems, see {out / "recover.log"}')
    return out


def digest(dll, work):
    """{method: hash of its code, or 'STUB why'}."""
    return dict(l.rsplit('\t', 1) for l in call(['dotnet', runner(work)[0], 'digest', dll]).split('\n') if l)


def stubbed(hashes, method):
    return hashes.get(method, 'STUB').startswith('STUB')


def compare(built, work, dll, libs, inputs):
    """{entry: ('SAME' | 'STUB' | 'DIFF', detail)} for one recovered Assembly-CSharp beside the original."""
    results, start = {}, 0
    while True:
        p = subprocess.run(['dotnet', str(runner(work)[0]), 'compare', str(built / 'orig'), str(dll), str(libs), str(start), ','.join(map(str, inputs))],
                           capture_output=True, text=True, errors='replace', env=ENV)
        at, side, after, ended = None, '', None, False
        for line in p.stdout.split('\n'):
            kind, _, rest = line.partition(' ')
            if kind == 'AT':
                at = rest.split()
            elif kind == 'IN':
                side = rest
            elif kind == 'NEXT':
                after = int(rest)
            elif kind in ('SAME', 'STUB', 'DIFF'):
                name, _, detail = rest.partition('\t')
                results[name], at = (kind, detail), None
            elif kind == 'END':
                ended = True
        if ended and not p.returncode:
            return results
        if p.returncode == 3 and after is not None:
            start = after
            continue
        if not at:
            raise Failed(f'runner exit {p.returncode}: {p.stderr[-2000:]}')
        results[at[1]] = 'DIFF', f'the process died in the {side or "?"}: ' + p.stderr.strip().split('\n')[0][:200]  # a stack overflow
        start = int(at[0]) + 1


def cases(names):
    found = sorted(p for p in (HERE / 'cases').iterdir() if (p / 'T.cs').exists())
    if names:
        wanted = [Path(n).resolve() if (Path(n) / 'T.cs').exists() else HERE / 'cases' / n for n in names]
        missing = [str(p) for p in wanted if not (p / 'T.cs').exists()]
        if missing:
            raise Failed('no such case: ' + ', '.join(missing))
        found = wanted
    if not found:
        raise Failed('no cases')
    return found


def run(a):
    """The table; 0 all compared are equal, 1 a difference, 2 something could not be compared."""
    data = editor(a.editor)
    rows, notes, status = [], [], 0
    for case in cases(a.case):
        try:
            built = build(case, a.work, data, a.jobs)
            rec = recover(built, a.tool, a.jobs)
            orig = {f.name: digest(f, a.work) for f in (built / 'orig').glob('*.dll')}
            got = {n: digest(rec / n, a.work) for n in orig}
        except Failed as e:
            notes.append(f'{case.name}: {e}')
            status = 2
            continue
        with_lib = 'Lib.dll' in orig
        for variant, libs, names in [('original Lib', built / 'orig', ['Assembly-CSharp.dll'])] * with_lib + [('recovered Lib' if with_lib else '-', rec, sorted(orig))]:
            methods = [(n, m) for n in names for m in orig[n]]
            stubs = [(n, m, got[n].get(m, 'STUB missing')) for n, m in methods if stubbed(got[n], m)]
            try:
                results = compare(built, a.work, rec / 'Assembly-CSharp.dll', libs, a.inputs)
            except Failed as e:
                notes.append(f'{case.name} ({variant}): {e}')
                status = 2
                continue
            kinds = [k for k, _ in results.values()]
            compared = len(kinds) - kinds.count('STUB')
            rows.append((case.name, variant, len(kinds), compared, kinds.count('STUB'), kinds.count('DIFF'), f'{len(methods) - len(stubs)}/{len(methods)}'))
            for name, (kind, detail) in sorted(results.items()):
                if kind == 'DIFF':
                    k, *seen = detail.split('\t')
                    notes.append(f'{case.name} ({variant}) {name} differs, {k}' + ''.join(f'\n    {side} {v}' for side, v in zip(('original ', 'recovered'), seen)))
                elif kind == 'STUB':
                    notes.append(f'{case.name} ({variant}) {name} reaches a stub: not compared')
            notes += [f'{case.name} ({variant}) not recovered: {m} ({why[5:]})' for _, m, why in stubs]
            if kinds.count('DIFF'):
                status = max(status, 1)
            if not compared or a.strict and (stubs or kinds.count('STUB')):
                status = 2
                notes.append(f'{case.name} ({variant}): ' + ('nothing was compared' if not compared else 'not all recovered (--strict)'))
    head = ('case', 'variant', 'entries', 'compared', 'stubbed', 'differ', 'methods recovered')
    wide = [max(len(str(r[i])) for r in [head, *rows]) for i in range(len(head))]
    print(*notes, sep='\n')
    for r in [head, *rows]:
        print('  '.join(str(v).ljust(w) for v, w in zip(r, wide)).rstrip())
    total = sum(r[3] for r in rows)
    print(f'{total} entries compared, {sum(r[5] for r in rows)} differ, {sum(r[4] for r in rows)} stubbed')
    return status if total else 2


def check(a):
    """That the comparison is not fooled: fooled/T.cs against itself with CHANGED, without editor or Il2Cpp."""
    out = a.work / 'fooled'
    _, csc = runner(a.work)
    for side, flags in (('orig', []), ('changed', ['-define:CHANGED'])):
        (out / side).mkdir(parents=True, exist_ok=True)
        call([*csc, '-target:library', '-nowarn:0162', *flags, f'-out:{out / side / "Assembly-CSharp.dll"}', HERE / 'fooled/T.cs'])
    results = compare(out, a.work, out / 'changed/Assembly-CSharp.dll', out / 'orig', [1, -2147483648])
    want = lambda name: {'8': 'STUB', '9': 'SAME'}.get(name[1], 'DIFF')
    wrong = {n: k for n, (k, _) in results.items() if k != want(n)}
    for name, (kind, detail) in sorted(results.items()):
        print(name, kind, detail.replace('\t', '  ')[:150])
    print(f'{len(results)} entries, {len(wrong)} judged wrongly', *(f'{n} is {k}, not {want(n)}' for n, k in wrong.items()), sep='\n' if wrong else '')
    return 1 if wrong or not results else 0


def digests(place, work):
    """{dll: method: hash} of a recovered DLL or a folder of them."""
    files = sorted(place.glob('*.dll')) if place.is_dir() else [place]
    out = {}
    for f in files:
        try:
            out.update({f'{f.stem if place.is_dir() else ""} {m}': h for m, h in digest(f, work).items()})
        except Failed as e:
            raise Failed(f'{f}: {e}') from None
    return out


def diff(a):
    """Methods both versions recover but write differently."""
    if (a.old / 'il2cpp/managed.py').exists():
        data = editor(a.editor)
        old, new = {}, {}
        for case in cases(a.case):
            built = build(case, a.work, data, a.jobs)
            for side, tool in ((old, a.old), (new, a.new)):
                side.update({f'{case.name}/{m}': h for m, h in digests(recover(built, tool, a.jobs), a.work).items()})
    else:
        old, new = digests(a.old, a.work), digests(a.new, a.work)
    both = [m for m in old if not stubbed(old, m) and not stubbed(new, m)]
    changed = sorted(m for m in both if old[m] != new[m])
    for m in changed:
        print(m.strip())
    print(f'{len(both)} methods recovered by both, {len(changed)} of them changed; '
          f'recovered only by the new {sum(stubbed(old, m) and not stubbed(new, m) for m in new)}, '
          f'only by the old {sum(stubbed(new, m) and not stubbed(old, m) for m in old)}')
    return (1 if changed else 0) if both else 2


def main():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--work', type=Path, default=os.environ.get('BEHAVIOUR_WORK', '~/.cache/unity-extractor-behaviour'), help='builds and results (BEHAVIOUR_WORK)')
    common.add_argument('--editor', help='Unity editor folder (UNITY_EDITOR; otherwise searched)')
    common.add_argument('--case', action='append', help='a name under cases/ or a folder; repeatable (default: all)')
    common.add_argument('--jobs', type=int, default=4)
    top = argparse.ArgumentParser(description=__doc__)
    sub = top.add_subparsers(dest='command', required=True)
    p = sub.add_parser('build', parents=[common], help='only compile the cases with Il2Cpp')
    p.add_argument('--keep', action='store_true', help='build anew and leave the generated C++ and the binary with symbols (full.so)')
    for name, text in (('recover', 'build and recover'), ('run', 'build, recover and compare behaviour')):
        p = sub.add_parser(name, parents=[common], help=text)
        p.add_argument('--tool', type=Path, default=HERE.parents[1], help='folder of the version to test (default: this one)')
    p.add_argument('--strict', action='store_true', help='fail on any method that is not recovered')
    p.add_argument('--inputs', type=lambda s: [int(x) for x in s.split(',')], default=INPUTS, help='the numbers every entry is called with')
    sub.add_parser('check', parents=[common], help='that the comparison reports what it must (only needs dotnet)')
    p = sub.add_parser('diff', parents=[common], help='methods whose code two versions write differently')
    p.add_argument('old', type=Path, help='a recovered DLL, a folder of them, or a folder of the tool')
    p.add_argument('new', type=Path)
    a = top.parse_args()
    a.work = a.work.expanduser().resolve()
    a.work.mkdir(parents=True, exist_ok=True)
    try:
        if a.command == 'run':
            return run(a)
        if a.command == 'diff':
            return diff(a)
        if a.command == 'check':
            return check(a)
        data = editor(a.editor)
        for case in cases(a.case):
            built = build(case, a.work, data, a.jobs, getattr(a, 'keep', False))
            print(built if a.command == 'build' else recover(built, a.tool, a.jobs))
        return 0
    except Failed as e:
        print(e, file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
