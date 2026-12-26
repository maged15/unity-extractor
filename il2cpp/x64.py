"""x86-64 instructions for the lifter."""
import collections, re, types

import guards
import machine as mc
from machine import E, Block, as_float, as_int, binary, compare, const, fconst, high, insert, isc, join, known_bits, low, negate, real, select, sx, tr, zx
from lift import Lifter, same
from program import prim
from shapes import CAST, NULL, RANGE, Unknown

SIZES = {'byte': 1, 'word': 2, 'dword': 4, 'qword': 8, 'xmmword': 16}
WHOLE, PART = {}, {}
for n, (d, w, b) in {'rax': ('eax', 'ax', 'al'), 'rbx': ('ebx', 'bx', 'bl'), 'rcx': ('ecx', 'cx', 'cl'), 'rdx': ('edx', 'dx', 'dl'), 'rsi': ('esi', 'si', 'sil'), 'rdi': ('edi', 'di', 'dil'), 'rbp': ('ebp', 'bp', 'bpl'), 'rsp': ('esp', 'sp', 'spl'),
                     **{f'r{i}': (f'r{i}d', f'r{i}w', f'r{i}b') for i in range(8, 16)}}.items():
    for r, bits in ((n, 64), (d, 32), (w, 16), (b, 8)):
        PART[r] = n, bits
HIGH = {'ah': 'rax', 'bh': 'rbx', 'ch': 'rcx', 'dh': 'rdx'}
SIZE = {'byte': 1, 'word': 2, 'dword': 4, 'qword': 8, 'xmmword': 16, 'ymmword': 32, 'tbyte': 10}
KEEPS = {'mov', 'movabs', 'movzx', 'movsx', 'movsxd', 'lea', 'movss', 'movsd', 'movaps', 'movups', 'movd', 'movq', 'nop'}
JUMPS = {'je', 'jne', 'jl', 'jle', 'jg', 'jge', 'jb', 'jbe', 'ja', 'jae', 'js', 'jns', 'jp', 'jnp', 'jo', 'jno'}
IDLE = {'nop', 'int3', 'endbr64', 'ud2', 'hlt', 'data16'}
OWN = {NULL, RANGE, CAST, 'System.ArrayTypeMismatchException'}              # the errors that instructions of IL raise themselves
NULL_TARGET = b"Delegate to an instance method cannot have null 'this'."                    # and the one of making a delegate
FLOAT = {'add': 'fadd', 'sub': 'fsub', 'mul': 'fmul', 'div': 'fdiv'}
MEM = re.compile(r'(?:(\w+) ptr )?\[([^\]]+)\]')
READS = {'cmp', 'test', 'ucomiss', 'ucomisd', 'comiss', 'comisd', 'push', 'bt', 'mul', 'div', 'idiv', 'call', 'jmp', 'nop'}


def vector(text):
    return text[:3] == 'xmm' and text[3:4].isdigit()


def operands(text):
    return text.split(', ') if text else []


def regs(text):
    """The registers named in an operand, by their full names, without those that only find places on the stack or in the file."""
    return {PART[w][0] for w in re.findall(r'[a-z][a-z0-9]*', text) if w in PART} - {'rsp'}


def rings(area):
    """The parts of a graph in which every block leads to every other one."""
    number, low, stack, on, out = {}, {}, [], set(), []
    for root in sorted(area, key=lambda b: b.at):
        if root in number:
            continue
        work = [(root, iter(root.next))]
        number[root] = low[root] = len(number)
        stack.append(root)
        on.add(root)
        while work:
            b, it = work[-1]
            n = next((n for n in it if n in area), None)
            if n is None:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[b])
                if low[b] == number[b]:
                    ring = set()
                    while b not in ring:
                        ring.add(stack.pop())
                    on -= ring
                    if len(ring) > 1:
                        out.append(ring)
            elif n not in number:
                number[n] = low[n] = len(number)
                stack.append(n)
                on.add(n)
                work.append((n, iter(n.next)))
            elif n in on:
                low[b] = min(low[b], number[n])
    return out


class X64(Lifter):
    def __init__(self, *a):
        super().__init__(*a)
        windows = self.p.l.windows
        self.volatile = ['rax', 'rcx', 'rdx', 'r8', 'r9', 'r10', 'r11', *([] if windows else ['rsi', 'rdi']), *(f'xmm{i}' for i in range(6 if windows else 16))]

    # ---- control flow --------------------------------------------------------------------------
    def graph(self):
        a, end = self.start, self.p.end_of(self.start)
        code = self.r.code(a)
        self.trys, guard = [], guards.of(self.p.l, self.r, a)
        self.rethrows = set()                                           # raises that keep where the exception came from: not ones the source wrote
        self.guard, self.stores = guard, []
        if guard:
            code = [*code, *guard.code]
        at = {c[0]: i for i, c in enumerate(code)}
        self.throws, self.slot_cache, self.quiet, self.tables = {}, {}, set(), {}
        self.made, self.data = {}, set()                                   # data: tables between the code
        heads, todo, reached, behind = {a}, [a], set(), []
        if guard:
            if not guard.tries:
                guard.arrive(code, at)
            for t in guard.tries:
                heads |= {*t.entries, *(t.back or ())}
                todo += [*t.entries, *(t.back or ())]
            behind += guard.refused
        known = self.looked_up(code)
        ends = {}
        while todo:
            i = at.get(todo.pop())
            if i is None:
                raise Unknown('a jump into the middle of an instruction')
            while i < len(code) and code[i][0] not in reached:
                pc, size, op, args = code[i]
                reached.add(pc)
                if op in JUMPS or op == 'jmp':
                    to = int(args, 16) if args.startswith('0x') else None
                    if op == 'jmp' and to is None:
                        rows = self.jump_table(code, i)
                        if rows is None:
                            ends[pc] = ('tail', args)
                        else:
                            heads |= set(rows)
                            todo += rows
                            ends[pc] = ('table', rows)
                    elif op == 'jmp' and to not in at:
                        ends[pc] = ('tail', args)
                    elif op == 'jmp':
                        heads.add(to)
                        todo.append(to)
                        ends[pc] = ('jump', to)
                    elif guard and pc in guard.decided:
                        heads.add(guard.decided[pc])
                        todo.append(guard.decided[pc])
                        ends[pc] = ('jump', guard.decided[pc])
                    elif op in ('je', 'jne') and to in at and known and self.tests(code, i) in known:
                        on, off = (to, pc + size) if op == 'jne' else (pc + size, to)
                        heads.add(on)
                        todo.append(on)
                        behind.append(off)
                        ends[pc] = ('jump', on)
                    else:
                        if to not in at:                                   # another method in place of the rest
                            at[to] = len(code)
                            code = [*code, (to, 0, 'jmp', args)]
                            ends[to] = ('tail', args)
                            reached.add(to)
                        heads |= {to, pc + size}
                        todo += [to, pc + size]
                        ends[pc] = ('if', to, pc + size)
                    break
                if op == 'ret' or op in ('ud2', 'int3', 'hlt'):
                    ends[pc] = ('stop',) if op != 'ret' else ('back',) if guard and pc in guard.parts else ('ret',)
                    break
                if op == 'call' and args.startswith('0x') and (int(args, 16) in self.r.endings or self.r.gone(int(args, 16)) or self.r.thrower(int(args, 16))):
                    ends[pc] = ('stop',)
                    if self.r.thrower(int(args, 16)):                      # the compiler did not know, and went on behind it
                        behind.append(pc + size)
                    break
                i += 1
            else:
                if i >= len(code):
                    raise Unknown('code that runs past its end')
        excused = set()
        while behind:
            i = at.get(behind.pop())
            while i is not None and i < len(code) and code[i][0] not in reached and code[i][0] not in excused:
                pc, size, op, args = code[i]
                excused.add(pc)
                if (op in JUMPS or op == 'jmp') and args.startswith('0x'):
                    behind.append(int(args, 16))
                if op in ('jmp', 'ret', 'ud2', 'int3', 'hlt'):
                    break
                i += 1
        if any(c[0] not in reached and c[2] not in IDLE for c in code):
            left = [c for c in code if c[0] not in reached and c[0] not in excused and c[2] not in IDLE and c[0] + c[1] <= min(self.data, default=1 << 64)]
            if not all(self.filler(c) for c in left):
                self.unwinding(left)

        def cut():
            blocks = {}
            for h in sorted(heads):
                b = blocks[h] = Block(h)
                b.index = len(blocks)
                i = at[h]
                while True:
                    b.code.append(code[i])
                    pc, size = code[i][:2]
                    if pc in ends:
                        b.end = ends[pc]
                        break
                    i += 1
                    if code[i][0] in heads:
                        b.end = ('jump', code[i][0])
                        break
                if guard:
                    b.part = guard.parts.get(h)
            for b in blocks.values():
                e = b.end
                b.next = [blocks[x] for x in {'jump': lambda: [e[1]], 'if': lambda: [e[1], e[2]], 'table': lambda: list(dict.fromkeys(e[1])), 'back': lambda: list(dict.fromkeys(b.part.back or ()))}.get(e[0], lambda: [])()]
            self.throws = {}
            return blocks
        blocks = cut()
        self.blocks = list(blocks.values())
        self.arrange(self.enclose(cut, blocks, heads, a) if guard else blocks[a])
        self.unroll()

    def open_up(self, b, i, a, tail):
        """Put the code of a small function in place of a call to it."""
        code = self.r.code(a)
        depth = self.nested.get(b, 0) + 1
        if not code or len(code) > 320 or depth > 6 or len(self.blocks) > 700 or b.kind or b.end == ('stop',) and i == len(b.code) - 1 or guards.of(self.p.l, self.r, a):
            return False
        at = {c[0]: j for j, c in enumerate(code)}
        heads, ends, todo, reached = {a}, {}, [a], set()
        while todo:
            j = at.get(todo.pop())
            if j is None:
                return False
            while code[j][0] not in reached:
                pc, size, op, args = code[j]
                reached.add(pc)
                to = int(args, 16) if args.startswith('0x') else None
                if op in JUMPS:
                    if to not in at or pc + size not in at:
                        return False
                    ends[pc] = ('if', to, pc + size)
                elif op == 'jmp':
                    ends[pc] = ('jump', to) if to in at else ('away',)
                elif op in ('ret', 'ud2', 'int3', 'hlt'):
                    ends[pc] = ('back',) if op == 'ret' else ('stop',)
                elif op == 'call' and to is not None and (to in self.r.endings or self.r.gone(to) or self.r.thrower(to)):
                    ends[pc] = ('stop',)
                if pc in ends:
                    heads |= set(ends[pc][1:])
                    todo += ends[pc][1:]
                    break
                j += 1
                if j >= len(code):
                    return False
        new = {h: Block(h) for h in heads}
        call = b.code[i]
        rest = None
        if not tail:
            rest = Block(call[0] + call[1])
            rest.code = b.code[i + 1:] or [(call[0] + call[1], 0, 'nop', '')]
            rest.end, rest.next, rest.part = b.end, b.next, b.part
        for h, q in new.items():
            q.part, j = b.part, at[h]
            while True:
                c = code[j]
                end = ends.get(c[0])
                if end is None:
                    q.code.append(c)
                    j += 1
                    if code[j][0] in heads:
                        q.end, q.next = ('jump', code[j][0]), [new[code[j][0]]]
                        break
                    continue
                q.end, q.next = end, [new[x] for x in end[1:]]
                if end[0] in ('back', 'away') and not tail:
                    q.code.append((c[0], 0, 'rise', ''))
                    if end[0] == 'away':
                        q.code.append((c[0], c[1], 'call', c[3]))
                    q.end, q.next = ('jump', rest.at), [rest]
                else:
                    q.code.append(c)
                    if tail and end[0] in ('back', 'away'):
                        q.end = ('ret',) if end[0] == 'back' else ('tail', c[3])
                break
        b.code = [*b.code[:i], (call[0], 0, 'nop' if tail else 'dive', '')]
        b.end, b.next = ('jump', a), [new[a]]
        for q in (*new.values(), *([rest] if rest else ())):
            self.nested[q] = depth if q is not rest else depth - 1
            for t in self.trys:
                if b in t.body:
                    t.body.add(q)
        self.throws, self.quiet, self.slot_cache = {}, set(), {}
        self.arrange(self.blocks[0])
        self.unroll()
        return True

    def one_each(self):
        """The compiler moves the test whether a class was seen to from the start of a loop to its end and leaves the call where it was, so the
        loop can be entered at the call and behind it. With a call of its own for each way there, only one place to enter is left."""
        again = False
        for b in list(self.blocks):
            if (len(b.preds) < 2 or b.kind or b.part or b.end[0] != 'jump' or len(b.code) > 8 or len(self.blocks) > 700
                    or not any(c[2] == 'call' and c[3].startswith('0x') and self.r.what(int(c[3], 16)) == 'init' for c in b.code) or sum(c[2] == 'call' for c in b.code) > 1 or any(t.first is b for t in self.trys)):
                continue
            for q in list(dict.fromkeys(b.preds))[1:]:
                x = Block(b.at)
                x.code, x.end, x.next, x.part = b.code, b.end, list(b.next), b.part
                q.next = [x if n is b else n for n in q.next]
                if b in self.nested:
                    self.nested[x] = self.nested[b]
                for t in self.trys:
                    if b in t.body:
                        t.body.add(x)
                again = True
        if again:
            self.throws, self.quiet, self.slot_cache = {}, set(), {}
            self.arrange(self.blocks[0])

    def unroll(self):
        """Loops that copy a large struct piece by piece, a known number of times: one copy after the other."""
        self.one_each()

        def sets(c, r):
            return r in self.written(types.SimpleNamespace(code=[c]))

        def rounds(b):
            if b.end[0] != 'if' or len(b.next) != 2 or b not in b.next or b.kind or b.code[-1][2] != 'jne':
                return None
            i = next((i for i in range(len(b.code) - 2, -1, -1) if not b.code[i][2].startswith(('mov', 'lea', 'nop'))), None)
            if i is None or not (b.code[i][2] == 'dec' or b.code[i][2] == 'sub' and operands(b.code[i][3])[1] == '1'):
                return None
            r = PART.get(operands(b.code[i][3])[0], (None,))[0]
            rest = [c for j, c in enumerate(b.code[:-1]) if j != i]
            if r is None or any(sets(c, r) or not c[2].startswith(('mov', 'lea', 'nop', 'add', 'sub')) for c in rest) or not any(vector(operands(c[3])[0]) for c in rest if c[3]):
                return None
            q = b
            for _ in range(8):
                before = [x for x in q.preds if x is not b]
                if len(before) != 1:
                    return None
                q = before[0]
                for c in reversed(q.code):
                    if sets(c, r):
                        a = operands(c[3])
                        return int(a[1], 0) if c[2] == 'mov' and re.fullmatch(r'(0x)?[0-9a-f]+', a[1]) else None
            return None
        again = False
        for b in self.blocks:
            n = rounds(b)
            if n is None or not 0 < n <= 64:
                continue
            out, last = next(x for x in b.next if x is not b), b
            b.code, again = b.code[:-1], True
            for _ in range(n - 1):
                x = Block(b.at)
                x.code, x.part = b.code, b.part
                last.end, last.next = ('jump', b.at), [x]
                if b in self.nested:
                    self.nested[x] = self.nested[b]
                for t in self.trys:
                    if b in t.body:
                        t.body.add(x)
                last = x
            last.end, last.next = ('jump', out.at), [out]
        if again:
            self.throws, self.quiet, self.slot_cache = {}, set(), {}
            self.arrange(self.blocks[0])

    def do_dive(self):
        self.b.defs['rsp'] = binary('sub', self.get('rsp'), const(8))

    def do_rise(self):
        self.b.defs['rsp'] = binary('add', self.get('rsp'), const(8))

    def enclose(self, cut, blocks, heads, a):
        """Put the try blocks into the control flow: a block before each, which goes on to its code and to its handler."""
        guard = self.guard
        def silent(a):
            """What raises nothing, whatever the tables list."""
            if guard.parts:
                return self.r.name(a) in {guards.CATCH, *guards.DONE}
            return guards.quiet(self.r.name(a)) or self.r.role.get(self.r.thunk(a)) == 'copy'
        calls = lambda b: [i for i, c in enumerate(b.code) if c[2] == 'call' and guard.chain(c[0]) is not None and not (c[3].startswith('0x') and silent(int(c[3], 16)))]

        def checked():
            """{block: the try blocks around the check that comes just before it}: what it reads was checked there, and in C# only the read itself is there."""
            out = {}
            for b in blocks.values():
                if b.end[0] == 'if':
                    for n, other in ((b.next[0], b.next[1]), (b.next[1], b.next[0])):
                        for _ in range(8):
                            if n.end[0] != 'jump' or not all(c[2] in IDLE or c[2] == 'jmp' for c in n.code):
                                break
                            n = n.next[0]
                        if self.only_throws(n) and calls(n):
                            c = guard.chain(n.code[calls(n)[-1]][0])
                            if c and len(c) >= len(out.get(other, ())):
                                out[other] = c
            return out
        if not guard.parts:                                               # which try block a handler is in shows in what it passes on
            for t in guard.tries:
                seen, todo = set(), [next(b for b in blocks.values() if any(c[0] == t.low for c in b.code))]
                while todo:
                    b = todo.pop()
                    if b in seen:
                        continue
                    seen.add(b)
                    names = {self.r.name(int(c[3], 16)): c[0] for c in b.code if c[2] == 'call' and c[3].startswith('0x') and c[0] >= (t.low if b.at <= t.low else 0)}
                    for name, pc in names.items():
                        if name in guards.AGAIN and guard.inner(pc) not in (None, False, t):
                            t.up = guard.inner(pc)
                    if not guards.DONE & set(names):
                        todo += b.next
        first = checked()
        for b in blocks.values():
            if self.only_throws(b):
                continue
            rows, last = calls(b), None
            lead = first.get(b, ()) if any('[' in c[3] and '[rsp' not in c[3] and '[rip' not in c[3] for c in b.code[:rows[0] if rows else None]) else ()
            for i in rows:
                c = guard.chain(b.code[i][0])
                before = lead if last is None else guard.chain(b.code[last][0])
                if c != before:
                    start = 0 if last is None else last + 1
                    j = i if lead and last is None else guard.begins(b.code, start, i) if len(c) >= len(before) else start
                    heads.add(b.code[j][0])
                last = i
            if last is not None and last + 1 < len(b.code) and not b.part:
                heads.add(b.code[last + 1][0])
        there = {c[0] for b in blocks.values() for c in b.code}
        heads.update(x for x in getattr(guard, 'starts', ()) if x in there)
        blocks = cut()
        first, chains, checks = checked(), {}, set()

        def repeated(b, other):
            """Whether code after a check still has the read it was for: one whose result nobody uses is left out, and only its check stays."""
            last = next((c for c in b.code[::-1] if c[2] in ('cmp', 'test')), None)
            rows = operands(last[3]) if last else ()
            null = len(rows) == 2 and (last[2] == 'test' and rows[0] == rows[1] or last[2] == 'cmp' and rows[1] in ('0', '0x0'))
            if rows and last[2] == 'cmp' and not null and rows[0] in PART and re.fullmatch(r'0x[0-9a-f]+|\d+', rows[1]) and any(c[2] in ('je', 'jne') for c in b.code[-1:]):
                return False                                               # `x == 24 ? null : y`: no read asks that again
            asked = {r for c in b.code[-3:] if c[2] in ('cmp', 'test') for r in regs(c[3])}
            copied = [tuple(PART[w][0] for w in operands(c[3])) for c in b.code if c[2] in ('mov', 'movsxd') and all(w in PART for w in operands(c[3]))]
            for x, y in copied[::-1] + copied:                             # the same number in another register
                if x in asked or y in asked:
                    asked |= {x, y}
            seen, todo = {b}, [(other, asked)]
            while todo and len(seen) < 40:
                n, asked = todo.pop(0)
                if n in seen:
                    continue
                seen.add(n)
                asked = set(asked)
                for c in n.code:
                    if asked & {r for m in re.findall(r'\[([^]]*)\]', c[3]) for r in regs(m)}:
                        return True
                    if c[2] == 'call':
                        if null and self.conv.ints[0] in asked:                     # a method of the object: calling it asks the same
                            return True
                        break
                    rows = operands(c[3])
                    if c[2] in ('mov', 'movsxd') and len(rows) == 2 and all(w in PART for w in rows) and PART[rows[1]][0] in asked:
                        asked.add(PART[rows[0]][0])
                    elif rows and rows[0] in PART and c[2] not in READS:
                        asked.discard(PART[rows[0]][0])
                else:
                    todo += [(q, asked) for q in n.next]
            return False
        lone = {n for b in blocks.values() if b.end[0] == 'if' for n, other in ((b.next[0], b.next[1]), (b.next[1], b.next[0]))
                if self.only_throws(n) and calls(n) and not repeated(b, other)}
        for b in blocks.values():
            rows = calls(b)
            if self.only_throws(b) and not (rows and guard.chain(b.code[rows[-1]][0]) and self.raises_itself(b.code[rows[-1]])):
                checks.add(b)                                            # one of the runtime's own errors: raised by the read or call that repeats it
                if b in lone and guard.chain(b.code[calls(b)[-1]][0]):
                    chains[b] = guard.chain(b.code[calls(b)[-1]][0])     # or here, where nothing repeats it
            elif rows:
                chains[b] = guard.chain(b.code[rows[0]][0])
            elif b in first and any('[' in c[3] and '[rsp' not in c[3] and '[rip' not in c[3] for c in b.code):
                chains[b] = first[b]
        def raised(b):
            """The try blocks around the error that a block is certain to end in, however it gets there."""
            for _ in range(8):
                if b.end[0] != 'jump' or calls(b):
                    break
                b = b.next[0]
            return guard.chain(b.code[calls(b)[-1]][0]) if b in checks and calls(b) else None
        for b in blocks.values():
            if b not in checks and b not in chains and b.next and b.end[0] in ('if', 'jump') and not calls(b):
                ends = [raised(n) for n in b.next]
                if all(ends) and all(c == ends[0] for c in ends):          # no read or call comes after it that would raise the error instead
                    chains[b] = ends[0]
        for b in [b for b in blocks.values() if b.end[0] == 'back']:       # the end of a handler, once for each way to it: which one it was says where to go on
            for q in [q for q in blocks.values() if b in q.next][1:]:
                n = Block(b.at)
                n.code, n.end, n.next, n.part = b.code, b.end, list(b.next), b.part
                q.next = [n if x is b else x for x in q.next]
                blocks[b.at, q.at] = n
        start, left = blocks[a], list(guard.tries)
        for t in left:
            t.entries_at = [blocks[e] for e in dict.fromkeys(t.entries)]

        def separate_handlers(pieces):
            """Keep each caught value on its own path until it meets ordinary code. The C++ end_catch
            call can precede the managed handler itself, so it does not mark the end of that path."""
            outside = {ti.hand for ti in pieces}
            todo = [start, *(blocks[e] for u in left for e in u.entries)]
            while todo:
                b = todo.pop()
                if b not in outside:
                    outside.add(b)
                    todo.extend(b.next)
            if any(outside.intersection(ti.hand.next) for ti in pieces):
                raise Unknown('a jump into a handler')
            for ti in pieces[1:]:
                copies, todo = {}, list(ti.hand.next)
                while todo:
                    b = todo.pop()
                    if b in copies or b in outside:
                        continue
                    if b.kind or len(blocks) >= 5000:
                        raise Unknown('a handler that cannot be split')
                    n = copies[b] = Block(b.at)
                    n.code, n.end, n.part = b.code, b.end, b.part
                    blocks[ti, b] = n
                    if b in chains:
                        chains[n] = chains[b]
                    if b in checks:
                        checks.add(n)
                    if b in first:
                        first[n] = first[b]
                    todo.extend(b.next)
                for b, n in copies.items():
                    n.next = [copies.get(q, q) for q in b.next]
                ti.entries_at = ti.hand.next = [copies[b] for b in ti.hand.next]

        def place(ti, original):
            nonlocal start
            ahead = self.ahead_of(ti, blocks, original in (first.get(ti.first) or ()))
            if ahead is not None and start is ti.first:
                start = ahead
            ti.begin, ti.hand = Block(ti.first.at), Block(ti.first.at)
            ti.begin.kind, ti.hand.kind = ('try', ti), ('hand', ti)
            ti.begin.end = ti.hand.end = ('kind',)
            ti.hand.next = [blocks[e] for e in dict.fromkeys(ti.entries)]
            for b in blocks.values():
                if b not in ti.body:
                    b.next = [ti.begin if n is ti.first else n for n in b.next]
            ti.begin.next = [ti.first, ti.hand]
            blocks['try', len(self.trys)], blocks['hand', len(self.trys)] = ti.begin, ti.hand
            for u in self.trys:
                if ti.first is u.begin or ti.begin in u.body:
                    u.up = u.up or ti
            if start is ti.first:
                start = ti.begin
            self.trys.append(ti)

        depth = lambda t: 0 if t.up is None else 1 + depth(t.up)
        while left:                                                        # a try block around code of a handler shows once that is wired up
            rows = []
            for t in left:
                got = guards.region(t, {b for b, c in chains.items() if c and t in c}, start, blocks, {}, [])
                if got:
                    rows.append((len(got[1]), t))
            if not rows:
                break
            there = guards.dominators(start, blocks)[0]
            whole = [r for r in rows if all(b in there for b, c in chains.items() if c and r[1] in c)]
            for _, t in sorted(whole or rows, key=lambda r: (-depth(r[1]), r[0])):
                left.remove(t)
                wanted = {b for b, c in chains.items() if c and t in c} | {u.begin for u in self.trys if u.up is t}
                if guard.parts:
                    parts = [(wanted, *guards.region(t, wanted, start, blocks, chains, self.trys))]
                else:
                    parts = guards.split_region(t, wanted, start, blocks, chains, self.trys)
                if len(parts) == 1:
                    t.first, t.body = parts[0][1], parts[0][2]
                    place(t, t)
                    continue
                pieces = []
                for w_i, d_i, body_i in parts:
                    pcs = [b.code[idx][0] for b in body_i for idx in calls(b)]
                    entries_i = guard.entries_of(pcs, t.entries)
                    ti = guards.Try(entries_i, t.low, t.high, t.back, t.spot)
                    ti.up = t.up
                    ti.entries_at = [blocks[e] for e in dict.fromkeys(entries_i)]
                    ti.first, ti.body = d_i, body_i
                    for b in w_i:
                        if b in chains and t in chains[b]:
                            chains[b] = tuple(ti if q is t else q for q in chains[b])
                    for u in self.trys:
                        if u.up is t and u.begin in body_i:
                            u.up = ti
                    place(ti, t)
                    pieces.append(ti)
                separate_handlers(pieces)
                t.pieces = pieces
        if any(c and t in c for t in left for c in chains.values()):
            raise Unknown('a try block that cannot be placed')
        ups, more = {}, True
        for b in blocks.values():
            for n in b.next:
                ups.setdefault(n, []).append(b)
        errors = {}
        for b in checks:
            if not (rows := calls(b)):
                continue
            errors[b] = chain = guard.chain(b.code[rows[-1]][0])
            if chain and any(t.pieces for t in chain):
                # The successful path may meet unprotected code before the read. Keep the
                # register test with its protected predecessors if it has just one error edge.
                for q in ups.get(b, ()):
                    if (q.end[0] == 'if' and len(q.code) == 2 and q.code[0][2] in ('test', 'cmp')
                            and '[' not in q.code[0][3] and sum(n in checks for n in q.next) == 1):
                        errors[q] = chain
        while more:                                                        # an error that nothing raises again is written as it is: where the tables have it
            more = False
            for b, chain in errors.items():
                for orig_t in chain or ():
                    for t in orig_t.pieces or (orig_t,):
                        if b not in t.body and ups.get(b) and all(q in t.body for q in ups[b]):
                            for u in self.trys:                                # and all those around it
                                if u is t or t.begin in u.body:
                                    u.body.add(b)
                            more = True
        there = guards.dominators(start, blocks)[0]
        if any(b in there and any(b not in t.body and b.at not in (t.back or ()) for t in c) for b, c in chains.items() if c):
            raise Unknown('a try block without all of its code')
        ways, inside = collections.Counter(n for b in blocks.values() for n in b.next), {}
        for t in self.trys:
            for b in t.body:
                inside.setdefault(b, set()).add(id(t))
        gone = set()
        for b in sorted((b for b in blocks.values() if not b.kind), key=lambda b: b.at):      # what was cut for nothing
            while b not in gone and b.end[0] == 'jump' and b.code[-1][2] != 'jmp' and b.code[-1][2] not in JUMPS and len(b.next) == 1:
                n = b.next[0]
                if n is b or n is start or n.kind or ways[n] != 1 or n.part is not b.part or inside.get(n) != inside.get(b) or any(t.first is n for t in self.trys):
                    break
                b.code, b.end, b.next = [*b.code, *n.code], n.end, n.next
                gone.add(n)
        for t in self.trys:
            t.body -= gone
        self.throws = {}
        return start

    @staticmethod
    def flag_place(c):
        """The address an instruction names relative to itself."""
        m = re.match(r'byte ptr \[rip ([+-]) (0x[0-9a-f]+)\], [01]$', c[3])
        return c[0] + c[1] + (1 if m[1] == '+' else -1) * int(m[2], 16) if m else None

    def looked_up(self, code):
        """Flags that say a method's references were looked up, which it sees to before anything else."""
        out, last = set(), None
        for c in code:
            if c[2] == 'mov' and c[3].endswith('], 1') and last and last[2] == 'call' and last[3].startswith('0x') and self.r.what(int(last[3], 16)) == 'metadata':
                out.add(self.flag_place(c))
            if c[2] != 'nop':
                last = c
        return out - {None}

    def tests(self, code, i):
        """The flag that a jump depends on."""
        for c in reversed(code[max(i - 8, 0):i]):
            if c[2] == 'cmp':
                return self.flag_place(c) if c[3].endswith('], 0') else None
            if c[2] not in ('mov', 'lea', 'nop', 'push', 'movzx', 'movsxd', 'movss', 'movsd', 'movups', 'movaps', 'movdqa', 'movdqu', 'xorps'):
                return None

    def unwinding(self, code):
        """Code only exceptions reach can be left out when it does nothing and passes them on, as after most foreach loops."""
        for _, _, op, args in code:
            if op in ('call', 'jmp') and not args.startswith('0x'):
                raise Unknown('a finally block')
            if op == 'call':
                to = int(args, 16)
                if self.r.what(to) == 'assignable':
                    raise Unknown('a catch block')
                if self.candidates(to) and not self.r.empty(to) or self.r.what(to) in ('new', 'newarr', 'box', 'barrier', 'barrier3'):
                    raise Unknown('a finally block')
            elif op not in READS and op != 'lea' and '[' in operands(args + ', ')[0] and '[rsp' not in args and '[rbp' not in args and '[rip' not in args:
                raise Unknown('a finally block')

    @staticmethod
    def filler(c):
        return c[2] in ('nop', 'xchg', 'lea') or c[2] in ('mov',) and len(set(operands(c[3]))) == 1

    def one_way_in(self, first):
        """A loop that is entered at several places gets copies of the few blocks up to where all ways meet.
        Compilers make such loops when they turn them round and move a check of a class in front."""
        special = {b for t in self.trys for b in (t.begin, t.hand, t.first)}
        for _ in range(24):
            seen, todo = {first}, [first]
            while todo:
                for n in todo.pop().next:
                    if n not in seen:
                        seen.add(n)
                        todo.append(n)
            areas, found = [seen], None
            while areas and not found:
                for ring in rings(areas.pop()):
                    ways = {b: [q for q in seen if q not in ring and b in q.next] for b in ring}
                    entries = [b for b in ring if ways[b] or b is first]
                    if not entries:
                        continue
                    if len(entries) < 2:
                        areas.append(ring - set(entries))
                        continue
                    best = None
                    for h in sorted(ring, key=lambda b: b.at):
                        copies, todo = set(), [e for e in entries if e is not h]
                        while todo and len(copies) <= 24:
                            b = todo.pop()
                            if b not in copies:
                                copies.add(b)
                                todo += [n for n in b.next if n in ring and n is not h]
                        size = sum(len(b.code) for b in copies)
                        if len(copies) <= 24 and size <= 300 and not any(b in special or b.kind or b.part for b in copies) and (best is None or size < best[0]):
                            best = size, copies
                    if best:
                        found = best[1], [(q, b) for b in best[1] for q in ways[b]]
                        break
                    areas.append(ring - set(entries))
            if not found:
                return
            self.doubled = True
            new = {b: Block(b.at) for b in found[0]}
            for b, n in new.items():
                n.code, n.end, n.next = b.code, b.end, [new.get(x, x) for x in b.next]
                for t in self.trys:
                    if b in t.body:
                        t.body.add(n)
            for q, b in found[1]:
                q.next = [new[b] if x is b else x for x in q.next]

    def arrange(self, first):
        """Blocks in an order where only loops lead back; loops and what they write."""
        if self.one_door:
            self.one_way_in(first)
        order, seen, stack = [], set(), [(first, iter(first.next))]
        seen.add(first)
        while stack:
            b, it = stack[-1]
            n = next(it, None)
            if n is None:
                order.append(b)
                stack.pop()
            elif n not in seen:
                seen.add(n)
                stack.append((n, iter(n.next)))
        self.blocks = order[::-1]
        for i, b in enumerate(self.blocks):
            b.index, b.preds, b.loop, b.writes = i, [], None, self.written(b)
        for t in self.trys:
            for b in t.body:                                              # some of it may have become a copy that nothing leads to
                if b not in seen:
                    b.writes = self.written(b)
        for b in self.blocks:
            for n in dict.fromkeys(b.next):
                n.preds.append(b)
        for b in self.blocks:
            for n in b.next:
                if n.index <= b.index:                                    # a way back: only blocks reachable from n and reaching b
                    reach, todo = {n}, [n]
                    while todo:
                        q = todo.pop()
                        for m in q.next:
                            if m not in reach:
                                reach.add(m)
                                todo.append(m)
                    if b not in reach:
                        continue
                    body, todo = {n}, [b]
                    while todo:
                        q = todo.pop()
                        if q not in body and q.index >= n.index and q in reach:
                            body.add(q)
                            todo += q.preds
                    n.loop = (n.loop or set()) | body
        for b in self.blocks:
            b.up = None
        first.up = first
        again = True
        while again:                                                      # the last block every way to a block goes through
            again = False
            for b in self.blocks[1:]:
                up = None
                for q in b.preds:
                    if q.up is not None:
                        if up is None:
                            up = q
                        else:
                            x = q
                            while x is not up:
                                while x.index > up.index:
                                    x = x.up
                                while up.index > x.index:
                                    up = up.up
                if up is not b.up:
                    b.up, again = up, True
        for b in self.blocks:
            if b.loop is not None and not any(c[2] == 'call' or c[2] == 'lea' and '[rsp' in c[3] for q in b.loop for c in q.code):
                self.quiet.add(b.index)
        if len(self.blocks) > 5000:
            raise Unknown('a method of extraordinary size')
        self.whole_numbers()
        self.whole_again()
        self.this_aside()
        self.read_at_once()

    def whole_numbers(self):
        """A flag and what it is about are copied in pieces of 16 bytes, from the second byte on: this cuts the numbers in two.
        Right behind such a piece the numbers in it are copied once more, each as a whole, which changes nothing in memory."""
        place = re.compile(r'\w+ ptr \[(.*?)(?: ([+-]) (0x[0-9a-f]+|\d+))?\]')

        def at(m, n, size):
            n += int(f'{m[2] or "+"}{int(m[3] or "0", 0)}')
            return f'{"q" if size == 8 else "d"}word ptr [{m[1]} {"-" if n < 0 else "+"} {abs(n):#x}]'
        for b in self.blocks:
            waiting, code, before, wrote = {}, [], {}, {'[': -1}             # before: pieces already copied, and when; wrote: when registers and other memory changed
            for now, c in enumerate(b.code):
                code.append(c)
                rows = operands(c[3])
                if c[2] in ('movups', 'movdqu', 'movupd') and len(rows) == 2:
                    m, n = place.fullmatch(rows[1]), place.fullmatch(rows[0])
                    if m and vector(rows[0]):
                        waiting[rows[0]] = m, len(code), now
                        continue
                    if n and rows[1] in waiting:
                        m, i, then = waiting.pop(rows[1])
                        side = next((x for x in (m, n) if 'rbp' not in x[1] and 'rip' not in x[1] and '*' not in x[1]), None)
                        odd = -int(f'{side[2] or "+"}{int(side[3] or "0", 0)}') % 8 if side else 0
                        if odd % 4:
                            parts = [(4, odd - 4)] * (odd > 4) + [(8, odd)] + [(4, odd + 8)] * (odd < 4)
                            piece = m[1], int(f'{m[2] or "+"}{int(m[3] or "0", 0)}'), n[1], int(f'{n[2] or "+"}{int(n[3] or "0", 0)}')
                            first = before.get((piece[0], piece[1] - 16, piece[2], piece[3] - 16), (-1,))[0]
                            since = max(t for r, t in wrote.items() if r in f'[{piece[0]} {piece[2]}')
                            if first > since and then > since and not any(min(first, then) < t < max(first, then) for _, t in before.values()):
                                parts = [(8, odd - 8)] + [q for q in parts if q[1] != odd - 4]      # begins in the piece before
                            before[piece] = then, now
                            names = []
                            for size, _ in parts:
                                self.spare += 1
                                names.append((f'xmm{self.spare}', 'movsd' if size == 8 else 'movss'))
                            code[i:i] = [(*c[:2], op, f'{x}, {at(m, o, size)}') for (x, op), (size, o) in zip(names, parts)]
                            code += [(*c[:2], op, f'{at(n, o, size)}, {x}') for (x, op), (size, o) in zip(names, parts)]
                            waiting = {r: (p, k + len(parts) if k >= i else k, t) for r, (p, k, t) in waiting.items()}
                        else:
                            wrote['['] = now
                        continue
                if c[2] == 'call':
                    waiting = {}
                elif rows and rows[0] in waiting:
                    del waiting[rows[0]]
                if c[2] == 'call' or rows and '[' in rows[0] and c[2] not in ('cmp', 'test') or c[2] in ('push', 'pop', 'xchg', 'cdq', 'cqo', 'cdqe'):
                    wrote['['] = now
                elif rows and rows[0] in PART:
                    wrote[PART[rows[0]][0]] = now
            b.code = code

    def whole_again(self):
        """16 bytes copied as a flag and the 15 bytes behind it, in pieces of 8, 4, 2 and 1: that cuts every number in them. The same
        registers can take 1, 2, 4 and 8 bytes, which is the same 15 bytes, each number as a whole. For copies that begin and end like that."""
        place = re.compile(r'(\w+) ptr \[(.*?)(?: ([+-]) (0x[0-9a-f]+|\d+))?\]')
        parts = (('qword', 0, 7), ('dword', 8, 3), ('word', 12, 1), ('byte', 14, 0))        # size, where it is, where it goes

        def group(code, i, write):
            """[(position, register, operand anew)] of such a copy's four halves that starts with instruction i."""
            out, base, same = [], None, {}
            for j in range(max(0, i - 6), i):                                      # the same address in a second register
                rows = operands(code[j][3])
                if rows and rows[0] in PART:
                    same = {a: b for a, b in same.items() if PART[rows[0]][0] not in (a, b)}
                if code[j][2] == 'mov' and len(rows) == 2 and all(PART.get(a, (0, 0))[1] == 64 for a in rows):
                    same[rows[0]] = same.get(rows[1], rows[1])
            for j in range(i, min(i + 14, len(code))):
                rows = operands(code[j][3])
                if len(rows) == 2 and len(out) < 4 and code[j][2] in ('mov', 'movsd', 'movzx'):
                    m, r = place.fullmatch(rows[not write]), rows[write]
                    if m and r in PART or m and vector(r):
                        n = int(f'{m[3] or "+"}{int(m[4] or "0", 0)}')
                        size, at, to = parts[len(out)]
                        if base is None and n % 4 == 1 and m[1] == size:
                            base = m[2], n
                            alike = {m[2], *(a for a, b in same.items() if m[2] in (a, b)), *([same[m[2]]] if m[2] in same else ())}
                        if base and (m[1], n) == (size, base[1] + at) and m[2] in alike:
                            n = base[1] + to
                            out.append((j, reg(r), f'{size} ptr [{m[2]} {"-" if n < 0 else "+"} {abs(n):#x}]'))
                            if len(out) == 4:
                                return out
                            if not write:
                                alike = {a for a in alike if reg(r) not in re.findall(r'\w+', a)}
                            continue
                if not out or code[j][2] == 'call':
                    return None
                if rows and rows[0] in PART and code[j][2] not in ('cmp', 'test'):
                    alike = {a for a in alike if PART[rows[0]][0] not in re.findall(r'\w+', a)}
            return None

        def reg(r):
            return PART[r][0] if r in PART else r

        def touch(c, r):
            """(whether an instruction reads register r, whether it sets it anew). r may be a place on the stack: (offset, size)."""
            rows, op = operands(c[3]), c[2]
            if isinstance(r, tuple):
                over = []
                for i, a in enumerate(rows):
                    m = place.search(a)
                    n = int(m[4] or '0', 0) if m and m[2] == 'rsp' and m[3] != '-' else None
                    if n is not None and n < r[0] + r[1] and r[0] < n + SIZES.get(m[1], 64):
                        over.append(i)
                return any(over) or over and (op[:3] != 'mov' or len(rows) != 2), 0 in over
            named = [r in {reg(w) for w in re.findall(r'\w+', a)} for a in rows]
            if op == 'call':
                return False, r not in ('rbx', 'rbp', 'rsi', 'rdi', 'r12', 'r13', 'r14', 'r15') and not (r[:3] == 'xmm' and r[3:].isdigit() and 6 <= int(r[3:]) < 16)
            if op in ('cdq', 'cqo', 'cdqe', 'cwde', 'mul', 'div', 'idiv', 'leave', 'imul') and r in ('rax', 'rdx') and len(rows) < 2:
                return True, True
            if not named or not any(named):
                return False, False
            fresh = named[0] and reg(rows[0]) == r and (op in ('mov', 'lea', 'movzx', 'movsx', 'movsxd', 'movaps', 'movups', 'movdqa', 'movdqu', 'pop') or op in ('movsd', 'movss', 'movd', 'movq') and '[' in rows[-1]
                                                       or op in ('xor', 'xorps', 'pxor') and len(set(rows)) == 1)
            return not fresh and op != 'pop' or any(named[1:]) and not (fresh and op in ('xor', 'xorps', 'pxor')), fresh

        def changes(c, r):
            """True when an instruction writes any of register r."""
            rows = operands(c[3])
            return not isinstance(r, tuple) and bool(rows) and '[' not in rows[0] and reg(rows[0]) == r and c[2] not in ('cmp', 'test', 'push', 'call', 'comiss', 'comisd', 'ucomiss', 'ucomisd')

        def zero(code, at, r):
            """True when the instruction there makes all of r zero."""
            rows, op = operands(code[at][3]), code[at][2]
            if len(rows) != 2:
                return False
            if op in ('xor', 'xorps', 'pxor', 'xorpd') and rows[0] == rows[1]:
                return reg(rows[0]) == r
            if op not in ('mov', 'movd', 'movups', 'movaps', 'movdqa', 'movdqu', 'movq', 'movsd') or not (reg(rows[0]) == r or isinstance(r, tuple) and '[' in rows[0]):
                return False
            if isinstance(r, tuple):
                m = place.fullmatch(rows[0])
                n = int(m[4] or '0', 0) if m and m[2] == 'rsp' and m[3] != '-' else None
                if n is None or not n <= r[0] or not r[0] + r[1] <= n + SIZES.get(m[1], 0):
                    return False
            if rows[1] in ('0', '0x0'):
                return True
            for c in reversed(code[:at] if vector(rows[1]) else []):
                a = operands(c[3])
                if a and a[0] == rows[1]:
                    if c[2] in ('psrldq', 'pslldq'):
                        continue
                    return c[2] in ('xorps', 'pxor', 'xorpd') and a[0] == a[1]
            return False
        blocks = {*self.blocks, *(b for t in self.trys for b in t.body)}
        found = {}                                                              # (block, position): (group, which piece, whether it writes)
        groups = []
        for b in blocks:
            for i, c in enumerate(b.code):
                if c[2] in ('mov', 'movsd') and 'qword ptr [' in c[3] and (b, i) not in found:
                    rows = operands(c[3])
                    write = '[' in rows[0]
                    g = group(b.code, i, write)
                    if g:
                        groups.append((b, g, write))
                        for k, (j, *_) in enumerate(g):
                            found[b, j] = len(groups) - 1, k, write
        if not groups:
            return
        preds = collections.defaultdict(list)
        for b in blocks:
            for n in b.next:
                preds[n].append(b)

        def copied(c, k):
            """(to, from) where an instruction only moves a piece to another register or to a place on the stack, or back."""
            rows = operands(c[3])
            if c[2] not in ('mov', 'movzx', 'movsd', 'movaps') or len(rows) != 2:
                return None
            out = []
            for a in rows:
                m = place.fullmatch(a)
                if m:
                    if m[1] != parts[k][0] or m[2] != 'rsp' or m[3] == '-':
                        return None
                    out.append((int(m[4] or '0', 0), SIZES[m[1]]))
                elif a in PART or vector(a):
                    out.append(reg(a))
                else:
                    return None
            return out

        def partners(b, j, r, k, write):
            """The groups at the other end of a piece, or None when something else reads or sets the register."""
            out, seen, todo = set(), set(), [(b, j - 1 if write else j + 1, r)]
            while todo:
                q, i, r = todo.pop()
                if (q, i, r) in seen:
                    continue
                seen.add((q, i, r))
                steps = range(i, -1, -1) if write else range(i, len(q.code))
                for at in steps:
                    reads, sets = touch(q.code[at], r)
                    there = found.get((q, at))
                    if there and there[1] == k and there[2] != write and groups[there[0]][1][k][1] == r:
                        out.add(there[0])
                        if write:
                            break
                        continue
                    moved = None if there else copied(q.code[at], k)
                    if moved and moved[not write] == r and moved[0] != moved[1]:
                        todo.append((q, at - 1, moved[1]) if write else (q, at + 1, moved[0]))
                        if write:
                            break
                        continue
                    if write and (sets or changes(q.code[at], r)):
                        if zero(q.code, at, r):                                 # nothing at all is nothing in any pieces
                            break
                        return None
                    if not write and (reads or changes(q.code[at], r) and not sets):
                        return None
                    if sets:
                        break
                else:
                    if write and (not preds[q] or q is self.blocks[0]):
                        return None
                    todo += [(n, len(n.code) - 1, r) for n in preds[q]] if write else [(n, 0, r) for n in q.next]
            return out or None
        ends = [[partners(b, j, r, k, write) for k, (j, r, _) in enumerate(g)] for b, g, write in groups]
        good = {i for i, e in enumerate(ends) if all(e) and all(x == e[0] for x in e)}
        while True:
            left = {i for i in good if ends[i][0] <= good}
            if left == good:
                break
            good = left
        for i in good:
            b, g, write = groups[i]
            for j, _, text in g:
                c = b.code[j]
                rows = operands(c[3])
                b.code[j] = (*c[:3], f'{text}, {rows[1]}' if write else f'{rows[0]}, {text}')

    def this_aside(self):
        """A place on the stack that keeps `this` for a while and then holds another variable. C# cannot take the address of `this`,
        so what takes the address of the place means the other one. What only the saved `this` can reach reads it from a place of its own."""
        if not hasattr(self, 'types') or not self.p.l.windows or not self.blocks:
            return
        frames = self.frames()
        if frames is None:
            return
        first = self.blocks[0]
        if not self.static:
            where = self.conv.arguments([*self.types, prim('System.IntPtr')] if self.about else self.types, self.back)[0][0][0][2]
            mine, saved = {where[1]}, []
            for i, c in enumerate(first.code if where[0] == 'r' else ()):
                rows = operands(c[3])
                if c[2] == 'mov' and len(rows) == 2 and rows[1] in mine and rows[0].startswith('qword ptr [rsp') and (at := self.spot(rows[0], frames[first][i])) is not None:
                    saved.append((i, at))
                if c[2] == 'call':
                    break
                if rows and rows[0] in PART and c[2] not in ('cmp', 'test', 'push'):
                    r = PART[rows[0]][0]
                    mine = mine | {r} if c[2] == 'mov' and len(rows) == 2 and rows[1] in mine else mine - {r}
            for i, at in saved:
                self.own_place([(first, i)], at, frames, True)
                if self.changed:
                    frames = self.frames()
                    break
        for at, stores in self.passed_on(frames):
            self.own_place(stores, at, frames, False, all(frames[b][0][0] is None for b, _ in stores))       # a finally block's place is empty at first
        for at, stores in self.passed_on(frames, True):
            self.own_place(stores, at, frames, False, True)

    changed = False

    def frames(self):
        """{block: [(rsp, rbp) before each instruction]}, counted from rsp at the start; None for what is not known. None when ways disagree.
        A handler is a function of its own that gets the frame of the method it belongs to."""
        out, todo = {}, [(self.blocks[0], (0, None))]
        base = [0, None]                                                           # rsp and rbp once the frame is there
        sp = 0
        for c in self.blocks[0].code:
            rows = operands(c[3])
            if c[2] == 'push':
                sp -= 8
            elif c[2] == 'sub' and rows[0] == 'rsp' and re.fullmatch(r'0x[0-9a-f]+|\d+', rows[1]):
                sp -= int(rows[1], 0)
            elif c[2] in ('lea', 'mov') and rows[0] == 'rbp' and 'rsp' in rows[1]:
                m = re.fullmatch(r'\[?rsp(?: ([+-]) (0x[0-9a-f]+|\d+))?\]?', rows[1])
                if m:
                    base[1] = sp + int(f'{m[1] or "+"}{int(m[2] or "0", 0)}')
        base[0] = sp
        arrive = {t.hand for t in self.trys}
        todo += [(b, (None, None)) for b in arrive]
        while todo:
            b, (sp, bp) = todo.pop()
            if b in arrive or b is not self.blocks[0] and any(c[2] in ('mov', 'lea') and re.fullmatch(r'rbp, \[?rdx( \+ (0x[0-9a-f]+|\d+))?\]?', c[3]) for c in b.code):
                sp, bp = None, None
            if b in out:
                if out[b][0] != (sp, bp):
                    return None
                continue
            rows = out[b] = []
            for c in b.code:
                rows.append((sp, bp))
                a = operands(c[3])
                if c[2] in ('push', 'dive', 'pop', 'rise'):
                    sp = None if sp is None else sp + (8 if c[2] in ('pop', 'rise') else -8)
                    if c[2] == 'pop' and a[0] == 'rbp':
                        bp = None
                elif c[2] in ('sub', 'add') and a[0] == 'rsp':
                    sp = None if sp is None or not re.fullmatch(r'0x[0-9a-f]+|\d+', a[1]) else sp + int(a[1], 0) * (1 if c[2] == 'add' else -1)
                elif c[2] == 'ret':
                    sp, bp = base
                elif a and a[0] == 'rbp' and c[2] not in ('cmp', 'test'):
                    m = re.fullmatch(r'\[?(rsp|rdx)(?: ([+-]) (0x[0-9a-f]+|\d+))?\]?', a[1]) if c[2] in ('mov', 'lea') else None
                    of = None if m is None else sp if m[1] == 'rsp' else base[0] if rows[0][0] is None else None
                    bp = None if of is None else of + int(f'{m[2] or "+"}{int(m[3] or "0", 0)}')
                elif a and a[0] == 'rsp' and c[2] in ('mov', 'lea'):
                    sp = None
            if not rows:
                rows.append((sp, bp))
            todo += [(n, (sp, bp)) for n in b.next]
        return out

    @staticmethod
    def spot(text, frame):
        """Where on the stack an operand lies."""
        m = re.search(r'\[(rsp|rbp)(?: ([+-]) (0x[0-9a-f]+|\d+))?\]', text)
        at = frame[m[1] == 'rbp'] if m else None
        return None if at is None else at + int(f'{m[2] or "+"}{int(m[3] or "0", 0)}')

    def passed_on(self, frames, caught=False):
        """[(place, what writes it)] of the places where a finally block's exception waits until the block is done.
        caught: where a catch block, which is a function of its own, leaves something for the code behind it."""
        found = {}
        for b, rows in frames.items() if caught else ():
            for i, c in enumerate(b.code):
                w = operands(c[3])
                if c[2] == 'mov' and rows[0][0] is None and w[0].startswith('qword ptr [rbp') and w[1] in PART and (at := self.spot(w[0], rows[i])) is not None and at < 0:
                    found.setdefault(at, []).append((b, i))
        if caught:
            return list(found.items())
        for b, rows in frames.items():
            for (i, c), d in zip(enumerate(b.code), b.code[1:]):
                m, w = re.fullmatch(r'(\w+), qword ptr \[\w+\]', c[3]) if c[2] == 'mov' else None, operands(d[3])
                if m and d[2] == 'mov' and rows[0][0] is None and w[1] == m[1] and w[0].startswith('qword ptr [rbp') and (at := self.spot(w[0], rows[i + 1])) is not None:
                    found.setdefault(at, []).append((b, i + 1))
        for b, rows in frames.items():
            for i, c in enumerate(b.code):
                if c[2] == 'mov' and re.fullmatch(r'qword ptr \[rsp[^\]]*\], (0|0x0)', c[3]) and self.spot(c[3], rows[i]) in found:
                    found[self.spot(c[3], rows[i])].append((b, i))
        return list(found.items())

    def never_back(self, a):
        """True for a function of the runtime that only raises something."""
        if self.r.what(a) in ('raise', 'null') or a not in self.p.at_code and self.r.ends_here(a):
            return True
        try:
            return any('0x19930520' in c[3] for c in self.r.code(a)[:16])           # what Microsoft's C++ library marks its exceptions with
        except (KeyError, Unknown):
            return False

    @staticmethod
    def at_once(stores, reads):
        """True when nothing is called and no other object is written from these stores to the reads."""
        seen, todo = set(), [(b, i + 1) for b, i in stores]
        while todo:
            b, i = todo.pop()
            if (b, i) in seen:
                continue
            seen.add((b, i))
            for j in range(i, len(b.code)):
                if (b, j) in reads:
                    break
                rows = operands(b.code[j][3])
                if b.code[j][2] in ('call', 'dive') or rows and re.match(r'(q|xmm)word ptr', rows[0]) and (b, j) not in stores and b.code[j][2] not in ('cmp', 'test'):      # an object is written as a whole
                    return False
            else:
                todo += [(n, 0) for n in b.next]
        return True

    def own_place(self, stores, off, frames, still, caught=False):
        """Gives what these instructions store a place of its own, for all that reads it. still: whatever took the place's address may use it at any time.
        Behind an exception that waits lie the addresses of the variables its finally block uses: they are stored right after it, and move along."""
        self.changed, size, stores = False, 8, set(stores)
        for b, i in () if still else [(b, i) for b, i in stores if frames[b][0][0] is not None]:
            for j in range(i + 1, len(b.code)):
                m, n = re.fullmatch(r'qword ptr \[rsp[^\]]*\], (\w+)', b.code[j][3]) if b.code[j][2] == 'mov' else None, self.spot(b.code[j][3], frames[b][j])
                if m and m[1] in PART and n is not None and 0 < n - off <= 64 and (n - off) % 8 == 0 and all((b, q) in stores for q in range(i + 1, j) if self.spot(b.code[q][3], frames[b][q]) is not None and b.code[q][2] != 'lea'):
                    stores.add((b, j))
                    size = max(size, n - off + 8)
        handlers = collections.defaultdict(list)
        for t in self.trys:
            for b in t.body:
                handlers[b].append(t.hand)

        def touches(b, i):
            """'read' for the whole number into a register, 'other' where it is written or its address taken."""
            c = b.code[i]
            if '[rsp' not in c[3] and '[rbp' not in c[3]:
                return None
            for j, a in enumerate(rows := operands(c[3])):
                if '[' not in a or not re.search(r'\[r[sb]p', a):
                    continue
                m, n = re.match(r'(\w+) ptr', a), self.spot(a, frames[b][i])
                if n is None:                                                       # an index, or a register that is no frame here
                    k = re.search(r'\[(rsp|rbp) \+ (?!0x|\d)\w+(?:\*\d)?(?: ([+-]) (0x[0-9a-f]+|\d+))?\]', a)
                    at = frames[b][i]['[rbp' in a]
                    if at is None:
                        continue
                    n = at + int(f'{k[2] or "+"}{int(k[3] or "0", 0)}') if k else None    # a table on the stack: it lies behind its start, and among the variables
                    if n is None or n < off + size and (n < 0) == (off < 0):
                        return 'other'
                    continue
                if c[2] == 'lea':
                    if off < n < off + size:
                        return 'read'
                    if off - 128 < n < off + size and (n < 0) == (off < 0):         # a larger variable around it counts as well
                        return 'other'
                elif n < off + size and off < n + SIZES.get(m and m[1], 64):
                    return 'read' if n >= off and (n - off) % 8 == 0 and m[1] == 'qword' and j == 1 and c[2] == 'mov' and rows[0] in PART else 'other'
            return None

        def reached(starts, through):
            """The reads that a value left at one of these spots gets to, and what ends its time."""
            found, ends, seen, todo = set(), set(), set(), list(starts)
            while todo:
                b, i = todo.pop()
                if (b, i) in seen:
                    continue
                seen.add((b, i))
                todo += [(h, 0) for h in handlers[b]]
                for j in range(i, len(b.code)):
                    kind = touches(b, j)
                    if kind == 'read':
                        found.add((b, j))
                    elif kind == 'other' and not through:
                        ends.add((b, j))
                        break
                    if b.code[j][2] == 'call' and re.fullmatch(r'0x[0-9a-f]+', b.code[j][3]) and self.never_back(int(b.code[j][3], 16)):
                        break
                else:
                    todo += [(n, 0) for n in b.next]
            return found, ends
        own, ends = reached([(b, i + 1) for b, i in stores], False)
        others = [(b, i + 1) for b in frames for i in range(len(b.code)) if (b, i) not in stores and touches(b, i) == 'other']
        if not own or not others or own & reached(others, still)[0]:
            return
        if caught and any(b.code[i][2] == 'lea' for b, i in ends):                  # `throw;` gets the exception by its address
            return
        if not still and not self.at_once(stores, own):                             # an exception that waits: looked at once, and raised if there is one
            for b, i in own:
                r = operands(b.code[i][3])[0]
                if self.spot(b.code[i][3], frames[b][i]) != off or b.code[i + 1:i + 2] and b.code[i + 1][2:4] == ('test', f'{r}, {r}'):
                    continue
                return
            if any(b.code[i][2] == 'lea' for b, i in ends):
                return
        self.aside -= size
        self.changed = True

        def text(b, i):
            sp, bp = frames[b][i]
            n, r = self.aside + self.spot(b.code[i][3], frames[b][i]) - off - (bp if sp is None else sp), 'rbp' if sp is None else 'rsp'
            return f'{"" if b.code[i][2] == "lea" else "qword ptr "}[{r} {"-" if n < 0 else "+"} {abs(n):#x}]'
        for b, i in own:
            c = b.code[i]
            b.code[i] = (*c[:3], f'{operands(c[3])[0]}, {text(b, i)}')
        for b, i in stores:
            c = b.code[i]
            spot = f'{text(b, i)}, {operands(c[3])[1]}'
            if still:
                b.code.insert(i + 1, (*c[:3], spot))
            else:
                b.code[i] = (*c[:3], spot)

    aside = -0x4000

    def read_at_once(self):
        """Where several ways meet, one piece of code reads the struct that any of them left somewhere else on the stack, or hands
        it to a call: a register says where. Each way does that itself instead, before it goes on."""
        for b in self.blocks:
            if len(b.preds) < 2 or b.kind or any(q.kind or q is b or len(q.next) != 1 or not q.end or q.end[0] != 'jump' for q in b.preds):
                continue
            left = [self.points_to_stack(q) for q in b.preds]
            differs = self.told_apart(left)
            upto = 0
            for i, (_, _, op, args) in enumerate(b.code[:40]):
                if op == 'ret' or op[0] == 'j' or not differs:
                    break
                rows = operands(args)
                new = PART[rows[0]][0] if rows and rows[0] in PART and op not in ('cmp', 'test', 'push', 'call') else None
                read = {PART[w][0] for k, a in enumerate(rows) if k or a not in PART or op not in ('mov', 'lea', 'movzx', 'movsxd', 'movsx') for w in re.findall(r'\w+', a) if w in PART}
                if op == 'call':
                    read |= set(self.conv.ints)
                if differs & read and not (op == 'xor' and len(set(rows)) == 1):
                    upto = i + 1
                differs -= {new} if op != 'call' else {'rax', 'rcx', 'rdx', 'r8', 'r9', 'r10', 'r11'} | ({'rsi', 'rdi'} if 'rdi' in self.conv.ints else set())
            if upto and upto < len(b.code):
                self.before_going_on(b, b.code[:upto])
                del b.code[:upto]
            left = [self.points_to_stack(q) for q in b.preds]
            for r in sorted(self.told_apart(left)):
                moved = {}
                for q, i, c in self.read_later(b, r):                    # behind a check: a register that no machine has keeps it until then
                    d, src = operands(c[3])
                    if (c[2], src) not in moved:
                        self.spare += 1
                        moved[c[2], src] = f'xmm{self.spare}'
                        self.before_going_on(b, [(*c[:3], f'{moved[c[2], src]}, {src}')])
                    q.code[i] = (*c[:2], 'movaps', f'{d}, {moved[c[2], src]}')

    @staticmethod
    def told_apart(left):
        """Registers that hold a place on the stack on every way, but not the same one."""
        return {r for r in left[0] if all(r in rows for rows in left) and len({rows[r] for rows in left}) > 1}

    spare = 99

    @staticmethod
    def before_going_on(b, code):
        for q in b.preds:
            at = len(q.code) - (bool(q.code) and q.code[-1][2] == 'jmp')
            q.code[at:at] = code

    @staticmethod
    def read_later(b, r):
        """[(block, step, instruction)] that load a vector register from where r leads, before anything is written or called."""
        out, todo = [], [(b, 0)]
        while todo:
            q, depth = todo.pop()
            for i, c in enumerate(q.code):
                rows = operands(c[3])
                if c[2] in ('call', 'ret') or rows and '[' in rows[0] and c[2] not in ('cmp', 'test'):
                    break
                if len(rows) == 2 and vector(rows[0]) and re.search(rf'\[{r}( \+ (0x)?[0-9a-f]+)?\]$', rows[1]) and c[2] in ('movups', 'movaps', 'movsd', 'movss', 'movupd', 'movapd'):
                    out.append((q, i, c))
                elif rows and rows[0] in PART and PART[rows[0]][0] == r and c[2] not in ('cmp', 'test'):
                    break
            else:
                todo += [(n, depth + 1) for n in q.next if len(n.preds) == 1 and not n.kind and depth < 4]
        return out

    def points_to_stack(self, b):
        """{register: the place on the stack it holds at the end of a block}, as far as the block itself shows; for what a call returned, the call."""
        out, seen = {}, set()
        for at, _, op, args in reversed(b.code):
            rows = operands(args)
            if op == 'call':
                if 'rax' not in seen:
                    out['rax'] = at, b.index
                break
            if rows and rows[0] in PART and op not in ('cmp', 'test', 'push'):
                r = PART[rows[0]][0]
                if r not in seen and op == 'lea' and re.match(r'\[(rsp|rbp)\b', rows[1]):
                    out[r] = rows[1]
                seen.add(r)
        return out

    def ahead_of(self, t, blocks, checked):
        """The start of a try block's first block that cannot raise anything, as a block of its own before it: what it
        sets is there whatever happens inside. A read or write of the machine code raises nothing by itself; where it stands for
        the check right before it (`checked`), and that is inside, it belongs inside as well."""
        b = t.first
        if b.kind or b.part or any(b in q.next for q in t.body):
            return None
        n, fixed = 0, set()                                               # fixed: registers with an address in the library itself
        for n, c in enumerate(b.code):
            rows, m = operands(c[3]), re.search(r'\[([^]]*)\]', c[3])
            if c[2] in ('call', 'jmp', 'push', 'pop', 'cmp', 'test', 'div', 'idiv', 'ret') or c[2] in JUMPS or checked and m and c[2] != 'lea' and not re.match('rsp|rip', m[1]) and m[1] not in fixed:
                break
            if rows and rows[0] in PART:
                fixed.discard(PART[rows[0]][0])
                if c[2] == 'lea' and m[1].startswith('rip'):
                    fixed.add(rows[0])
        if not n:
            return None
        a = Block(b.at)
        a.code, a.end, a.next = b.code[:n], ('jump', b.code[n][0]), [b]
        b.at, b.code = b.code[n][0], b.code[n:]
        for q in blocks.values():
            if q is not a and b in q.next:
                q.next = [a if x is b else x for x in q.next]
        for k in [k for k, q in blocks.items() if q is b]:
            blocks[k] = a
        blocks['ahead', b.at] = b
        return a

    def written_of(self, c):
        _, _, op, args = c
        a = operands(args)
        if op == 'call':
            return set(self.volatile)
        if op in ('push', 'pop', 'leave', 'ret', 'dive', 'rise'):
            out = {'rsp'}
            if op == 'pop':
                out.add(PART[a[0]][0])
            if op == 'leave':
                out.add('rbp')
            return out
        if op in ('cdq', 'cqo'):
            return {'rdx'}
        if op in ('cdqe', 'cwde'):
            return {'rax'}
        if op in ('mul', 'div', 'idiv') or op == 'imul' and len(a) == 1:
            return {'rax', 'rdx'}
        if op.startswith('rep'):
            return {'rcx', 'rsi', 'rdi', 'rax'}
        if a and op not in READS and op not in JUMPS:
            out = set()
            for r in a if op in ('xchg', 'xadd') else a[:1]:
                if r in PART:
                    out.add(PART[r][0])
                elif r in HIGH:
                    out.add(HIGH[r])
                elif vector(r):
                    out.add(r)
            return out
        return set()

    def written(self, b):
        out = set()
        for c in b.code:
            out |= self.written_of(c)
        return out

    def writes_before_throw(self, b, r):
        """Whether a block that leaves a try block writes register r before an instruction that could still raise."""
        seen = False
        for c in b.code:
            if r in self.written_of(c):
                seen = True
            if seen and (c[2] in ('call', 'div', 'idiv', 'ud2', 'int', 'int3', 'hlt') or c[2].startswith('rep') or '[' in c[3] and c[2] != 'lea'):
                return True
        return False

    def stack_stores(self, b):
        for _, _, op, args in b.code:
            a = operands(args)
            if a and '[' in a[0] and op not in READS and op != 'lea':
                m = MEM.fullmatch(a[0])
                parts = m[2].replace('- ', '-').replace('+ ', '').split(' ')
                if parts[0] in PART and len(parts) <= 2 and (len(parts) == 1 or re.fullmatch(r'-?(0x)?[0-9a-f]+', parts[1])):
                    yield PART[parts[0]][0], int(parts[1], 0) if len(parts) == 2 else 0, SIZE.get(m[1], 8)
            elif op == 'push':
                yield 'rsp', -8, 8

    def jump_table(self, code, i):
        """Targets of a computed jump, read from its table."""
        r = code[i][3]
        base = scale = None
        limit = None
        lo = max(i - 24, 0)
        entry = index = None                                              # index: the register with the number of the entry, while that is certain
        for j in range(i - 1, lo - 1, -1):
            _, _, op, args = code[j]
            a = operands(args)
            if entry is None and op in ('mov', 'movsxd') and len(a) == 2 and '*' in a[1] and '[' in a[1]:
                m = re.search(r'\[(\w+) \+ (\w+)\*(4|8)(?: ([+-]) (0x[0-9a-f]+))?\]', a[1])
                if m:
                    entry, index = (m[1], int(m[3]), int(m[5], 16) if m[5] else 0), PART[m[2]][0]
                    continue
            elif entry and base is None and op == 'lea' and a[0] == entry[0] and '[rip' in a[1]:
                m = re.search(r'\[rip ([+-]) (0x[0-9a-f]+)\]', a[1])
                base = code[j][0] + code[j][1] + (1 if m[1] == '+' else -1) * int(m[2], 16)
            elif limit is None and op in ('ja', 'jae') and j:
                h = j - 1
                while h and code[h][2] in KEEPS:                           # moves in between leave the flags alone
                    h -= 1
                q = operands(code[h][3])
                if code[h][2] == 'cmp' and re.fullmatch(r'(0x)?[0-9a-f]+', q[1]):
                    limit = int(q[1], 0) + (op == 'ja')
            if index and a and a[0] in PART and PART[a[0]][0] == index and op not in READS:
                if limit is None and op == 'and' and re.fullmatch(r'(0x)?[0-9a-f]+', a[1]) and PART[a[0]][1] >= 32:
                    limit = int(a[1], 0) + 1                               # no more bits than these: there is no check
                index = PART[a[1]][0] if op == 'mov' and a[1] in PART and PART[a[1]][1] >= 32 else None
            elif op == 'call' or op in JUMPS or op == 'jmp':
                index = None
        if entry is not None and base is None:                             # set long before, for several tables; the jump itself is checked later
            places = set()
            for at, size, op, args in code:
                m = re.fullmatch(rf'{entry[0]}, (?:qword ptr )?\[rip ([+-]) (0x[0-9a-f]+)\]', args) if op == 'lea' else None
                if m:
                    places.add(at + size + (1 if m[1] == '+' else -1) * int(m[2], 16))
            base = places.pop() if len(places) == 1 else None
        if entry is None or base is None or limit is None or limit > 4096:
            return None
        start, rows = base + entry[2], []
        for k in range(limit):
            try:
                v = int.from_bytes(self.p.l.bytes(start + k * entry[1], entry[1]), 'little')
            except KeyError:
                return None
            if entry[1] == 4:
                v = (base + mc.SIGN(v, 32)) & mc.MASK[64]
            rows.append(v)
        self.tables[start] = rows
        self.data.add(start)
        return rows

    def checks(self, b):
        if b.end[0] == 'jump' and all(c[2] in IDLE or c[2] == 'jmp' for c in b.code) and b.next[0] is not b:
            return self.only_throws(b.next[0])                        # only the way to such a block
        if b.end != ('stop',):
            return False
        made = thrown = False
        last = next((c[0] for c in b.code[::-1] if c[2] not in IDLE), None)
        for pc, size, op, args in b.code:
            if op in IDLE:
                continue
            if op == 'call':
                if not args.startswith('0x'):
                    return False
                to = int(args, 16)
                role = self.r.what(to)
                if self.r.thrower(to):
                    thrown = True
                    continue
                if self.candidates(to) or role in ('new', 'newarr', 'box', 'metadata') or role != 'raise' and not self.r.ends_here(to) and pc == last:
                    return False
                if role == 'raise':
                    if not made:                                  # what is raised was not made here: it passes an exception on
                        return False
                elif role != 'init':
                    error = self.r.error(to)
                    if error is not None:
                        if self.r.fails(to) is None:                  # a part of the method that does more than raise it
                            return False
                        if error not in OWN and not (error == 'System.ArgumentException' and self.says(b, NULL_TARGET)):      # no instruction of IL raises it by itself: the way has to stay
                            return False
                        made = True
                    elif pc == last and not thrown:               # it raises what it was handed, such as the exception of a finally block
                        return False
            elif op not in ('mov', 'lea', 'xor', 'push', 'pop', 'sub', 'add', 'movaps', 'movups') or op != 'lea' and '[' in operands(args)[0] and '[rsp' not in args:
                return False
        return True

    def says(self, b, text):
        """True when a block mentions a message."""
        for pc, size, op, args in b.code:
            m = re.search(r'\[rip ([+-]) (0x[0-9a-f]+)\]', args) if op == 'lea' else None
            try:
                if m and bytes(self.p.l.bytes(pc + size + int(m[1] + m[2], 16), len(text))) == text:
                    return True
            except KeyError:
                pass
        return False

    # ---- operands ------------------------------------------------------------------------------
    def address(self, text):
        m = MEM.search(text)
        out, pc, size = const(0), self.insn[0], self.insn[1]
        sign = 1
        for part in m[2].split(' '):
            if part in '+-':
                sign = 1 if part == '+' else -1
                continue
            if '*' in part:
                r, k = part.split('*')
                v = binary('mul', self.reg(r), const(int(k)))
                v = binary('shl', self.reg(r), const({1: 0, 2: 1, 4: 2, 8: 3}[int(k)], 8))
            elif part == 'rip':
                v = const(pc + size)
            elif part in PART:
                v = self.reg(part)
            elif re.fullmatch(r'(0x)?[0-9a-f]+', part):
                v = const(sign * int(part, 0))
            else:
                raise Unknown(f'the address {text}')
            out = binary('add', out, zx(v, 64) if v.w < 64 else v)
            sign = 1
        return out

    def reg(self, r):
        if r in PART:
            n, bits = PART[r]
            v = self.get(n)
            return v if bits == 64 else tr(v, bits)
        if r in HIGH:
            return tr(binary('shr', self.get(HIGH[r]), const(8, 8)), 8)
        raise Unknown(f'the register {r}')

    def put(self, r, v):
        v = real(v)
        self.stamp(v)
        d = self.b.defs
        if r in HIGH:
            raise Unknown('a write to the second byte of a register')
        n, bits = PART[r]
        if v.w == 1:
            v = zx(v, 8 if bits == 8 else bits)
        if bits == 64:
            d[n] = v if v.w == 64 else zx(v, 64)
        elif bits == 32:
            d[n] = zx(tr(as_int(v), 32), 64)
        else:
            d[n] = insert(self.get(n), tr(as_int(v), bits))
        self.stamp(d[n])

    def stamp(self, v):
        """Note where a value was made, so that it can be kept in a variable there."""
        mc.placed(v, self.b, self.seq)

    def bytes_of(self, text):
        if text in PART:
            return PART[text][1] // 8
        if text in HIGH:
            return 1
        if vector(text):
            return 16
        m = MEM.search(text)
        return SIZE.get(m[1], 8) if m else None

    def value(self, text, n=None):
        """An integer operand of n bytes."""
        if text in PART or text in HIGH:
            return self.reg(text)
        if '[' in text:
            return self.fetch(self.address(text), n or self.bytes_of(text))
        return const(int(text, 0), 8 * (n or 4))

    def fetch(self, addr, n):
        """Memory, or a table in the library's constant data."""
        terms, off = self.split(addr) if addr.op not in ('sp',) else ([], 0)
        off &= mc.MASK[64]
        if len(terms) == 1 and terms[0][0].t is None and terms[0][0].op not in ('klass', 'statics', 'sp', 'usage', 'method', 'objklass', 'kfield', 'helper', 'local', 'unbox') and terms[0][1] in (1, 2, 4, 8) and off > 0xfff and self.p.l.inside(off) and (not self.p.l.writable(off) or n == 8 == terms[0][1] and off in self.p.l.fixed):
            e = E('table', (terms[0][0], off, terms[0][1]), 8 * n)
            e.block = self.b                                              # what is known about the number is known here
            return e
        return self.load(addr, n)

    def assign(self, text, v):
        if '[' in text:
            n = self.bytes_of(text)
            v = real(v)
            if v.w == 1:
                v = zx(v, 8 * n)
            self.store(self.address(text), v if v.w == 8 * n else tr(as_int(v), 8 * n), n)
        else:
            self.put(text, v)

    def between(self, a):
        """True for an address in the middle of 8 bytes that can be one value, such as a reference."""
        a = real(a)
        off = a.a if a.op == 'sp' else self.split(a)[1]
        return isinstance(off, int) and off % 8 == 4

    def lanes(self, text, n=16):
        """Four 32-bit parts of a vector operand."""
        if vector(text):
            return [self.get(f'{text}.{i}') for i in range(4)]
        a = self.address(text)
        zero = const(0, 32)
        if n == 4:
            return [self.fetch(a, 4), zero, zero, zero]
        if n == 8:
            v = self.fetch(a, 8)
            return [low(v), high(v), zero, zero]
        if addr_const(a) and not self.p.l.writable(a.a):
            return [self.fetch(binary('add', a, const(4 * i)), 4) for i in range(4)]
        if self.between(a):
            v, w = self.fetch(a, 4), self.fetch(binary('add', a, const(4)), 8)
            return [v, low(w), high(w), self.fetch(binary('add', a, const(12)), 4)]
        v = self.fetch(a, 8)
        w = self.fetch(binary('add', a, const(8)), 8)
        return [low(v), high(v), low(w), high(w)]

    def single(self, text):
        return as_float(self.get(f'{text}.0') if vector(text) else self.fetch(self.address(text), 4))

    def double(self, text):
        if vector(text):
            a, b = self.get(f'{text}.0'), self.get(f'{text}.1')
            whole = join(a, b)
            if whole.op == 'cat':
                self.halves(real(a), real(b))
            return as_float(whole)
        return as_float(self.fetch(self.address(text), 8))

    def halves(self, a, b):
        """Two values that go around a loop and are read as one double: from the next pass on they are one."""
        if not all(x.op == 'phi' and x.w == 32 and x.a['kind'] == 'whole' and x.a.get('at') for x in (a, b)) or a.block is not b.block or a.block.loop is None:
            return
        for x in (a, b):
            if (*x.a['at'], 'pair') not in self.banned and not self.hints.setdefault(x.a['at'], {}).get('pair'):
                self.hints[x.a['at']].update(pair=True, f=True)
                self.changed = True

    def set_lanes(self, r, rows):
        for i, v in enumerate(rows):
            if v is not None:
                v = real(v)
                self.stamp(v)
                self.b.defs[f'{r}.{i}'] = v

    def set_single(self, r, v, clear=False):
        z = const(0, 32) if clear else None
        self.set_lanes(r, [v, z, z, z])

    def set_double(self, r, v, clear=False):
        self.stamp(real(v))
        z = const(0, 32) if clear else None
        self.set_lanes(r, [low(v), high(v), z, z])

    # ---- flags ---------------------------------------------------------------------------------
    def flag(self, kind, x, y=None):
        self.b.defs['flags'] = E('flags', (kind, x, y))

    def cond(self, cc):
        return self.meaning(self.condition(cc))

    def compared_before(self, b):
        """The comparison that every way into a loop ends with, word for word the same: made again at its start it says the same."""
        found = set()
        for q in b.preds:
            i = next((i for i in range(len(q.code) - 1, -1, -1) if q.code[i][2] not in JUMPS and q.code[i][2] != 'jmp'), None)
            if i is None or q.code[i][2] not in ('cmp', 'test'):
                return None
            found.add(q.code[i][2:4])
        return found.pop() if len(found) == 1 else None

    def condition(self, cc):
        b = self.b
        if b.loop is not None and self.step_no == 0 and 'flags' not in b.defs and not b.kind and len(b.preds) > 1 and (again := self.compared_before(b)):
            self.step(*self.insn[:2], *again)
        f = self.get('flags')
        if f.op == 'phi' and f.block.waiting.get('flags') is not f and f.a['args'] and all(real(v).op == 'flags' for _, v in f.a['args']):
            rows = [(q, zx(self.meaning(self.came_of(cc, *real(v).a)), 8)) for q, v in f.a['args']]      # each way compared something else: what came of it
            if all(isc(v) for _, v in rows) and len({v.a for _, v in rows}) == 1:
                return const(rows[0][1].a, 1)
            e = E('phi', {'at': (f.block.index, ('flags', cc)), 'of': (), 'kind': 'whole', 'args': rows}, 8, False, prim('bool'))
            e.block = f.block
            self.phis.append(e)
            return E('cmp', ('ne', e, const(0, 8)), 1)
        if f.op != 'flags':
            raise Unknown('flags from more than one place')
        return self.came_of(cc, *f.a)

    def came_of(self, cc, kind, x, y):
        cc = {'z': 'e', 'nz': 'ne', 'c': 'b', 'nc': 'ae', 'nae': 'b', 'nb': 'ae', 'na': 'be', 'nbe': 'a', 'nge': 'l', 'nl': 'ge', 'ng': 'le', 'nle': 'g', 'pe': 'p', 'po': 'np'}.get(cc, cc)
        if kind == 'float':
            op = {'a': 'fgt', 'ae': 'fge', 'b': 'fnge', 'be': 'fngt', 'e': 'fueq', 'ne': 'fone', 'p': 'funo', 'np': 'ford'}.get(cc)
            if op is None:
                raise Unknown('an unusual float comparison')
            if op in ('fngt', 'fnge') or op in ('fgt', 'fge'):
                return E('cmp', (op, x, y), 1)
            return E('cmp', (op, x, y), 1)
        if kind == 'bit':
            c = compare('ne', binary('and', binary('shr', x, y), const(1, x.w)), const(0, x.w))
            if cc in ('b', 'ae'):
                return c if cc == 'b' else negate(c)
            raise Unknown('flags of a bit test')
        if kind == 'carry':
            if cc in ('b', 'ae'):
                return y if cc == 'b' else negate(y)
            kind = 'result'
        if kind == 'logic':
            z = const(0, x.w)
            op = {'e': 'eq', 'ne': 'ne', 's': 'slt', 'ns': 'sge', 'l': 'slt', 'ge': 'sge', 'le': 'sle', 'g': 'sgt', 'a': 'ne', 'be': 'eq'}.get(cc)
            if cc in ('b', 'o'):
                return const(0, 1)
            if cc in ('ae', 'no'):
                return const(1, 1)
            if op is None:
                raise Unknown('the parity of a number')
            return compare(op, x, z)
        if kind == 'result':
            op = {'e': 'eq', 'ne': 'ne', 's': 'slt', 'ns': 'sge'}.get(cc)
            if op is None:
                raise Unknown('the overflow of a calculation')
            return compare(op, x, const(0, x.w))
        op = {'e': 'eq', 'ne': 'ne', 'l': 'slt', 'ge': 'sge', 'le': 'sle', 'g': 'sgt', 'b': 'ult', 'ae': 'uge', 'be': 'ule', 'a': 'ugt'}.get(cc)
        if kind == 'step' and cc in ('b', 'ae', 'be', 'a'):
            raise Unknown('a carry kept across a step')
        if op is None:
            if cc in ('s', 'ns'):
                return compare('slt' if cc == 's' else 'sge', binary('sub', x, y), const(0, x.w))
            raise Unknown('the overflow of a comparison')
        if x.w == 64 and y.w == 64 and self.is_place(real(x)) and self.is_place(real(y)):      # two places in one array: compare how far they are in
            (p, m), (q, n) = self.split(x), self.split(y)
            both = [(a, i) for a, i in p if any(self.equal(a, c) and i == j for c, j in q)]
            if any(a.t is not None and a.t.kind == 'array' for a, _ in both):
                def rest(rows, k):
                    e = const(k)
                    for a, i in rows:
                        if not any(self.equal(a, c) and i == j for c, j in both):
                            e = binary('add', e, binary('mul', a, const(i)))
                    return e
                return compare(op.replace('u', 's', 1) if op[0] == 'u' else op, rest(p, m), rest(q, n))
        return compare(op, x, y)

    # ---- instructions --------------------------------------------------------------------------
    def step(self, pc, size, op, args):
        if op in IDLE and op != 'ud2':
            return
        a = operands(args)
        op = op.removeprefix('lock ').removeprefix('notrack ').removeprefix('bnd ')
        got = getattr(self, 'do_' + op.replace(' ', '_'), None)
        if got:
            return got(*a)
        for start, f in (('cmov', self.conditional), ('set', self.setcc)):
            if op.startswith(start):
                return f(op[len(start):], *a)
        if op in JUMPS:
            e = self.b.end
            self.b.term = ('if', self.cond(op[1:]), self.b.next[0], self.b.next[-1])
            return
        if op[-2:] in ('ss', 'sd', 'ps', 'pd') and len(op) >= 5:
            got = getattr(self, 'float_' + op[:-2], None)
            if op[:-2] in FLOAT:
                return self.arithmetic(op[:-2], op[-2:], *a)
            if op.startswith('cmp'):
                return self.mask(op[3:-2], op[-2:], *a)
            if got:
                return got(op[-2:], *a)
        raise Unknown(f'the instruction {op}')

    def do_rep_movsq(self, *a, step=8):
        """A block copied piece by piece, forwards: a struct, like a copy by the C library."""
        n, to, of = real(self.get('rcx')), self.get('rdi'), self.get('rsi')
        if not isc(n):
            raise Unknown('a copy of unknown size')
        size = const(n.a * step)
        self.copied(to, of, size)
        b = self.b.defs
        b['rdi'], b['rsi'], b['rcx'] = binary('add', to, size), binary('add', of, size), const(0)

    def do_rep_movsd(self, *a):
        self.do_rep_movsq(step=4)

    def do_ud2(self):
        self.b.term = ('stop',)

    def do_mov(self, d, s):
        self.assign(d, self.value(s, self.bytes_of(d)))

    do_movabs = do_mov

    def do_movzx(self, d, s):
        self.put(d, zx(as_int(self.value(s)), PART[d][1]))

    def do_movsx(self, d, s):
        self.put(d, sx(self.value(s), PART[d][1]))

    do_movsxd = do_movsx

    def do_lea(self, d, s):
        v = self.address(s)
        if PART[d][1] == 32 and real(v).op == 'add' and isc(real(real(v).a[1])):             # an object that is null here, used as the number it is
            x = real(real(v).a[0])
            if x.t is not None and self.s.reference(x.t) and self.nil(x):
                v = real(v).a[1]
        self.put(d, v if PART[d][1] == 64 else tr(v, PART[d][1]))

    def do_cdqe(self):
        self.put('rax', sx(self.reg('eax'), 64))

    def do_cwde(self):
        self.put('eax', sx(self.reg('ax'), 32))

    def do_cbw(self):
        self.put('ax', sx(self.reg('al'), 16))

    def do_cwd(self):
        self.put('dx', binary('sar', self.reg('ax'), const(15, 8)))

    def do_cdq(self):
        self.put('edx', binary('sar', self.reg('eax'), const(31, 8)))

    def do_cqo(self):
        self.put('rdx', binary('sar', self.reg('rax'), const(63, 8)))

    def do_push(self, s):
        v = self.value(s, 8)
        if v.w < 64:
            v = zx(v, 64)
        sp = self.b.defs['rsp'] = binary('sub', self.get('rsp'), const(8))
        self.stack_store(sp.a, v, 8)

    def do_pop(self, d):
        sp = self.get('rsp')
        self.put(d, self.stack_load(sp.a, 8))
        self.b.defs['rsp'] = binary('add', sp, const(8))

    def do_leave(self):
        self.b.defs['rsp'] = self.get('rbp')
        self.do_pop('rbp')

    def do_ret(self, *_):
        if self.b.end == ('back',):
            return self.go_on()
        if self.trys and real(self.get('rsp')).a != 0:
            raise Unknown('a stack out of balance')
        self.pushed = 0
        self.leave()

    def do_call(self, s):
        code, i = self.b.code, self.step_no
        if self.conv.stack == 'rsp' and i + 1 < len(code) and code[i + 1][2:] == ('sub', 'rsp, rax') and real(self.get('rax')).op == 'const':
            return                                                          # room for more than a page of variables: this only touches the pages, and keeps all registers
        self.call(self.value(s, 8))
        if self.b.term is None and self.b.end == ('stop',) and self.insn is self.b.code[-1]:
            self.b.term = ('stop',)

    def do_jmp(self, s):
        kind = self.b.end[0]
        if kind == 'jump':
            self.b.term = ('jump', self.b.next[0])
        elif kind == 'table':
            v = self.reg(s) if s in PART else self.value(s, 8)
            t = next((x for x in walk(v) if x.op == 'table'), None)
            if t is None and real(v).op == 'const':                              # on this way the number is known
                only = next((n for n in self.b.next if n.at == real(v).a), None)
                if only is not None:
                    self.b.term = ('jump', only)
                    return
            if t is None or t.a[1] not in self.tables:
                raise Unknown('a computed jump')
            rows = self.tables[t.a[1]]
            by = {b.at: b for b in self.b.next}
            i = real(t.a[0])
            i = real(i.a[0]) if i.op in ('zx', 'sx') and i.a[0].w == 32 else tr(i, 32)
            self.b.term = ('switch', i, [by[r] for r in rows], by[rows[0]])
        else:
            e = self.call(self.value(s, 8), tail=True)
            self.returned(e)

    def two(self, d, s):
        n = self.bytes_of(d)
        x = self.value(d)
        y = self.value(s, n)
        return x, as_int(tr(y, x.w) if y.w > x.w else y)

    def do_add(self, d, s):
        x, y = self.two(d, s)
        if real(x).op == 'table' and isc(y) or real(y).op == 'table' and isc(x):
            r = E('add', (x, y), x.w)
        else:
            r = self.sum(x, y)
        self.b.defs['flags'] = E('flags', ('carry', r, None))
        if not isc(real(r)) and r.op != 'sp' and r.w <= 64 and not self.is_address(x):
            self.b.defs['flags'] = E('flags', ('carry', r, compare('ult', r, x)))
        self.assign(d, r)

    def is_address(self, v):
        v = real(v)
        return v.t is not None and v.w == 64 and not self.s.simple(v.t) or v.op in ('klass', 'statics', 'local', 'sp', 'usage')

    def sum(self, x, y):
        return binary('add', x, y)

    def do_sub(self, d, s):
        x, y = self.two(d, s)
        self.flag('cmp', x, y)
        self.assign(d, binary('sub', x, y))

    def do_cmp(self, d, s):
        x, y = self.two(d, s)
        self.flag('cmp', x, y)

    def do_test(self, d, s):
        x, y = self.two(d, s)
        self.flag('logic', x if x is y or d == s else binary('and', x, y))

    def logic(op):
        def do(self, d, s):
            if op == 'xor' and d == s:
                r = const(0, self.bytes_of(d) * 8)
            else:
                r = binary(op, *self.two(d, s))
            self.flag('logic', r)
            self.assign(d, r)
        return do

    do_and, do_or, do_xor = logic('and'), logic('or'), logic('xor')

    def do_not(self, d):
        x = self.value(d)
        self.assign(d, binary('xor', x, const(mc.MASK[x.w], x.w)))

    def do_neg(self, d):
        x = self.value(d)
        self.flag('cmp', const(0, x.w), x)
        self.assign(d, E('neg', (as_int(x),), x.w) if not isc(x) else const(-x.a, x.w))

    def do_inc(self, d):
        x = as_int(self.value(d))
        self.flag('step', x, const(-1, x.w))
        self.assign(d, binary('add', x, const(1, x.w)))

    def do_dec(self, d):
        x = as_int(self.value(d))
        self.flag('step', x, const(1, x.w))
        self.assign(d, binary('add', x, const(-1, x.w)))

    def shift(op):
        def do(self, d, s='1'):
            x = as_int(self.value(d))
            y = tr(self.value(s, 1), 8)
            n = y.a & (63 if x.w == 64 else 31) if isc(y) else 0                # of a byte or a short, more bits can be pushed out than there are
            if n >= x.w and op in ('shl', 'shr'):
                r = const(0, x.w)
            else:
                r = binary(op, x, const(min(n, x.w - 1) if op == 'sar' else n % x.w, 8) if isc(y) else y)
            if op in ('shl', 'shr', 'sar') and isc(y):
                self.flag('result', r)
            else:
                self.b.defs['flags'] = E('undef', 'flags')
            self.assign(d, r)
        return do

    do_shl, do_shr, do_sar, do_rol, do_ror = shift('shl'), shift('shr'), shift('sar'), shift('rol'), shift('ror')
    do_sal = do_shl

    def do_bt(self, d, s):
        x = as_int(self.value(d))
        n = self.value(s, 1) if s not in PART else tr(self.reg(s), 8)
        self.flag('bit', x, binary('and', n, const(x.w - 1, 8)))

    def bit_changed(self, op, d, s):
        x = as_int(self.value(d))
        if '[' in d and s in PART:                                        # it may lie far beyond the place that is named
            raise Unknown('a bit of a place in memory')
        n = binary('and', self.value(s, 1) if s not in PART else tr(self.reg(s), 8), const(x.w - 1, 8))
        one = binary('shl', const(1, x.w), n)
        self.flag('bit', x, n)
        self.assign(d, binary('and', x, binary('xor', one, const(-1, x.w))) if op == 'and' else binary(op, x, one))

    def do_bts(self, d, s):
        self.bit_changed('or', d, s)

    def do_btr(self, d, s):
        self.bit_changed('and', d, s)

    def do_btc(self, d, s):
        self.bit_changed('xor', d, s)

    def do_imul(self, d, s=None, n=None):
        if s is None:
            return self.wide('sx', d)
        w = PART[d][1]
        x = self.value(s, w // 8) if n is not None else self.reg(d)
        y = const(int(n, 0), w) if n is not None else self.value(s, w // 8)
        r = binary('mul', x, y)
        self.b.defs['flags'] = E('undef', 'flags')
        self.assign(d, r)

    def wide(self, ext, s):
        x = as_int(self.value(s))
        y = as_int(self.reg({64: 'rax', 32: 'eax', 16: 'ax', 8: 'al'}[x.w]))
        if x.w < 32:                                                  # the answer is in ax, or in dx and ax
            r = binary('mul', (sx if ext == 'sx' else zx)(y, 32), (sx if ext == 'sx' else zx)(x, 32))
            self.put('ax', tr(r, 16))
            if x.w == 16:
                self.put('dx', tr(binary('shr', r, const(16, 8)), 16))
        elif x.w == 32:
            r = binary('mul', (sx if ext == 'sx' else zx)(y, 64), (sx if ext == 'sx' else zx)(x, 64))
            self.put('eax', tr(r, 32))
            self.put('edx', tr(binary('shr', r, const(32, 8)), 32))
        else:
            self.put('rax', binary('mul', y, x))
            self.b.defs['rdx'] = E('smulh' if ext == 'sx' else 'umulh', (y, x), 64)
        self.b.defs['flags'] = E('undef', 'flags')

    def do_mul(self, s):
        self.wide('zx', s)

    def divide(kind):
        def do(self, s):
            y = as_int(self.value(s))
            if y.w == 8:                                                # what ax holds; the answer is in al, what is left over in ah
                x, wider = as_int(self.reg('ax')), sx if kind == 's' else zx
                r = [tr(E(kind + n, (wider(x, 32), wider(y, 32)), 32), 8) for n in ('div', 'rem')]
                self.put('ax', insert(binary('shl', zx(r[1], 16), const(8, 8)), r[0]))
                self.b.defs['flags'] = E('undef', 'flags')
                return
            if y.w == 16:
                x, h, wider = as_int(self.reg('ax')), as_int(self.reg('dx')), sx if kind == 's' else zx
                if kind == 'u' and not isc(h, 0) or kind == 's' and not (h.op == 'sar' and isc(h.a[1], 15) and same(h.a[0], x)):
                    raise Unknown('a division of a wider number')
                for r, n in ('ax', 'div'), ('dx', 'rem'):
                    self.put(r, tr(E(kind + n, (wider(x, 32), wider(y, 32)), 32), 16))
                self.b.defs['flags'] = E('undef', 'flags')
                return
            lo, hi = ('eax', 'edx') if y.w == 32 else ('rax', 'rdx')
            x, h = as_int(self.reg(lo)), as_int(self.reg(hi))
            if kind == 'u' and not isc(h, 0) or kind == 's' and not (h.op == 'sar' and isc(h.a[1], y.w - 1) and same(h.a[0], x) or isc(h) and isc(x) or isc(h, 0) and known_bits(x) < x.w):
                raise Unknown('a division of a wider number')
            self.put(lo, E(kind + 'div', (x, y), y.w))
            self.put(hi, E(kind + 'rem', (x, y), y.w))
            self.b.defs['flags'] = E('undef', 'flags')
        return do

    do_idiv, do_div = divide('s'), divide('u')

    def do_sbb(self, d, s):
        c = self.cond('b')
        x = self.value(d)
        if d == s:
            r = select(c, const(-1, x.w), const(0, x.w))
        else:
            r = binary('sub', binary('sub', x, self.value(s, x.w // 8)), zx(c, x.w))
        self.flag('logic' if d == s else 'result', r)
        self.assign(d, r)

    def do_adc(self, d, s):
        c = self.cond('b')
        x = self.value(d)
        r = binary('add', binary('add', x, self.value(s, x.w // 8)), zx(c, x.w))
        self.flag('result', r)
        self.assign(d, r)

    def do_xchg(self, d, s):
        if '[' in d or '[' in s:
            raise Unknown('an atomic exchange')
        x, y = self.reg(d), self.reg(s)
        self.put(d, y)
        self.put(s, x)

    def do_bswap(self, d):
        x = self.reg(d)
        r = const(0, x.w)
        for i in range(0, x.w, 8):
            part = binary('and', binary('shr', x, const(i, 8)), const(0xff, x.w))
            r = binary('or', r, binary('shl', part, const(x.w - 8 - i, 8)))
        self.put(d, r)

    def conditional(self, cc, d, s):
        w = PART[d][1]
        x, y = self.value(s, w // 8), self.reg(d)
        self.put(d, self.choose_value(self.cond(cc), x, y))

    def choose_value(self, c, x, y):
        x, y = real(x), real(y)
        e = select(c, x, y)
        if e.op == 'select' and e.t is None:
            ts = [v.t for v in (x, y) if v.t is not None and not isc(v)]
            if ts and e.w == 64 and all(self.s.reference(t) for t in ts) and not any(v.t is None and v.op in ('add', 'sub') for v in (x, y)):
                e.t = c.t if real(c).op == 'is' and isc(y, 0) and self.equal(x, c.a[0]) and not c.t.value else ts[0] if len(ts) == 1 else self.s.common(*ts)
                if isc(y, 0) and x.t is not None:
                    e.t = self.flagged(c, x) or e.t
        return e

    def setcc(self, cc, d):
        self.assign(d, zx(self.cond(cc), 8))

    # ---- floats and vectors --------------------------------------------------------------------
    def arithmetic(self, op, kind, d, s):
        op = FLOAT[op]
        if kind == 'ss':
            self.set_single(d, E(op, (self.single(d), self.single(s)), 32, True))
        elif kind == 'sd':
            self.set_double(d, E(op, (self.double(d), self.double(s)), 64, True))
        elif kind == 'ps':
            x, y = self.lanes(d), self.lanes(s)
            self.set_lanes(d, [E(op, (as_float(p), as_float(q)), 32, True) if p.op != 'undef' and q.op != 'undef' else E('undef', 'lane', 32) for p, q in zip(x, y)])
        else:
            x, y = self.lanes(d), self.lanes(s)
            rows = []
            for i in (0, 2):
                up, by = real(x[i + 1]), mc.as_c(join(y[i], y[i + 1]))
                if op == 'fsub' and (isc(up, 0x43300000) and isc(by, 0x4330000000000000) or isc(up, 0x45300000) and isc(by, 0x4530000000000000)):
                    v = E('i2f', (zx(as_int(x[i]), 64),), 64, True)               # 2^52 + n - 2^52: how a number without a sign becomes a double
                    if up.a == 0x45300000:
                        v = E('fmul', (v, fconst(2.0 ** 32, 64)), 64, True)       # and the upper half of one
                    self.stamp(v)
                    rows += [low(v), high(v)]
                    continue
                v = E(op, (as_float(join(x[i], x[i + 1])), as_float(join(y[i], y[i + 1]))), 64, True)
                self.stamp(v)
                rows += [low(v), high(v)]
            self.set_lanes(d, rows)

    def do_movss(self, d, s):
        if '[' in d:
            self.store(self.address(d), self.get(f'{s}.0'), 4)
        elif '[' in s:
            self.set_lanes(d, self.lanes(s, 4))
        else:
            self.set_lanes(d, [self.get(f'{s}.0'), None, None, None])

    def do_pextrw(self, d, s, i):
        i = int(i, 0)
        self.put(d if d in PART else 'eax', zx(tr(binary('shr', as_int(self.get(f'{s}.{i // 2}')), const(16 * (i % 2), 8)), 16), 32))

    def do_movsd(self, d, s, *_):
        if '[' in d and 'rdi' in d and 'rsi' in s:
            raise Unknown('a block copy')
        if '[' in d:
            self.store(self.address(d), join(self.get(f'{s}.0'), self.get(f'{s}.1')), 8)
        elif '[' in s:
            self.set_lanes(d, self.lanes(s, 8))
        else:
            self.set_lanes(d, [self.get(f'{s}.0'), self.get(f'{s}.1'), None, None])

    def do_movaps(self, d, s):
        if '[' in d:
            v = self.lanes(s)
            a = self.address(d)
            if self.between(a):
                self.store(a, v[0], 4)
                self.store(binary('add', a, const(4)), join(v[1], v[2]), 8)
                self.store(binary('add', a, const(12)), v[3], 4)
                return
            self.store(a, join(v[0], v[1]), 8)
            self.store(binary('add', a, const(8)), join(v[2], v[3]), 8)
        else:
            self.set_lanes(d, self.lanes(s))

    do_movups = do_movapd = do_movupd = do_movdqa = do_movdqu = do_lddqu = do_movaps

    def do_movd(self, d, s):
        if vector(d):
            v = self.value(s, 4)
            z = const(0, 32)
            self.set_lanes(d, [v if v.w == 32 else tr(v, 32), z, z, z] if v.w == 32 else [low(v), high(v), z, z])
        else:
            self.assign(d, as_int(self.get(f'{s}.0')))

    def do_movq(self, d, s):
        v = join(self.get(f'{s}.0'), self.get(f'{s}.1')) if vector(s) else self.value(s, 8)
        if vector(d):
            self.set_double(d, v, True)
        elif '[' in d:
            self.store(self.address(d), v, 8)
        else:
            self.put(d, as_int(v))

    def do_movlps(self, d, s):
        if '[' in d:
            self.store(self.address(d), join(self.get(f'{s}.0'), self.get(f'{s}.1')), 8)
        else:
            v = self.lanes(s, 8)
            self.set_lanes(d, [v[0], v[1], None, None])

    do_movlpd = do_movlps

    def do_movhps(self, d, s):
        if '[' in d:
            self.store(self.address(d), join(self.get(f'{s}.2'), self.get(f'{s}.3')), 8)
        else:
            v = self.lanes(s, 8)
            self.set_lanes(d, [None, None, v[0], v[1]])

    do_movhpd = do_movhps

    def do_movlhps(self, d, s):
        v = self.lanes(s)
        self.set_lanes(d, [None, None, v[0], v[1]])

    def do_movhlps(self, d, s):
        v = self.lanes(s)
        self.set_lanes(d, [v[2], v[3], None, None])

    def do_movshdup(self, d, s):
        v = self.lanes(s)
        self.set_lanes(d, [v[1], v[1], v[3], v[3]])

    def do_movsldup(self, d, s):
        v = self.lanes(s)
        self.set_lanes(d, [v[0], v[0], v[2], v[2]])

    def do_unpcklps(self, d, s):
        x, y = self.lanes(d), self.lanes(s)
        self.set_lanes(d, [x[0], y[0], x[1], y[1]])

    do_punpckldq = do_unpcklps

    def do_unpckhps(self, d, s):
        x, y = self.lanes(d), self.lanes(s)
        self.set_lanes(d, [x[2], y[2], x[3], y[3]])

    do_punpckhdq = do_unpckhps

    def do_unpcklpd(self, d, s):
        x, y = self.lanes(d), self.lanes(s)
        self.set_lanes(d, [x[0], x[1], y[0], y[1]])

    do_punpcklqdq = do_unpcklpd

    def do_unpckhpd(self, d, s):
        x, y = self.lanes(d), self.lanes(s)
        self.set_lanes(d, [x[2], x[3], y[2], y[3]])

    do_punpckhqdq = do_unpckhpd

    def do_psrldq(self, d, n):
        x, n = [*self.lanes(d), *[const(0, 32)] * 5], int(n, 0)
        k = 8 * (n % 4)
        if n < 16 and k:
            return self.set_lanes(d, [binary('or', binary('shr', as_int(x[i]), const(k, 8)), binary('shl', as_int(x[i + 1]), const(32 - k, 8))) for i in range(n // 4, n // 4 + 4)])
        self.set_lanes(d, x[n // 4:][:4] if n < 16 else [const(0, 32)] * 4)

    def do_pslldq(self, d, n):
        x, n = [*[const(0, 32)] * 5, *self.lanes(d)], int(n, 0)
        k = 8 * (n % 4)
        if n < 16 and k:
            return self.set_lanes(d, [binary('or', binary('shl', as_int(x[i]), const(k, 8)), binary('shr', as_int(x[i - 1]), const(32 - k, 8))) for i in range(5 - n // 4, 9 - n // 4)])
        self.set_lanes(d, x[5 - n // 4:][:4] if n < 16 else [const(0, 32)] * 4)

    def do_shufps(self, d, s, n):
        x, y, n = self.lanes(d), self.lanes(s), int(n, 0)
        self.set_lanes(d, [x[n & 3], x[n >> 2 & 3], y[n >> 4 & 3], y[n >> 6 & 3]])

    def do_shufpd(self, d, s, n):
        x, y, n = self.lanes(d), self.lanes(s), int(n, 0)
        i, j = 2 * (n & 1), 2 * (n >> 1 & 1)
        self.set_lanes(d, [x[i], x[i + 1], y[j], y[j + 1]])

    def do_pshufd(self, d, s, n):
        x, n = self.lanes(s), int(n, 0)
        self.set_lanes(d, [x[n >> 2 * i & 3] for i in range(4)])

    def do_insertps(self, d, s, n):
        n = int(n, 0)
        x = self.lanes(d)
        y = self.lanes(s) if vector(s) else self.lanes(s, 4)
        x[n >> 4 & 3] = y[n >> 6 & 3] if vector(s) else y[0]
        self.set_lanes(d, [const(0, 32) if n >> i & 1 else v for i, v in enumerate(x)])

    def do_blendps(self, d, s, n):
        x, y, n = self.lanes(d), self.lanes(s), int(n, 0)
        self.set_lanes(d, [y[i] if n >> i & 1 else x[i] for i in range(4)])

    def do_ucomiss(self, d, s):
        self.flag('float', self.single(d), self.single(s))

    def do_ucomisd(self, d, s):
        self.flag('float', self.double(d), self.double(s))

    do_comiss, do_comisd = do_ucomiss, do_ucomisd

    def do_cvtsi2ss(self, d, s):
        self.set_single(d, E('i2f', (as_int(self.value(s)),), 32, True))

    def do_cvtsi2sd(self, d, s):
        self.set_double(d, E('i2f', (as_int(self.value(s)),), 64, True))

    def do_cvttss2si(self, d, s):
        self.put(d, E('f2i', (self.single(s),), PART[d][1]))

    def do_cvttsd2si(self, d, s):
        self.put(d, E('f2i', (self.double(s),), PART[d][1]))

    def do_cvtss2sd(self, d, s):
        self.set_double(d, E('f2f', (self.single(s),), 64, True))

    def do_cvtsd2ss(self, d, s):
        self.set_single(d, E('f2f', (self.double(s),), 32, True))

    def do_cvtdq2ps(self, d, s):
        self.set_lanes(d, [E('i2f', (as_int(v),), 32, True) for v in self.lanes(s)])

    def do_cvttps2dq(self, d, s):
        self.set_lanes(d, [E('f2i', (as_float(v),), 32) for v in self.lanes(s)])

    def do_cvtdq2pd(self, d, s):
        v = self.lanes(s, 8)
        rows = []
        for i in range(2):
            e = E('i2f', (as_int(v[i]),), 64, True)
            rows += [low(e), high(e)]
        self.set_lanes(d, rows)

    def do_cvtps2pd(self, d, s):
        v = self.lanes(s, 8)
        rows = []
        for i in range(2):
            e = E('f2f', (as_float(v[i]),), 64, True)
            rows += [low(e), high(e)]
        self.set_lanes(d, rows)

    def do_cvtpd2ps(self, d, s):
        v = self.lanes(s)
        self.set_lanes(d, [*(E('f2f', (as_float(join(v[2 * i], v[2 * i + 1])),), 32, True) for i in range(2)), const(0, 32), const(0, 32)])

    def float_sqrt(self, kind, d, s):
        if kind == 'ss':
            self.set_single(d, E('sqrt', (self.single(s),), 32, True))
        elif kind == 'sd':
            self.set_double(d, E('sqrt', (self.double(s),), 64, True))
        else:
            raise Unknown('several roots at once')

    def extreme(self, op, kind, d, s):
        if kind in ('ss', 'sd'):
            get, put, w = (self.single, self.set_single, 32) if kind == 'ss' else (self.double, self.set_double, 64)
            x, y = get(d), get(s)
            put(d, E('select', (E('cmp', (op, x, y), 1), x, y), w, True))
        elif kind == 'ps':
            self.set_lanes(d, [E('select', (E('cmp', (op, as_float(x), as_float(y)), 1), as_float(x), as_float(y)), 32, True) for x, y in zip(self.lanes(d), self.lanes(s))])
        else:
            raise Unknown('several comparisons at once')

    def float_max(self, kind, d, s):
        self.extreme('fgt', kind, d, s)

    def float_min(self, kind, d, s):
        self.extreme('flt', kind, d, s)

    def mask(self, op, kind, d, s, *n):
        if not op:
            op, = (['eq', 'lt', 'le', 'unord', 'neq', 'nlt', 'nle', 'ord'][int(n[0], 0)],)
        op = {'eq': 'feq', 'lt': 'flt', 'le': 'fle', 'unord': 'funo', 'neq': 'fne', 'nlt': 'fnlt', 'nle': 'fnle', 'ord': 'ford'}.get(op)
        if op is None:
            raise Unknown('an unusual float comparison')
        one = lambda x, y, w: E('select', (E('cmp', (op, x, y), 1), const(-1, w), const(0, w)), w)
        if kind == 'ss':
            self.set_single(d, one(self.single(d), self.single(s), 32))
        elif kind == 'sd':
            m = E('cmp', (op, self.double(d), self.double(s)), 1)
            self.set_lanes(d, [E('select', (m, const(-1, 32), const(0, 32)), 32)] * 2 + [None, None])
        elif kind == 'ps':
            self.set_lanes(d, [one(as_float(x), as_float(y), 32) for x, y in zip(self.lanes(d), self.lanes(s))])
        else:
            raise Unknown('several comparisons at once')

    def bitwise(op):
        def do(self, d, s):
            if op == 'xor' and d == s:
                return self.set_lanes(d, [const(0, 32)] * 4)
            x, y = self.lanes(d), self.lanes(s)
            out = [None] * 4
            for i in (0, 2):
                pair = self.sign(op, join(x[i], x[i + 1]) if whole(x[i], x[i + 1]) else None, y[i], y[i + 1])
                if pair is None and op != 'andn':
                    pair = self.sign(op, join(y[i], y[i + 1]) if whole(y[i], y[i + 1]) else None, x[i], x[i + 1])
                if pair is not None:
                    self.stamp(pair)
                    out[i], out[i + 1] = low(pair), high(pair)
                else:
                    for j in (i, i + 1):
                        out[j] = self.lane(op, x[j], y[j])
                    pair = self.chosen_double(out[i], out[i + 1]) if op == 'or' else None
                    if pair is not None:
                        self.stamp(pair)
                        out[i], out[i + 1] = low(pair), high(pair)
            self.set_lanes(d, out)
        return do

    @staticmethod
    def chosen_double(lo, hi):
        """One of two doubles, taken by a comparison without a jump: both halves were taken the same way."""
        lo, hi = real(lo), real(hi)
        if not lo.op == hi.op == 'select' or not same(lo.a[0], hi.a[0]):
            return None
        rows = [join(p, q) for p, q in zip(lo.a[1:], hi.a[1:])]
        if not any(v.f for v in rows) or not all(v.f or v.op == 'const' for v in rows):
            return None
        return select(lo.a[0], *map(as_float, rows))

    @staticmethod
    def sign(op, v, lo, hi):
        """Changing the sign of a double: a constant that touches only its top bit."""
        if v is None or not v.f:
            return None
        lo, hi = mc.as_c(real(lo)), mc.as_c(real(hi))
        if op == 'xor' and isc(lo, 0) and isc(hi, 1 << 31):
            return E('fneg', (v,), 64, True)
        if op == 'and' and isc(lo, 0xffffffff) and isc(hi, 0x7fffffff):
            return E('fabs', (v,), 64, True)
        return None

    def lane(self, op, x, y):
        x, y = real(x), real(y)
        if op == 'andn':
            if is_mask(x):
                c = x.a[0]
                return select(c, const(0, 32), y)
            return self.lane('and', binary('xor', as_int(x), const(-1, 32)), y)
        for p, q in ((x, y), (y, x)):
            c = mc.as_c(q)
            if isc(c) and p.f:
                if op == 'xor' and c.a == 1 << 31:
                    return E('fneg', (p,), 32, True)
                if op == 'and' and c.a == 0x7fffffff:
                    return E('fabs', (p,), 32, True)
            if op == 'and' and is_mask(p):
                return select(p.a[0], q, const(0, 32))
            if isc(c, 0):
                return const(0, 32) if op == 'and' else p
        if op == 'or' and x.op == y.op == 'select' and same(x.a[0], y.a[0]):
            if isc(mc.as_c(real(x.a[2])), 0) and isc(mc.as_c(real(y.a[1])), 0):
                return select(x.a[0], x.a[1], y.a[2])
            if isc(mc.as_c(real(x.a[1])), 0) and isc(mc.as_c(real(y.a[2])), 0):
                return select(x.a[0], y.a[1], x.a[2])
        if x.op == 'undef' or y.op == 'undef':
            return E('undef', 'lane', 32)
        return binary(op, as_int(x), as_int(y))

    do_andps, do_orps, do_xorps, do_andnps = bitwise('and'), bitwise('or'), bitwise('xor'), bitwise('andn')
    do_andpd, do_orpd, do_xorpd, do_andnpd = do_andps, do_orps, do_xorps, do_andnps
    do_pand, do_por, do_pxor, do_pandn = do_andps, do_orps, do_xorps, do_andnps

    def lanewise(op):
        def do(self, d, s):
            self.set_lanes(d, [E('undef', 'lane', 32) if 'undef' in (x.op, y.op) else binary(op, as_int(x), as_int(y)) for x, y in zip(self.lanes(d), self.lanes(s))])
        return do

    do_paddd, do_psubd = lanewise('add'), lanewise('sub')


def walk(e, seen=None):
    seen = set() if seen is None else seen
    e = real(e)
    if id(e) in seen:
        return
    seen.add(id(e))
    yield e
    if e.op != 'phi' and isinstance(e.a, tuple):
        for x in e.a:
            if isinstance(x, E):
                yield from walk(x, seen)


def addr_const(a):
    return a.op == 'const'


def whole(lo, hi):
    """Two parts that are one value."""
    lo, hi = real(lo), real(hi)
    return hi.op == 'hi' and lo.op in ('lo', 'tr') and same(lo.a[0], hi.a[0])


def is_mask(e):
    return e.op == 'select' and isc(real(e.a[1]), 0xffffffff) and isc(real(e.a[2]), 0)
