#!/usr/bin/env python3
"""Try an unpacked release with what is in it, on a machine that has nothing installed for it.

  <release>/python/bin/python3 smoke.py <release folder> <fixture folder> <empty work folder>      (python\\python.exe on Windows)

No Unity is there, so the game it recovers is made here: a scene with one object, written with the type trees UnityPy
brings. The fixture folder holds Game.dll, built from fixture/Game.cs, for the layout generator and the decompiler."""
import json, os, struct, subprocess, sys
from pathlib import Path

WINDOWS = os.name == 'nt'
UNITY = '2022.3.62f2'


def check(what, ok, more=''):
    print(('ok    ' if ok else 'FAIL  ') + what, flush=True)
    if not ok:
        raise SystemExit(f'{what}: {more}')


def start(release, *args):
    """The command a user types: the start file of the release."""
    if WINDOWS:
        line = ' '.join(f'"{x}"' for x in (release / 'unity-extractor.bat', *args))
        return subprocess.run(f'cmd /s /c "{line}"', capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=600)
    return subprocess.run([str(release / 'unity-extractor.sh'), *map(str, args)], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=600)


# ---- a small game, without Unity ------------------------------------------------------------------------
def blank(node):
    """An empty value of one type tree node."""
    kind, kids = node.m_Type, node.m_Children
    if kind == 'string':
        return ''
    if kind in ('vector', 'staticvector', 'map', 'set') or kids and kids[0].m_Type == 'Array' or kind == 'Array':
        return []
    if kind == 'TypelessData':
        return b''
    if kids:
        return {k.m_Name: blank(k) for k in kids}
    return 0.0 if kind in ('float', 'double') else False if kind == 'bool' else 0


def filled(node, value):
    """`value` with everything that it leaves out empty."""
    kids = {k.m_Name: k for k in node.m_Children}
    if isinstance(value, dict):
        return {n: filled(k, value[n]) if n in value else blank(k) for n, k in kids.items()}
    if isinstance(value, list) and 'Array' in kids and node.m_Type != 'map':
        return [filled(kids['Array'].m_Children[1], v) for v in value]
    return value


def serialized(path, objects, files=()):
    """A binary asset file with these objects, [(path id, class id, values that are not empty)]. `files`: the names of the files that a reference's m_FileID counts, from 1."""
    import binary_writer
    from UnityPy.helpers.Tpk import get_typetree_node
    from UnityPy.helpers.TypeTreeHelper import write_typetree
    from UnityPy.helpers.UnityVersion import UnityVersion
    from UnityPy.streams import EndianBinaryWriter
    types, rows, data = [], [], bytearray()
    for path_id, class_id, values in objects:
        root = get_typetree_node(class_id, UnityVersion.from_str(UNITY))
        if class_id not in [c for c, _ in types]:
            types.append((class_id, root))
        w = EndianBinaryWriter(endian='<')
        write_typetree(filled(root, values), root, w)
        data += bytes(-len(data) % 8)
        rows.append((path_id, len(data), len(w.bytes), [c for c, _ in types].index(class_id)))
        data += w.bytes
    meta = UNITY.encode() + b'\0' + struct.pack('<i?i', 19, True, len(types))      # 19: built for Windows
    for class_id, root in types:
        meta += struct.pack('<i?h', class_id, False, -1) + bytes(16) + binary_writer.type_tree(root) + struct.pack('<i', 0)
    meta += struct.pack('<i', len(rows))
    for row in rows:
        meta += bytes(-(48 + len(meta)) % 4) + struct.pack('<qqIi', *row)
    meta += struct.pack('<ii', 0, len(files)) + b''.join(bytes(21) + name.encode() + b'\0' for name in files) + struct.pack('<i', 0) + b'\0'
    start_at = (48 + len(meta) + 15) // 16 * 16
    head = struct.pack('>IIIIB3x', 0, 0, 22, 0, 0) + struct.pack('>Iqqq', len(meta), start_at + len(data), start_at, 0)
    path.write_bytes(head + meta + bytes(start_at - len(head) - len(meta)) + data)


def small_game(folder):
    ref = lambda i: {'m_FileID': 0, 'm_PathID': i}
    data = folder / 'Probe_Data'
    (data / 'Managed').mkdir(parents=True)          # a Mono game has one; this one has no code
    serialized(data / 'globalgamemanagers', [(1, 141, {'scenes': ['Assets/Scenes/Main.unity'], 'm_Version': UNITY}), (2, 78, {}), (3, 129, {'companyName': 'Nobody', 'productName': 'Probe'})])
    serialized(data / 'globalgamemanagers.assets', [(1, 49, {'m_Name': 'note', 'm_Script': 'made by the smoke test\n'})])
    serialized(data / 'level0', [(3, 104, {}), (1, 1, {'m_Component': [{'component': ref(2)}], 'm_Name': 'Probe object', 'm_IsActive': True}),
                                 (2, 4, {'m_GameObject': ref(1), 'm_LocalRotation': {'x': 0.0, 'y': 0.0, 'z': 0.0, 'w': 1.0},
                                         'm_LocalPosition': {'x': 1.5, 'y': 0.0, 'z': 0.0}, 'm_LocalScale': {'x': 1.0, 'y': 1.0, 'z': 1.0}})])


def shader():
    """The smallest Direct3D 11 pixel program: a container with one chunk that only returns."""
    code = struct.pack('<III', 0x50, 3, 0x0100003E)
    chunk = b'SHEX' + struct.pack('<I', len(code)) + code
    return b'DXBC' + bytes(16) + struct.pack('<III', 1, 36 + len(chunk), 1) + struct.pack('<I', 36) + chunk


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors='replace')         # a Windows console cannot show every letter
    release, fixture, work = (Path(x).resolve() for x in sys.argv[1:4])
    app = release / 'app'
    sys.path.insert(0, str(app))
    check('runs on the Python in the release', release in Path(sys.executable).resolve().parents, sys.executable)
    for args in (['--help'], ['recover', '--help'], ['update', '--help'], ['package', '--help']):
        r = start(release, *args)
        check(' '.join(args), r.returncode == 0 and 'usage' in r.stdout.lower() or r.returncode == 0 and 'unity_extractor.py' in r.stdout, r.stdout + r.stderr)

    import UnityPy, fmod_toolkit, numpy, PIL.Image, texture2ddecoder, etcpak, astc_encoder  # noqa: E401,F401
    from UnityPy.export import Texture2DConverter  # noqa: F401
    check('packages load', True)
    from layouts import ShippedLayouts
    g = ShippedLayouts(UNITY)
    for dll in (app / 'bundled/ilspy/netstandard.dll', app / 'bundled/ilspy/System.Runtime.dll', app / 'bundled/ilspy/System.Private.CoreLib.dll', fixture / 'Game.dll'):      # a game brings its own .NET too
        g.load_dll(dll.read_bytes())
    # The first native error can cache the console handle. A second write through a stale handle can abort recovery.
    for name in ('Game.Missing', 'Game.OtherMissing'):
        try:
            g.get_nodes_up('Game', name)
        except AssertionError as error:
            check(f'missing script {name} is named', name in str(error), error)
        else:
            raise SystemExit('the generator found a nonexistent script')
    names = [n.m_Name for n in g.get_nodes_up('Game', 'Game.Gun').m_Children]
    check('layout generator reads an assembly', {'rounds', 'label'} <= set(names), names)

    sys.path.insert(0, str(app / 'il2cpp'))
    import machine
    try:
        read = machine.Disassembler('x64')(bytes.fromhex('8d047fc3'), 0x1000)
    except RuntimeError as error:
        read = error
    check('Il2Cpp machine code reader', read == [(0x1000, 3, 'lea', 'eax, [rdi + rdi*2]'), (0x1003, 1, 'ret', '')], read)

    exe = '.exe' if WINDOWS else ''
    r = subprocess.run([str(app / f'bundled/ilspy/ilspycmd{exe}'), '--disable-updatecheck', str(fixture / 'Game.dll')], capture_output=True, text=True, timeout=300)
    check('C# decompiler', r.returncode == 0 and 'class Gun' in r.stdout, r.stdout + r.stderr)
    work.mkdir(parents=True, exist_ok=True)
    (work / 'ret.dxbc').write_bytes(shader())
    r = subprocess.run([str(app / f'bundled/d3dasm/d3dasm{exe}'), str(work / 'ret.dxbc'), '--emit', 'hlsl', '-o', str(work / 'ret.hlsl')], capture_output=True, text=True, timeout=120)
    check('shader decompiler', r.returncode == 0 and 'main(' in (work / 'ret.hlsl').read_text(), r.stdout + r.stderr)

    sys.path[:0] = [str(app / 'shader_rebuild'), str(app / 'tests')]
    import dxil, dxil_samples, unity_shader  # noqa: E401
    given = os.environ.pop('DXIL_SPIRV', None)
    names = unity_shader.Parameters(buffers_srv={'_In': 0}, uavs={'_Out': 0})
    check('Direct3D 12 shader reader', app in (dxil.library_path() or Path()).parents and 'WaveActiveSum(' in dxil.Dxil(dxil_samples.COMPUTE, names).finish(), given)

    small_game(work / 'game')
    out = work / 'project'
    r = start(release, 'recover', work / 'game', out)
    scene = out / 'Assets/Scenes/Main.unity'
    report = out / 'recovery-report.json'
    check('recovery reports no problems', report.is_file() and not json.loads(report.read_text(encoding='utf-8'))['problems'], report.is_file() and report.read_text(encoding='utf-8'))
    check('recovers a small game', r.returncode == 0 and scene.is_file() and 'm_Name: Probe object' in scene.read_text(encoding='utf-8') and 'x: 1.5' in scene.read_text(encoding='utf-8'), r.stdout[-3000:] + r.stderr[-3000:])

    os.environ['UNITY_EXTRACTOR_WORKERS'] = 'spawn'             # as on Windows: several processes, which a game of this size does not get by itself
    r = start(release, 'recover', work / 'game', work / 'project2', '--jobs', '2')
    del os.environ['UNITY_EXTRACTOR_WORKERS']
    read = lambda folder: {p.relative_to(folder): p.read_bytes() for p in folder.rglob('*') if p.is_file() and p != folder / 'recovery-report.json'}
    check('several processes write the same', r.returncode == 0 and read(out) == read(work / 'project2'), r.stdout[-3000:] + r.stderr[-3000:])

    os.environ['PATH'] = os.pathsep.join([*map(str, sorted((app / 'bundled').iterdir())), os.environ.get('PATH', '')])      # as the start file does
    try:
        import app as window
        import tkinter as tk
        root = tk.Tk()
    except Exception as e:  # noqa: BLE001
        check('window', not (WINDOWS or os.environ.get('DISPLAY')), f'{type(e).__name__}: {e}')
        print('      (no display here: the window was not opened)')
    else:
        a = window.App(root)
        a.vars['game'].set(str(work / 'game'))
        for _ in range(100):
            root.update()
            if a.ready is not None:
                break
            root.after(100)
        a.check_recover()
        root.update()
        check('window opens and finds the Python packages', a.ready == [] and a.game, f'missing {a.ready}')
        check('window finds the programs beside it', a.found.get('d3dasm'), a.found)
        root.destroy()

    r = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', str(app / 'tests')], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=900)
    print(r.stderr[-1500:])
    check('unit tests', r.returncode == 0, r.stderr[-6000:])


if __name__ == '__main__':
    main()
