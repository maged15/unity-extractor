"""Names the player keeps only as a CRC32, found again in the game's own code or put together from related words.

A match is accepted only when its CRC32 is the wanted one, so a name is either right or absent."""
import itertools, re, zlib

COMMON = ('volume', 'level', 'cutoff', 'freq', 'frequency', 'resonance', 'q', 'pitch', 'gain', 'low', 'high', 'pass', 'lowpass', 'highpass', 'filter', 'distortion', 'reverb', 'room', 'echo', 'delay',
          'master', 'music', 'sfx', 'voice', 'ambient', 'ambience', 'effects', 'ui', 'dialogue', 'engine', 'param', 'amount', 'vol', 'attenuation', 'mix', 'wet', 'dry', 'send')


def code_strings(paths):
    """Every readable string in the given assemblies: identifiers and string literals."""
    out = set()
    for p in paths:
        d = p.read_bytes()
        out.update(m[0][::2].decode() for m in re.finditer(rb'(?:[\x20-\x7e]\x00){2,80}', d))
        out.update(m[0].decode() for m in re.finditer(rb'[\x20-\x7e]{2,80}', d))
    return out | {s[1:] for s in out if len(s) > 2}


def forms(words):
    caps = [w[:1].upper() + w[1:] for w in words]
    for sep in ('', ' ', '_', '-'):
        yield sep.join(words)
        yield sep.join(caps)
        yield sep.join(w.upper() for w in words)
        yield sep.join([words[0], *caps[1:]])
        yield sep.join([caps[0], *words[1:]])


def find(wanted, strings, related=(), depth=3):
    """{CRC32: name} for as many of `wanted` as can be found."""
    wanted, out = set(wanted), {}

    def test(s):
        h = zlib.crc32(s.encode())
        if h in wanted:
            out.setdefault(h, s)
            wanted.discard(h)
    for s in sorted(strings, key=len) if wanted else ():
        test(s)
    pool = list(dict.fromkeys(w.lower() for r in (*related, *COMMON) for w in re.findall(r'[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+', r)))[:64]
    for n in range(1, depth + 1):
        for ws in itertools.product(pool, repeat=n) if wanted else ():
            for s in forms(ws):
                test(s)
            if not wanted:
                break
    return out
