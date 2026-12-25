"""Try blocks: what a library notes down about exceptions, and which pieces of a method's code they guard."""
import bisect, re, struct

from machine import Numbered
from roles import LOW
from shapes import Unknown

CATCH = '__cxa_begin_catch'
DONE = {'__cxa_end_catch', '__cxa_free_exception'}
AGAIN = {'__cxa_throw', '__cxa_rethrow'}


class Try(Numbered):
    """One try block and the one C++ handler it has: Il2Cpp catches everything and looks at the type itself."""
    def __init__(self, entries, low=0, high=0, back=(), spot=None):
        self.entries, self.low, self.high, self.back, self.spot = entries, low, high, back, spot
        self.up = None                                                  # the try block around it, where the tables tell
        self.begin = self.hand = self.first = None                      # blocks: before it, where exceptions arrive, its first
        self.body = set()
        self.pieces = ()                                                # disjoint tries made from this table entry

    def at_check(self, block, error):
        """Which copy of the handler a check uses, even if several checks jump to one raise."""
        for t in self.pieces:
            if block in t.body or error in t.body:
                return t
        entering = [t for t in self.pieces if t.begin in block.next]
        return entering[0] if len(entering) == 1 else self


class Data:
    """Reads one value after another."""
    def __init__(self, l, a):
        self.l, self.a = l, a

    def take(self, code):
        n = struct.calcsize(code)
        v = struct.unpack(code, bytes(self.l.bytes(self.a, n)))[0]
        self.a += n
        return v

    def small(self):
        """Microsoft's packed numbers: the low bits of the first byte say how many follow."""
        b = self.take('<B')
        for n, (mark, bits) in enumerate(((0, 1), (1, 2), (3, 3), (7, 4))):
            if b & (1 << bits) - 1 == mark:
                for k in range(n):
                    b |= self.take('<B') << 8 * (k + 1)
                return b >> bits
        return self.take('<I')

    def leb(self, signed=False):
        v = n = 0
        while True:
            b = self.take('<B')
            v |= (b & 0x7f) << n
            n += 7
            if not b & 0x80:
                return v - (1 << n) if signed and b & 0x40 else v

    def pointer(self, form, base=0):
        """A pointer in the form the DWARF tables name."""
        if form == 0xff:
            return None
        at = self.a
        v = {0: lambda: self.take('<Q' if self.l.wide else '<I'), 1: self.leb, 2: lambda: self.take('<H'), 3: lambda: self.take('<I'), 4: lambda: self.take('<Q'),
             9: lambda: self.leb(True), 10: lambda: self.take('<h'), 11: lambda: self.take('<i'), 12: lambda: self.take('<q')}[form & 15]()
        if not v:
            return 0
        return v + {0: 0, 0x10: at, 0x30: base}[form & 0x70]


class Frames:
    """Where the functions of an ELF library start and end, and their exception tables, from .eh_frame."""
    def __init__(self, l, a):
        self.l, self.starts, self.rows, self.kinds = l, [], [], {}
        d = Data(l, a)
        version, first, count, table = (d.take('<B') for _ in range(4))
        if version != 1 or table != 0x3b or count == 0xff:
            return
        d.pointer(first, a)
        n = d.pointer(count, a)
        raw = bytes(l.bytes(d.a, 8 * n))
        for start, row in struct.iter_unpack('<ii', raw):
            self.starts.append(a + start)
            self.rows.append(a + row)

    def kind(self, a):
        """(form of addresses, form of the table's address) that the records of one kind use."""
        if a not in self.kinds:
            d = Data(self.l, a + 8)
            d.take('<B')
            text = ''
            while (c := d.take('<B')):
                text += chr(c)
            d.leb(), d.leb(True), d.leb()
            place, table = 0, 0xff
            if text[:1] == 'z':
                d.leb()
                for c in text[1:]:
                    if c == 'P':
                        d.pointer(d.take('<B') & 0x7f)
                    elif c == 'L':
                        table = d.take('<B')
                    elif c == 'R':
                        place = d.take('<B')
            self.kinds[a] = place, table
        return self.kinds[a]

    def around(self, a):
        """(start, end, exception table) of the function an address lies in."""
        k = bisect.bisect_right(self.starts, a) - 1
        if k < 0:
            return None
        d = Data(self.l, self.rows[k])
        d.take('<I')
        at = d.a
        place, table = self.kind(at - d.take('<I'))
        start = d.pointer(place)
        size = d.pointer(place & 15)
        d.leb()
        notes = d.pointer(table & 0x7f) if table != 0xff else None
        return (start, start + size, notes or None) if start <= a < start + size else None


class Guard:
    """The try blocks of one function."""
    code, decided, refused, parts = (), {}, (), {}

    def entries_of(self, pcs, allowed):
        return list(allowed)

    def chain(self, pc):
        """The try blocks around a call, innermost first; None for a call that cannot raise anything."""
        t, out = self.inner(pc), []
        if t is None:
            return None
        while t and t not in out:
            out.append(t)
            t = t.up
        return tuple(out)


class Microsoft(Guard):
    def __init__(self, l, runner, a):
        self.l, self.tries, self.at, self.states, self.parts = l, [], [], [], {}
        table = l.handlers[a][1]
        try:
            old = Data(l, table).take('<I') & 0x1fffffff in (0x19930520, 0x19930521, 0x19930522)
            rows = self.older(table) if old else self.newer(table, a)
        except (KeyError, struct.error, IndexError):
            raise Unknown('exception handlers of another kind') from None
        if self.at != sorted(self.at) or not all(-1 <= s < 1 << 16 for s in self.states):
            raise Unknown('exception handlers of another kind')
        for low, high, handlers in rows:
            if len(handlers) != 1 or not handlers[0][0]:
                raise Unknown('several C++ handlers for one try block')
            _, spot, part, back = handlers[0]
            t = Try([part], low, high, back, spot)
            self.tries.append(t)
        for t in self.tries:
            around = [u for u in self.tries if u is not t and u.low <= t.low and t.high <= u.high and (u.low, u.high) != (t.low, t.high)]
            t.up = min(around, key=lambda u: u.high - u.low, default=None)
            body = runner.code(t.entries[0])
            self.code = [*self.code, *body]
            self.parts.update((c[0], t) for c in body)
        self.starts = []                                                 # where try blocks begin
        self.later(runner.code(a))

    def later(self, code):
        """Constants put on the stack cannot fail: where a try block begins with one, it might as well begin behind it."""
        at = {c[0]: c for c in code}
        jumps = {}
        for c in code:
            if c[2][0] == 'j' and c[3].startswith('0x'):
                jumps.setdefault(int(c[3], 16), []).append(c[0])
        for k in range(len(self.at)):
            before = self.states[k - 1] if k else -1
            if self.states[k] <= before or not any(t.low <= self.states[k] <= t.high and not t.low <= before <= t.high for t in self.tries):
                continue
            stop = self.at[k + 1] if k + 1 < len(self.at) else 1 << 64
            while self.at[k] in at:
                a, size, op, args = at[self.at[k]][:4]
                if op != 'mov' or not re.fullmatch(r'[dq]word ptr \[rsp( \+ (0x)?[0-9a-f]+)?\], (0x)?[0-9a-f]+', args) or a + size >= stop or any(self.inner(j) for j in jumps.get(a, ())):
                    break
                self.at[k] = a + size
            self.starts.append(self.at[k])

    def newer(self, table, a):
        d = Data(self.l, table)
        head = d.take('<B')
        if head & 3:
            raise Unknown('a function whose exception tables are in parts')
        if head & 4:
            d.small()
        if head & 8:
            d.take('<i')
        tries = self.l.base + d.take('<i') if head & 16 else 0
        d, start = Data(self.l, self.l.base + d.take('<i')), a
        for _ in range(d.small()):
            a += d.small()
            self.at.append(a)
            self.states.append(d.small() - 1)
        rows = []
        if tries:
            d = Data(self.l, tries)
            for _ in range(d.small()):
                low, high, _ = d.small(), d.small(), d.small()
                h, handlers = Data(self.l, self.l.base + d.take('<i')), []
                for _ in range(h.small()):
                    b = h.take('<B')
                    if b & 1:
                        h.small()
                    kind = h.take('<i') if b & 2 else 0
                    spot = h.small() if b & 4 else None
                    part = self.l.base + h.take('<i')
                    handlers.append((kind, spot, part, [self.l.base + h.take('<i') if b & 8 else start + h.small() for _ in range(b >> 4 & 3)]))
                rows.append((low, high, handlers))
        return rows

    def older(self, table):
        _, _, _, count, tries, n, places = struct.unpack('<7I', bytes(self.l.bytes(table, 28)))
        for k in range(n):
            at, state = struct.unpack('<Ii', bytes(self.l.bytes(self.l.base + places + 8 * k, 8)))
            self.at.append(self.l.base + at)
            self.states.append(state)
        rows = []
        for k in range(count):
            low, high, _, n, where = struct.unpack('<iiiiI', bytes(self.l.bytes(self.l.base + tries + 20 * k, 20)))
            handlers = [struct.unpack('<IIiII', bytes(self.l.bytes(self.l.base + where + 20 * j, 20))) for j in range(n)]
            rows.append((low, high, [(kind, spot or None, self.l.base + part, None) for _, kind, spot, part, _ in handlers]))
        return rows

    def inner(self, pc):
        if pc in self.parts:                                            # an exception in a handler belongs to what is around its try block
            return self.parts[pc].up or False
        k = bisect.bisect_right(self.at, pc) - 1
        s = self.states[k] if k >= 0 else -1
        return min((t for t in self.tries if t.low <= s <= t.high), key=lambda t: t.high - t.low, default=False)

    def begins(self, code, first, i):
        """Where the code that a call's try block guards begins."""
        c = self.chain(code[i][0])
        return next(j for j in range(first, i + 1) if self.chain(code[j][0]) == c)


def quiet(name):
    """Whether a function of another library never raises anything: C's own, and all of the C++ library's part in exceptions but
    the two that throw. The compiler knows, and notes nothing down for a call of them, even in the middle of a try block."""
    return bool(name) and name not in AGAIN and not name.startswith(('_Z', '_Unwind_', '__cxa_guard_'))


def whole(place):
    """A register by its full name, whatever part of it is meant; memory without its size."""
    return LOW.get(place, re.sub(r'^\w+ ptr ', '', place))


class Itanium(Guard):
    """Every call that may raise something is listed with the place where its exceptions arrive."""
    def __init__(self, l, runner, a, table):
        self.tries, self.at, self.rows, self.decided, self.refused, self.name = [], [], [], {}, [], runner.name
        d = Data(l, table)
        base = d.pointer(d.take('<B')) or a
        kinds = d.take('<B')
        types = d.leb() if kinds != 0xff else 0
        types += d.a
        wide = {2: 2, 3: 4, 10: 2, 11: 4}.get(kinds & 15, 8 if l.wide else 4)
        form = d.take('<B')
        end = d.leb()
        end += d.a
        while d.a < end:
            start, size, place, action = d.pointer(form) or 0, d.pointer(form) or 0, d.pointer(form) or 0, d.leb()
            catches = False
            if action:
                q = Data(l, end + action - 1)
                for _ in range(64):
                    kind = q.leb(True)
                    at = q.a
                    step = q.leb(True)
                    catches = catches or kind > 0 and any(l.bytes(types - kind * wide, wide))       # no type: whatever comes ends the program
                    if not step:
                        break
                    q.a = at + step
            self.at.append(a + start)
            self.rows.append((a + start + size, base + place if place else None, catches))
        self.landing = {}

    def arrive(self, code, at):
        """Follow every landing place to where C++ takes the exception; those that meet belong to one try block."""
        homes, calls = {}, [c for c in code if c[2] == 'call']
        starts = [c[0] for c in calls]

        def raises(low, high):
            """Whether anything in a row of the table can raise something. The two ends of a handler cannot, but C++ lists them,
            with a way on that nothing ever takes: it runs an object's clean-up, which Il2Cpp's own code has called by then."""
            some = calls[bisect.bisect_left(starts, low):bisect.bisect_left(starts, high)]
            return not some or any(not c[3].startswith('0x') or not quiet(self.name(int(c[3], 16))) for c in some)
        for place in dict.fromkeys(p for low, (high, p, catches) in zip(self.at, self.rows) if p and catches and raises(low, high)):
            pc, held, seen = place, {'rdx'}, set()                          # where the number of the kind of exception is
            while True:
                if pc not in at or pc in seen:
                    raise Unknown('a landing place of another shape')
                seen.add(pc)
                i = at[pc]
                _, size, op, args = code[i]
                a = args.split(', ') if args else []
                if op == 'mov':
                    held = held | {whole(a[0])} if whole(a[1]) in held else held - {whole(a[0])}
                elif op == 'jmp' and args.startswith('0x'):
                    pc = int(args, 16)
                    continue
                elif op == 'cmp' and whole(a[0]) in held:
                    j = i + 1
                    while code[j][2] in ('mov', 'lea', 'nop'):
                        j += 1
                    if code[j][2] not in ('je', 'jne'):
                        raise Unknown('a landing place of another shape')
                    after, to = code[j][0] + code[j][1], int(code[j][3], 16)
                    yes, no = (to, after) if code[j][2] == 'je' else (after, to)
                    self.decided[code[j][0]] = yes
                    self.refused.append(no)
                    for k in range(i + 1, j):
                        seen.add(code[k][0])
                    pc = yes
                    continue
                elif op == 'call':
                    name = self.name(int(args, 16)) if args.startswith('0x') else None
                    if name == CATCH:
                        break
                    if name not in DONE:
                        raise Unknown('a landing place of another shape')
                elif op in ('ret', 'ud2') or op[0] == 'j':
                    raise Unknown('a landing place of another shape')
                pc += size
            if pc not in homes:
                homes[pc] = Try([])
                self.tries.append(homes[pc])
            homes[pc].entries.append(place)
            homes[pc].low = pc
            self.landing[place] = homes[pc]

    def inner(self, pc):
        k = bisect.bisect_right(self.at, pc) - 1
        if k < 0 or pc >= self.rows[k][0]:
            return None
        return self.landing.get(self.rows[k][1]) or False

    def entries_of(self, pcs, allowed):
        found = []
        for pc in pcs:
            k = bisect.bisect_right(self.at, pc) - 1
            if k >= 0 and pc < self.rows[k][0] and self.rows[k][1] in allowed and self.rows[k][1] not in found:
                found.append(self.rows[k][1])
        return found or list(allowed)

    def begins(self, code, first, i):
        return i


def of(l, runner, a):
    """What is known about the exceptions of the function at an address; None without a try block."""
    if l.windows:
        if a not in l.handlers:
            return None
        g = Microsoft(l, runner, a)
        return g if g.tries else None
    if l.frames is None:
        return None
    row = l.frames.around(a)
    if not row or not row[2]:
        return None
    g = Itanium(l, runner, row[0], row[2])
    return g if any(p and catches for _, p, catches in g.rows) else None


# ---- which blocks a try block consists of -----------------------------------------------------------
def dominators(first, blocks, follow=lambda b: b.next):
    """{block: the last one that every way to it goes through}."""
    order, seen, stack = [], {first}, [(first, iter(follow(first)))]
    while stack:
        b, it = stack[-1]
        n = next(it, None)
        if n is None:
            order.append(b)
            stack.pop()
        elif n not in seen:
            seen.add(n)
            stack.append((n, iter(follow(n))))
    order.reverse()
    at = {b: i for i, b in enumerate(order)}
    preds = {b: [] for b in order}
    for b in order:
        for n in follow(b):
            preds[n].append(b)
    rows = immediate([[at[q] for q in preds[b]] for b in order], [[at[n] for n in follow(b)] for b in order])
    up = {b: order[u] for b, u in zip(order, rows)}

    def meet(x, y):
        while x is not y:
            while at[x] > at[y]:
                x = up[x]
            while at[y] > at[x]:
                y = up[y]
        return x
    return up, preds, meet, at


def immediate(preds, follow):
    """The same by numbers, for a graph that starts at 0 and is all reached from there (Lengauer and Tarjan): methods with
    thousands of blocks that all lead to one place took too long the simple way."""
    n = len(preds)
    number, vertex, parent = [-1] * n, [0], [0] * n
    number[0], stack = 0, [(0, iter(follow[0]))]
    while stack:
        v, it = stack[-1]
        w = next(it, None)
        if w is None:
            stack.pop()
        elif number[w] < 0:
            number[w] = len(vertex)
            vertex.append(w)
            parent[number[w]] = number[v]
            stack.append((w, iter(follow[w])))
    semi, label, above, up, bucket = list(range(n)), list(range(n)), [-1] * n, [0] * n, [[] for _ in range(n)]

    def least(v):
        path = []
        while above[v] >= 0 and above[above[v]] >= 0:
            path.append(v)
            v = above[v]
        for x in reversed(path):
            a = above[x]
            if semi[label[a]] < semi[label[x]]:
                label[x] = label[a]
            above[x] = above[a]
        return label[path[0] if path else v]
    for w in range(n - 1, 0, -1):
        for q in preds[vertex[w]]:
            semi[w] = min(semi[w], semi[least(number[q])])
        bucket[semi[w]].append(w)
        above[w] = p = parent[w]
        for v in bucket[p]:
            u = least(v)
            up[v] = u if semi[u] < semi[v] else p
        bucket[p] = []
    for w in range(1, n):
        if up[w] != semi[w]:
            up[w] = up[up[w]]
    out = [0] * n
    for w in range(1, n):
        out[vertex[w]] = vertex[up[w]]
    return out


def turns(t, d, body, preds, up, chains, done):
    """What leads back to the first block: a loop inside the try block, unless its handler goes on in the loop as well."""
    loop, todo = {d}, []
    for q in preds[d]:
        b = q
        while b is not d and up[b] is not b:
            b = up[b]
        if b is d:
            todo.append(q)
    while todo:
        b = todo.pop()
        if b not in loop:
            loop.add(b)
            todo += preds[b]
    more = loop - body
    if not more and loop == {d} or any(chains.get(b) is not None and t not in chains[b] for b in more):
        return set()
    seen, todo = set(), list(t.entries_at)
    while todo:                                                       # only the handler's own code
        b = todo.pop()
        if b in loop:
            return set()
        if b not in seen and b not in up:
            seen.add(b)
            todo += b.next
    return more


def _raw_region(t, wanted, up, preds, meet, chains, done):
    """The smallest dominated region covering `wanted`, whole inner try blocks, and safe loop back-edges."""
    for _ in range(50):
        d = None
        for b in wanted:
            d = b if d is None else meet(d, b)
        for u in done:
            if d in u.body or d is u.hand:
                d = u.begin
        body, todo = {d}, [b for b in wanted]
        while todo:
            b = todo.pop()
            if b not in body:
                body.add(b)
                todo += preds[b]
        more = set()
        for u in done:
            if u.begin in body or u.body & body:
                more |= ({u.begin, u.hand} | u.body) - body
        if not more and d in body:
            more = turns(t, d, body, preds, up, chains, done)
            if not more:
                return d, body
        wanted |= more | {d}
    raise Unknown('try blocks that cross each other')


def region(t, wanted, first, blocks, chains, done):
    """The blocks from the first one a try block needs to all the others, with whole try blocks inside it."""
    up, preds, meet, at = dominators(first, blocks)
    wanted = {b for b in wanted if b in up}
    if not wanted:
        return None
    d, body = _raw_region(t, wanted, up, preds, meet, chains, done)
    if any(chains.get(b) == () for b in body):
        raise Unknown('a try block mixed with other code')
    return d, body


def split_region(t, wanted, first, blocks, chains, done, limit=8):
    """Split a try block into disjoint sub-regions when non-try code separates blocks sharing one handler."""
    up, preds, meet, at = dominators(first, blocks)
    wanted = {b for b in wanted if b in up}
    if not wanted:
        return []

    def part(group, left):
        d, body = _raw_region(t, set(group), up, preds, meet, chains, done)
        bad = {b for b in body if chains.get(b) == ()}
        if not bad:
            return [(set(group), d, body)]
        if left <= 1:
            raise Unknown('a try block mixed with other code')
        after, todo = set(bad), list(bad)
        while todo:
            cur = todo.pop()
            for n in cur.next:
                if n in body and n not in after:
                    after.add(n)
                    todo.append(n)
        w_after = group & after
        w_before = group - w_after
        if not w_before or not w_after:
            def top(b):
                if b is d:
                    return None
                cur = up[b]
                while cur is not b and cur is not d:
                    if cur in group:
                        return cur
                    b, cur = cur, up[cur]
                return None
            entries = [b for b in group if top(b) is None]
            if len(entries) >= 2 and len(entries) <= left:
                groups = {e: {e} for e in entries}
                for b in group:
                    cur = b
                    while cur not in groups:
                        cur = up[cur]
                    groups[cur].add(b)
                out = []
                for g in groups.values():
                    out += part(g, left - len(out))
                for i in range(len(out)):
                    for j in range(i + 1, len(out)):
                        if out[i][2] & out[j][2]:
                            raise Unknown('a try block mixed with other code')
                return out
            raise Unknown('a try block mixed with other code')
        a = part(w_before, left - 1)
        b = part(w_after, left - len(a))
        out = a + b
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                if out[i][2] & out[j][2]:
                    raise Unknown('a try block mixed with other code')
        return out

    return part(wanted, limit)
