"""Assets Unity imports from a file format of their own: sound, fonts, text, video and shaders."""
import collections, json, os, re, shutil, struct, subprocess, sys, zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from UnityPy.helpers.ResourceReader import get_resource_data

import audio_clips as ac
import project_files as pf
import unity_text as ut


def resource(b, sf, tree):
    r = tree.get('m_Resource') or tree.get('m_ExternalResources') or {}
    if not r.get('m_Source'):
        return bytes(tree.get('m_AudioData') or tree.get('m_VideoData') or b'')
    if r['m_Source'].startswith('archive:'):
        return bytes(get_resource_data(r['m_Source'], sf, r['m_Offset'], r['m_Size']))
    with open(b.side.data / Path(r['m_Source']).name, 'rb') as f:
        f.seek(r['m_Offset'])
        return f.read(r['m_Size'])


def raw_text(tree):
    s = tree['m_Script']
    return s.encode('utf-8', 'surrogateescape') if isinstance(s, str) else bytes(s)


def text_ext(b, sf, pid):
    d = raw_text(sf.objects[pid].read_typetree())
    try:
        t = d.decode('utf-8')
    except UnicodeDecodeError:
        return '.bytes'
    if '\0' in t:
        return '.bytes'
    head = t.lstrip('\ufeff \r\n\t')[:1]
    if head in '{[' and head:
        try:
            json.loads(t.lstrip('\ufeff'))
            return '.json'
        except ValueError:
            return '.txt'
    return '.xml' if head == '<' and t.rstrip().endswith('>') else '.txt'


def font_ext(b, sf, pid):
    d = sf.objects[pid].read_typetree().get('m_FontData') or b''
    return '.fontsettings' if not d else '.otf' if bytes(x & 255 for x in d[:4]) == b'OTTO' else '.ttf'


def audio_ext(b, sf, pid):
    return {1: '.ogg', 3: '.mp3'}.get(sf.objects[pid].read_typetree().get('m_CompressionFormat'), '.wav')


def video_ext(b, sf, pid):
    return Path(sf.objects[pid].read_typetree().get('m_OriginalPath') or '.mp4').suffix.lower() or '.mp4'


EXTENSION = {'TextAsset': text_ext, 'Font': font_ext, 'AudioClip': audio_ext, 'VideoClip': video_ext}


# ---- sound --------------------------------------------------------------------------------------
# sample rate/channels/CRC32 of the Vorbis setup header -> the import quality that makes Unity write it, measured by importing noise with every setting
QUALITY = json.loads(Path(__file__).with_name('vorbis_quality.json').read_text(encoding='utf-8'))


def fmod_setups(wanted):
    """{CRC32: (setup header, None, None)} for those the FMOD library holds, which comes with UnityPy to decode sound.

    Its encoder is older than today's libvorbis, and some of its headers only it still has. The CRC32 proves a find."""
    out = {}
    try:
        import fmod_toolkit
    except ImportError:
        return out
    for lib in sorted(Path(fmod_toolkit.__file__).parent.joinpath('libfmod').rglob('*fmod*')):
        data, at = lib.read_bytes() if lib.is_file() else b'', 0
        while wanted - out.keys() and (at := data.find(b'\x05vorbis', at)) >= 0:
            crc = zlib.crc32(data[at:at + 7])
            for end in range(at + 7, min(at + 9000, len(data))):
                crc = zlib.crc32(data[end:end + 1], crc)
                if crc in wanted:
                    out[crc] = data[at:end + 1], None, None
            at += 1
    return out


def make_setups(wanted):
    """{CRC32: (setup header, block sizes, quality)} for Vorbis setup headers the game's sounds need.

    FMOD drops these headers from the data. They depend only on the encoder settings, so encoding silence with
    libvorbis at every rate and quality makes them again, and the CRC32 kept in the game proves which one is right."""
    out = {}

    def one(job):
        ch, rate, q = job
        r = subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'anullsrc=r={rate}:cl={"mono" if ch == 1 else "stereo"}', '-t', '0.05', '-c:a', 'libvorbis', '-q:a', f'{q / 10:g}', '-f', 'ogg', '-'],
                           capture_output=True)
        h = ac.ogg_packets(r.stdout, 3)
        return (zlib.crc32(h[2][0]), h[2][0], h[0][0][28], q / 100) if len(h) == 3 else None
    rates = [44100, 48000, 22050, 24000, 32000, 16000, 11025, 12000, 8000]
    with ThreadPoolExecutor(8) as ex:
        for rate in rates:
            if wanted <= out.keys() or not shutil.which('ffmpeg'):
                break
            for r in ex.map(one, [(ch, rate, q) for ch in (1, 2) for q in range(-10, 101)]):
                if r:
                    out.setdefault(r[0], r[1:])
    out = {c: v for c, v in out.items() if c in wanted}
    return {**out, **fmod_setups(wanted - out.keys())}


PCM = {1: 1, 2: 2, 3: 3, 4: 4, 5: 4}
IMA_STEP = [7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544,
            598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635,
            13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767]
IMA_INDEX = [-1, -1, -1, -1, 2, 4, 6, 8]


def bank(data):
    """(mode, channels, rate, samples, payload) of a one-sound FSB5 bank."""
    magic, version, count, headers, names, size, mode = struct.unpack_from('<4s6I', data)
    if magic != b'FSB5' or count != 1:
        raise ValueError(f'not one FSB5 sound ({magic!r}, {count})')
    at = 60 if version else 64
    raw, = struct.unpack_from('<Q', data, at)
    more, rate, ch, start, samples = raw & 1, ac.RATES.get(raw >> 1 & 15), (raw >> 5 & 1) + 1, (raw >> 6 & 0xfffffff) * 16, raw >> 34 & 0x3fffffff
    p = at + 8
    while more:
        v, = struct.unpack_from('<I', data, p)
        more, length, kind = v & 1, v >> 1 & 0xffffff, v >> 25
        if kind == 1:
            ch = data[p + 4]
        elif kind == 2:
            rate, = struct.unpack_from('<I', data, p + 4)
        p += 4 + length
    first = at + headers + names + start
    return mode, ch, rate, samples, data[first:at + headers + names + size]


def ima(data, ch, samples):
    """FMOD's IMA ADPCM: per block and channel 4 header bytes, then 4-byte groups by turns, 64 samples in all. No block needs
    another one, so all of them are decoded side by side, one sample after the other."""
    from static_meshes import np
    n = len(data) // (36 * ch)
    raw = np.frombuffer(data, 'u1', 36 * ch * n).reshape(n, 9, ch, 4)
    v = raw[:, 0, :, :2].copy().view('<i2')[..., 0].astype('i4')
    i = np.minimum(raw[:, 0, :, 2], 88).astype('i4')
    codes = raw[:, 1:].transpose(0, 2, 1, 3).reshape(n, ch, 32).astype('i4')
    steps, moves, out = np.array(IMA_STEP, 'i4'), np.array(IMA_INDEX, 'i4'), np.empty((n, 64, ch), '<i2')
    out[:, 0] = v
    for k in range(63):
        x = codes[..., k >> 1] >> 4 * (k & 1) & 15
        s = steps[i]
        d = (s >> 3) + (x >> 2 & 1) * s + (x >> 1 & 1) * (s >> 1) + (x & 1) * (s >> 2)
        v = np.clip(np.where(x & 8, v - d, v + d), -32768, 32767)
        i = np.clip(i + moves[x & 7], 0, 88)
        out[:, k + 1] = v
    return out.reshape(-1, ch)[:samples].tobytes()


def wav(data):
    mode, ch, rate, samples, body = bank(data)
    if mode == 7:
        body, width, tag = ima(body, ch, samples), 2, 1
    elif mode in PCM:
        width, tag = PCM[mode], 3 if mode == 5 else 1
        body = body[:samples * ch * width]
        if mode == 1:
            body = bytes(x + 128 & 255 for x in body)
    else:
        raise ValueError(f'sound format {mode} not supported')
    return b'RIFF' + struct.pack('<I', 36 + len(body)) + b'WAVEfmt ' + struct.pack('<IHHIIHH', 16, tag, ch, rate, rate * ch * width, ch * width, width * 8) + b'data' + struct.pack('<I', len(body)) + body


def quality(rate, channels, crc, made_with=None):
    """The import quality for a header: as measured, else the one it was made with, else as measured at another rate."""
    key = f'{rate}/{channels}/{crc:08x}'
    if key in QUALITY:
        return QUALITY[key]
    if made_with is not None:
        return max(0.0, min(1.0, made_with))
    return next((v for k, v in QUALITY.items() if k.endswith(f'/{channels}/{crc:08x}')), 0.7)


def sound(r, sf, pid, f):
    tree = sf.objects[pid].read_typetree()
    data = resource(r.b, sf, tree)
    if f.rel.endswith('.ogg'):
        channels, rate, _, crc, _ = ac.fsb(data)
        setup, blocks, q = r.setups.get(crc, (None, None, None))
        blocks = blocks or setup and ac.fitting_blocks(data)
        if not blocks:
            try:                                                     # not a header libvorbis makes: decode it instead
                import fmod_toolkit
                sound, = fmod_toolkit.raw_to_wav(data, 'sound', channels, rate, False).values()
            except Exception as e:  # noqa: BLE001
                why = 'could not be made' if shutil.which('ffmpeg') else 'cannot be made without ffmpeg'
                r.notes['sound not recovered'].append(f'{f.rel}: Vorbis header {crc:08x} {why}, decoding failed ({type(e).__name__})')
                return
            r.notes['sound decoded to WAV'].append(f.rel)
            f.rel = r.free(f.rel[:-4] + '.wav')
            r.w.put(f.rel, bytes(sound), pf.audio(f.guid, tree, quality(rate, channels, crc)))
            return
        r.w.put(f.rel, ac.rebuild(data, {crc: setup}, blocks), pf.audio(f.guid, tree, quality(rate, channels, crc, q)))
    elif f.rel.endswith('.mp3'):
        r.w.put(f.rel, bank(data)[4], pf.audio(f.guid, tree, 1.0, 1))
    else:
        r.w.put(f.rel, wav(data), pf.audio(f.guid, tree, 1.0, {0: 0, 2: 2}.get(tree.get('m_CompressionFormat'), 0)))


# ---- shaders --------------------------------------------------------------------------------------
def shader_tools():
    here = Path(__file__).resolve().parent / 'shader_rebuild'
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))
    import rebuild
    return rebuild


def property_list(tree):
    """Name and properties only, for a shader whose programs could not be rebuilt: materials keep every value."""
    shader_tools()
    import shaderlab as sl
    pf_ = tree['m_ParsedForm']
    props = ''.join(f'\t\t{sl.prop_line(p)}\n' for p in pf_['m_PropInfo']['m_Props'])
    fall = f'\tFallback {sl.quote(pf_["m_FallbackName"])}\n' if pf_['m_FallbackName'] else ''
    return f'Shader {sl.quote(pf_["m_Name"])}\n{{\n\t// The programs of this shader were not recovered: see recovery-report.json.\n\tProperties\n\t{{\n{props}\t}}\n' \
           f'\tSubShader\n\t{{\n\t\tPass\n\t\t{{\n\t\t\tColorMask 0\n\t\t\tZWrite Off\n\t\t}}\n\t}}\n{fall}}}\n'


def shader(r, sf, pid, f):
    tree = sf.objects[pid].read_typetree()
    if not r.a.no_shaders:
        tool, visible = shader_tools(), getattr(r, 'visible_programs', False)
        path = r.out / f.rel
        r.w.folder(Path(f.rel).parent)
        try:
            more = [r.b.side.file(n).objects[p].read_typetree() for n, p in r.variants.get((sf.name, pid), ())]
            try:
                entry = tool.rebuild(tree, path, r.out / 'Assets', r.d3dasm, more, visible)
            except Exception as e:  # noqa: BLE001
                if not more:
                    raise
                r.notes['shader variants of another copy left out'].append(f"{tree['m_ParsedForm']['m_Name']}: {type(e).__name__} {str(e)[:160]}")
                entry = tool.rebuild(tree, path, r.out / 'Assets', r.d3dasm, visible=visible)
            Path(f'{path}.meta').write_text(pf.shader(f.guid), encoding='utf-8', newline='\n')
            (r.out / '.unity-extractor/shaders').mkdir(parents=True, exist_ok=True)
            (r.out / f'.unity-extractor/shaders/{f.guid}.json').write_text(json.dumps({**entry, 'guid': f.guid}), encoding='utf-8')
            r.stats['shader programs decompiled'] += entry['programs']
            if entry.get('depth_not_recognised'):
                r.notes['shader that only OpenGL draws in full: a depth use was not recognised'].append(f"{tree['m_ParsedForm']['m_Name']}: {'; '.join(entry['depth_not_recognised'])}")
            if entry.get('precision_widened'):
                r.notes[WIDENED].append(tree['m_ParsedForm']['m_Name'])
            if entry.get('sampler_states_lost'):
                r.notes['shader that other graphics APIs may draw differently: the shipped OpenGL code names no sampler states'].append(tree['m_ParsedForm']['m_Name'])
            if entry.get('fixed_texture_direction'):
                r.notes['shader that other graphics APIs may draw upside down: the compiler fixed which way textures run'].append(f"{tree['m_ParsedForm']['m_Name']}: {', '.join(entry['fixed_texture_direction'])}")
            if entry.get('reversed_depth_only'):
                r.notes['shader that OpenGL and OpenGL ES draw differently: its code is for a reversed depth buffer'].append(f"{tree['m_ParsedForm']['m_Name']}: {', '.join(entry['reversed_depth_only'])}")
            return
        except Exception as e:  # noqa: BLE001
            r.notes['shader kept as property list'].append(f"{tree['m_ParsedForm']['m_Name']}: {type(e).__name__} {str(e)[:160]}")
    r.w.put(f.rel, property_list(tree), pf.shader(f.guid))


WIDENED = 'shader with values of reduced precision that are computed at full precision in the recovered code'
PASS_TYPE = {'': 0, 'ALWAYS': 0, 'VERTEX': 1, 'VERTEXLM': 2, 'FORWARDBASE': 4, 'FORWARDADD': 5, 'SHADOWCASTER': 8, 'DEFERRED': 10, 'META': 11, 'MOTIONVECTORS': 12}


def collection(shaders):
    """The shipped variants of passes with too many keywords to compile every combination, as a ShaderVariantCollection."""
    rows = ''
    for s in shaders:
        got = sorted({(c, PASS_TYPE.get(p['lightmode'].upper(), 13)) for p in s['passes'] if p['shader_feature'] for c in p['combos']})
        if got:
            rows += f"  - first: {{fileID: 4800000, guid: {s['guid']}, type: 3}}\n    second:\n      variants:\n" + ''.join(f'      - keywords: {c}\n        passType: {t}\n' for c, t in got)
    return rows and '%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n--- !u!200 &20000000\nShaderVariantCollection:\n  m_ObjectHideFlags: 0\n  m_CorrespondingSourceObject: {fileID: 0}\n  m_PrefabInstance: {fileID: 0}\n' \
        '  m_PrefabAsset: {fileID: 0}\n  m_Name: ShippedShaderVariants\n  m_Shaders:\n' + rows


def finish(r):
    """After the workers: one list of the shipped shader variants, and the build step that keeps to it."""
    found = sorted((r.out / '.unity-extractor/shaders').glob('*.json')) if (r.out / '.unity-extractor/shaders').is_dir() else []
    if found:
        shaders = [json.loads(p.read_text(encoding='utf-8')) for p in found]
        home = 'Assets/Editor/UnityExtractor'
        r.w.put(f'{home}/shipped-variants.json', json.dumps({'shaders': shaders}, indent=0), pf.text_asset(pf.guid_for(f'{home}/shipped-variants.json')))
        svc, at = collection(shaders), 'Assets/Resources/ShippedShaderVariants.shadervariants'        # in Resources: a build only compiles what it can reach
        if svc:
            r.w.put(at, svc, pf.native(pf.guid_for(at), 20000000))
        for name in ('ShippedShaderVariants.cs', 'ShaderPrograms.cs'):
            r.w.put(f'{home}/{name}', (Path(__file__).resolve().parent / 'editor' / name).read_text(encoding='utf-8'), pf.script(pf.guid_for(f'{home}/{name}')))


def compute(r, sf, pid, f):
    tree = sf.objects[pid].read_typetree()
    if not r.a.no_shaders:
        shader_tools()
        import rebuild_compute
        r.w.folder(Path(f.rel).parent)
        try:
            got = rebuild_compute.rebuild_compute(tree, r.out / f.rel, r.out / 'Assets', r.d3dasm)
            Path(f'{r.out / f.rel}.meta').write_text(pf.compute(f.guid), encoding='utf-8', newline='\n')
            r.stats['compute programs decompiled'] += got['programs']
            if got.get('precision_widened'):
                r.notes[WIDENED].append(tree['m_Name'])
            for name, why in got['refused']:
                r.notes['compute kernel not recovered and left empty'].append(f"{tree['m_Name']}: {name}: {why[:160]}")
            return
        except Exception as e:  # noqa: BLE001
            r.notes['compute shader not decompiled'].append(f"{tree['m_Name']}: {type(e).__name__} {str(e)[:160]}")
    names = sorted({k['name'] for v in tree.get('variants', []) for k in v.get('kernels', [])}) or ['CSMain']
    text = '// The kernels of this compute shader were not recovered.\n' + ''.join(f'#pragma kernel {n}\n' for n in names) + ''.join(f'\n[numthreads(1,1,1)]\nvoid {n}(uint3 id : SV_DispatchThreadID) {{ }}\n' for n in names)
    r.notes['compute shader kept as kernel list'].append(f'{tree["m_Name"]}: {", ".join(names)[:120]}')
    r.w.put(f.rel, text, pf.compute(f.guid))


def write(r, sf, pid, f):
    t = sf.objects[pid].type.name
    if t == 'AudioClip':
        sound(r, sf, pid, f)
    elif t == 'Shader':
        shader(r, sf, pid, f)
    elif t == 'ComputeShader':
        compute(r, sf, pid, f)
    elif t == 'TextAsset':
        r.w.put(f.rel, raw_text(sf.objects[pid].read_typetree()), pf.text_asset(f.guid))
    elif t == 'Font':
        tree = sf.objects[pid].read_typetree()
        ref = r.refs(sf, f.guid)
        fallbacks = [x for x in (ref(p) for p in tree.get('m_FallbackFonts') or ()) if x != '{fileID: 0}']
        r.w.put(f.rel, bytes(x & 255 for x in tree['m_FontData']), pf.font(f.guid, tree, fallbacks))
    elif t == 'VideoClip':
        r.w.put(f.rel, resource(r.b, sf, sf.objects[pid].read_typetree()), pf.video(f.guid))


def prepare(r):
    """Before the workers start: the Vorbis headers all sounds need, and the shader decompiler."""
    wanted = collections.Counter()
    for f in r.files.values():
        if f.kind == 'raw' and f.rel.endswith('.ogg'):
            name, pid, _ = f.objects[0]
            sf = r.b.side.env.get_cab(name) or r.b.side.file(name)
            try:
                wanted[ac.fsb(resource(r.b, sf, sf.objects[pid].read_typetree()))[3]] += 1
            except Exception as e:  # noqa: BLE001
                r.notes['sound not recovered'].append(f'{f.rel}: {e}')
    r.setups = make_setups(set(wanted)) if wanted else {}
    if wanted and not shutil.which('ffmpeg'):
        r.log('sounds: ffmpeg not found, so most Vorbis sounds can only be decoded, or are left out where that is not possible either')
    if wanted:
        r.log(f'sounds: {len(r.setups)} of {len(wanted)} Vorbis headers made, for {sum(n for c, n in wanted.items() if c in r.setups)} of {sum(wanted.values())} sounds')
    r.d3dasm = None
    if not r.a.no_shaders:
        tool = shader_tools()
        if tool.D3DASM and Path(tool.D3DASM).exists():
            r.d3dasm = tool._tool_stamp()
        else:
            r.log('shaders: d3dasm not found (set D3DASM), so Direct3D 11 programs keep only their properties; Vulkan, OpenGL and Metal ones are still translated')
