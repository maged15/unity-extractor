"""What Unity does not save, hidden from the layout generator in an assembly's bytes (nothing on disk is changed).

Unity saves T[] and List<T>, never float[,]; the generator lays such a field out as one float and misreads all that follows.
It does know that arrays of arrays are not saved, so each float[,] in a field's (or generic base class's) signature is
rewritten, in the same number of bytes, as float[][]...[]. Nor does Unity save IntPtr and UIntPtr, which the
generator takes for numbers of their own, and nothing of a field whose generic type is given a float[,]
(as a 2022.3 build writes it): such fields are marked [NonSerialized]. So are fields that are never saved whatever
their types, because the generator looks those types up first and fails when a build lacks their assembly.

The generator takes [Serializable] as the sign that a class or struct is saved. A 2022.3 build also saves RectInt,
SphericalHarmonicsL2 and fixed size buffers, which do not carry it, and saves no class or struct of the game's own whose
namespace is System or below it: those types get the flag set or cleared (layouts.py gives the first ones their form).
"""
import re, struct

ARRAY, SZARRAY = 0x14, 0x1D
POINTER_SIZED = (0x18, 0x19)                                    # IntPtr, UIntPtr
NOT_SERIALIZED = 0x80                                           # a bit of a field's flags
STATIC_OR_READONLY = 0x10 | 0x20 | 0x40                         # static, initonly, literal
SERIALIZABLE = 0x2000                                           # a bit of a type's flags
SAVED_ENGINE_STRUCTS = {('UnityEngine', 'RectInt'), ('UnityEngine.Rendering', 'SphericalHarmonicsL2')}
FIXED_BUFFER = re.compile(r'<.*>e__FixedBuffer')
FRAMEWORK = re.compile(r'(mscorlib|netstandard|System(\..*)?|Mono\..*)\.dll|CommonLanguageRuntimeLibrary', re.I)
# the columns of the metadata tables up to TypeSpec: 2/4 are fixed, 'S' 'G' 'B' heaps, int a table, str a coded index
TABLES = {0: '2SGGG', 1: ('R', 'S', 'S'), 2: ('4', 'S', 'S', 'D', 4, 6), 3: (4,), 4: '2SB', 5: (6,), 6: ('4', '2', '2', 'S', 'B', 8), 7: (8,), 8: '22S', 9: (2, 'D'), 10: ('M', 'S', 'B'),
          11: ('2', 'C', 'B'), 12: ('A', 'T', 'B'), 13: ('F', 'B'), 14: ('2', 'P', 'B'), 15: ('2', '4', 2), 16: ('4', 4), 17: ('B',), 18: (2, 20), 19: (20,),
          20: ('2', 'S', 'D'), 21: (2, 23), 22: (23,), 23: ('2', 'S', 'B'), 24: ('2', 6, 'H'), 25: (2, 'm', 'm'), 26: ('S',), 27: ('B',)}
CODED = {'R': (2, (0, 26, 35, 1)), 'D': (2, (2, 1, 27)), 'M': (3, (2, 1, 26, 6, 27)), 'C': (2, (4, 8, 23)), 'F': (1, (4, 8)),
         'A': (5, (6, 4, 1, 2, 8, 9, 10, 0, 14, 23, 20, 17, 26, 27, 32, 35, 38, 39, 40, 42, 44, 43)), 'T': (3, (None, None, 6, 10, None)),
         'P': (2, (2, 6, 32)), 'H': (1, (20, 23)), 'm': (1, (6, 10))}


def number(data, at):
    """A compressed unsigned number: (value, where the next byte is)."""
    b = data[at]
    if b < 0x80:
        return b, at + 1
    if b < 0xC0:
        return (b & 0x3F) << 8 | data[at + 1], at + 2
    return (b & 0x1F) << 24 | data[at + 1] << 16 | data[at + 2] << 8 | data[at + 3], at + 4


def flatten(sig, at):
    """Rewrite the type that starts at sig[at] in place; where it ends."""
    kind = sig[at]
    at += 1
    if kind in (0x1F, 0x20):                                    # a custom modifier before the type
        return flatten(sig, number(sig, at)[1])
    if kind in (0x0F, 0x10, SZARRAY, 0x45):                     # pointer, by reference, T[], pinned
        return flatten(sig, at)
    if kind in (0x11, 0x12, 0x13, 0x1E):                        # struct, class, type parameters: one number
        return number(sig, at)[1]
    if kind == 0x15:                                            # Name<arguments>
        at = number(sig, at + 1)[1]
        count, at = number(sig, at)
        for _ in range(count):
            at = flatten(sig, at)
        return at
    if kind != ARRAY:
        return at                                               # primitives, object, string; function pointers are never saved
    start = at - 1
    end_of_element = flatten(sig, at)
    element = bytes(sig[at:end_of_element])
    _, end = number(sig, end_of_element)                        # rank
    for _ in range(2):                                          # sizes, lower bounds
        count, end = number(sig, end)
        for _ in range(count):
            end = number(sig, end)[1]
    sig[start:end] = bytes([SZARRAY]) * (end - start - len(element)) + element
    return end


def pointer_sized(sig):
    """True for a field signature of IntPtr or UIntPtr, or of an array or List of them."""
    at = 1
    while at < len(sig) and sig[at] in (0x1F, 0x20):
        at = number(sig, at + 1)[1]
    if at >= len(sig):
        return False
    if sig[at] == SZARRAY:
        at += 1
    elif sig[at] == 0x15:                                       # Name<one argument>
        at = number(sig, at + 2)[1]
        count, at = number(sig, at)
        if count != 1:
            return False
    while at < len(sig) and sig[at] in (0x1F, 0x20):
        at = number(sig, at + 1)[1]
    return at < len(sig) and sig[at] in POINTER_SIZED


def never_saved(sig, flags, names):
    """True for a field that Unity cannot save whatever its types are: static, const or readonly, an array of arrays or
    of several dimensions, or a generic class of the framework other than a List of single values. names: {TypeRef row: (namespace, name)}."""
    at = 1
    while at < len(sig) and sig[at] in (0x1F, 0x20):
        at = number(sig, at + 1)[1]
    if flags & STATIC_OR_READONLY or sig[at] == ARRAY:
        return True

    def framework(at):
        """The framework's name of the generic type at sig[at], or None for another one."""
        token = number(sig, at + 2)[0]
        space, name = names.get(token >> 2, ('', '')) if token & 3 == 1 else ('', '')
        return name if space == 'System' or space.startswith('System.') else None
    if sig[at] == SZARRAY:
        return sig[at + 1] in (ARRAY, SZARRAY) or sig[at + 1] == 0x15 and framework(at + 1) == 'List`1'
    if sig[at] != 0x15 or framework(at) is None:
        return False
    if framework(at) != 'List`1':
        return True
    inside = number(sig, number(sig, at + 2)[1])[1]
    return sig[inside] in (ARRAY, SZARRAY) or sig[inside] == 0x15 and framework(inside) == 'List`1'


def blobs(data, names=None, types=None):
    """Where in the file the signatures of fields and type specifications are: [(start, length, where a field's flags are)].
    `names`, a dict, is filled with the names of the types referred to, and `types`, a list, with the types defined:
    (where the flags are, namespace, name, the module's name)."""
    u2, u4 = lambda o: struct.unpack_from('<H', data, o)[0], lambda o: struct.unpack_from('<I', data, o)[0]
    pe = u4(0x3C)
    optional = pe + 24
    sections = [optional + u2(pe + 20) + 40 * i for i in range(u2(pe + 6))]

    def place(rva):
        for s in sections:
            if u4(s + 12) <= rva < u4(s + 12) + max(u4(s + 8), u4(s + 16)):
                return rva - u4(s + 12) + u4(s + 20)
        raise ValueError('address outside the file')
    cli = place(u4(optional + (208 if u2(optional) == 0x10B else 224)))
    root = place(u4(cli + 8))
    if u4(root) != 0x424A5342:
        raise ValueError('no .NET metadata')
    at = root + 16 + u4(root + 12)
    streams = {}
    count, at = u2(at + 2), at + 4
    for _ in range(count):
        end = data.index(b'\0', at + 8)
        streams[bytes(data[at + 8:end]).decode()] = root + u4(at)
        at += 8 + (end - at - 8 + 4) // 4 * 4
    tables, heap = streams.get('#~', streams.get('#-')), streams.get('#Blob')
    if tables is None or heap is None:
        return []
    sizes, valid = data[tables + 6], struct.unpack_from('<Q', data, tables + 8)[0]
    at, rows = tables + 24, {}
    for t in range(64):
        if valid >> t & 1:
            rows[t], at = u4(at), at + 4
    if sizes & 0x40:
        at += 4
    wide = {'S': sizes & 1, 'G': sizes & 2, 'B': sizes & 4}

    def width(column):
        if column in ('2', '4'):
            return int(column)
        if column in wide:
            return 4 if wide[column] else 2
        if isinstance(column, int):
            return 4 if rows.get(column, 0) > 0xFFFF else 2
        bits, among = CODED[column]
        return 4 if max(rows.get(t, 0) for t in among if t is not None) >= 1 << 16 - bits else 2
    out, strings = [], streams.get('#Strings')

    def text(row, column, widths):
        at = row + sum(widths[:column])
        start = strings + int.from_bytes(data[at:at + widths[column]], 'little')
        return bytes(data[start:data.index(b'\0', start)]).decode('utf-8', 'replace')
    module = ''
    for t in sorted(rows):
        if t > 27:
            break
        widths = [width(c) for c in TABLES[t]]
        if t == 0 and strings is not None:
            module = text(at, 1, widths)
        if t == 2 and types is not None and strings is not None:
            for i in range(rows[t]):
                row = at + i * sum(widths)
                types.append((row, text(row, 2, widths), text(row, 1, widths), module))
        if t == 1 and names is not None and strings is not None:
            for i in range(rows[t]):
                row = at + i * sum(widths)
                names[i + 1] = text(row, 2, widths), text(row, 1, widths)
        if t in (4, 27):
            offset, size = sum(widths[:-1]), widths[-1]
            for i in range(rows[t]):
                row = at + i * sum(widths)
                length, start = number(data, heap + int.from_bytes(data[row + offset:row + offset + size], 'little'))
                out.append((start, length, row if t == 4 else None))
        at += rows[t] * sum(widths)
    return out


def saved_only(dll):
    """The assembly's bytes with what Unity does not save made into what the generator leaves out, and the reverse."""
    out = bytearray(dll)
    names, types = {}, []
    for start, length, flags in blobs(dll, names, types):
        sig = bytearray(dll[start:start + length])
        flatten(sig, 0 if flags is None else 1)
        out[start:start + length] = sig
        if flags is None:
            continue
        at = 1
        while sig[at] in (0x1F, 0x20):
            at = number(sig, at + 1)[1]
        at += sig[at] == SZARRAY
        generic_of_one = sig[at] == 0x15 and sig != dll[start:start + length]    # Name<float[,]>, [] of it too: nothing is saved
        if generic_of_one or pointer_sized(sig) or never_saved(dll[start:start + length], dll[flags], names):
            out[flags] |= NOT_SERIALIZED
    for row, space, name, module in types:
        value = struct.unpack_from('<I', dll, row)[0]
        if (space, name) in SAVED_ENGINE_STRUCTS or FIXED_BUFFER.match(name):
            struct.pack_into('<I', out, row, value | SERIALIZABLE)
        elif (space == 'System' or space.startswith('System.')) and not FRAMEWORK.fullmatch(module):
            struct.pack_into('<I', out, row, value & ~SERIALIZABLE)
    return bytes(out)
