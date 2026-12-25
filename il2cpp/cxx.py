"""The C++ library's part in exceptions, where a game has that library built in and no names are left.

Each of these functions either hands an exception to the unwinder, which is another library and has names, or checks an
exception's class against the mark of GNU's C++. Both together tell which is which; what does not fit exactly gets no name."""
import collections, re, struct

MARK = 0x474e5543432b2b00                                                 # 'GNUCC++' and a zero
NEEDS = {'_Unwind_RaiseException', '_Unwind_Resume_or_Rethrow', '_Unwind_DeleteException'}


def find(l, dis, name):
    """{address: name}. `dis(bytes, address)` reads instructions, `name(address)` names a function of another library."""
    if not l.frames or not NEEDS <= set(l.imports.values()) or '__cxa_begin_catch' in l.imports.values():
        return {}
    code = [(a, bytes(l.bytes(a, n))) for a, n, _, runs in l.segments if runs]
    checks, makes = (set(marked(l, code, v)) for v in (-MARK & (1 << 64) - 1, MARK))

    def calls(a, high):
        """[(target, name of it)] of a function, in order."""
        return [(to := int(c[3], 16), name(to)) for c in dis(l.bytes(a, high - a), a) if c[2] in ('call', 'jmp') and c[3].startswith('0x') and not a <= int(c[3], 16) < high]

    out, ends, throws = {}, [], []
    for a, high in checks:
        rows = calls(a, high)
        names = [n for _, n in rows]
        if '_Unwind_Resume_or_Rethrow' in names:
            after = rows[names.index('_Unwind_Resume_or_Rethrow') + 1:]
            if after and after[0][0] in dict(checks):
                out[a], out[after[0][0]] = '__cxa_rethrow', '__cxa_begin_catch'
        elif '_Unwind_DeleteException' in names:
            ends.append(a)
    if len(out) != 2 or len(ends) != 1:
        return {}
    out[ends[0]] = '__cxa_end_catch'
    made = dict(makes)
    for a, high in {f for m in makes for f in [m, *callers(l, code, m[0], 4)]}:
        rows = calls(a, high)
        names = [n for _, n in rows]
        if '_Unwind_RaiseException' in names and (a in made or any(to in made for to, _ in rows[:names.index('_Unwind_RaiseException')])):
            throws.append(a)
    if len(throws) == 1:
        out[throws[0]] = '__cxa_throw'
        room = collections.Counter()
        for a, high in callers(l, code, throws[0], 200):                  # room for a pointer to the exception, made just before it is thrown
            last = size = None
            for c in dis(l.bytes(a, high - a), a):
                if c[2] == 'call':
                    if c[3] == hex(throws[0]):
                        room[last] += 1
                    last = int(c[3], 16) if size and c[3].startswith('0x') else None
                size = c[2] == 'mov' and c[3] == 'edi, 8' or size and c[2] != 'call'
        if room and (best := room.most_common(1)[0])[0] and best[1] > .9 * sum(room.values()) and best[0] not in out:
            out[best[0]] = '__cxa_allocate_exception'
    return out


def marked(l, code, value):
    """The functions, as (start, end), that have a number in their code."""
    for a, data in code:
        for m in re.finditer(re.escape(struct.pack('<Q', value)), data):
            if row := l.frames.around(a + m.start()):
                yield row[0], row[1]


def callers(l, code, to, most):
    """Up to `most` functions that call one."""
    out = {}
    for a, data in code:
        k = data.find(b'\xe8')
        while 0 <= k <= len(data) - 5:
            if a + k + 5 + struct.unpack_from('<i', data, k + 1)[0] == to and (row := l.frames.around(a + k)):
                out[row[0]] = row[1]
                if len(out) == most:
                    return list(out.items())
            k = data.find(b'\xe8', k + 1)
    return list(out.items())
