"""Which of the runtime's helpers without a name is which, by what methods hand to them and do with what comes back.

`votes(runtime)` does the work of Runtime.votes. A role that is not certain is not given: the call is then refused,
while a wrong role drops or changes what the call did.
"""
import collections, re

LOW = {f'{x}{p}': f'r{x}x' for x in 'abcd' for p in 'lh'} | {f'e{x}x': f'r{x}x' for x in 'abcd'} | {f'{x}x': f'r{x}x' for x in 'abcd'}
for r in ('si', 'di', 'bp', 'sp'):
    LOW |= {f'e{r}': f'r{r}', r: f'r{r}', f'{r}l': f'r{r}'}
for i in range(8, 16):
    LOW |= {f'r{i}{p}': f'r{i}' for p in 'dwb'}
WRITES_NOTHING = ('cmp', 'test', 'push', 'bt', 'nop', 'ucomiss', 'ucomisd', 'comiss', 'comisd')


class Registers:
    """What registers are known to hold, instruction after instruction: ('slot', s) is the address of a slot that code reads
    a type, method or string from, ('value', s) what the slot holds, ('made', f, class) what the function f returned (class:
    it was handed the content of a slot that names a class). Where ways meet, only what all of them agree on is kept."""
    def __init__(self, program):
        self.p, self.l = program, program.l
        self.first = 'rcx' if self.l.windows else 'rdi'
        self.lost = ('rax', 'rcx', 'rdx', 'r8', 'r9', 'r10', 'r11', *(() if self.l.windows else ('rsi', 'rdi')))
        self.held, self.ways, self.back = {}, {}, set()

    def begin(self, code):
        """A new method: nothing is known, and where jumps lead back to, nothing will be."""
        self.held, self.ways, self.on = {}, {}, True
        self.back = {to for at, _, op, args in code if op[0] == 'j' and args.startswith('0x') and (to := int(args, 16)) <= at}

    def reach(self, at):
        """At an instruction: what the ways that lead here have in common."""
        ways = self.ways.pop(at, [])
        if at in self.back:
            self.held = {}
        elif ways:
            ways += [self.held] if self.on else []
            self.held = {r: v for r, v in ways[0].items() if all(w.get(r) == v for w in ways[1:])}
        self.on = True

    def get(self, reg):
        return self.held.get(reg)

    def call(self, to):
        """After a call; `to` is None where the address is computed."""
        arg = self.held.get(self.first)
        klass = bool(arg and arg[0] == 'value' and self.p.usages[arg[1]] >> 29 == 1)
        for r in self.lost:
            self.held.pop(r, None)
        if to is not None:
            self.held['rax'] = 'made', to, klass

    def step(self, at, size, op, args):
        if op[0] == 'j' and args.startswith('0x') and int(args, 16) > at:
            self.ways.setdefault(int(args, 16), []).append(dict(self.held))
        if op in ('jmp', 'ret', 'int3', 'ud2'):
            self.held, self.on = {}, False
            return
        if op in WRITES_NOTHING or op[0] == 'j' or not args:
            if op in ('cdq', 'cqo', 'cdqe', 'cwde'):
                self.held.pop('rax', None), self.held.pop('rdx', None)
            return
        dest, _, src = args.partition(', ')
        if op in ('mul', 'div', 'idiv') or op == 'imul' and not src:
            self.held.pop('rax', None), self.held.pop('rdx', None)
            return
        if op == 'xchg':
            self.held.pop(LOW.get(src, src), None)
        if '[' in dest:
            return
        tag = None
        rip = re.search(r'\[rip ([+-]) (0x[0-9a-f]+)\]', src)
        to = at + size + (1 if rip[1] == '+' else -1) * int(rip[2], 16) if rip else None
        if op == 'lea':
            tag = ('slot', to) if to in self.p.usages else None
        elif op == 'mov' and dest[0] == 'r' and dest not in LOW:          # the whole register: a part of an address is none
            if rip:
                fixed = self.l.fixed.get(to)                              # position independent code reads a slot's address from a table
                tag = ('value', to) if to in self.p.usages else ('slot', fixed) if fixed in self.p.usages else None
            elif m := re.fullmatch(r'qword ptr \[(\w+)\]', src):
                held = self.held.get(m[1])
                tag = ('value', held[1]) if held and held[0] == 'slot' else None
            else:
                tag = self.held.get(src)
        reg = LOW.get(dest, dest)
        self.held.pop(reg, None)
        if tag:
            self.held[reg] = tag


def code_at(self, a):
    """The first instructions at an address, whatever function it is in."""
    try:
        return [c for c in self.dis(self.p.l.bytes(a, 48), a) if c[2] not in ('endbr64', 'nop', 'bti')]
    except KeyError:
        return []


def imported(self, a, moves=False):
    """The name of the other library's function that `a` only jumps on to; `moves`: registers may be moved about on the way."""
    for _ in range(6):
        rows = code_at(self, a)
        while moves and rows and rows[0][2] == 'mov' and re.fullmatch(r'[re]\w+, [re]\w+', rows[0][3]):
            rows = rows[1:]
        if not rows or rows[0][2].split(' ')[-1] != 'jmp':
            return None
        at, size, _, args = rows[0]
        if args.startswith('0x'):
            a = int(args, 16)
            continue
        m = re.fullmatch(r'qword ptr \[rip ([+-]) (0x[0-9a-f]+)\]', args)
        return getattr(self.p.l, 'imports', {}).get(at + size + (1 if m[1] == '+' else -1) * int(m[2], 16)) if m else None


def shaped(self, a, regs):
    """The role of a helper that can be told by what it does with its arguments, or None."""
    # the collector is another library here, and this is how it is told that a pointer was written; nothing else happens
    if imported(self, a, True) == 'GC_end_stubborn_change':
        return 'barrier'
    role = {'memset': 'fill', 'memcpy': 'copy', 'memmove': 'copy'}.get(imported(self, a))      # the C library's own, by name
    if role:
        return role
    rows = code_at(self, self.thunk(a))
    text = [f'{c[2]} {c[3]}' for c in rows[:9]]
    # sees to a class unless that was done, and nothing else: `if (!klass->ready) init(klass);`
    if (len(rows) > 2 and text[0] == f'cmp dword ptr [{regs.first} + {self.at["ready"]:#x}], 0' and rows[1][2] == 'je' and rows[2][2] == 'ret'
            and rows[1][3].startswith('0x') and 'init' in (self.role.get(int(rows[1][3], 16)), self.role.get(self.thunk(int(rows[1][3], 16))))):
        return 'init'
    # memset as Microsoft's newer C library begins it: the byte is spread over eight and over a vector register
    if (self.p.l.windows and len(text) == 9 and text[:2] == ['mov rax, rcx', 'mov r9, rcx'] and text[2].startswith('lea r10, [rip - ')
            and text[3:8] == ['movzx edx, dl', 'movabs r11, 0x101010101010101', 'imul r11, rdx', 'movq xmm0, r11', 'cmp r8, 0xf'] and text[8].startswith('ja ')):
        return 'fill'
    return None


def votes(self):
    """Helpers without a name, recognised by how methods use them."""
    init, null, new = collections.Counter(), collections.Counter(), collections.Counter()
    calls, slotted, classed = collections.Counter(), collections.Counter(), collections.Counter()
    m = self.p.m
    makers = {a for k, a in self.p.code_of.items() if m.string(m.methods[k].name) == '.ctor' and not m.types[m.methods[k].declaring].bits & 1}
    usages = self.p.usages
    x64 = self.p.l.arch == 'x64'
    starts = list(self.p.at_code)
    depth, flags = collections.Counter(), collections.Counter()
    for a in starts[::max(len(starts) // 2500, 1)]:
        code = self.code(a)
        if x64:
            self.layout(code, depth, flags)
            regs, inside = Registers(self.p), {c[0] for c in code}
            regs.begin(code)
            tables = any(op == 'jmp' and args in LOW.values() for _, _, op, args in code)      # where its jumps lead is not known here
        where = {c[0]: i for i, c in enumerate(code)}
        page = {}
        for i, (at, size, op, args) in enumerate(code):
            to = int(args.lstrip('#'), 16) if op in ('call', 'bl', 'jmp') and args.lstrip('#').startswith('0x') else None
            if x64:
                regs.reach(at)
                if to is not None and not tables and (op == 'call' or to not in inside):             # a jump out is a call as well
                    calls[to] += 1
                    arg = regs.get(regs.first)                                        # the argument, or the object of a method
                    slotted[to] += bool(arg and arg[0] == 'slot')
                    if to in makers and arg and arg[0] == 'made':                     # what it returned is what a constructor is run on
                        maker = self.thunk(arg[1])
                        new[maker] += 1
                        classed[maker] += arg[2]
                if op == 'call':
                    regs.call(to)
                else:
                    regs.step(at, size, op, args)
            elif op in ('call', 'bl') and to is not None and i:
                if to in makers:                                       # the call before a constructor's makes the object
                    last = next((c for c in code[i - 1:max(i - 7, 0):-1] if c[2] in ('call', 'bl', 'blr')), None)
                    if last and last[3].lstrip('#').startswith('0x'):
                        new[self.thunk(int(last[3].lstrip('#'), 16))] += 1
                if code[i - 1][2] == 'add' and i > 1:
                    q = page.get(code[i - 1][3].split(', ')[1])
                    r = re.fullmatch(r'(x\d+), (x\d+), #(0x[0-9a-f]+|\d+)', code[i - 1][3])
                    if r and q is not None and q + int(r[3], 0) in usages:
                        init[to] += 1
            if op == 'adrp':
                r, v = args.split(', ')
                page[r] = int(v.lstrip('#'), 16)
            elif op == 'je' and i and code[i - 1][2] == 'test' and len(set(code[i - 1][3].split(', '))) == 1 and code[i - 1][3][0] == 'r' or op == 'cbz' and args[0] == 'x':
                j = where.get(int(args.split(', ')[-1].lstrip('#'), 16))
                if j is not None and code[j][2] in ('call', 'bl') and code[j][3].lstrip('#').startswith('0x'):
                    null[int(code[j][3].lstrip('#'), 16)] += 1
    if depth and depth.most_common(1)[0][1] > 2:                   # the class structure changed between versions: casts show where its parts are
        d = depth.most_common(1)[0][0]
        self.at.update(depth=d, count=d - 2, flags=d + 5)
    if flags and flags.most_common(1)[0][1] > 2:
        self.at['flags'] = flags.most_common(1)[0][0] - 1
    if x64:
        # Looking up what a slot stands for is the one thing that is asked of a slot's address rather than of what it holds,
        # so a helper that is handed one (nearly) every time it is called does that, whether its result is used or not.
        metadata = [a for a, n in slotted.most_common() if n >= 3 and 10 * n >= 9 * calls[a] and a not in self.p.at_code]
        known = {self.thunk(a) for a in metadata}
        new = collections.Counter({a: n for a, n in new.items() if classed[a] >= 3})     # and it is told the class by a slot
    else:
        metadata = [a for a, n in init.most_common(3) if n >= max(3, init.most_common(1)[0][1] // 5) and a not in self.p.at_code]
        known = {self.thunk(a) for a, n in init.items() if n > 2}
    new = collections.Counter({a: n for a, n in new.items() if a not in self.p.at_code and a not in known})
    if new and new.most_common(1)[0][1] >= 3:
        self.role[new.most_common(1)[0][0]] = 'new'
    for a in metadata:
        self.role[a] = 'metadata'
    for a, n in null.most_common(3):
        if n >= max(3, null.most_common(1)[0][1] // 5) and a not in self.p.at_code:
            self.role[a] = 'null'
    if x64:
        regs = Registers(self.p)
        for a in calls:
            if a not in self.p.at_code and a not in self.role and (role := shaped(self, a, regs)):
                self.role[a] = role
