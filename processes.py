"""Worker processes whose end is noticed.

multiprocessing.Pool waits for ever for a piece of work whose process was ended from outside. That happens to large games: when
the memory runs out the system ends the largest process, and a library that is not Python can crash. Here every process has a
line of its own to the first one, so it is known when it is gone and what it was doing. That piece is done again at the end, by
one process that has all the memory to itself. If that one ends too, the piece is given up and named.
"""
import collections, multiprocessing, pickle, signal, sys, traceback
from multiprocessing import connection

MOST = 60           # Windows cannot wait for more than 63 lines at once
KILLED = -9


class Lost(RuntimeError):
    """A piece of work that ends every process that does it."""


def serve(line, others, start, args):
    """What a worker does until it is told to stop, or the first process is gone."""
    for x in others:                                    # a forked worker has the lines of all others open too
        x.close()
    if start:
        start(*args)
    while True:
        try:
            job = line.recv()
        except (EOFError, OSError):
            return
        if job is None:
            return
        func, item = job
        try:
            answer = True, func(item), ''
        except Exception as e:  # noqa: BLE001 -- raised again in the first process
            answer = False, movable(e), traceback.format_exc()
        try:
            data = pickle.dumps(answer, 5)
        except Exception as e:  # noqa: BLE001 -- the same
            data = pickle.dumps((False, RuntimeError(f'a result cannot be sent: {type(e).__name__} {e}'), traceback.format_exc()), 5)
        try:
            line.send_bytes(data)
        except OSError:
            return


def movable(error):
    """The error, or one that says the same if it does not survive the way to another process."""
    try:
        if type(pickle.loads(pickle.dumps(error))) is type(error):
            return error
    except Exception:  # noqa: BLE001 -- whatever its class does when it is made again
        pass
    return RuntimeError(f'{type(error).__name__} {error}')


class Worker:
    __slots__ = ('process', 'line', 'done')


class Crew:
    """`jobs` processes. start(*args) runs first in each; after `lifetime` pieces of work one is replaced by a new one."""
    def __init__(self, method, jobs, lifetime=None, start=None, args=(), log=print):
        self.context, self.forks, self.jobs = multiprocessing.get_context(method), method == 'fork', max(min(jobs, MOST), 1)
        self.lifetime, self.start, self.args, self.log = lifetime, start, args, log
        self.idle, self.busy = [], {}                   # the busy ones by their lines: (worker, number of its piece)

    def new(self):
        w = Worker()
        w.line, its = self.context.Pipe()
        others = [w.line, *(x.line for x in self.idle), *self.busy] if self.forks else ()
        w.process, w.done = self.context.Process(target=serve, args=(its, others, self.start, self.args), daemon=True), 0
        w.process.start()
        its.close()                                     # now only the worker has it: the line breaks when the worker ends
        return w

    def give(self, func, item, n):
        w = self.idle.pop() if self.idle else self.new()
        self.busy[w.line] = w, n
        try:
            w.line.send((func, item))
        except OSError:                                 # it ended while it had nothing to do: noticed like any other
            pass

    def dismiss(self, *workers):
        for w in workers:
            try:
                w.line.send(None)
            except OSError:
                pass
        for w in workers:
            w.line.close()
            w.process.join(30)
            if w.process.is_alive():
                w.process.terminate()

    def ended(self, w):
        """(why a worker is gone, whether the memory is likely to have run out)"""
        w.line.close()
        w.process.join(30)
        code = w.process.exitcode
        if code is None:
            w.process.kill()
            return 'its process no longer answered', False
        if code == KILLED:
            return 'the system ended its process, most likely because the memory ran out', True
        if code < 0:
            return f'its process crashed ({signal.Signals(-code).name if -code in set(signal.Signals) else code})', False
        return f'its process ended with code {hex(code) if code > 255 else code}', False

    def run(self, func, items, ordered=True, lost=None):
        """func(item) for every item, in their order or as they are done. What ends its process twice is lost(item, why), or
        raises Lost without that."""
        items, waiting, at, again, alone = list(items), {}, 0, [], False
        todo = collections.deque(range(len(items)))
        try:
            while todo or again or self.busy:
                if not todo and not self.busy:
                    self.close()
                    alone = True
                    todo.append(again.pop(0))
                while todo and len(self.busy) < (1 if alone else self.jobs):
                    n = todo.popleft()
                    self.give(func, items[n], n)
                for line in connection.wait(list(self.busy)):
                    w, n = self.busy.pop(line)
                    try:
                        good, value, trace = line.recv()
                    except (EOFError, OSError):
                        why, memory = self.ended(w)
                        if not alone:
                            again.append(n)
                            self.fewer(why, memory)
                            continue
                        if lost is None:
                            raise Lost(f'a part of the work was tried twice, and both times {why}') from None
                        good, value = True, lost(items[n], why)
                    else:
                        w.done += 1
                        if self.lifetime and w.done >= self.lifetime or len(self.busy) >= self.jobs:
                            self.dismiss(w)
                        else:
                            self.idle.append(w)
                    if not good:
                        raise value from RuntimeError(f'in a worker process:\n{trace}')
                    if not ordered:
                        yield value
                        continue
                    waiting[n] = value
                    while at in waiting:
                        yield waiting.pop(at)
                        at += 1
        finally:
            if self.busy:                               # left early: what they still do is of no use to anyone
                self.close()

    def fewer(self, why, memory):
        before = self.jobs
        if memory:
            self.jobs = max(before // 2, 1)
        self.log(f'a part of the work is done again at the end: {why}' + (f'; {self.jobs} instead of {before} processes from now on' if self.jobs < before else ''))

    def close(self):
        self.dismiss(*self.idle)
        for w, _ in self.busy.values():
            w.process.terminate()
            w.process.join(30)
            w.line.close()
        self.idle, self.busy = [], {}


def forks():
    """Whether a worker can be a copy of this process. macOS has it, but its own libraries do not survive it."""
    return 'fork' in multiprocessing.get_all_start_methods() and sys.platform != 'darwin'
