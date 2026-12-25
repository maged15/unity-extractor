"""Read and edit Unity text assets as separate object documents, leaving untouched ones byte-identical."""
import json
import re

HEAD = re.compile(rb'^--- !u!(\d+) &(-?\d+)( stripped)?\r?\n', re.M)
KEY = re.compile(r'("(?:[^"\\]|\\.)*"|\'(?:[^\']|\'\')*\'|[^\s"\'{\[#-][^:]*?|-?[^\s"\'{\[#:-][^:]*?|-\d+):(?: (.*)|$)')


def unquote(s):
    if s[:1] == '"':
        def esc(m):
            c = m[1]
            if c == '\\':
                return '\\\\'
            if c[0] == 'x':
                return '\\u00' + c[1:]
            if c[0] == 'U':
                return json.dumps(chr(int(c[1:], 16)))[1:-1]
            return {"'": "'", ' ': ' ', 'e': '\\u001b', '0': '\\u0000'}[c]
        body = re.sub(r'\\(\\|x[0-9A-Fa-f]{2}|U[0-9A-Fa-f]{8}|[\' e0])', esc, s[1:-1])
        try:
            return json.loads('"' + body + '"', strict=False)
        except ValueError:
            return body
    if s[:1] == "'":
        return s[1:-1].replace("''", "'")
    return s


def closed(s, q):
    """Whether a quoted scalar that starts `s` ends in it."""
    i = 1
    while i < len(s):
        if q == '"' and s[i] == '\\':
            i += 2
            continue
        if s[i] == q:
            if q == "'" and s[i + 1:i + 2] == "'":
                i += 2
                continue
            return True
        i += 1
    return False


def flow_depth(v):
    """Bracket depth of a flow collection, ignoring brackets inside quoted strings."""
    depth, q, i = 0, '', 0
    while i < len(v):
        c = v[i]
        if q:
            if q == '"' and c == '\\':
                i += 2
                continue
            if c == q:
                if q == "'" and v[i + 1:i + 2] == "'":
                    i += 2
                    continue
                q = ''
        elif c in '"\'':
            q = c
        elif c in '{[':
            depth += 1
        elif c in '}]':
            depth -= 1
        i += 1
    return depth


class Parser:
    """The YAML subset Unity writes: block maps and sequences, flow maps, quoted and folded text."""

    def __init__(self, text):
        self.lines, self.i = text.split('\n'), 0

    def indent(self):
        while self.i < len(self.lines) and not self.lines[self.i].strip():
            self.i += 1
        if self.i >= len(self.lines):
            return -1
        line = self.lines[self.i]
        return len(line) - len(line.lstrip(' '))

    def block(self, ind):
        line = self.lines[self.i][ind:]
        return self.sequence(ind) if line == '-' or line.startswith('- ') else self.mapping(ind)

    def sequence(self, ind):
        out = []
        while self.indent() == ind and re.match(r'-( |$)', self.lines[self.i][ind:]):
            rest = self.lines[self.i][ind + 2:]
            if KEY.fullmatch(rest) and rest[:1] not in '{[' or rest.startswith('- '):
                self.lines[self.i] = ' ' * (ind + 2) + rest
                out.append(self.block(ind + 2))
            else:
                self.i += 1
                out.append(self.value(rest, ind + 1))
        return out

    def mapping(self, ind):
        out = {}
        while self.indent() == ind:
            m = KEY.fullmatch(self.lines[self.i][ind:])
            if not m:
                break
            self.i += 1
            v = m[2] or ''
            if v == '':
                nxt = self.indent()
                if nxt > ind or nxt == ind and re.match(r'-( |$)', self.lines[self.i][ind:]):
                    out[unquote(m[1])] = self.block(nxt)
                    continue
            out[unquote(m[1])] = self.value(v, ind)
        return out

    def value(self, v, ind):
        if v[:1] in ('"', "'"):
            q, blank = v[0], 0
            while not closed(v, q) and self.i < len(self.lines):
                line = self.lines[self.i].strip()
                self.i += 1
                if line == '':
                    blank += 1
                    continue
                if q == '"' and (len(v) - len(v.rstrip('\\'))) % 2 and not blank:
                    v = v[:-1] + line
                else:
                    v = v.rstrip() + ('\\n' * blank if q == '"' and blank else '\n' * blank if blank else ' ') + line
                blank = 0
            return unquote(v.rstrip())
        if v[:1] in ('{', '['):
            while flow_depth(v) > 0 and self.i < len(self.lines):
                v += ' ' + self.lines[self.i].strip()
                self.i += 1
            return self.flow(v)
        while v != '' and self.indent() > ind:
            v += ' ' + self.lines[self.i].strip()
            self.i += 1
        return v.strip()

    @staticmethod
    def flow(v):
        v = v.strip()
        inner = v[1:-1].strip()
        parts, depth, cur, q, i = [], 0, '', '', 0
        while i < len(inner):
            c = inner[i]
            if q:
                if q == '"' and c == '\\':
                    cur += inner[i:i + 2]
                    i += 2
                    continue
                if c == q:
                    if q == "'" and inner[i + 1:i + 2] == "'":
                        cur += "''"
                        i += 2
                        continue
                    q = ''
            elif c in '"\'':
                q = c
            elif c in '{[':
                depth += 1
            elif c in '}]':
                depth -= 1
            if c == ',' and not depth and not q:
                parts.append(cur)
                cur = ''
            else:
                cur += c
            i += 1
        if cur.strip():
            parts.append(cur)
        item = lambda s: Parser.flow(s) if s[:1] in ('{', '[') else unquote(s)
        if v[0] == '[':
            return [item(x.strip()) for x in parts]
        out = {}
        for x in parts:
            s = x.strip()
            m = re.match(r'("(?:[^"\\]|\\.)*"|\'(?:[^\']|\'\')*\')\s*:(.*)', s, re.S)
            k, y = (m[1], m[2]) if m else s.partition(':')[::2]
            out[unquote(k.strip())] = item(y.strip())
        return out


def parse(text):
    p = Parser(text)
    return p.block(p.indent()) if p.indent() >= 0 else {}


class Asset:
    def __init__(self, path):
        self.path = path
        data = path.read_bytes()
        marks = list(HEAD.finditer(data))
        self.head = data[:marks[0].start()] if marks else data
        self.order, self.docs, self.kind = [], {}, {}
        for m, nxt in zip(marks, marks[1:] + [None]):
            fid = int(m[2])
            self.order.append(fid)
            self.kind[fid] = int(m[1])
            self.docs[fid] = data[m.start():nxt.start() if nxt else len(data)]

    def tree(self, fid):
        body = self.docs[fid].split(b'\n', 1)[1]
        return next(iter(parse(body.decode('utf-8', 'surrogateescape').replace('\r', '')).values()))

    def bytes(self):
        return self.head + b''.join(self.docs[f] for f in self.order)


def fields(doc):
    """[(name, text block)] of an object's top-level fields, plus its two header lines."""
    lines = doc.decode('utf-8', 'surrogateescape').removesuffix('\n').split('\n')
    head, out = lines[:2], []
    for line in lines[2:]:
        m = line.startswith('  ') and KEY.fullmatch(line[2:].rstrip('\r'))
        if m:
            out.append([unquote(m[1]), line + '\n'])
        elif out and line != '':
            out[-1][1] += line + '\n'
        elif out and line == '' and ('"' in out[-1][1] or "'" in out[-1][1]):
            out[-1][1] += '\n'       # blank line inside a folded string
    return head, out
