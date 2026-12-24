"""The `Managed` folder an Il2Cpp game would have had as a Mono build.

Every assembly is written again as a .NET DLL: the types come from global-metadata.dat, the method bodies from the
machine code. Methods that cannot be recovered throw a NotImplementedException that says why; none is guessed.
"""
import collections, json, multiprocessing, re, sys, time, traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assembly, il, program  # noqa: E402
from metadata import READS  # noqa: E402, F401

ENGINE = re.compile(r'(UnityEngine(\..*Module|\.SharedInternals.*)?|mscorlib|netstandard|System(\..*)?|Mono\..*|Microsoft\.Win32\..*|I18N.*|WindowsBase|Accessibility)$')


def find(game, data):
    """(global-metadata.dat, the library with the machine code) of a game, or None."""
    meta = next((p for p in (data / 'il2cpp_data/Metadata/global-metadata.dat', data / 'Managed/Metadata/global-metadata.dat') if p.exists()), None)
    names = ('GameAssembly.dll', 'GameAssembly.so', 'GameAssembly.dylib', 'libil2cpp.so', 'UserAssembly.dll')
    code = next((d / n for d in (game, data, data.parent.parent / 'Frameworks', data / 'Frameworks', data / 'Plugins') for n in names if (d / n).exists()), None)
    return (meta, code) if meta and code else None


class Bodies:
    """il.Recovery, but a slip in one method costs that method only."""
    def __init__(self, recovery):
        self.r, self.failed = recovery, collections.Counter()

    def __call__(self, asm, k):
        try:
            return self.r(asm, k)
        except Exception as e:  # noqa: BLE001 -- reported below, the method is marked like any other that is not recovered
            at = traceback.extract_tb(e.__traceback__)[-1]
            self.failed[f'{type(e).__name__} in {Path(at.filename).name}:{at.lineno}'] += 1
            return self.r.give_up(asm, k, 'an error in the recovery itself')


    def attributes(self, image):
        return self.r.attributes(image)

    def extern(self, k):
        return self.r.extern(k)

    def field(self, i, f):
        return self.r.field(i, f)

    def room(self, i):
        return self.r.room(i)


JOB = None


def write(i):
    p, recovery, out = JOB
    image = p.m.images[i]
    name = p.m.string(image.name)
    name = name if name.lower().endswith('.dll') else name + '.dll'
    recovery.good, recovery.bad, recovery.reasons = 0, {}, collections.Counter()
    plain = recovery.machine is None or ENGINE.match(name[:-4]) is not None
    bodies = None if plain else Bodies(recovery)
    try:
        (out / name).write_bytes(assembly.Assembly(p, image, bodies, recovery.attributes).finish())
    except Exception:  # noqa: BLE001
        return name[:-4], None, traceback.format_exc()[-500:]
    return name[:-4], None if plain else {'recovered': recovery.good, 'not recovered': len(recovery.bad), 'why': dict(recovery.reasons.most_common()), 'not in the build': recovery.not_built(), 'errors': dict(bodies.failed)}, None


def rebuild(metadata, library, out, jobs=4, log=print, only=None):
    """Writes the DLLs into `out`; {assembly: what became of its methods}, problems."""
    global JOB
    out.mkdir(parents=True, exist_ok=True)
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 6000))
    p = program.Program(metadata, library)
    log(f'Il2Cpp: metadata version {p.m.version}, {len(p.m.types)} types and {len(p.m.methods)} methods in {len(p.m.images)} assemblies, {p.l.arch} code')
    recovery = il.Recovery(p)
    if recovery.machine is None:
        log(f'Il2Cpp: methods of {p.l.arch} builds are not recovered yet, only their declarations')
    JOB = p, recovery, out
    size = {i: sum(p.m.types[t].methodCount for t in range(m.typeStart, m.typeStart + m.typeCount)) for i, m in enumerate(p.m.images)}
    todo = sorted((i for i in size if not only or p.m.string(p.m.images[i].name) in only), key=lambda i: -size[i])
    result, problems = {}, []
    fork = 'fork' in multiprocessing.get_all_start_methods() and jobs > 1
    if fork:
        recovery.prepare()                                            # once, for all workers to share
    pool = multiprocessing.get_context('fork').Pool(jobs, maxtasksperchild=8) if fork else None
    try:
        for name, got, problem in pool.imap_unordered(write, todo) if pool else map(write, todo):
            if problem:
                problems.append(f'{name}: {problem}')
            elif got:
                result[name] = got
    finally:
        if pool:
            pool.terminate()
    good, bad = (sum(r[k] for r in result.values()) for k in ('recovered', 'not recovered'))
    if good + bad:
        log(f'Il2Cpp: {good} of {good + bad} methods recovered ({100 * good / (good + bad):.1f} %)')
        lost = sum(len(r['not in the build']) for r in result.values())
        if lost:
            log(f'Il2Cpp: {lost} methods are not in the build at all, as nothing in the game used them; the report names them')
    return result, problems


if __name__ == '__main__':
    t = time.time()
    r, bad = rebuild(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4]) if len(sys.argv) > 4 else 4, only=set(sys.argv[5:]) or None)
    why, errors = collections.Counter(), collections.Counter()
    for n, x in sorted(r.items(), key=lambda q: -q[1]['recovered']):
        print(f"{n:45} {x['recovered']:6} of {x['recovered'] + x['not recovered']:6}")
        why.update(x['why'])
        errors.update(x['errors'])
    for k, v in why.most_common(45):
        print(f'{v:6} {k}')
    print('not in the build', *(m for x in r.values() for m in x['not in the build']), sep='\n    ')
    print('errors', errors.most_common(12))
    print('problems', *bad, sep='\n')
    print(f'{time.time() - t:.0f}s')
