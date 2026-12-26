"""Use a library's original release instead of its shipped DLL, where the release is the version in the game.

A release (.unitypackage, .zip or folder) is read, every assembly definition in it that names one of the game's third-party
assemblies is compiled against the game's assemblies, and the result is compared with the shipped assembly: types, fields,
signatures, constants and, where the shipped method has a body, what that body does. Only what passes is replaced, and what
could not be decided is named in the report: a match is evidence, not proof.
"""
import collections, json, os, re, shutil, subprocess, tarfile, zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

import project_files as pf
from package_table import SPACE, TYPE
from package_versions import order
from scripts import find_editor, full_references, hubs, language

# what compilers add by themselves: never part of the comparison, their methods belong to whoever uses them
MADE = re.compile(r'(^|[./+])\'?<|^<|__JobReflectionRegistrationOutput|^UnitySourceGenerated|\$BurstDirectCall|^Microsoft\.CodeAnalysis\.|'
                  r'^System\.Runtime\.CompilerServices\.\w+Attribute$')
UNREAD = 'Not recovered from Il2Cpp'
IMPLICIT = {'ToString', 'Equals', 'GetHashCode', 'Dispose'}       # virtual methods of the framework, which code calls without naming them
INLINABLE = 32        # instructions up to which a compiler to machine code is taken to put a method into any caller
CONDITIONAL = {'System.Diagnostics.ConditionalAttribute'}
TOKEN = re.compile(r"'(?:\\.|[^'])*'|[^\s']+")


def plain(text):
    """A name or signature without generic arguments, assembly prefixes and type kinds."""
    out, depth = [], 0
    for m in re.finditer(r"'(?:\\.|[^'])*'|.", text):
        c = m[0]
        if c == '<':
            depth += 1
        elif c == '>':
            depth -= 1
        elif not depth:
            out.append(c.strip("'") if c[0] == "'" else c)
    t = ''.join(out)
    t = re.sub(r'\[[\w.\- ]+\](?=[\w\'<])', '', t)                     # [mscorlib]System.Object
    return re.sub(r'\b(class|valuetype) |\bmod(?:req|opt)\([^)]*\) ?', '', t).strip()


class Method:
    __slots__ = ('name', 'sig', 'flags', 'atoms', 'calls', 'unread', 'body', 'returns', 'size', 'attributes', 'number', 'sinks')

    def __init__(self, name, sig, flags):
        self.name, self.sig, self.flags, self.atoms, self.calls, self.unread, self.body, self.returns, self.size = name, sig, flags, set(), set(), False, False, False, 0
        self.attributes = set()
        self.number, self.sinks = None, set()                  # the number just loaded; (where a number went to, the number)


class Type:
    def __init__(self, name, kind):
        self.name, self.kind, self.base, self.faces = name, kind, '', ()
        self.fields, self.methods = [], []                              # fields: (name, type, static, constant)


def parse(il):
    """{full name: Type} of a disassembly by ilspycmd -il."""
    types, stack, lines, i = {}, [], il.split('\n'), 0

    def header():
        nonlocal i
        rows = []
        while i < len(lines) and lines[i].strip() != '{':
            rows.append(lines[i].strip())
            i += 1
        i += 1
        return rows

    while i < len(lines):
        s = lines[i].strip()
        if s.startswith('.class ') and not s.startswith('.class extern'):
            rows = header()
            text = ' '.join(rows)
            head = re.split(r' (?:extends|implements) ', text)[0]
            name = plain(TOKEN.findall(_no_generics(head))[-1])
            if stack:
                name = f'{stack[-1].name}/{name}'
            t = Type(name, 'interface' if ' interface ' in head else 'class')
            m = re.search(r' extends (.+?)(?: implements |$)', text)
            t.base = plain(m[1]) if m else ''
            m = re.search(r' implements (.+)$', text)
            t.faces = tuple(plain(x) for x in _no_generics(m[1]).split(',')) if m else ()
            t.kind = {'System.Enum': 'enum', 'System.ValueType': 'struct', 'System.MulticastDelegate': 'delegate'}.get(t.base, t.kind)
            types[name] = t
            stack.append(t)
        elif s.startswith('} // end of class'):
            stack.pop()
            i += 1
        elif s.startswith('.field ') and stack:
            stack[-1].fields.append(_field(s))
            i += 1
        elif s.startswith('.method ') and stack:
            rows = header()
            method = _method(rows)
            stack[-1].methods.append(method)
            while i < len(lines) and not lines[i].strip().startswith('} // end of method'):
                _instruction(method, lines[i].strip())
                i += 1
            i += 1
        else:
            i += 1
    return types


def _no_generics(text):
    """The text without <...> groups; quoted names stay."""
    out, depth = [], 0
    for m in re.finditer(r"'(?:\\.|[^'])*'|.", text):
        c = m[0]
        depth += c == '<'
        if not depth:
            out.append(c)
        depth -= c == '>'
    return ''.join(out)


def _field(s):
    s, _, value = s.partition(' = ')
    s = re.sub(r'\bmarshal\(.*\) ', '', re.split(r' at \w+$', s)[0])
    words = TOKEN.findall(_no_generics(s))
    name = words[-1].strip("'")
    body = s[len('.field '):s.rfind(words[-1])].strip()
    body = re.sub(r'^\[\d+\] ', '', body)
    flags = []
    while body.split(' ', 1)[0] in ('public', 'private', 'family', 'assembly', 'famandassem', 'famorassem', 'privatescope', 'static', 'literal', 'initonly', 'notserialized', 'specialname', 'rtspecialname'):
        word, _, body = body.partition(' ')
        flags.append(word)
    return name, _typed(body), 'static' in flags, value.strip() or None, 'notserialized' in flags, body.startswith(('valuetype ', '!'))


def _typed(text):
    """A type as written, without assembly prefixes: generic arguments stay."""
    t = re.sub(r'\[[\w.\- ]+\](?=[\w\'<])', '', text)
    return re.sub(r'\b(class|valuetype) |\bmod(?:req|opt)\([^)]*\) ?', '', t).replace("'", '').strip()


def _method(rows):
    open_at = next(n for n, r in enumerate(rows) if r.endswith('(') or re.search(r'\(.*\) (cil|native|runtime)\b', r) and not r.startswith('.method'))
    head = ' '.join(rows[:open_at + 1])
    head = re.sub(r'pinvokeimpl\((?:"(?:\\.|[^"])*"|[^)"])*\)|marshal\((?:"[^"]*"|[^)"])*\)|mod(?:req|opt)\([^)]*\)', '', head)
    head, _, inline = _no_generics(head).rpartition('(')
    words = TOKEN.findall(head)
    name = words[-1].strip("'")
    if rows[open_at].endswith('('):
        params = []
        for r in rows[open_at + 1:]:
            if r.startswith(')'):
                break
            params.append(r.rstrip(','))
    else:
        params = []
    sig = tuple(_typed(re.sub(r'^(\[(?:in|out|opt)\] ?)+| ?marshal\(.*\)', '', p).rsplit(' ', 1)[0]) for p in params)
    returns = re.sub(r'^\.method( (public|private|family|assembly|famandassem|famorassem|privatescope|static|hidebysig|specialname|rtspecialname|virtual|final|newslot|abstract|strict|instance|unmanagedexp|reqsecobj))*', '', head.rsplit(words[-1], 1)[0]).strip()
    generic = re.search(re.escape(words[-1]) + r'<(.*?)>\s*\(', ' '.join(rows))
    flags = frozenset(w for w in ('static', 'virtual', 'abstract') if w in words)
    return Method(name, (sig, _typed(returns.removeprefix('instance ')), generic[1].count(',') + 1 if generic else 0), flags)


def _instruction(method, s):
    m = re.match(r'IL_[0-9a-f]+: (\S+)\s*(.*)$', s)
    if not m:
        if s.startswith('.custom '):
            method.attributes.add(plain(s.split('::')[0]).rsplit(' ', 1)[-1])
        return
    method.body = True
    method.size += 1
    number, method.number = method.number, None
    method.returns |= m[1] == 'ret'
    op, arg = m[1], m[2]
    if op == 'ldstr':
        if UNREAD in arg:
            method.unread = True
        method.atoms.add(('string', arg))
    elif op in ('ldfld', 'ldsfld', 'ldflda', 'ldsflda', 'stfld', 'stsfld'):
        t, _, name = plain(arg.rsplit(' ', 1)[-1] if '::' not in arg else arg).rpartition('::')
        method.atoms.add(('field', f'{t.rsplit(" ", 1)[-1]}::{name}'))
        if op.startswith('st'):
            if number is not None:
                method.sinks.add((f'{t.rsplit(" ", 1)[-1]}::{name}', number))
            method.atoms.add(('stored', f'{t.rsplit(" ", 1)[-1]}::{name}'))
    elif op in ('call', 'callvirt', 'newobj', 'ldftn', 'ldvirtftn'):
        t = plain(arg)
        at = t.find('::')
        if at >= 0:
            owner = t[:at].rsplit(' ', 1)[-1]
            name, _, rest = t[at + 2:].partition('(')
            count = 0 if rest.startswith(')') else re.sub(r'\[[^\]]*\]', '', rest).count(',') + 1               # int32[0..., 0...] is one
            method.calls.add((owner, name, count))
            if number is not None and count and not op.startswith('ld'):
                method.sinks.add((f'{owner}::{name}', number))
    elif op.startswith('ldc.'):
        v = op.split('.', 2)[2] if op.count('.') == 2 and op != 'ldc.i4.s' else arg
        v = '-1' if v in ('m1', 'M1') else v
        method.atoms.add(('number', v))
        method.number = v


# ---- comparison --------------------------------------------------------------------------------

def real(types):
    return {k: v for k, v in types.items() if not MADE.search(k) and k != '<Module>'}


class Bodies:
    """What the methods of some assemblies do, with the lambdas and state machines of a method counted as part of it."""

    def __init__(self, assemblies, outside=None):
        """outside: finds the types of the engine and framework by name, for what a compiler put into the libraries from there."""
        self.types, self.named, self.mine, self.outside, self.asked = {}, collections.defaultdict(list), {}, outside, set()
        self.subs = collections.defaultdict(list)
        for types in assemblies:
            for t in types.values():
                self.add(t)
                for above in (t.base, *t.faces):
                    self.subs[above].append(t.name)
        self.library = frozenset(self.types)
        self.uses = collections.Counter(c for t in self.types.values() for m in t.methods for c in m.calls)

    def add(self, t):
        self.types[t.name] = t
        for m in t.methods:
            self.named[(t.name, m.name, len(m.sig[0]))].append(m)

    def look(self, name):
        if self.outside and name not in self.types and name not in self.asked:
            self.asked.add(name)
            for t in self.outside(name):
                if t.name not in self.types:
                    self.add(t)

    def own(self, type_name, method, types=None):
        """(strings, numbers and fields of the method itself, [calls]); `types`: where to find its lambdas."""
        types = types or self.types
        key = id(method)
        if key not in self.mine:
            atoms, calls, todo, done = set(), set(), [method], set()
            while todo:
                m = todo.pop()
                if id(m) in done:
                    continue
                done.add(id(m))
                for a in m.atoms:
                    if a[0] not in ('field', 'stored') or not (MADE.search(a[1].split('::')[0]) or '::<>' in a[1]):
                        atoms.add(a)
                for owner, name, n in m.calls:
                    if MADE.search(owner) or name.startswith('<'):
                        t = types.get(owner)
                        todo += [x for x in t.methods if name in ('.ctor', x.name)] if t else []
                    else:
                        calls.add((owner, name, n))
            self.mine[key] = atoms, calls
        return self.mine[key]

    def targets(self, call):
        """The methods a call can end up in: itself, one it inherits, or an override."""
        owner, name, n = call
        t = owner
        self.look(t)
        while t in self.types and (t, name, n) not in self.named:
            t = self.types[t].base
            self.look(t)
        out, todo = list((t, m) for m in self.named.get((t, name, n), ())), list(self.subs.get(owner, ())) if owner in self.library else []
        while todo:
            s = todo.pop()
            out += [(s, m) for m in self.named.get((s, name, n), ()) if 'virtual' in m.flags or self.types.get(owner) and self.types[owner].kind == 'interface']
            todo += self.subs.get(s, ())
        return out

    def of_struct(self, field):
        """A struct is also copied field by field in machine code, which cannot be told from using the field."""
        t = self.types.get(field.partition('::')[0])
        return bool(t) and (t.kind == 'struct' or field.endswith('::value__'))

    def same_as_inline(self, found, atoms):
        """Methods with the same machine code are merged, so a call may name a small one that stands for code in place."""
        return any(a and not c and a <= atoms for a, c in (self.own(t, m) for t, m in found))

    def never(self, call):
        """True when a call can only answer false, or never returns: the compiler then drops what depends on it."""
        found = self.targets(call) if call[0] in self.library else []
        return bool(found) and all(m.body and not m.returns or m.sig[1] == 'bool' and m.atoms == {('number', '0')} and not m.calls for _, m in found)

    def built_in_place(self, field):
        """True for a field that holds a struct: machine code fills it member by member, so no write to it itself may show."""
        owner, _, name = field.partition('::')
        t = self.types.get(owner)
        return bool(t) and any(f[0] == name and f[5] for f in t.fields)

    def reach(self, calls):
        """Everything that could have been put in place of these calls by a compiler that inlines: (atoms, calls)."""
        atoms, more, todo = set(), set(), list(calls)
        while todo:
            call = todo.pop()
            if call in more:
                continue
            more.add(call)
            for t, m in self.targets(call) if call[0] in self.library else ():
                a, c = self.own(t, m)
                atoms |= a
                todo += c
        return atoms, more

    def near(self, calls):
        """The calls that are likely to show in place of these: what small methods, and those called only once, do, at any depth."""
        out, todo = set(), list(calls)
        while todo:
            call = todo.pop()
            if call in out:
                continue
            out.add(call)
            for t, m in self.targets(call):
                if m.size <= INLINABLE or t in self.library and self.uses[(t, m.name, len(m.sig[0]))] == 1:
                    todo += self.own(t, m)[1]
        return out

    def vanishes(self, call, have):
        """None when inlining explains that a call is not in the machine code: everything it calls in turn is among `have`.
        Otherwise why not: 'outside' for a function of the engine or a plugin, which cannot be put in place, else why it is open."""
        todo, seen = [call], set()
        while todo:                                                 # each call once, however many ways lead to it
            call = todo.pop()
            if call in seen:
                continue
            seen.add(call)
            found = self.targets(call)
            if not found:
                return 'not found'
            for t, m in found:
                if 'virtual' in m.flags or 'abstract' in m.flags:
                    return 'virtual'
                if not m.body:
                    return 'part of the runtime' if t.startswith('System.') else 'outside'
                if m.unread:
                    return 'body not recovered'
                todo += sorted((x for x in self.own(t, m)[1] if (x[1], x[2]) not in have), reverse=True)
        return None


def literal(atom):
    return atom[1]


def differences(game, built, bodies, exact, woven=None):
    """(what speaks against this being the version in the game, what could not be decided, counts).

    exact: the shipped code is the compiler's own output (Mono), so a body must do the same things. Otherwise it comes from
    machine code, where the compiler has put methods into their callers and worked out constants: then only strings, and
    fields and methods of the libraries themselves, are decidable, each looked for through the calls in between."""
    wrong, open_, count = [], collections.defaultdict(list), collections.Counter()
    all_game, all_built, game, built = game, built, real(game), real(built)
    library = bodies.library
    for name, t in sorted(game.items()):
        o = built.get(name)
        if o is None:
            if woven and woven.type(name):
                count['woven types'] += 1
            else:
                wrong.append(f'type {name} is not in the release')
            continue
        if (t.kind, t.base) != (o.kind, o.base):
            wrong.append(f'type {name} is a {t.kind} of {t.base or "nothing"}, in the release a {o.kind} of {o.base or "nothing"}')
        fields = {f[0]: (i, f) for i, f in enumerate(o.fields)}
        last = -1
        for f in t.fields:
            if f[0] not in fields:
                if woven and woven.member(f[0]):
                    count['woven fields'] += 1
                else:
                    wrong.append(f'field {name}::{f[0]} is not in the release')
                continue
            i, g = fields[f[0]]
            if f[1:4] != g[1:4]:
                wrong.append(f'field {name}::{f[0]} is {f[1]}{" = " + f[3] if f[3] else ""}, in the release {g[1]}{" = " + g[3] if g[3] else ""}')
            if not f[2] and not f[4] and not g[4]:
                if i < last:
                    wrong.append(f'field {name}::{f[0]} comes in another order than in the release')
                last = max(last, i)
        methods = {(m.name, m.sig): m for m in o.methods}
        have = {(m.name, m.sig) for m in t.methods}
        count['missing methods'] += sum(1 for k in methods.keys() - have if not k[0].startswith('<'))
        count['missing fields'] += len(fields.keys() - {f[0] for f in t.fields})
        moved = woven.moved(t) if woven else {}
        for m in t.methods:
            if m.name.startswith('<'):
                continue
            key = (m.name, m.sig)
            x = methods.get(key)
            if x is None:
                if woven and woven.member(m.name):
                    count['woven methods'] += 1
                elif m.name in ('.cctor', '.ctor') and not m.sig[0] and m.body and not m.atoms and all(c[1] == '.ctor' for c in m.calls):
                    pass                                            # a constructor that does nothing: compilers differ in writing one
                else:
                    wrong.append(f'method {name}::{m.name}({", ".join(m.sig[0])}) is not in the release')
                continue
            if m.flags != x.flags:
                wrong.append(f'method {name}::{m.name} is {" ".join(sorted(m.flags)) or "plain"}, in the release {" ".join(sorted(x.flags)) or "plain"}')
            if key in moved:                                        # the weaver moved the body and left a stub behind
                m = moved[key]
            if not m.body or not x.body:
                continue
            ga, gc = bodies.own(name, m, all_game)
            oa, oc = bodies.own(name, x, all_built)
            if m.unread or any(a[0] == 'string' and UNREAD in a[1] for a in ga):
                count['bodies not recovered'] += 1
                continue
            count['bodies compared'] += 1
            if woven:
                ga = ga | woven.accesses(gc)
            at = f'{name}::{m.name}'
            if exact:
                diff = ([f'{at}: only the game has {a[0]} {a[1]}' for a in sorted(ga - oa)] + [f'{at}: only the release has {a[0]} {a[1]}' for a in sorted(oa - ga)] +
                        [f'{at}: only the game calls {c[0]}::{c[1]}' for c in sorted(gc - oc)] + [f'{at}: only the release calls {c[0]}::{c[1]}' for c in sorted(oc - gc)])
                wrong += diff
                continue
            o_in, o_calls = bodies.reach(oc)
            g_in, g_calls = bodies.reach(gc)
            o_all, g_all = oa | o_in, ga | g_in
            if woven:
                o_more, o_names = woven.inlined(o_calls | oc, o_all)
                o_all, o_calls = o_all | o_more, o_calls | o_names
            ours = lambda f: f.split('::')[0] in library
            dead = any(bodies.never(c) for c in oc)                 # a test that is always false takes code with it
            for kind, value in sorted(ga - o_all):
                if woven and woven.explains(kind, value):
                    count['woven uses'] += 1
                elif kind == 'string' or kind == 'field' and ours(value) and not bodies.of_struct(value):
                    wrong.append(f'{at}: only the game has {kind} {value}')
                elif kind == 'number' or kind == 'field' and ours(value):
                    open_[kind + 's'].append(f'{at}: {value} only in the game')
            for kind, value in sorted(oa - g_all):
                by_reference = kind == 'stored' and woven and value in woven.setters and ('field', value) in g_all
                if kind == 'string' and not dead or kind == 'stored' and ours(value) and not (dead or by_reference or bodies.of_struct(value) or bodies.built_in_place(value)):
                    wrong.append(f'{at}: only the release has {"string" if kind == "string" else "a write to field"} {value}')
                elif kind == 'string' or kind == 'field' and ours(value):              # a read whose value nothing needs is not compiled
                    open_[kind + 's'].append(f'{at}: {value} only in the release')
                elif kind == 'number':
                    open_['numbers'].append(f'{at}: {value} only in the release')
            swapped(at, m, x, oc, bodies, wrong)
            outside_calls(at, gc, oc, oa, dead, bodies, woven, wrong, open_)
            there = {id(y) for c in oc | o_calls if c[0] in library for _, y in bodies.targets(c)}
            for c in sorted(c for c in gc - oc - o_calls if c[0] in library):
                found = bodies.targets(c)
                if woven and woven.explains('call', f'{c[0]}::{c[1]}'):
                    count['woven uses'] += 1
                elif found and bodies.same_as_inline(found, o_all):
                    open_['calls'].append(f'{at}: {c[0]}::{c[1]}, which does no more than the release does itself')
                elif found and not there & {id(y) for _, y in found} and c[1] not in IMPLICIT:
                    wrong.append(f'{at}: only the game calls {c[0]}::{c[1]}')
                elif c[1] not in {y[1] for y in o_calls | oc}:
                    open_['calls'].append(f'{at}: {c[0]}::{c[1]} only in the game')
    return wrong, dict(open_), count


def swapped(at, m, x, oc, bodies, wrong):
    """A number handed straight to one method or field on both sides is not the work of constant folding: refused when the two
    sides hand it different ones, and nothing the release calls there hands on the game's."""
    game, release = collections.defaultdict(set), collections.defaultdict(set)
    for out, sinks in ((game, m.sinks), (release, x.sinks)):
        for to, value in sinks:
            out[to].add(value)
    for to in sorted(game.keys() & release.keys()):
        if not game[to] & release[to]:
            inner = {value for c in bodies.near(oc) for _, y in bodies.targets(c) for t, value in y.sinks if t == to}
            if not game[to] & inner:
                wrong.append(f'{at}: {to} is given {", ".join(sorted(game[to]))} in the game, {", ".join(sorted(release[to]))} in the release')


def outside_calls(at, gc, oc, oa, dead, bodies, woven, wrong, open_):
    """Calls into the engine and framework that only one side makes: refused unless inlining explains them, else named."""
    have_release = bodies.near(oc)
    if woven:
        have_release |= bodies.near(woven.inlined(have_release, oa)[1])
    have_game = bodies.near(gc)
    for side, calls, mine, other in (('game', gc, have_release, have_game), ('release', oc, have_game, have_release)):
        names = {(c[1], c[2]) for c in mine}                          # by name: machine code goes straight to the override
        for c in sorted(calls):
            if c[0] in bodies.library or (c[1], c[2]) in names or c[1] in IMPLICIT:
                continue
            if side == 'game' and (woven and woven.explains('call', f'{c[0]}::{c[1]}') or bodies.same_as_inline(bodies.targets(c), oa)):
                continue
            why = 'a test that is always false' if side == 'release' and dead else bodies.vanishes(c, names)
            if why == 'outside':
                wrong.append(f'{at}: only the {side} calls {c[0]}::{c[1]}')
            elif why:
                open_['calls'].append(f'{at}: {c[0]}::{c[1]} only in the {side} ({why})')


def shape(m):
    return 'static' in m.flags, len(m.sig[0]), m.sig[0][:1], m.sig[1] == 'void'


def stripped(game, built, bodies, woven, registered):
    """(members of the release that must be in a build of it and are not, the others the game lacks).

    A build may drop what nothing uses. It cannot drop what the release's own code in the game uses, nor what the code generator
    refers to: where it has taken every method of one form that a class of the game has, it would have taken the others too."""
    needed, rest = {}, []
    game, all_built, built = real(game), built, real(built)
    for name, t in game.items():
        o = built.get(name)
        if o is None:
            continue
        have = {(m.name, len(m.sig[0])) for m in t.methods}
        fields = {f[0] for f in t.fields}
        forms = collections.defaultdict(list)
        for m in t.methods:
            if not m.sig[2]:                                        # a generator does not take generic methods
                forms[shape(m)].append((name, m.name, len(m.sig[0])) in registered)
        everywhere = {f for f, taken in forms.items() if f[0] and f[1] and len(taken) >= 3 and all(taken)}
        gone = {(m.name, len(m.sig[0])) for m in o.methods if not m.name.startswith('<')} - have
        for m in o.methods:
            if (m.name, len(m.sig[0])) not in gone:
                continue
            if woven and not m.sig[2] and shape(m) in everywhere and not any(a in woven.literals for a in m.attributes):
                needed[f'{name}::{m.name}'] = 'the code generator takes every method of this form'
        for x in o.methods:
            if (x.name, len(x.sig[0])) in gone or x.name.startswith('<'):
                continue
            atoms, calls = bodies.own(name, x, all_built)
            for owner, callee, n in calls:
                there, source = game.get(owner), built.get(owner)
                if there and source and not any((m.name, len(m.sig[0])) == (callee, n) for m in there.methods):
                    if any((m.name, len(m.sig[0])) == (callee, n) and 'virtual' not in m.flags and not m.attributes & CONDITIONAL for m in source.methods):
                        needed[f'{owner}::{callee}'] = f'{name}::{x.name} calls it'
        rest += [f'{name}::{m}' for m, _ in gone] + [f'{name}::{f[0]}' for f in o.fields if f[0] not in fields]
    return needed, sorted(set(rest) - needed.keys())


class Woven:
    """What a release's code generator adds to assemblies after compiling them, told by the names written in its source."""

    def __init__(self, sources):
        self.literals, self.prefixes, self.stubs, self.setters = set(), set(), collections.defaultdict(list), collections.defaultdict(list)
        for text in sources:
            for m in re.finditer(r'\$?"((?:\\.|[^"\\\n])*)"', text):
                head = m[1].split('{')[0]
                if len(head) >= 3:
                    self.literals.add(head)
                    if '{' in m[1]:
                        self.prefixes.add(head)

    def member(self, name):
        name = re.sub(r'^[gs]et_(?=.)', '', name)
        return any(name == x or name.startswith(x) and (len(x) >= 7 or x.startswith('_')) for x in self.literals)

    def type(self, name):
        return re.split(r'[./]', name)[-1] in self.literals

    def moved(self, t):
        """{(name, signature): the method that now holds its body}: named after it with a written prefix."""
        out = {}
        for m in t.methods:
            for p in self.literals:
                if len(p) >= 7 and m.name.startswith(p):
                    rest = m.name[len(p):].split('__')[0]
                    if any(x.name == rest and x.sig == m.sig for x in t.methods):
                        out[(rest, m.sig)] = m
        return out

    def accesses(self, calls):
        """Fields that are reached through added properties: set_<Prefix>x stands for a use of x."""
        out = set()
        for owner, name, _ in calls:
            for p in self.prefixes:
                if p.startswith(('get_', 'set_')) and name.startswith(p) and len(name) > len(p):
                    out.add(('field', f'{owner}::{name[len(p):]}'))
                    if p[0] == 's':
                        out.add(('stored', f'{owner}::{name[len(p):]}'))
        return out

    def learn(self, shipped, bodies):
        """The code added to a game's assembly: it can turn up inside any method that calls or writes what it was added to."""
        for t in shipped.values():
            moved = self.moved(t)
            for m in t.methods:
                if (m.name, m.sig) in moved and m.body:                   # the stub left where a body was
                    self.stubs[(t.name, m.name, len(m.sig[0]))].append(bodies.own(t.name, m, shipped))
                for p in self.prefixes:
                    if p.startswith('set_') and m.name.startswith(p) and m.body:
                        self.setters[f'{t.name}::{m.name[len(p):]}'].append(bodies.own(t.name, m, shipped))

    def inlined(self, calls, atoms):
        """(atoms, calls) of added code that may have been put in place of these calls and writes."""
        found = [x for c in calls for x in self.stubs.get(c, ())]
        found += [x for kind, value in atoms if kind == 'stored' for x in self.setters.get(value, ())]
        out, more = set(), set()
        for a, c in found:
            out |= a
            more |= c
        return out, more

    def explains(self, kind, value):
        if kind == 'string':
            m = re.match(r'"\S+ ([^ :]+)::([^ (]+)\(', value)                  # how added code names a method it was made for
            if m and any(k[:2] == (m[1].split('`')[0] if '`' not in m[1] else m[1], m[2]) for k in self.stubs):
                return True
            return any(len(x) >= 10 and x in value for x in self.literals)
        if kind not in ('field', 'call'):
            return False
        name = value.split('::')[-1]
        prop = re.match(r'<(\w+)>k__BackingField$', name)
        return name in self.literals or self.member(name) or bool(prop) and f'get_{prop[1]}' in self.literals


# ---- engine and framework ----------------------------------------------------------------------

class Outside:
    """The types of the engine and framework assemblies, disassembled when first asked for and parsed one by one."""

    def __init__(self, paths, disassemble):
        self.paths, self.disassemble, self.wanted, self.blocks, self.parsed = paths, disassemble, set(), {}, {}

    def load(self):
        todo = sorted(a for a in self.wanted if a in self.paths)
        with ThreadPoolExecutor(4) as ex:
            for a, text in zip(todo, ex.map(lambda a: self.disassemble(self.paths.pop(a)), todo)):
                for m in re.finditer(r'^\.class (?!extern).*?^\} // end of class[^\n]*', text, re.M | re.S):
                    head = re.split(r'\s(?:extends|implements)\s|\n\{', m[0])[0]
                    self.blocks.setdefault(plain(TOKEN.findall(_no_generics(' '.join(head.split())))[-1]), m[0])

    def __call__(self, name):
        if self.wanted & self.paths.keys():
            self.load()
        top = name.split('/')[0]
        if top in self.blocks:
            self.parsed[top] = parse(self.blocks.pop(top)).values()
        return self.parsed.get(top, ())


# ---- releases ----------------------------------------------------------------------------------

def hidden(path):
    """Files and folders that Unity does not import."""
    return any(p.startswith('.') or p.endswith('~') or p == 'cvs' for p in PurePosixPath(path).parts)


def read(source):
    """{project path: bytes} of a .unitypackage, a .zip or a folder; .meta files are files of their own. What lies in a folder
    whose name begins with a dot is left out: in a cloned repository its whole history is in one."""
    source, files = Path(source), {}
    if source.is_dir():
        for at, folders, names in os.walk(source):
            folders[:] = sorted(x for x in folders if not x.startswith('.'))
            for p in (Path(at, n) for n in sorted(names)):
                if p.is_file() and not p.is_symlink():
                    files[p.relative_to(source).as_posix()] = p.read_bytes()
    elif source.suffix.lower() == '.zip':
        with zipfile.ZipFile(source) as z:
            files = {i.filename: z.read(i) for i in z.infolist() if not i.is_dir()}
    elif source.suffix.lower() == '.unitypackage':
        entries = collections.defaultdict(dict)
        with tarfile.open(source) as t:
            for m in t.getmembers():
                parts = m.name.removeprefix('./').split('/')
                if len(parts) == 2 and m.isfile():
                    entries[parts[0]][parts[1]] = t.extractfile(m).read()
        for e in entries.values():
            if 'pathname' in e:
                path = e['pathname'].split(b'\n')[0].decode()
                for part, name in (('asset', path), ('asset.meta', path + '.meta')):
                    if part in e:
                        files[name] = e[part]
    else:
        raise SystemExit(f'{source.name}: a release is a .unitypackage, a .zip or a folder')
    for p in files:
        if pf.leads_out(p):
            raise SystemExit(f'{source.name}: the path {p} leads out of the project')
    tops = {p.split('/', 1)[0] for p in files}
    if source.suffix.lower() != '.unitypackage' and len(tops) == 1 and 'Assets' not in tops and all('/' in p for p in files):
        inner = {p.split('/', 1)[1]: d for p, d in files.items()}
        if not any(p.endswith('.asmdef') and '/' not in p for p in inner):              # the one folder that archives put around everything
            files = inner
    return {p if p.startswith('Assets/') else f'Assets/{p}': d for p, d in files.items()}


def meta_guid(files, path):
    m = re.search(rb'^guid: ([0-9a-f]{32})', files.get(path + '.meta', b''), re.M)
    return m[1].decode() if m else None


def decode(data):
    return data.decode('utf-8-sig', 'replace')


class Definition:
    """One assembly definition of a release."""

    def __init__(self, release, files, path, data):
        self.release, self.files, self.path, self.data = release, files, path, data
        self.name, self.folder, self.guid = data['name'], path.rsplit('/', 1)[0] + '/', meta_guid(files, path)
        self.sources, self.scripts = [], []                            # .cs it compiles, everything in its folder


def data_of(files, path):
    """What a JSON file holds; {} for one that cannot be read, which is as good as none."""
    try:
        data = json.loads(decode(files[path]))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def definitions(release, files, log=lambda text: None):
    """The assembly definitions of a release, each with its files."""
    out = {}
    for p in files:
        if p.endswith('.asmdef') and not hidden(p):
            data = data_of(files, p)
            if not isinstance(data.get('name'), str):
                log(f'scripts: {release}: {p} cannot be read as an assembly definition and is left out')
                continue
            x = Definition(release, files, p, {**data, 'references': data.get('references') or []})
            out[x.folder] = x
    refs = {}
    for p in files:
        if p.endswith('.asmref') and not hidden(p):
            to = data_of(files, p).get('reference', '')
            owner = next((x for x in out.values() if to in (x.name, f'GUID:{x.guid}')), None)
            refs[p.rsplit('/', 1)[0] + '/'] = owner
    for p in files:
        if hidden(p):
            continue
        folder = max((f for f in [*out, *refs] if p.startswith(f)), key=len, default=None)
        owner = refs[folder] if folder in refs else out.get(folder)
        if owner:
            owner.scripts.append(p)
            if p.endswith('.cs') and '/Editor/' not in p[len(owner.folder) - 1:]:
                owner.sources.append(p)
            elif p.endswith('.cs') and owner.data.get('includePlatforms') == ['Editor']:
                owner.sources.append(p)
    return list(out.values())


# ---- what Unity would compile it with ----------------------------------------------------------

def defines(version, il2cpp, netstandard=False):
    """The symbols Unity defines for a player build of this version on 64-bit Windows."""
    major, minor, patch = (int(x) for x in re.findall(r'\d+', version)[:3])
    out = [f'UNITY_{major}', f'UNITY_{major}_{minor}', f'UNITY_{major}_{minor}_{patch}', 'UNITY_STANDALONE', 'UNITY_STANDALONE_WIN', 'UNITY_64', 'CSHARP_7_3_OR_NEWER',
           'ENABLE_IL2CPP' if il2cpp else 'ENABLE_MONO', 'ENABLE_LEGACY_INPUT_MANAGER']
    out += ['NET_STANDARD_2_0', 'NET_STANDARD'] if netstandard else ['NET_4_6']
    out += ['NET_STANDARD_2_1', 'NETSTANDARD', 'NETSTANDARD2_1'] if netstandard and (major, minor) >= (2021, 2) else []
    releases = [(5, n) for n in range(3, 7)] + [(y, n) for y in range(2017, 2024) for n in range(1, 5 if y < 2020 else 4)] + [(6000, n) for n in range(minor + 1 if major == 6000 else 1)]
    return out + [f'UNITY_{a}_{b}_OR_NEWER' for a, b in releases if (a, b) <= (major, minor)]


def in_range(version, expression):
    """A version expression of an assembly definition: "1.2" means at least, [1.0,2.0) a range."""
    e = expression.strip()
    if not e:
        return True
    key = lambda v: order(v.strip())[0]
    if e[0] not in '[(':
        return key(version) >= key(e)
    low, comma, high = e[1:-1].partition(',')
    if not comma:
        return key(version) == key(low)
    above = not low.strip() or (key(version) >= key(low) if e[0] == '[' else key(version) > key(low))
    return above and (not high.strip() or (key(version) <= key(high) if e[-1] == ']' else key(version) < key(high)))


def holds(constraint, have):
    return any((part.strip()[1:] not in have) if part.strip().startswith('!') else part.strip() in have for part in constraint.split('||'))


def in_player(data):
    """False, or why this assembly is not part of a 64-bit Windows player."""
    inc, exc = data.get('includePlatforms') or [], data.get('excludePlatforms') or []
    return not ('WindowsStandalone64' in exc or inc and 'WindowsStandalone64' not in inc)


def installed_editor():
    """The Data folder of the newest installed editor, for its reference assemblies, or None."""
    found = [p for root in hubs() if root.is_dir() for p in root.iterdir() if p.is_dir()]
    return next(filter(None, (find_editor(p.name) for p in sorted(found, key=lambda p: order(p.name), reverse=True))), None)


# ---- the whole -----------------------------------------------------------------------------------

class Originals:
    """The releases the user named, matched against the assemblies of one game."""

    def __init__(self, code, sources):
        """code: the scripts.Scripts of the game."""
        self.code, self.result, self.built, self.shipped, self.details = code, {}, {}, {}, {}
        self.unsure, self.names = [], set()
        names = collections.Counter(Path(s).name for s in sources)
        self.releases = {Path(s).name if names[Path(s).name] == 1 else Path(s).as_posix(): read(s) for s in sources}       # two versions can have one name
        self.texts, self.outside = {}, None
        self.editor = code.editor or installed_editor()
        self.definitions = [d for name, files in self.releases.items() for d in definitions(name, files, code.log)]
        self.il2cpp = any(UNREAD.encode('utf-16-le') in p.read_bytes() for p in code.managed.glob('*.dll'))
        self.weavers = {d: d.data.get('references', []) for d in self.definitions if any(re.search(r':\s*ILPostProcessor\b', decode(d.files[p])) for p in d.scripts if p.endswith('.cs'))}

    def reference(self, name):
        """The definition of this release that an entry of "references" means, or None."""
        return next((d for d in self.definitions if name in (d.name, f'GUID:{d.guid}')), None)

    def weaver(self, d):
        """The code generator that would process this assembly: one of the release that refers to it or to what it refers to."""
        near = {d.name} | {x.name for x in map(self.reference, d.data.get('references', [])) if x}
        return next((w for w, refs in self.weavers.items() if {x.name for x in map(self.reference, refs) if x} & near), None)

    def framework_refs(self):
        """The DLLs to compile a release against. A build is cut down to what it uses, the sources are not: an editor's full ones are needed."""
        game = {p.stem: p for p in sorted(self.code.managed.glob('*.dll'))}
        e = self.editor
        if not e:
            return game, False
        standard = not self.code.framework()
        full = full_references(e, 'standard' if standard else 'framework')
        if not full:
            return game, False
        return {**{a: p for a, p in game.items() if self.code.fate.get(a) != 'engine' and a not in ('mscorlib', 'netstandard') and not a.startswith('System')}, **full}, standard

    def symbols(self, d, refs_standard):
        have = set(defines(self.code.version, self.il2cpp, refs_standard))
        for path, data in d.files.items():                     # symbols that the release's own editor scripts add to the project
            if path.endswith('.cs') and b'SetScriptingDefineSymbols' in data:
                have |= set(re.findall(r'"([A-Z][A-Z0-9]*_[A-Z0-9_]+)"', decode(data)))
        for v in d.data.get('versionDefines') or []:
            version = self.code.version if v['name'] == 'Unity' else self.code.packages.get(v['name'])
            if version and in_range(str(version), v.get('expression', '')):
                have.add(v['define'])
        return have

    def compile(self, d):
        """The release's source of one assembly as a DLL; RuntimeError says why not."""
        code = self.code
        refs, standard = self.framework_refs()
        refs = {**refs, **self.built}
        refs.pop(d.name, None)
        have = self.symbols(d, standard)
        failed = [c for c in d.data.get('defineConstraints') or [] if not holds(c, have)]
        if failed or not in_player(d.data):
            raise RuntimeError(f'the release does not build it into a Windows player ({", ".join(failed) or "platforms"})')
        folder = code.work / 'original' / d.name
        folder.mkdir(parents=True, exist_ok=True)
        sources = []
        for n, p in enumerate(sorted(d.sources)):
            to = folder / f'{n}.cs'
            to.write_bytes(d.files[p])
            sources.append(to)
        out, rsp = folder / f'{d.name}.dll', folder / 'args.rsp'
        rows = ['-nologo -target:library -langversion:' + language(code.version) + ' -optimize+ -deterministic -nostdlib -noconfig -warn:0' + (' -unsafe' if d.data.get('allowUnsafeCode') else ''), f'-out:"{out}"', '-define:' + ';'.join(sorted(have))]
        rows += [f'-r:"{p}"' for p in refs.values()] + [f'"{p}"' for p in sources]
        rsp.write_text('\n'.join(rows), encoding='utf-8')
        r = subprocess.run([*code.compiler, '-noconfig', '-utf8output', f'@{rsp}'], capture_output=True, encoding='utf-8', errors='replace', env={**os.environ, 'DOTNET_CLI_TELEMETRY_OPTOUT': '1'})
        if r.returncode or not out.is_file():
            errors = re.findall(r'^.*?error (CS\d+: .*)$', r.stdout, re.M)
            hint = '' if self.editor else ' (no Unity editor found: compiled against the game\'s cut-down DLLs)'
            raise RuntimeError(f'the release does not compile against this game{hint}, {len(errors)} errors, first: {(errors or [(r.stdout + r.stderr).strip()[-200:]])[0][:200]}')
        return out

    def disassemble(self, path):
        return parse(self.il(path))

    def il(self, path):
        tool = shutil.which('ilspycmd') or str(Path.home() / '.dotnet/tools/ilspycmd')
        r = subprocess.run([tool, '--disable-updatecheck', '-il', str(path)], capture_output=True, text=True, encoding='utf-8', errors='replace',
                           env={**os.environ, 'DOTNET_ROLL_FORWARD': 'Major', 'DOTNET_CLI_TELEMETRY_OPTOUT': '1'})
        if r.returncode or '.class' not in r.stdout:
            raise RuntimeError(f'{path.name} could not be disassembled: {r.stderr.strip()[-120:]}')
        return r.stdout

    def outsiders(self):
        """Where the bodies of engine and framework methods come from. An Il2Cpp build recovered by this tool only declares
        them, so an editor's are read; without one there are none, and what would need them stays undecided."""
        if self.outside is None:
            paths = {p.stem: p for p in self.code.managed.glob('*.dll') if self.code.fate.get(p.stem) != 'own'}
            if self.il2cpp:
                e = self.editor
                full = {p.stem: p for d in ('MonoBleedingEdge/lib/mono/unityjit-win32', 'Managed/UnityEngine') for p in (sorted((e / d).glob('*.dll')) if e else ())}
                paths = {a: full.get(a, p) for a, p in paths.items() if a in full or not (a == 'mscorlib' or a.startswith(('System', 'UnityEngine')) and self.code.fate.get(a) == 'engine')}
            self.outside = Outside(paths, self.il)
        return self.outside

    def choose(self, candidates):
        """{assembly: (definition or None, problem or None, notes)} for every candidate that a release defines.

        Where several releases define the same assemblies, each is tried by itself, and the one that passes for most of
        them with the fewest open points is taken."""
        names = collections.defaultdict(set)                     # release -> the candidates it defines
        for d in self.definitions:
            if d.name in candidates:
                names[d.release].add(d.name)
        groups = []                                              # releases that are alternatives to each other
        for r in sorted(names):
            same = [g for g in groups if any(names[r] & names[x] for x in g)]
            groups = [g for g in groups if g not in same] + [sorted([r, *(x for g in same for x in g)])]
        everything, chosen, tried = self.definitions, {g[0]: g[0] for g in groups}, {}
        for g in groups:
            if len(g) == 1:
                continue
            for r in g:
                chosen[g[0]] = r
                self.definitions = [d for d in everything if d.release in chosen.values()]
                result = self.evaluate(candidates)
                mine = [a for a in result if a in names[r]]
                passed = [a for a in mine if result[a][0]]
                tried[r] = len(passed), -sum(self.open_points(a) for a in passed)
            chosen[g[0]] = max(g, key=lambda r: (tried[r], r))
        self.definitions = [d for d in everything if d.release in chosen.values()]
        self.evaluate(candidates)
        for g in groups:
            if len(g) > 1:
                best, others = chosen[g[0]], ', '.join(f'{r}: {tried[r][0]} pass, {-tried[r][1]} open points' for r in g if r != chosen[g[0]])
                for a in names[best]:
                    d, problem, notes = self.result.get(a, (None, None, []))
                    if d:
                        notes.append(f'taken from {best}: {tried[best][0]} pass, {-tried[best][1]} open points ({others})')
        return self.result

    def open_points(self, a):
        return sum(map(len, self.details.get(a, {}).values()))

    def evaluate(self, candidates):
        """choose() for self.definitions, of which no two have one name."""
        self.result, self.built, self.details = {}, {}, {}
        found = {}
        for a in candidates:
            here = [d for d in self.definitions if d.name == a]
            if here:
                found[a] = here[0]
                if len(here) > 1:
                    self.result[a] = None, f'{len(here)} definitions of this name in the releases', []
        order_, seen = [], set()

        def visit(a):
            if a not in seen:
                seen.add(a)
                for x in map(self.reference, found[a].data.get('references', [])):
                    if x and x.name in found:
                        visit(x.name)
                order_.append(a)
        for a in sorted(found):
            visit(a)
        originals, refs = {}, set()
        for a in order_:
            if a in self.result:
                continue
            try:
                out = self.compile(found[a])
                text = self.il(out)
                originals[a] = parse(text)
                refs |= set(re.findall(r'\[([A-Za-z_][\w.\-]*)\]', text))
                if a not in self.shipped:
                    self.shipped[a] = self.disassemble(self.code.managed / f'{a}.dll')
                self.built[a] = out                                  # later ones compile against it, as they will in the project
            except Exception as e:  # noqa: BLE001 -- whatever goes wrong, the shipped assembly stays and the report says why
                self.result[a] = None, str(e) if isinstance(e, RuntimeError) else f'{type(e).__name__}: {str(e)[:200]}', []
        outside = self.outsiders()
        outside.wanted |= refs
        bodies = Bodies(originals.values(), outside)
        generators = {}
        for a in originals:
            w = self.weaver(found[a])
            if w:
                if w not in generators:
                    generators[w] = Woven(decode(w.files[p]) for p in w.scripts if p.endswith('.cs'))
                generators[w].learn(self.shipped[a], bodies)
        registered = {c for a in originals for w in [generators.get(self.weaver(found[a]))] if w
                      for t in self.shipped[a].values() if w.type(t.name) for m in t.methods for c in m.calls}
        for a in order_:
            if a not in originals or a in self.result:
                continue
            d = found[a]
            w = self.weaver(d)
            woven = generators.get(w)
            try:
                wrong, open_, count = differences(self.shipped[a], originals[a], bodies, not self.il2cpp, woven)
                needed, absent = stripped(self.shipped[a], originals[a], bodies, woven, registered)
            except Exception as e:  # noqa: BLE001
                self.result[a] = None, f'could not be compared: {type(e).__name__}: {str(e)[:200]}', []
                self.built.pop(a, None)
                continue
            wrong += [f'{k} is not in the game, though {why}' for k, why in sorted(needed.items())]
            notes = [f'{count["bodies compared"]} method bodies compared']
            if self.editor and self.editor != self.code.editor:
                notes.append(f'the editor of this Unity version is not installed: compiled against the assemblies of {self.editor.parent.parent.name}')
            if count['bodies not recovered']:
                notes.append(f'{count["bodies not recovered"]} could not be, as the game\'s were not recovered')
            if absent:
                notes.append(f'{len(absent)} members of the release are not in the game: named in the report')
            if open_:
                notes.append('not decided, named in the report: ' + ', '.join(f'{len(v)} {k}' for k, v in sorted(open_.items())))
            added = count['woven types'] + count['woven methods'] + count['woven fields']
            if added:
                notes.append(f'{added} members and types of the game are added by the code generator {w.name} after compiling')
            self.details[a] = {**{f'undecided {k}': v for k, v in sorted(open_.items())}, **({'members of the release not in the game': absent} if absent else {})}
            self.result[a] = (None, f'{len(wrong)} differences: ' + '; '.join(wrong[:12]) + (f'; and {len(wrong) - 12} more' if len(wrong) > 12 else ''), wrong) if wrong else (d, None, notes)
            if wrong:
                self.built.pop(a, None)
        for a, (d, problem, _) in list(self.result.items()):
            if d:
                missing = self.unplaced(d, a)
                if missing:
                    self.result[a] = None, f'{len(missing)} scripts the game uses have no file in the release, first: {missing[0]}', []
                    self.built.pop(a, None)
        return self.result

    # ---- into the project ----------------------------------------------------------------------
    @staticmethod
    def classes(d):
        """{(namespace, class): the file that declares it}, a file of the class's own name first."""
        out = {}
        for p in sorted(d.sources):
            text = decode(d.files[p])
            ns = SPACE.search(text)
            for c in TYPE.findall(text):
                k = (ns[1] if ns else '', c)
                if k not in out or PurePosixPath(p).stem == c:
                    out[k] = p
        return out

    def unplaced(self, d, a):
        have = self.classes(d)
        return sorted(f'{ns}.{c}'.lstrip('.') for x, ns, c, _ in self.code.monos if x == a and ((ns, c) not in have or not meta_guid(d.files, have[(ns, c)])))

    def support(self, chosen):
        """Editor assemblies and code generators of the releases that need nothing but what is installed."""
        have, grew = list(chosen), True
        while grew:
            grew = False
            for d in self.definitions:
                refs = [self.reference(r) for r in d.data.get('references', [])]
                if d not in have and d.release in {x.release for x in chosen} and (d.data.get('includePlatforms') == ['Editor']) and \
                        all(x in have for x in refs if x) and (any(x in chosen for x in refs) or d in self.weavers):
                    have.append(d)
                    grew = True
        return have[len(chosen):]

    def install(self, skip_plugins=(), native_files=()):
        """Copies the replaced assemblies with their .meta files and points the game's references at their scripts. Native files come
        along where the project gets none of that name from the game (native_files): a Windows build has only those for Windows."""
        chosen = [d for d, problem, _ in self.result.values() if d]
        if not chosen:
            return
        code, installed = self.code, chosen + self.support(chosen)
        names = {d.name for d in installed}
        game_dlls = {p.name.lower() for p in code.managed.glob('*.dll')}
        orders = {}
        for a, (d, _, _) in self.result.items():
            if d:
                have = self.classes(d)
                for x, ns, c, o in code.monos:
                    if x == a:
                        code.refs[(a, ns, c)] = '{fileID: 11500000, guid: %s, type: 3}' % meta_guid(d.files, have[(ns, c)])
                        if o:
                            orders[have[(ns, c)]] = o
        written, beside, self.names = set(), self.beside(installed), names
        for d in installed:
            extra = [p for p in d.files if not p.endswith('.meta') and not hidden(p) and (
                re.match(r'(?i)(licen[cs]e|copying|notice|readme|version|package)\b', PurePosixPath(p).name) and d.folder.startswith(p.rsplit('/', 1)[0] + '/')
                or PurePosixPath(p).name in (d.data.get('precompiledReferences') or []))]
            for p in [*d.scripts, *extra, *beside.pop(d.release, ())]:
                own = native(p, d.files[p])
                if p.endswith('.meta') or p in written or {PurePosixPath(p).name.lower(), (own or '').lower()} & set(skip_plugins):
                    continue
                if own and own.lower() in native_files or not own and p.endswith('.dll') and PurePosixPath(p).name.lower() in game_dlls:
                    continue
                written.add(p)
                data = d.files[p]
                if p == d.path:
                    data = self.asmdef(d, names)
                meta = d.files.get(p + '.meta')
                if meta is None:
                    meta = (pf.script if p.endswith('.cs') else pf.assembly_definition if p.endswith('.asmdef') else pf.default)(pf.guid_for(p)).encode()
                if p in orders:
                    meta = re.sub(rb'executionOrder: -?\d+', b'executionOrder: %d' % orders[p], meta)
                code.w.put(p, data)
                Path(f'{code.w.root / p}.meta').write_bytes(meta)
                folder = PurePosixPath(p).parent
                while len(folder.parts) > 1:                        # folders keep their GUIDs too
                    m = d.files.get(f'{folder}.meta')
                    if m:
                        (code.w.root / f'{folder}.meta').write_bytes(m)
                    folder = folder.parent
        self.installed, self.unsure = [d.name for d in installed], [d for d in installed if d.path in written and any(x and x.name not in names for x in map(self.reference, d.data.get('references') or []))]
        self.native = sorted({PurePosixPath(p).name for d in installed for p in written & d.files.keys() if native(p, d.files[p])})

    def finish(self):
        """Once it is known what became of the other assemblies: a refused one can still be in the project, from its DLL's own code."""
        for d in self.unsure:
            self.code.w.put(d.path, self.asmdef(d, self.names))

    def beside(self, installed):
        """{release: native plugins in it that lie outside the folders of its assemblies and that the installed code names}"""
        out = {}
        for d in installed:
            if d.release not in out:
                named = set(re.findall(r'"([\w.-]+)"', ' '.join(decode(d.files[p]) for x in installed if x.release == d.release for p in x.sources)))
                inside = {p for x in self.definitions if x.release == d.release for p in x.scripts}
                out[d.release] = [p for p, data in d.files.items() if not p.endswith('.meta') and p not in inside and not hidden(p) and (n := native(p, data))
                                  and {n, n.rsplit('.', 1)[0], n.rsplit('.', 1)[0].removeprefix('lib')} & named]
        return out

    def asmdef(self, d, names):
        """The definition without references that nothing in the project answers to."""
        code = self.code
        keep, data = [], dict(d.data)
        for r in data.get('references') or []:
            x = self.reference(r)
            there = lambda a: code.fate.get(a) in ('source', 'package')
            if x and x.name not in names:
                keep += [x.name] * there(x.name)                    # by name: the GUID is the one of the release's own definition
            elif x or r.startswith('GUID:') or r.startswith('Unity') or there(r):
                keep.append(r)
        if keep == (data.get('references') or []):
            return d.files[d.path]
        data['references'] = keep
        return json.dumps(data, indent=4).encode()

    def about(self, d):
        """(version the release says, its licence file)."""
        version, licence = None, None
        folder = d.folder
        while folder.count('/') >= 1:
            here = {p[len(folder):]: p for p in d.files if p.startswith(folder) and '/' not in p[len(folder):] and not p.endswith('.meta')}
            for n, p in sorted(here.items()):
                if not licence and re.match(r'(?i)(licen[cs]e|copying)\b', n):
                    licence = p
                if not version and n.lower() == 'package.json':
                    version = data_of(d.files, p).get('version')
                if not version and re.match(r'(?i)version(\.txt)?$', n):
                    m = re.search(r'\d+(\.\d+)+', decode(d.files[p]))
                    version = m and m[0]
            if folder.count('/') == 1:
                break
            folder = folder[:-1].rsplit('/', 1)[0] + '/'
        return version, licence


def native(path, data):
    """The file name of the native plugin that a file is or belongs to, or None. Two of one name do not go together."""
    if m := re.search(r'([^/]+\.bundle)(/|$)', path):
        return m[1]
    if path.endswith('.dll') and b'BSJB' not in data or re.search(r'\.(so|a|jar|aar|dylib|jslib)$', path):        # BSJB: the signature of managed metadata
        return path.rsplit('/', 1)[-1]
