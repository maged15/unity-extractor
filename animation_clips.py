#!/usr/bin/env python3
"""Turn a shipped AnimationClip back into an editable one.

The player keeps only the compiled curves (m_MuscleClip): streamed cubic segments, evenly sampled
dense curves, and constants. This gives the curves back key for key, with the exact shipped values,
times and slopes. With strict, humanoid muscle curves raise.
"""
import math, struct, zlib
from collections import defaultdict

SIZE = {1: 3, 2: 4, 3: 3, 4: 3}                      # Transform: position, rotation, scale, euler
FIELD = {1: 'm_PositionCurves', 2: 'm_RotationCurves', 3: 'm_ScaleCurves', 4: 'm_EulerCurves'}
AXES = 'xyzw'


def crc(text):
    return zlib.crc32(text.encode()) & 0xffffffff


def f32(x):
    return struct.unpack('<f', struct.pack('<f', x))[0]


def streamed(clip):
    """curve index -> [(time, a, b, c, d)]: value = ((a*t + b)*t + c)*t + d, t from the key's time."""
    raw = struct.pack('<%dI' % len(clip['data']), *clip['data'])
    out, at = defaultdict(list), 0
    while at < len(raw):
        time, count = struct.unpack_from('<fi', raw, at)
        at += 8
        for _ in range(count):
            i, a, b, c, d = struct.unpack_from('<i4f', raw, at)
            at += 20
            out[i].append((time, a, b, c, d))
    return out


def keys_of(segments, stop):
    """Hermite keys [(time, value, in slope, out slope)] of one streamed curve."""
    out = []
    for n, (time, a, b, c, d) in enumerate(segments):
        if time == math.inf or time > 1e30:
            continue
        start = time < -1e30
        if start and len(segments) > 1 and segments[1][0] < 1e30 and (segments[1][0] <= 0 or segments[1][4] == d):
            continue                                  # value held before the first key, not a key
        time = 0.0 if start else time
        slope_in = c
        if n and segments[n - 1][0] > -1e30:
            pt, pa, pb, pc, _ = segments[n - 1]
            t = time - pt
            slope_in = f32((3 * pa * t + 2 * pb) * t + pc)
        out.append((time, d, slope_in, c))
    return out


def fill(keys, times):
    """{time: key} with keys added at `times`, each on the curve and with its slope there."""
    have = {k[0]: k for k in keys}
    for t in times:
        if t in have:
            continue
        v = sample(keys, t)
        s = 0.0
        for (t0, v0, _, o0), (t1, v1, i1, _) in zip(keys, keys[1:]):
            if t0 < t < t1 and not (math.isinf(o0) or math.isinf(i1)):
                d, u = t1 - t0, (t - t0) / (t1 - t0)
                s = ((6*u*u - 6*u) * v0 + (6*u - 6*u*u) * v1) / d + (3*u*u - 4*u + 1) * o0 + (3*u*u - 2*u) * i1
        have[t] = (t, f32(v), f32(s), f32(s))
    return have


def curves(tree, strict=True):
    """[(binding, axis or None, [(time, value, in, out)])] for every curve of the clip."""
    m = tree['m_MuscleClip']
    clip = m['m_Clip']['data']
    s, dense, const = clip['m_StreamedClip'], clip['m_DenseClip'], clip['m_ConstantClip']['data']
    seg, stop = streamed(s), m['m_StopTime']
    ns, nd = s['curveCount'] + s.get('discreteCurveCount', 0), dense['m_CurveCount']       # discrete: integers and object references

    def one(i):
        if i < ns:
            return keys_of(seg[i], stop)
        i -= ns
        if i < nd:
            rate, begin, vals = dense['m_SampleRate'], dense['m_BeginTime'], dense['m_SampleArray']
            pts = [(f32(begin + f / rate), vals[f * nd + i]) for f in range(dense['m_FrameCount'])]
            slope = [(b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(pts, pts[1:])] or [0.0]
            return [(t, v, f32(slope[max(n - 1, 0)]), f32(slope[min(n, len(slope) - 1)])) for n, (t, v) in enumerate(pts)]
        v = const[i - nd]
        return [(0.0, v, 0.0, 0.0)] + ([(stop, v, 0.0, 0.0)] if stop > 0 else [])
    out, at = [], 0
    for b in tree['m_ClipBindingConstant']['genericBindings']:
        if strict and (b['typeID'] == 95 or b['customType'] == 8):
            raise ValueError('humanoid muscle curve')
        if strict and b['isPPtrCurve']:
            continue
        if b['typeID'] == 4:
            for k in range(SIZE[b['attribute']]):
                out.append((b, k, one(at + k)))
            at += SIZE[b['attribute']]
        else:
            out.append((b, None, one(at)))
            at += 1
    if at != ns + nd + len(const):
        raise ValueError(f'{at} curves bound, {ns + nd + len(const)} stored')
    return out


def sample(keys, t):
    """Value of a Hermite key list at time t, the way Unity evaluates it."""
    if t <= keys[0][0]:
        return keys[0][1]
    for (t0, v0, _, o0), (t1, v1, i1, _) in zip(keys, keys[1:]):
        if t <= t1:
            if math.isinf(o0) or math.isinf(i1):
                return v0
            d = t1 - t0
            u = (t - t0) / d
            return (2*u**3 - 3*u*u + 1)*v0 + (u**3 - 2*u*u + u)*d*o0 + (3*u*u - 2*u**3)*v1 + (u**3 - u*u)*d*i1
    return keys[-1][1]
