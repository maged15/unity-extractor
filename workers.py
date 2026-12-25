"""Worker processes for the recovery.

Where the system can fork, a worker is a copy of this process and shares everything that was read so far. Windows cannot, and
macOS only unreliably: a worker starts from nothing there. It opens the game itself and is handed the plan as a file, in which
the game's files and objects are only named. The workers stay, and read the plan again whenever it has changed.
"""
import atexit, contextlib, multiprocessing, os, pickle, shutil, sys, tempfile, traceback
from pathlib import Path

import broken, memory

R = None                    # the planned recovery, in a worker
READ = None                 # the plan file it was read from
WRONG = None                # why this worker could not open the game
FRESH = os.environ.get('UNITY_EXTRACTOR_WORKERS') == 'spawn'            # for tests: as on Windows
FORK = 'fork' in multiprocessing.get_all_start_methods() and sys.platform != 'darwin' and not FRESH          # macOS has it, but its own libraries do not survive it
SMALL = 40 << 20            # bytes: a smaller game is done before fresh workers have opened it


class Planned(pickle.Pickler):
    """What each process has for itself is only named: the opened game, its files and their objects."""
    def __init__(self, r, file):
        super().__init__(file, 5)
        self.kept = {id(r.b): ('build',), id(r.b.side): ('side',), id(r.b.side.generator): ('generator',), id(r.w): ('writer',), id(r): ('recovery',)}

    def persistent_id(self, x):
        t = type(x).__name__
        if t == 'SerializedFile':
            return 'file', x.name
        if t == 'ObjectReader':
            return 'object', x.assets_file.name, x.path_id
        return self.kept.get(id(x))


class Known(pickle.Unpickler):
    def __init__(self, r, file):
        super().__init__(file)
        self.r = r

    def persistent_load(self, key):
        kind, side = key[0], self.r.b.side
        if kind == 'file':
            return side.file(key[1])
        if kind == 'object':
            return side.file(key[1]).objects[key[2]]
        return {'recovery': self.r, 'build': self.r.b, 'side': side, 'generator': side.generator, 'writer': self.r.w}[kind]


def start(opened):
    """In a fresh worker: the game is opened as the first process did."""
    global R, WRONG
    try:
        cls, state = pickle.loads(opened)
        R = object.__new__(cls)
        vars(R).update(state)
        R.open()
    except Exception:  # noqa: BLE001 -- a pool would start a worker that fails here again and again: its first piece of work says why
        WRONG = traceback.format_exc()


def current(plan):
    """The recovery as it is planned now, in a worker."""
    global READ
    if WRONG:
        raise RuntimeError(f'a worker could not open the game: {WRONG}')
    if plan != READ and plan is not None:
        b, w = R.b, R.w
        vars(R).clear()                                 # before the new plan is read: two of them may not fit into memory
        R.b, R.w = b, w
        with open(plan, 'rb') as f:
            state, seen = Known(R, f).load()
        vars(R).update(state)
        R.ready()
        broken.bad.update(seen)
        READ = plan
    return R


def call(job):
    plan, func, item = job
    return func(current(plan), item), broken.take()


class Workers:
    """The processes of one recovery."""
    def __init__(self, r):
        self.r, self.pool, self.folder, self.number, self.fit = r, None, None, 0, None

    def alone(self):
        if self.r.a.jobs < 2 or not (FORK or FRESH) and self.r.size < SMALL:
            return True
        if not FORK and self.fit is None:
            self.fit, need = memory.fitting(self.r.a.jobs, 1.5)             # the plan it is handed later grows with the game
            if self.fit < self.r.a.jobs:
                self.r.log(f'{self.fit} of {self.r.a.jobs} processes at once: each needs about {need / (1 << 30):.1f} GB of memory')
        return not FORK and self.fit < 2

    def fresh(self):
        """The pool of fresh workers and the plan they are to use."""
        r = self.r
        if self.pool is None:
            self.folder = self.folder or Path(tempfile.mkdtemp(prefix='recover-plan-'))
            atexit.register(self.close)
            opened = pickle.dumps((type(r), {k: getattr(r, k) for k in r.OPENED}), 5)
            self.pool = multiprocessing.get_context('spawn').Pool(self.fit, start, (opened,), maxtasksperchild=200)
        self.number += 1
        plan = self.folder / f'{self.number}.plan'
        with open(plan, 'wb') as f:
            Planned(r, f).dump(({k: v for k, v in vars(r).items() if k not in ('b', 'w', 'workers', 'by_number')}, broken.bad))
        return self.pool, str(plan)

    @contextlib.contextmanager
    def run(self, func, items, ordered=True, lifetime=20):
        """An iterator over (func(recovery, item), objects that could not be read) for every item."""
        global R
        items = list(items)
        if self.alone() or not items:
            yield ((func(self.r, i), ()) for i in items)
        elif FORK:
            R = self.r
            with multiprocessing.get_context('fork').Pool(self.r.a.jobs, maxtasksperchild=lifetime) as pool:
                yield (pool.imap if ordered else pool.imap_unordered)(call, [(None, func, i) for i in items])
        else:
            pool, plan = self.fresh()
            yield (pool.imap if ordered else pool.imap_unordered)(call, [(plan, func, i) for i in items])
            os.unlink(plan)

    def close(self):
        if self.pool:
            self.pool.terminate()
            self.pool.join()
            self.pool = None
        if self.folder:
            shutil.rmtree(self.folder, True)
