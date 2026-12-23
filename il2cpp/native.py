"""What crosses the border to other libraries: extern methods, and how their arguments and structs are laid out there.

Il2Cpp turns [DllImport] and [MarshalAs] into code and forgets the attributes. The library, the function and how it is
called are read back from that code; what is left are sizes, and those are checked against the ones the game carries.
"""
import collections, functools, re

from assembly import packed
from shapes import BYTES, Native, Unknown

I1, BOOL, VARIANT, LPSTR, LPWSTR, BYVALTSTR, STRUCT, BYVALARRAY, FUNCTION, LPARRAY = 0x03, 0x02, 0x25, 0x14, 0x15, 0x17, 0x1b, 0x1e, 0x26, 0x2a
ELEMENT = {'bool': 2, 'char': 3, 'sbyte': 4, 'byte': 5, 'short': 6, 'ushort': 7, 'int': 8, 'uint': 9, 'long': 10, 'ulong': 11, 'float': 12, 'double': 13}
CALLS = {0: 0x100, 1: 0x200, 2: 0x300, 3: 0x400, 4: 0x500}
CHARS = {0: 0x2, 1: 0x4, 2: 0}
ERRORS = 0x40
HANDLE = 'System.Runtime.InteropServices.HandleRef'                      # only the handle in it is handed over


class Border:
    def __init__(self, recovery):
        self.r, self.p, self.m, self.s, self.w = recovery, recovery.p, recovery.p.m, recovery.s, recovery.p.w

    # ---- structs -------------------------------------------------------------------------------
    @functools.cached_property
    def crossings(self):
        """{type definition: the function that copies it into its native form}"""
        p, w = self.p, self.w
        if p.code is None:
            return {}
        table, n = p.val.get(p.code - 4 * w, 0), p.val.get(p.code - 5 * w, 0) & 0xffffffff
        if not p.l.inside(table) or not 0 < n < 1 << 20:
            return {}
        rows, out = p.l.ptrs(table, 7 * n), {}
        for k in range(n):
            to, kind = rows[7 * k + 1], rows[7 * k + 6]
            t = p.type_at(kind) if to and p.l.inside(kind) else None
            if t is not None and t.kind == 'def':
                out[t.index] = to
        return out

    @functools.lru_cache(None)
    def lengths(self, i):
        """{field: how many elements an array inside the native struct has}: longer arrays are refused, so the number is in the code."""
        a = self.crossings.get(i)
        if a is None:
            return {}
        at = {o: f for f, o in self.p.offsets(i).items() if not self.p.type(self.m.fields[f].type).attrs & 0x10 and self.p.type(self.m.fields[f].type).kind == 'array'}
        held, out = {}, {}
        for _, _, op, args in self.r.r.code(self.r.r.thunk(a)):
            load = re.match(r'(r\w+), qword ptr \[r\w+(?: \+ (0x[0-9a-f]+|\d+))?\]$', args) if op == 'mov' else None
            if load:
                held[load[1]] = int(load[2] or '0', 0)
                continue
            m = re.match(r'(?:qword|dword) ptr \[(r\w+) \+ 0x18\], (0x[0-9a-f]+|\d+)$', args) if op == 'cmp' else None
            f = at.get(held.get(m[1])) if m else None
            if f is not None:
                out.setdefault(f, int(m[2], 0))
        return out

    @functools.lru_cache(None)
    def field(self, i, f):
        """How a field is marshalled, as the bytes of its [MarshalAs]; None when nothing special was said."""
        t = self.p.type(self.m.fields[f].type)
        if not t.attrs & 0x1000:
            return None
        n, x = self.m.marshaled.get(f, 0), self.s.simple(t)
        if t.kind == 'prim' and t.name == 'bool':
            return bytes([{1: I1, 2: VARIANT, 4: BOOL}[n]]) if n in (1, 2, 4) else self.unclear('a bool of unknown size')
        if x is not None or t.name in ('System.IntPtr', 'System.UIntPtr'):
            return bytes([{('int', 1): 0x3, ('int', 2): 0x5, ('int', 4): 0x7, ('int', 8): 0x9}.get(('int', n), 0x7)]) if x is not None and x not in ('float', 'double') and n and n != BYTES[x] else b''
        if t.kind == 'array':
            n = self.lengths(i).get(f)
            return bytes([BYVALARRAY]) + packed(n) if n else self.unclear('an array of unknown length inside a native struct')
        if t.kind == 'prim' and t.name == 'string':
            if n:
                return bytes([BYVALTSTR]) + packed(n)
            how = self.letters(self.crossings[i]) if i in self.crossings else None
            return bytes([how]) if how else self.unclear('a string of unknown form inside a native struct')
        if self.s.struct(t):
            return bytes([STRUCT])
        if self.delegate(t):
            return bytes([FUNCTION])
        return self.unclear('a field of unknown native form')

    @staticmethod
    def unclear(why):
        raise Unknown(why)

    def delegate(self, t):
        return t.kind == 'def' and self.m.types[t.index].parent >= 0 and self.p.type(self.m.types[t.index].parent).name == 'System.MulticastDelegate'

    def native(self, t, spec=None, wide=False):
        """(size, alignment) of a value on the other side."""
        w = self.w
        if t.byref or t.kind in ('ptr', 'array') and not (spec and spec[0] == BYVALARRAY) or t.name in ('System.IntPtr', 'System.UIntPtr'):
            return w, w
        if spec and spec[0] in (BYVALARRAY, BYVALTSTR):
            n = self.unpacked(spec[1:])
            size, align = self.native(t.of, None, wide) if spec[0] == BYVALARRAY else ((2, 2) if wide else (1, 1))
            return n * size, align
        if t.kind == 'prim' and t.name == 'bool':
            n = {I1: 1, 0x04: 1, VARIANT: 2}.get(spec[0] if spec else BOOL, 4)
            return n, n
        if t.kind == 'prim' and t.name == 'char':
            return (2, 2) if wide else (1, 1)
        x = self.s.simple(t)
        if x is not None:
            return BYTES[x], BYTES[x]
        if t.kind == 'def' and t.name != HANDLE and self.m.types[t.index].bits & 1:
            return self.p.size(t.index)[1] if self.p.size(t.index)[1] > 0 else self.shape(t.index)[0], self.shape(t.index)[1]
        return w, w

    @functools.lru_cache(None)
    def shape(self, i):
        """(size, alignment) of a struct on the other side, from its fields."""
        t = self.m.types[i]
        limit = 1 << (t.bits >> 6 & 15) - 1 if t.bits >> 6 & 15 and not t.bits >> 10 & 1 else 8
        wide, end, most = bool(t.flags & 0x30000), 0, 1
        exact = t.flags & 0x18 == 0x10
        for f in range(t.fieldStart, t.fieldStart + t.fieldCount):
            ty = self.p.type(self.m.fields[f].type)
            if ty.attrs & 0x10:
                continue
            size, align = self.native(ty, self.field(i, f), wide)
            align = min(align, limit)
            at = self.p.offsets(i)[f] - (0 if t.bits & 1 else 2 * self.w) if exact else (end + align - 1) // align * align
            end, most = max(end, at + size), max(most, align)
        return max((end + most - 1) // most * most, 1), most

    @staticmethod
    def unpacked(raw):
        if raw[0] < 0x80:
            return raw[0]
        return (raw[0] & 0x3f) << 8 | raw[1] if raw[0] < 0xc0 else int.from_bytes(raw[:4], 'big') & 0x1fffffff

    # ---- methods -------------------------------------------------------------------------------
    @functools.cached_property
    def keeper(self):
        """The runtime's function that remembers the last error: called straight after the other library, without arguments."""
        R, votes = self.r.r, collections.Counter()
        first = {'rcx', 'ecx'} if self.p.l.windows else {'rdi', 'edi'}
        for k in {*R.natives[1].values()}:
            code = R.code(self.p.code_of[k])
            i = next((i for i, c in enumerate(code) if c[2] == 'call' and not c[3].startswith('0x')), None)
            c = next((c for c in code[i + 1:i + 7] if c[2] in ('call', 'ret')), None) if i is not None else None
            if c is not None and c[2] == 'call' and c[3].startswith('0x'):
                votes[R.thunk(int(c[3], 16))] += 1
        for a, n in votes.most_common():
            head = R.code(a)[:8]
            j = next((j for j, c in enumerate(head) if c[2] == 'call'), None)
            if n > 1 and j is not None and not any(set(re.findall(r'\w+', c[3])) & first for c in head[:j]):
                return a
        return None

    def result(self, code):
        """How many bytes of the answer are looked at, for a bool."""
        i = next((i for i, c in enumerate(code) if c[2] == 'call' and not c[3].startswith('0x')), None)
        held = {'rax', 'eax', 'ax', 'al'}
        for _, _, op, args in code[i + 1:] if i is not None else ():
            parts = args.split(', ')
            if op in ('test', 'cmp'):
                if parts[0] in held:
                    return 1 if parts[0].startswith('byte') or parts[0] in LOW else 2 if parts[0].startswith('word') else 4 if parts[0][0] in 'ed' or parts[0][-1] == 'd' else 8
                continue
            if op == 'movzx' and parts[1] in held:
                return 1 if parts[1].startswith('byte') or parts[1] in LOW else 2
            if op == 'mov' and parts[1] in held:
                held |= set(NAMES.get(parts[0], (parts[0],)))
                continue
            for r in ('rax', 'rcx', 'rdx', 'r8', 'r9', 'r10', 'r11') if op == 'call' else (parts[0],) if op not in ('push', 'jmp') and op[0] != 'j' else ():
                held -= set(NAMES.get(r, (r,)))
        return None

    @functools.cached_property
    def spellers(self):
        """{the runtime's function that turns a string into one for other libraries: LPSTR or LPWSTR}, learnt from where the declaration says which."""
        votes, R = collections.defaultdict(collections.Counter), self.r.r
        text = lambda t: t.kind == 'prim' and t.name == 'string' and not t.byref
        rows = []
        for k in {*R.natives[1].values()}:
            if any(text(t) for t in self.p.takes(k)) and not any(text(t) and t.attrs & 0x2000 for t in self.p.takes(k)):
                code = R.code(self.p.code_of[k])
                end = next((i for i, c in enumerate(code) if c[2] == 'call' and not c[3].startswith('0x')), len(code))
                got = self.asked(k)
                rows.append((code[:end], LPWSTR if got is not None and got.chars == 1 else LPSTR))
        for i, a in self.crossings.items():
            t = self.m.types[i]
            fields = [self.p.type(self.m.fields[f].type) for f in range(t.fieldStart, t.fieldStart + t.fieldCount)]
            if any(text(q) and not q.attrs & 0x10 for q in fields) and not any(text(q) and q.attrs & 0x1000 for q in fields):
                rows.append((R.code(R.thunk(a)), LPWSTR if t.flags & 0x30000 else LPSTR))
        seen = collections.Counter()
        for code, how in rows:
            for a in {R.thunk(int(c[3], 16)) for c in code if c[2] == 'call' and c[3].startswith('0x')} - R.natives[0] - {self.keeper} - {a for a, r in R.role.items() if r}:
                votes[a][how] += 1
                seen[how] += 1
        best = {}
        for how in (LPSTR, LPWSTR):
            n, a = max(((v[how], a) for a, v in votes.items() if len(v) == 1 and v[how]), default=(0, None))
            if n > 1 and sum(v[how] == n and len(v) == 1 for v in votes.values()) == 1:
                best[a] = how
        slim = next((a for a, how in best.items() if how == LPSTR), None)
        if slim is not None and LPWSTR not in best.values():                       # the other one gets its memory from the same place, and works with characters of two bytes
            calls = lambda a: {R.thunk(int(c[3], 16)) for c in R.code(a) if c[2] == 'call' and c[3].startswith('0x')}
            source = calls(slim) - set().union(*(calls(a) for a in calls(slim)), ())
            for a in {R.thunk(int(c[3], 16)) for x in self.crossings.values() for c in R.code(R.thunk(x)) if c[2] == 'call' and c[3].startswith('0x')} - set(best):
                if calls(a) & source and any(re.search(r'(?<![dq])word ptr', c[3]) for c in R.code(a)) and any(re.search(rf'\[r\w+ \+ {2 * self.w:#x}\]', c[3]) for c in R.code(a)):
                    best[a] = LPWSTR
        return best

    def letters(self, a):
        """LPSTR or LPWSTR, when all the strings that a piece of code hands over are of one kind; else None."""
        R = self.r.r
        code = R.code(R.thunk(a))
        kinds = {self.spellers.get(R.thunk(int(c[3], 16))) for c in code if c[2] == 'call' and c[3].startswith('0x')} - {None}
        if any(c[2] == 'lea' and re.search(rf'\[r\w+ \+ {2 * self.w + 4:#x}\]$', c[3]) for c in code):       # where a string keeps its characters
            kinds.add(LPWSTR)
        return kinds.pop() if len(kinds) == 1 else None

    def asked(self, k):
        """The library and the function that the runtime is asked for in a method, and how it is called; or None."""
        R, l = self.r.r, self.p.l
        regs, stack = {'rsp': (0,)}, {}                              # numbers, and as tuples places on the stack
        full = lambda r: NAMES[r][0] if r in NAMES else r
        code = R.code(self.p.code_of[k])
        for (at, size, op, args), after in zip(code, code[1:]):
            if op == 'test' and after[2] == 'jne' and len(set(args.split(', '))) == 1:
                regs[full(args.split(', ')[0])] = 0                    # what is not zero went another way
            if op == 'call' and args.startswith('0x') and R.thunk(int(args, 16)) in R.natives[0]:
                base = regs.get('rcx' if l.windows else 'rdi')
                try:
                    lib, n, name, m, form, chars, takes, exact = (int.from_bytes(bytes(stack[base[0] + o + j] for j in range(w)), 'little') for o, w in ((0, 8), (8, 8), (16, 8), (24, 8), (32, 4), (36, 4), (40, 4), (44, 1)))
                    if not (0 < n < 512 and 0 < m < 1024):
                        return None
                    return Native(bytes(l.bytes(lib, 2 * n)).decode('utf-16-le') if l.windows else bytes(l.bytes(lib, n)).decode(), bytes(l.bytes(name, m)).decode(), form, chars, takes, bool(exact))
                except (KeyError, TypeError, UnicodeDecodeError):
                    return None
            parts = args.split(', ')
            to, by = parts[0], parts[-1]
            number = int(by, 0) if re.fullmatch(r'-?(0x[0-9a-f]+|\d+)', by) else None
            place = re.search(r'\[(\w+)(?: ([+-]) (0x[0-9a-f]+|\d+))?\]$', to if to.endswith(']') else by)
            where = None
            if place:
                base = at + size if place[1] == 'rip' else regs.get(full(place[1]))
                off = int(place[3] or '0', 0) * (-1 if place[2] == '-' else 1)
                where = (base[0] + off,) if isinstance(base, tuple) else base + off if place[1] == 'rip' else None
            if op in ('push', 'sub', 'add') and (op == 'push' or to == 'rsp' and number is not None):
                regs['rsp'] = (regs['rsp'][0] + (-8 if op == 'push' else -number if op == 'sub' else number),)
            elif to.endswith(']'):
                v = number if number is not None else regs.get(full(by))
                for j in range({'byte': 1, 'word': 2, 'dword': 4, 'qword': 8, 'xmmword': 16}.get(to.split()[0], 0) if isinstance(where, tuple) and op[:3] == 'mov' else 0):
                    if isinstance(v, int):
                        stack[where[0] + j] = v >> 8 * j & 0xff
                    else:
                        stack.pop(where[0] + j, None)
            elif op == 'call':
                for r in ('rax', 'rcx', 'rdx', 'r8', 'r9', 'r10', 'r11'):
                    regs.pop(r, None)
            elif op not in ('test', 'cmp', 'jmp', 'nop') and op[0] != 'j':
                v = None
                if op == 'lea':
                    v = where
                elif op in ('mov', 'movabs') and not place:
                    v = number if number is not None else regs.get(full(by))
                elif op in ('xor', 'xorps', 'pxor') and to == by:
                    v = 0
                elif op in ('movups', 'movaps', 'movdqa', 'movdqu') and isinstance(where, int):
                    try:
                        v = int.from_bytes(l.bytes(where, 16), 'little')
                    except KeyError:
                        v = None
                regs.pop(full(to), None)
                if v is not None:
                    regs[full(to)] = v
        return None

    def extern(self, k):
        """The declaration of an extern method: (Native, flags of the import, {argument, 0 for the answer: how it is marshalled})."""
        d, m, p = self.m.methods[k], self.m, self.p
        if k not in p.code_of:
            raise Unknown('an extern method without code')
        got = self.asked(k)
        if got is None:
            raise Unknown('a native function without a name')
        if got.form not in CALLS or got.chars not in CHARS:
            raise Unknown('a native function called in an unknown way')
        specs, total = {}, 0
        for j in range(d.parameterCount):
            t = p.type(m.params[d.parameterStart + j].type)
            spec = self.argument(k, t) if t.attrs & 0x2000 else None
            if spec:
                specs[j + 1] = spec
            if not t.byref and t.kind == 'def' and self.s.struct(t) and t.name != HANDLE:
                self.checked(t.index)
            total += (self.native(t, spec, got.chars == 1)[0] + 3) // 4 * 4
        if total != got.size:
            raise Unknown('a native function whose arguments have another size')
        flags = CALLS[got.form] | CHARS[got.chars] | (1 if got.exact else 0)
        code = self.r.r.code(p.code_of[k])
        if self.keeper is not None and any(c[2] in ('call', 'jmp') and c[3].startswith('0x') and self.r.r.thunk(int(c[3], 16)) == self.keeper for c in code):
            flags |= ERRORS
        back = p.type(d.returns)
        if back.kind == 'prim' and back.name == 'bool':
            n = self.result(code)
            if n not in (1, 2, 4):
                raise Unknown('a native function whose answer has no clear size')
            if n < 4:
                specs[0] = bytes([I1 if n == 1 else VARIANT])
        elif not (back.kind in ('prim', 'ptr') and back.name not in ('string', 'object') or back.name in ('System.IntPtr', 'System.UIntPtr') or self.s.simple(back) or self.s.struct(back)):
            raise Unknown('a native function that returns an object')
        return got, flags, specs

    def argument(self, k, t):
        if not t.byref and t.kind == 'prim' and t.name == 'bool':
            return bytes([I1])
        if t.kind == 'array' and not t.byref and self.s.simple(t.of):
            return bytes([LPARRAY, 0x50])
        if t.kind == 'prim' and t.name == 'string' and not t.byref:
            other = any(q.kind == 'prim' and q.name == 'string' and not q.attrs & 0x2000 for q in self.p.takes(k))
            how = None if other else self.letters(self.p.code_of[k])
            return bytes([how]) if how else self.unclear('a string of unknown native form')
        if self.s.struct(t) and not t.byref:
            return bytes([STRUCT])
        if self.delegate(t):
            return bytes([FUNCTION])
        return self.unclear('an argument of unknown native form')

    @functools.lru_cache(None)
    def checked(self, i):
        """Raises when the size a struct should have over there is not the one the game was built with."""
        if self.p.size(i)[1] > 0 and self.shape(i)[0] != self.p.size(i)[1] and self.m.types[i].bits >> 11 & 1:
            raise Unknown('a native struct of another size')


NAMES = {}
for _r in ('a', 'b', 'c', 'd'):
    NAMES[f'r{_r}x'] = NAMES[f'e{_r}x'] = (f'r{_r}x', f'e{_r}x', f'{_r}x', f'{_r}l')
for _r in ('si', 'di', 'bp'):
    NAMES['r' + _r] = NAMES['e' + _r] = ('r' + _r, 'e' + _r, _r, _r + 'l')
for _r in range(8, 16):
    NAMES[f'r{_r}'] = NAMES[f'r{_r}d'] = (f'r{_r}', f'r{_r}d', f'r{_r}w', f'r{_r}b')
NAMES |= {n: row for row in list(NAMES.values()) for n in row}
LOW = {row[3] for row in NAMES.values()}
