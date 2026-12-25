"""Finally blocks. Il2Cpp makes them of a handler that takes every exception without asking for its type, runs the
block and passes the exception on; the ways out of the try block run the same code, shared with the handler or copied.
A catch block that was written by hand always asks for the type first, so the two cannot be mistaken."""
import guards
from machine import E, bits_of, isc, real
from shapes import Unknown

# statements that are not there to make a value: every way through a finally block makes the same ones
DONE = ('call', 'either', 'store', 'newobj', 'newarr', 'throw', 'box', 'boxed', 'cast', 'new', 'begin', 'check', 'helper')
MADE = {'newobj', 'newarr', 'box', 'boxed', 'new'}                       # never null


class No(Exception):
    """Not a finally block, or not one that can be shown to be."""


class At:
    """A place on one way through the code, with the block each block on the way was entered from."""
    def __init__(self, b, i=0, came=None):
        self.b, self.i, self.came = b, i, came or {}

    def on(self, i):
        return At(self.b, i, self.came)

    def to(self, n):
        return At(n, 0, {**self.came, n: self.b})


def jumps(at, path=None, stop=()):
    """Where jumps that nothing is done between lead to, noting the way in `path`; at the latest at one of the blocks in `stop`."""
    seen = set()
    while at.i >= len(at.b.stmts) and at.b.term[0] == 'jump' and at.b not in stop:
        if at.b in seen:
            raise No                                                        # round and round: it never gets anywhere
        seen.add(at.b)
        at = at.to(at.b.term[1])
        if path is not None:
            path.append(at)
    return at


def value(v, came):
    """What a merge is on one way."""
    v, seen = real(v), set()
    while v.op == 'phi' and v.block in came and id(v) not in seen:
        seen.add(id(v))
        got = [x for q, x in v.a['args'] if q is came[v.block]]
        if len(got) != 1:
            break
        v = real(got[0])
    return v


def against_zero(c, came):
    """(value, True when the condition holds for other than zero) of a test against zero."""
    c, side = real(c), True
    while c.op == 'not':
        c, side = real(c.a[0]), not side
    if c.op == 'cmp' and c.a[0] in ('eq', 'ne') and isc(real(c.a[2]), 0):
        return value(c.a[1], came), side == (c.a[0] == 'ne')
    return None, None


class Finally:
    def __init__(self, w, t):
        self.w, self.x, self.t = w, w.x, t
        self.body, self.tests, self.ends, self.acts, self.dead, self.passed = set(), {}, {}, False, set(), set()

    def caught(self, v):
        return v is not None and v.op == 'caught' and v.a[0] is self.t

    # ---- what runs when an exception arrives ----------------------------------------------------
    def this(self, v):
        return v.op == 'param' and v.a == 0 and not self.x.d.flags & 0x10

    def counts(self, q):
        """A statement that does something: looking whether `this` is there does not."""
        if q in self.dead:
            return False
        if q.op == 'check':
            v, side = against_zero(q.a[0], {})
            return not (side and self.this(v))
        return q.op in DONE

    def forgotten(self, preds):
        """A store into a variable that nothing reads once the exception is on its way: the compiler moved it here
        from before the try block, where the other ways do not need it."""
        b, alone = self.t.hand, []
        while b in self.body and b not in alone and all(q in self.body or q is self.t.begin for q in preds.get(b, ())):
            alone.append(b)
            if b.term[0] != 'jump':
                break
            b = b.term[1]
        stores = [q for b in alone for q in b.stmts if q.op == 'store' and q.a[0] == 'local']
        if not stores:
            return
        later, todo = set(self.body), []
        for u in self.x.trys:                                               # and what the handlers around go through
            if u is not self.t and self.t.begin in u.body:
                outer = Finally(self.w, u)
                try:
                    outer.handler()
                    later |= outer.body
                except No:
                    todo.append(u.hand)
        while todo:
            b = todo.pop()
            if b not in later:
                later.add(b)
                todo += self.x.targets(b)
        read = set()
        for b in later:
            values = [*(q for q in b.stmts if q.op in DONE and q not in stores), *(e for e in b.term[1:2] if isinstance(e, E))]      # a value nobody uses is not read
            done = set()
            while values:
                e = real(values.pop())
                if id(e) in done:
                    continue
                done.add(id(e))
                if e.op == 'local':                                         # its address is handed on
                    read.add(e.a[0])
                elif e.op in ('load', 'addr') and e.a[0] == 'local':
                    read.add(e.a[1])
                values += [v for q, v in e.a['args'] if q in later] if e.op == 'phi' else self.w.parts(e)
        self.dead = {q for q in stores if q.a[1] not in read}

    def one_way(self, hand):
        """Where exceptions arrive in several places, those must lead to one without doing anything on the way."""
        ends, passed = [], set()
        for n in dict.fromkeys(hand.term[1]):
            came = hand
            for _ in range(8):
                if n.term[0] != 'jump' or any(q.op in DONE for q in n.stmts):
                    break
                passed.add(n)
                came, n = n, n.term[1]
            ends.append((n, came))
        if len({n for n, _ in ends}) != 1 or any(real(dict(v.a['args']).get(ends[0][1], v)) is not real(dict(v.a['args']).get(c, v)) for _, c in ends
                                                 for v in self.w.merges.get(ends[0][0], ())):
            raise No
        self.body |= passed
        self.passed |= passed
        return ends[0]

    def handler(self):
        """The blocks of the handler; on its way the exception is there, and every way ends in passing it on."""
        todo = [At(self.t.hand, 0, {self.t.hand: self.t.begin})]
        while todo:
            at = todo.pop()
            b = at.b
            if b in self.body:
                continue
            self.body.add(b)
            if len(self.body) > 60:
                raise No
            end = next((q for q in b.stmts if q.op == 'throw' and q in self.x.rethrows and self.caught(value(q.a[0], at.came))), None)
            if end is not None:
                if end is not b.stmts[-1]:
                    raise No
                self.ends[b] = end
                self.acts = self.acts or any(map(self.counts, b.stmts[:-1]))
                continue
            self.acts = self.acts or any(map(self.counts, b.stmts))
            kind = b.term[0]
            if kind == 'if':
                c = real(b.term[1])
                v, other = against_zero(c, at.came)
                if self.caught(v):
                    self.tests[b] = b.term[2 if other else 3]
                    todo.append(at.to(self.tests[b]))
                    continue
                if any(self.caught(value(q, at.came)) for q in self.w.inside(c)):
                    raise No                                                # it asks what the exception is: a catch block
                todo += [at.to(n) for n in b.term[2:4]]
            elif kind == 'jump':
                todo.append(at.to(b.term[1]))
            elif kind == 'landing':
                end, came = self.one_way(b)
                todo.append(At(end, 0, {**at.came, end: came}))
            elif kind == 'fail':
                self.acts = True
            else:
                raise No
        if not self.ends or (self.body - self.passed) & self.t.body:
            raise No

    # ---- the ways out of the try block ----------------------------------------------------------
    def step(self, at, normal=False, path=None):
        """(what comes next on a way, where it is): a statement, a branch or an end."""
        seen = set()
        while True:
            b = at.b
            for i in range(at.i, len(b.stmts)):
                if b.stmts[i].op in DONE and b.stmts[i] not in self.dead:
                    return b.stmts[i], at.on(i)
            if b in seen:
                raise No
            seen.add(b)
            kind = b.term[0]
            if kind == 'jump':
                at = at.to(b.term[1])
            elif kind == 'landing':
                at = at.to(b.term[1][0])
            elif kind == 'if' and normal and self.constant(b.term[1], at.came) is not None:
                at = at.to(b.term[2 if self.constant(b.term[1], at.came) else 3])
            elif kind in ('if', 'fail'):
                return kind, at.on(len(b.stmts))
            else:
                raise No
            if path is not None:
                path.append(at)

    @staticmethod
    def constant(c, came):
        v, other = against_zero(c, came)
        if v is None:
            return None
        seen, todo, got = set(), [v], set()                                 # through a loop the same constant may come round in merges
        while todo:
            q = real(todo.pop())
            if q.op != 'phi':
                got.add(q.a if q.op == 'const' else None)
            elif id(q) not in seen:
                seen.add(id(q))
                todo += [x for _, x in q.a['args']]
        return (got.pop() != 0) == other if len(got) == 1 and None not in got else None

    def same(self, a, b, ca, cb, made, seen=None):
        """True when two values, one on the handler's way and one on another, are provably one."""
        seen = set() if seen is None else seen
        if not isinstance(a, E) or not isinstance(b, E):
            if isinstance(a, (tuple, list)):
                return isinstance(b, (tuple, list)) and len(a) == len(b) and all(self.same(x, y, ca, cb, made, seen) for x, y in zip(a, b))
            return not isinstance(b, E) and a == b
        a, b = value(a, ca), value(b, cb)
        if a is b:                  # one expression of code both ways run still differs where a merge inside it does
            if a.op in DONE or a.op in ('phi', 'caught') or id(a) in seen:
                return True
            seen.add(id(a))
            return all(self.same(v, v, ca, cb, made, seen) for v in self.w.parts(a))
        if a in made:
            return made[a] is b
        if a.op != b.op or a.w != b.w or a.f != b.f or a.op in DONE or a.op in ('phi', 'caught'):
            return False
        if a.op == 'fconst':
            return bits_of(a.a, a.w) == bits_of(b.a, b.w)                   # -0.0 == 0.0, and a NaN is not even equal to itself
        return a.t == b.t and self.same(a.a, b.a, ca, cb, made, seen)

    def certain(self, v, at):
        """True when a value cannot be null at a place: it was just made, or something was already done with it."""
        if v.op in MADE or self.this(v):
            return True
        b, i = at.b, at.i
        while True:
            for q in b.stmts[:i]:
                if q.op == 'call' and q.a[3] and not self.w.m.methods[q.a[0]].flags & 0x10 and value(q.a[3][0], at.came) is v:
                    return True
                if q.op in ('load', 'store') and q.a[0] == 'obj' and value(q.a[1], at.came) is v:
                    return True
            up = self.up.get(b, b)
            if up is b:
                return False
            b, i = up, len(up.stmts)

    def walk(self, n, p):
        """Run the handler and one way out of the try block side by side: (where the other begins to differ from the try block, where it goes on)."""
        cut, ends, seen, path, budget = [], [], set(), [], [200]
        start = At(n, 0, {n: p})
        path.append(start)

        def consume(at):
            if not cut:
                cut.append(('stmt', at))

        def follow(e, o, made):
            budget[0] -= 1
            if budget[0] < 0:
                raise No
            key = (e.b, e.i, o.b, o.i, *(frozenset(a.came.items()) for a in (e, o)))     # merges differ by the way there
            if key in seen:
                return
            seen.add(key)
            what, e = self.step(e)
            if what is self.ends.get(e.b):
                for _ in range(8):                                          # the test of the exception, where the way still has it
                    q = jumps(o, path, self.tests)
                    if q.b not in self.tests or any(s.op in DONE for s in q.b.stmts[q.i:]) or self.constant(q.b.term[1], q.came) is None:
                        break
                    o = q.to(q.b.term[2 if self.constant(q.b.term[1], q.came) else 3])
                    path.append(o)
                ends.append(o)
                return
            if what == 'if' and e.b in self.tests:
                q = jumps(o, path, (e.b,))
                if q.b is e.b and self.constant(q.b.term[1], q.came) is not None:
                    o = q.to(q.b.term[2 if self.constant(q.b.term[1], q.came) else 3])
                    path.append(o)
                follow(e.to(self.tests[e.b]), o, made)
                return
            if isinstance(what, E):
                before = o
                try:
                    got, o = self.step(o, True, path)
                except No:
                    if what.op != 'check':
                        raise
                    got = None
                if what.op == 'check' and not (isinstance(got, E) and self.alike(what, got, e, o, made)):
                    v, side = against_zero(what.a[0], e.came)             # a null check the other way was spared
                    if v is None or not side or not self.certain(made.get(v, v), o):
                        raise No
                    follow(e.on(e.i + 1), before, made)
                    return
                while not cut and isinstance(got, E) and got.op == 'store' and not self.alike(what, got, e, o, made):
                    got, o = self.step(o.on(o.i + 1), True, path)           # a store that stays in the try block
                if not isinstance(got, E) or not self.alike(what, got, e, o, made):
                    raise No
                consume(o)
                follow(e.on(e.i + 1), o.on(o.i + 1), {**made, what: got})
                return
            c = real(e.b.term[1]) if what == 'if' else None
            try:
                got, q = self.step(o, True, path)
            except No:
                if c is None:
                    raise
                got = None
            if what == 'fail':
                if got != 'fail' or q.b.term[1] != e.b.term[1]:
                    raise No
                return
            if got == 'if':
                d, flip = real(q.b.term[1]), False
                if not self.same(c, d, e.came, q.came, made):
                    a, x = against_zero(c, e.came)
                    b, y = against_zero(d, q.came)
                    if a is None or b is None or not self.same(a, b, e.came, q.came, made):
                        d = None
                    flip = x != y
                if d is not None:
                    consume(q)
                    follow(e.to(e.b.term[2]), q.to(q.b.term[3 if flip else 2]), made)
                    follow(e.to(e.b.term[3]), q.to(q.b.term[2 if flip else 3]), made)
                    return
            v, other = against_zero(c, e.came)                              # the other way was spared a test: what it asks is certain there
            if v is None or not self.certain(made.get(v, v), o):
                raise No
            follow(e.to(e.b.term[2 if other else 3]), o, made)

        follow(At(self.t.hand, 0, {self.t.hand: self.t.begin}), start, {})
        if not ends:
            raise No

        ends = self.meeting(ends)
        end = ends[0]
        if any(not self.agree(end.b, a.came.get(end.b), end.came.get(end.b)) for a in ends):
            raise No
        # the way is its own up to the first thing it does for the finally block, or up to where it runs into the handler's code
        for a in [*path, None]:
            if a is not None and a.b in self.body:                    # it runs into the handler's code
                return ('edge', At(a.came[a.b], 0, a.came), a.b), path[:path.index(a)], ends
            if cut and a is not None and a.b is cut[0][1].b:
                return cut[0], path[:path.index(a) + 1], ends
        if cut:
            return cut[0], path, ends
        if self.acts:
            raise No
        return None, [], ends

    def meeting(self, ends):
        """Where all ways go on: at the first block they share that merges values, for what it merges is lost to a way that jumps past it."""
        rows = []
        for a in ends:
            row = [a]
            last = jumps(a, row)
            rows.append(row if last is row[-1] else [*row, last])
        merging = lambda a: a.i == 0 and a.b not in self.body and bool(self.w.merges.get(a.b))
        shared = set.intersection(*({(a.b, a.i) for a in row} for row in rows))
        first = [next((k for k, a in enumerate(row) if (a.b, a.i) in shared and merging(a)), len(row) - 1) for row in rows]
        out = [row[k] for row, k in zip(rows, first)]
        if len({(a.b, a.i) for a in out}) != 1:
            raise No
        if any(merging(a) for row, k in zip(rows, first) for a in row[:k]):
            raise Unknown('a value that a finally block leaves behind')
        return out

    def alike(self, s, t, e, o, made):
        return s.op == t.op and s.w == t.w and s.t == t.t and self.same(s.a, t.a, e.came, o.came, made)

    def agree(self, b, p, q):
        return all(real(dict(v.a['args']).get(p, v)) is real(dict(v.a['args']).get(q, v)) for v in self.w.merges.get(b, ()))

    def find(self):
        """The ways out: [(cut, where to go on)], and the blocks that stay part of the try block for them."""
        t = self.t
        self.forgotten(self.preds)
        self.acts = any(self.counts(q) for b in self.body for q in b.stmts if q is not self.ends.get(b)) or any(b.term[0] == 'fail' for b in self.body)
        if not self.acts and all(q in self.body or q is t.begin for b in self.body for q in self.preds[b]):
            self.ends, self.tests = {}, {}
            return [], set()                                            # it only passes the exception on, and nothing else runs that code
        inside = {b for b in t.body if b in self.up and b not in self.body}
        ways, stay = [], set()
        todo = [(p, n) for p in inside for n in dict.fromkeys(self.x.targets(p)) if n not in inside]
        done = set()
        while todo:
            p, n = todo.pop()
            if (p, n) in done or n in inside:
                continue
            done.add((p, n))
            try:
                cut, path, ends = self.walk(n, p)
            except No:
                if n in self.body or n.kind or any(q.op in DONE and q.op != 'store' for q in n.stmts) or n.term[0] not in ('jump', 'if'):
                    raise
                inside.add(n)                                               # it cannot raise anything: it may as well be in the try block
                stay.add(n)
                todo += [(n, m) for m in self.x.targets(n)]
                continue
            stay.update(a.b for a in path if a.b not in self.body and a.b is not ends[0].b)
            if cut:
                if cut[0] == 'stmt' and cut[1].b not in self.body:
                    stay.add(cut[1].b)
                ways.append((cut, ends))
        inside |= stay
        once = {}
        for c, (a, *_) in ways:                                             # two ways that meet where they are cut go on in one place
            where = (c[1].b, c[1].i) if c[0] == 'stmt' else (c[1].b, c[2])
            if once.setdefault(where[0] if c[0] == 'stmt' else where, (where[1], a.b, a.i)) != (where[1], a.b, a.i):
                raise No
        cut = {c[1].b for c, _ in ways if c[0] == 'stmt'}
        if self.acts and any(b.term[0] == 'return' for b in inside - cut) or any(a.b in self.body or a.b in inside and not (c[0] == 'stmt' and c[1].b is a.b) for c, (a, *_) in ways):
            raise No                                                        # a way that leaves without it, or goes back into it
        if any(q not in inside for b in stay for q in self.preds[b]):
            raise No                                                        # other code comes this way too
        return ways, stay


class Finals:
    """Rewrites the blocks of a method so that its finally blocks are run by the way out of the try block itself."""
    def __init__(self, w):
        self.w, self.x = w, w.x

    def look(self):
        """Blocks that lead to each block, the last block every way goes through, and the merges of each block."""
        first = self.w.blocks[0]
        up, preds, _, _ = guards.dominators(first, self.w.blocks, lambda b: list(dict.fromkeys(self.x.targets(b))))
        merges, seen, todo = {}, set(), []
        for b in up:
            todo += b.stmts
            todo += [e for e in b.term[1:2] if isinstance(e, E)]
        while todo:
            e = real(todo.pop())
            if id(e) in seen:
                continue
            seen.add(id(e))
            if e.op == 'phi':
                merges.setdefault(e.block, []).append(e)
                todo += [v for _, v in e.a['args']]
            else:
                todo += self.w.parts(e)
        self.w.merges, self.w.preds = merges, preds
        return up, preds

    @staticmethod
    def quiet(b):
        """True for a block where nothing can happen that a try block is about."""
        return b.term[0] in ('jump', 'if', 'try') and not any(q.op in DONE and q.op != 'store' for q in b.stmts)

    def around(self, t, up, preds):
        """A loop within a try block: the try block was cut to the calls in it, and seems to start anew each time round."""
        reach, todo = set(), [t.first]
        while todo:
            b = todo.pop()
            if b not in reach and b is not t.begin:
                reach.add(b)
                todo += self.x.targets(b)
        cycle, todo = set(), [t.begin]
        while todo:
            for q in preds[todo.pop()]:
                if q in reach and q not in cycle:
                    cycle.add(q)
                    todo.append(q)
        if not cycle or any(b not in t.body and not self.quiet(b) for b in cycle):
            return False
        cycle.add(t.begin)
        entries = [(b, [q for q in preds[b] if q not in cycle]) for b in cycle]
        entries = [(b, q) for b, q in entries if q]
        if len(entries) != 1 or entries[0][0] is t.begin or len(entries[0][1]) != 1:
            return False
        head, (p,) = entries[0]
        self.w.rewritten = True
        old = t.begin
        new = self.block(old, [], ('try', head, t.hand))
        new.kind, t.begin, t.first = old.kind, new, head
        old.kind, old.term = None, ('jump', old.term[1])
        self.retarget(p, head, new)
        for n, was in ((head, p), (t.hand, old)):
            for v in self.w.merges.get(n, ()):
                v.a['args'] = [(new if q is was else q, y) for q, y in v.a['args']]
        for u in self.x.trys:
            if u is not t and old in u.body:
                u.body.add(new)
        t.body |= cycle
        return True

    @staticmethod
    def retarget(p, old, new):
        p.term = tuple(new if y is old else [new if z is old else z for z in y] if isinstance(y, list) else y for y in p.term)

    def block(self, like, stmts, term):
        q = type(like)(like.at)
        q.index, q.preds, q.loop, q.writes, q.up = len(self.x.blocks), [], None, like.writes, None
        q.stmts, q.term, q.part = stmts, term, like.part
        self.x.blocks.append(q)
        self.x.reached.add(q.index)
        self.w.blocks.append(q)
        return q

    def run(self):
        """{try block: the blocks of its finally block}; None for one that does nothing."""
        x, out = self.x, {}
        depth = lambda t: 0 if t.up is None else 1 + depth(t.up)
        for t in sorted(x.trys, key=depth, reverse=True):
            up, preds = self.look()
            if t.begin not in up or t.begin.term[0] != 'try':
                continue
            f = Finally(self.w, t)
            try:
                f.handler()
                if self.around(t, up, preds):
                    up, preds = self.look()
                    f = Finally(self.w, t)
                    f.handler()
                f.up, f.preds = up, preds
                ways, stay = f.find()
                edges = {(c[1].b, c[2]) for c, _ in ways if c[0] == 'edge'}
                if any(q not in f.body and q is not t.begin and (q, b) not in edges for b in f.body for q in preds[b]):
                    raise No
            except No:
                continue
            self.up = up
            before = [q for b in up for q in b.stmts]
            self.rewrite(f, ways, stay)
            self.nothing_lost({q for q in before if q not in f.dead and q not in f.ends.values()})
            out[t] = f.body if f.acts else None
        return out

    def nothing_lost(self, before):
        """What a removed copy made is not there any more: nothing may still ask for it."""
        up, _ = self.look()
        there, gone = {q for b in up for q in b.stmts}, set(self.up) - set(up)
        todo = [q for q in there if q.op in DONE] + [e for b in up for e in b.term[1:2] if isinstance(e, E)]
        seen = set()
        while todo:
            e = real(todo.pop())
            if id(e) in seen:
                continue
            seen.add(id(e))
            if e in before and e not in there or e.op == 'phi' and e.block in gone:
                raise Unknown('a value of a finally block that is used after it')
            if e.op == 'phi':
                todo += [v for q, v in e.a['args'] if q in up and e.block in self.x.targets(q)]
            else:
                todo += self.w.parts(e)

    def rewrite(self, f, ways, stay):
        x, t = self.x, f.t
        self.w.rewritten = True
        for b in stay:
            for u in x.trys:
                if u is t or t.begin in u.body:
                    u.body.add(b)
        cuts = {a.b.index: set() for c, (a, *_) in ways if a.i}
        for c, (a, *_) in ways:
            if a.i:
                cuts[a.b.index].add(a.i)
        later = self.carried(f, ways)
        halves = {}
        for c, (a, *_) in ways:                                             # where a way goes on in the middle of a block, that block is split
            if a.i and (a.b, a.i) not in halves:
                for i in sorted(cuts[a.b.index], reverse=True):
                    halves[a.b, i] = self.split(a.b, i)
        inner = [u for u in x.trys if u is t or u.begin in t.body]
        for q in halves.values():                                           # it comes after the finally block, even if the code before it in
            for u in inner:                                                 # the same block is part of the try block
                u.body.discard(q)
        merged = {}
        for c, ends in ways:
            a = ends[0]
            to = halves[a.b, a.i] if a.i else a.b
            if c[0] == 'edge':
                p, old = c[1].b, c[2]
                self.retarget(p, old, to)
            else:
                p = self.moved(c[1].b, c[1].i, halves)
                old = None
                del p.stmts[c[1].i:]
                p.term = ('jump', to)
            if not a.i:
                for v in self.w.merges.get(to, ()):                          # what the block after the finally block merges comes from here now
                    got = self.left(f, c, ends, dict(v.a['args']).get(a.came.get(to), v))
                    if got is v or got.block in f.body or merged.setdefault((v, p), got) is not got:
                        raise Unknown('a value that a finally block leaves behind')
                    v.a['args'] = [*((q, y) for q, y in v.a['args'] if q is not p), (p, got)]
        for v, got in later:                                               # the finally block does not change them: now merged where the ways go on
            to = {halves[a.b, a.i] if a.i else a.b for _, (a, *_) in ways}
            if len(to) != 1:
                raise Unknown('a value that a finally block leaves behind')
            (to,) = to
            self.w.merges[v.block].remove(v)
            rows = list(dict.fromkeys((c[1].b, x) for (c, _), x in zip(ways, got)))
            if len(dict(rows)) != len(rows):
                raise Unknown('a value that a finally block leaves behind')
            v.block, v.a['args'] = to, rows
            self.w.merges.setdefault(to, []).append(v)
        t.body -= f.passed
        for b in f.body:
            b.stmts = [q for q in b.stmts if q not in f.dead]
        for b, end in f.ends.items():
            b.stmts.remove(end)
            b.term = ('endfinally',)
        for b, to in f.tests.items():
            if b not in f.ends:
                b.term = ('jump', to)
        if t.hand.term[0] == 'landing':
            t.hand.term = ('jump', t.hand.term[1][0])
        if not f.acts:
            t.begin.term = ('jump', t.first)

    @staticmethod
    def left(f, c, ends, v):
        """What a value is where a way is cut: only merges in what the way does not run any more are looked through."""
        got = [value(v, {b: q for b, q in a.came.items() if (b in f.body if c[0] == 'edge' else c[1].came.get(b) is not q)}) for a in ends]
        if any(x is not got[0] for x in got):
            raise Unknown('a value that a finally block leaves behind')
        return got[0]

    def carried(self, f, ways):
        """[(merge, its value on each way out)] for what is merged in the handler's code but used only after it."""
        todo = []
        for q in self.up:
            if q not in f.body:
                todo += q.stmts + [e for e in q.term[1:2] if isinstance(e, E)]
        todo += [x for b, rows in self.w.merges.items() if b not in f.body for v in rows for _, x in v.a['args']]
        seen, out = set(), []
        while todo and ways:
            e = real(todo.pop())
            if id(e) in seen:
                continue
            seen.add(id(e))
            if e.op != 'phi':
                todo += self.w.parts(e)
            elif e.block in f.body:
                got = [self.left(f, c, ends, e) for c, ends in ways]
                if any(x is e or x.op == 'phi' and x.block in f.body for x in got):
                    raise Unknown('a value that a finally block leaves behind')
                out.append((e, got))
                todo += got
        return out

    def moved(self, b, i, halves):
        """The half of a split block that a statement is in now."""
        for (whole, k), half in sorted(halves.items(), key=lambda r: -r[0][1]):
            if whole is b and i >= k:
                raise Unknown('a finally block that is entered twice in one block')
        return b

    def split(self, b, i):
        q = self.block(b, b.stmts[i:], b.term)
        del b.stmts[i:]
        b.term = ('jump', q)
        for s in q.stmts:
            s.block = q
        for n in dict.fromkeys(self.x.targets(q)):
            for v in self.w.merges.get(n, ()):
                v.a['args'] = [(q if p is b else p, y) for p, y in v.a['args']]
        for u in self.x.trys:
            if b in u.body:
                u.body.add(q)
        return q
