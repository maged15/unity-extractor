"""The `Managed` folder an Il2Cpp game would have had as a Mono build.

Every assembly is written again as a .NET DLL: the types come from global-metadata.dat, the method bodies from the
machine code. Methods that cannot be recovered throw a NotImplementedException that says why; none is guessed.
"""
import collections, json, os, re, sys, time, traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.append(str(Path(__file__).resolve().parent.parent))
import assembly, il, memory, processes, program  # noqa: E402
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


JOB = WRONG = None


def write(work):
    """work: an image, or (image, members to open, the assemblies they are opened for)."""
    i, items, friends = work if isinstance(work, tuple) else (work, (), ())
    if WRONG:
        raise RuntimeError(f'a worker could not read the game\'s code: {WRONG}')
    p, recovery, out = JOB
    image = p.m.images[i]
    name = p.m.string(image.name)
    name = re.sub(r'[\\/:]', '_', name if name.lower().endswith('.dll') else name + '.dll')            # a name in somebody else's file must not lead out of the folder
    recovery.good, recovery.bad, recovery.reasons = 0, {}, collections.Counter()
    plain = recovery.machine is None or ENGINE.match(name[:-4]) is not None
    bodies = None if plain else Bodies(recovery)
    try:
        a = assembly.Assembly(p, image, bodies, recovery.attributes)
        a.opened, a.friends = set(items), friends
        (out / name).write_bytes(a.finish())
    except Exception:  # noqa: BLE001
        return name[:-4], None, traceback.format_exc()[-500:], ()
    return name[:-4], None if plain else {'recovered': recovery.good, 'not recovered': len(recovery.bad), 'why': dict(recovery.reasons.most_common()), 'not in the build': recovery.not_built(), 'errors': dict(bodies.failed), 'inert': sorted(recovery.inert(image))}, None, a.asked


def opened(metadata, library, out, closed=None):
    global JOB
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 6000))
    p = program.Program(metadata, library)
    JOB = p, il.Recovery(p), out
    if closed is not None:
        JOB[1].doors = frozenset(m.i for m in p.m.images if not (n := p.m.string(m.name).removesuffix('.dll')) in closed and not ENGINE.match(n) and not n.startswith(('Unity.', 'UnityEngine.', 'UnityEditor.')))
    return JOB


def start(metadata, library, out, closed=None):
    """In a worker that shares nothing with the first process: it reads the game's code itself."""
    global WRONG
    try:
        opened(metadata, library, out, closed)[1].prepare()
    except Exception:  # noqa: BLE001 -- the first assembly that this worker gets says why
        WRONG = traceback.format_exc()


def rebuild(metadata, library, out, jobs=4, log=print, only=None, closed=None):
    """Writes the DLLs into `out`; {assembly: what became of its methods}, problems.
    closed: the names of assemblies that something else takes the place of later; a library that is not may open what the compiler built into others."""
    out.mkdir(parents=True, exist_ok=True)
    p, recovery, _ = opened(metadata, library, out, closed)
    log(f'Il2Cpp: metadata version {p.m.version}, {len(p.m.types)} types and {len(p.m.methods)} methods in {len(p.m.images)} assemblies, {p.l.arch} code')
    if recovery.machine is None:
        log(f'Il2Cpp: methods of {p.l.arch} builds are not recovered yet, only their declarations')
    size = {i: sum(p.m.types[t].methodCount for t in range(m.typeStart, m.typeStart + m.typeCount)) for i, m in enumerate(p.m.images)}
    todo = sorted((i for i in size if not only or p.m.string(p.m.images[i].name) in only), key=lambda i: -size[i])
    result, problems = {}, []
    crew, fresh = None, os.environ.get('UNITY_EXTRACTOR_WORKERS') == 'spawn'
    if jobs > 1 and recovery.machine is not None:
        if processes.forks() and not fresh:
            recovery.prepare()                                        # once, for all workers to share
            crew = processes.Crew('fork', jobs, 8, log=log)
        elif fresh or len(p.m.methods) > 20000:                       # below that, one process is done before fresh ones have read the code
            fit, need = memory.fitting(jobs, 2)                       # more than now, as the machine code is not taken apart yet
            if fit < jobs:
                log(f'Il2Cpp: {fit} of {jobs} processes at once: each needs about {need / (1 << 30):.1f} GB of memory')
            crew = processes.Crew('spawn', min(fit, len(todo)), 30, start, (metadata, library, out, closed), log)
    try:
        name_of = lambda work: p.m.string(p.m.images[work[0] if isinstance(work, tuple) else work].name).removesuffix('.dll')
        run = lambda work: crew.run(write, work, False, lambda x, why: (name_of(x), None, why, ())) if crew else map(write, work)
        wanted = collections.defaultdict(lambda: (set(), set()))
        for name, got, problem, asked in run(todo):
            if problem:
                problems.append(f'{name}: {problem}')
            elif got:
                result[name] = got
            for table, k in asked:
                i = p.m.image_of[k if table == 'TypeDef' else p.field_owner(k) if table == 'Field' else p.m.methods[k].declaring].i
                wanted[i][0].add((table, k))
                wanted[i][1].add(name)
        for name, _, problem, _ in run([(i, sorted(items), sorted(names)) for i, (items, names) in sorted(wanted.items(), key=lambda q: -size[q[0]])]):
            if problem:
                problems.append(f'{name}: {problem}')
        if wanted:
            log(f'Il2Cpp: {sum(len(items) for items, _ in wanted.values())} members of {len(wanted)} libraries are internal instead of private, as the build has them inside other code')
    finally:
        if crew:
            crew.close()
    good, bad = (sum(r[k] for r in result.values()) for k in ('recovered', 'not recovered'))
    if good + bad:
        log(f'Il2Cpp: {good} of {good + bad} methods recovered ({100 * good / (good + bad):.1f} %)')
        lost = sum(len(r['not in the build']) for r in result.values())
        if lost:
            log(f'Il2Cpp: {lost} methods have no code in the lists of the build, mostly because nothing in the game used them; the report names them')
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
