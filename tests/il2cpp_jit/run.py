"""Compiles Jit.cs with a Unity editor's C# compiler and has Unity's Mono JIT-compile every method of recovered DLLs.

Nothing is run; methods that Mono refuses or crashes on are listed, and a crash is noted so the run goes on behind it.
"""
import argparse, collections, concurrent.futures, glob, os, shutil, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MARKER = 'Not recovered from Il2Cpp'.encode('utf-16-le')
ENV = dict(os.environ, DOTNET_ROLL_FORWARD='Major', DOTNET_CLI_TELEMETRY_OPTOUT='1', MONO_DEBUG='no-gdb-backtrace')
MAX_CRASHES = 400
REFS = ('mscorlib.dll', 'System.dll', 'System.Core.dll')
KINDS = ('BAD', 'CRASH', 'LOAD', 'TYPE', 'STOP')


class Failed(Exception):
    pass


def mono_of(data):
    for rel in ('MonoBleedingEdge/bin/mono', 'MonoBleedingEdge/bin/mono.exe'):
        p = data / rel
        if p.is_file():
            return p
    return None


def refs_of(data):
    candidates = [data / rel for rel in (
        'MonoBleedingEdge/lib/mono/4.7.1-api',
        'MonoBleedingEdge/lib/mono/4.5',
        'UnityReferenceAssemblies/unity-4.8-api',
        'MonoBleedingEdge/lib/mono/unityjit-linux',
        'MonoBleedingEdge/lib/mono/unityjit-win32',
        'MonoBleedingEdge/lib/mono/unityaot-linux',
    )]
    mono_lib = data / 'MonoBleedingEdge/lib/mono'
    if mono_lib.is_dir():
        candidates += sorted(p for p in mono_lib.iterdir() if p.is_dir() and p not in candidates)
    for d in candidates:
        if all((d / name).is_file() for name in REFS):
            return d
    return None


def compiler_of(data):
    csc_dll = data / 'DotNetSdkRoslyn/csc.dll'
    if csc_dll.is_file():
        for rel in ('NetCoreRuntime/dotnet', 'NetCoreRuntime/dotnet.exe'):
            host = data / rel
            if host.is_file():
                return [str(host), str(csc_dll)]
        host = shutil.which('dotnet')
        if host:
            return [host, str(csc_dll)]
    mono = mono_of(data)
    if mono:
        for rel in ('MonoBleedingEdge/lib/mono/4.5/csc.exe', 'MonoBleedingEdge/lib/mono/4.5/mcs.exe'):
            csc_exe = data / rel
            if csc_exe.is_file():
                return [str(mono), str(csc_exe)]
    return None


def editor(given):
    """The Data folder of a Unity editor with Mono and a C# compiler."""
    fits = lambda d: bool(mono_of(d) and compiler_of(d) and refs_of(d))
    given = given or os.environ.get('UNITY_EDITOR')
    if given:
        base = Path(given).expanduser()
        found = [d for d in (base, base / 'Data', base / 'Editor/Data', base / 'Unity.app/Contents') if fits(d)]
    else:
        places = ('~/Unity/Hub/Editor/*/Editor/Data', '/opt/unity*/Editor/Data', '/opt/Unity*/Editor/Data', '/opt/unity*/editors/*/Editor/Data')
        found = [Path(d) for p in places for d in sorted(glob.glob(os.path.expanduser(p)), reverse=True) if fits(Path(d))]
    if not found:
        raise Failed('no Unity editor with Mono and csc found; give --unity or set UNITY_EDITOR')
    return found[0]


def compile_jit(data, out):
    exe = out / 'Jit.exe'
    refs = refs_of(data)
    cmd = [*compiler_of(data), '-nologo', '-nostdlib', '-noconfig', '-target:exe', '-optimize+',
           *(f'-r:{refs / name}' for name in REFS), f'-out:{exe}', str(HERE / 'Jit.cs')]
    r = subprocess.run(cmd, capture_output=True, text=True, errors='replace', env=ENV)
    if r.returncode:
        tail = (r.stdout + r.stderr)[-2000:]
        raise Failed(f'failed to compile Jit.cs (exit {r.returncode}): {tail}')
    return exe


def select_dlls(folder, names):
    if not folder.is_dir():
        raise Failed(f'{folder} is not a folder')
    if names:
        out = []
        for n in names:
            resolved = n if (folder / n).is_file() else (f'{n}.dll' if not n.endswith('.dll') else n)
            if not (folder / resolved).is_file():
                raise Failed(f'no such DLL in {folder}: {n}')
            out.append(resolved)
        return list(dict.fromkeys(out))
    all_dlls = sorted(p.name for p in folder.glob('*.dll'))
    if not all_dlls:
        raise Failed(f'no DLLs in {folder}')
    recovered = [n for n in all_dlls if MARKER in (folder / n).read_bytes()]
    return recovered or all_dlls


def run_one(mono, opts, exe, folder, dll, tmp):
    out_file = tmp / f'{dll}.log'
    at_file = tmp / f'{dll}.log.at'
    at = 0
    crashes = 0
    while True:
        r = subprocess.run([str(mono), *opts, str(exe), str(folder), str(at), str(out_file), dll],
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, cwd=str(tmp), env=ENV)
        lines = out_file.read_text(errors='replace').splitlines() if out_file.exists() else []
        if any(l.startswith('END\t') for l in lines):
            break
        row = at_file.read_text(errors='replace').rstrip('\r\n').split('\t') if at_file.exists() else []
        err = r.stderr.decode(errors='replace')
        if not row or not row[0].isdigit() or int(row[0]) <= at:
            tail = ' '.join(err[-300:].split())
            with out_file.open('a', encoding='utf-8') as f:
                f.write(f'STOP\t{dll}\t{r.returncode}\t{tail}\n')
            break
        at = int(row[0])
        crashes += 1
        why = next((l.strip() for l in err.splitlines() if 'ssert' in l), '')[:200]
        with out_file.open('a', encoding='utf-8') as f:
            f.write('CRASH\t' + '\t'.join(row[1:]) + f'\t{r.returncode}' + (f' {why}' if why else '') + '\n')
        if crashes >= MAX_CRASHES:
            with out_file.open('a', encoding='utf-8') as f:
                f.write(f'STOP\t{dll}\tstopped after {crashes} crashes\n')
            break
    return dll, (out_file.read_text(errors='replace').splitlines() if out_file.exists() else [])


def is_icall(line):
    parts = line.split('\t')
    return parts[0] == 'BAD' and 'MissingMethodException' in parts[-1] and '<unknown assembly>' in parts[-1]


def summarize(dll, lines):
    counts = collections.Counter()
    methods = 0
    findings = []
    for line in lines:
        kind, _, rest = line.partition('\t')
        if kind == 'END':
            if rest.isdigit():
                methods += int(rest)
        elif is_icall(line):
            counts['icall'] += 1
        elif kind == 'BAD' and 'Not recovered from Il2Cpp' in line:                 # a type whose static constructor did not come back
            counts['gap'] += 1
        elif kind in KINDS:
            counts[kind] += 1
            findings.append(line)
    return dll, methods, counts, findings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path, help='folder with all managed DLLs')
    parser.add_argument('dlls', nargs='*', help='DLL names in folder to check (default: DLLs containing "Not recovered from Il2Cpp", or all DLLs if none do)')
    parser.add_argument('--unity', help='Unity editor folder (UNITY_EDITOR; otherwise searched)')
    parser.add_argument('--jobs', type=int, default=6, help='libraries to check at once')
    parser.add_argument('--no-inline', action='store_true', help='pass -O=-inline to Mono')
    a = parser.parse_args()
    try:
        if a.jobs < 1:
            raise Failed('--jobs must be at least 1')
        folder = a.folder.expanduser().resolve()
        data = editor(a.unity)
        mono = mono_of(data)
        dlls = select_dlls(folder, a.dlls)
        opts = ['-O=-inline'] if a.no_inline else []
        with tempfile.TemporaryDirectory(prefix='il2cpp-jit-') as td:
            tmp = Path(td)
            exe = compile_jit(data, tmp)
            with concurrent.futures.ThreadPoolExecutor(min(a.jobs, len(dlls))) as ex:
                results = list(ex.map(lambda d: run_one(mono, opts, exe, folder, d, tmp), dlls))
    except Failed as e:
        print(e, file=sys.stderr)
        return 2

    rows = []
    all_findings = []
    totals = collections.Counter()
    total_methods = 0
    for dll, lines in results:
        _, methods, counts, findings = summarize(dll, lines)
        rows.append((dll, methods, counts['BAD'], counts['CRASH'], counts['LOAD'], counts['TYPE'], counts['STOP'], counts['icall'], counts['gap']))
        all_findings += findings
        totals += counts
        total_methods += methods

    for line in all_findings:
        print(line)
    head = ('library', 'methods', 'bad', 'crash', 'load', 'type', 'stop', 'icall', 'gap')
    wide = [max(len(str(r[i])) for r in [head, *rows]) for i in range(len(head))]
    for r in [head, *rows]:
        print('  '.join(str(v).ljust(w) for v, w in zip(r, wide)).rstrip())
    other = totals['LOAD'] + totals['TYPE'] + totals['STOP']
    print(f'{len(dlls)} libraries, {total_methods} methods, {len(all_findings)} findings '
          f'({totals["BAD"]} bad, {totals["CRASH"]} crash, {other} load/type/stop), {totals["icall"]} internal calls, {totals["gap"]} not recovered')
    return 1 if all_findings else 0


if __name__ == '__main__':
    sys.exit(main())
