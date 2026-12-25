"""Shaders that belong to a package, and the renderer settings of the Universal Render Pipeline.

A renderer and its PostProcessData name shaders that belong to the pipeline's code. A build has copies of them, which only go with the
version of the package that the game was made with. The recovered settings name the package's own, as the game's project did, so the
project also draws after Unity has moved it to a newer package. The same goes for every other shader of a package: version 14 of the pipeline
sets other keywords for shadows than version 10, so a copy from a game made with 10 draws none."""
import json, re
from pathlib import Path

import broken

RENDERER = 'de640fe3d0db1804a85f9fc8f5cadab6'                       # ForwardRendererData up to version 11, UniversalRendererData from 12 on
SHADERS = {'blitPS': 'c17132b1f77d20942aa75f8429c0f8bc', 'copyDepthPS': 'd6dae50ee9e1bfa4db75f19f99355220', 'samplingPS': '04c410c9937594faa893a11dceb85f7e',
           'stencilDeferredPS': 'e9155b26e1bc55942a41e518703fe304', 'fallbackErrorPS': 'e6e9a19c3678ded42a3bc431ebef7dbd', 'materialErrorPS': '5fd9a8feb75a4b5894c241777f519d4e',
           'coreBlitPS': '93446b5c5339d4f00b85c159e1159b7c', 'coreBlitColorAndDepthPS': 'd104b2fc1ca6445babb8e90b0758136b',
           'cameraMotionVector': 'c56b7e0d4c7cb484e959caeeedae9bbf', 'objectMotionVector': '7b3ede40266cd49a395def176e1bc486'}      # Unity fills in the others
ASSETS = {'postProcessData': '41439944d30ece34e96484bdb6645b55', 'xrSystemData': '60e1133243b97e347b653163a8c01b64'}


def renderer(text):
    """The file with the package's own resources in the settings of renderers; its other objects stay as they are."""
    return ''.join(map(one_renderer, re.split(r'(?m)^(?=--- )', text)))


def one_renderer(text):
    if not re.search(r'\n  m_Script: \{fileID: 11500000, guid: %s,' % RENDERER, text):
        return text
    block = '  shaders:\n' + ''.join(f'    {k}: {{fileID: 4800000, guid: {g}, type: 3}}\n' for k, g in SHADERS.items())
    text = re.sub(r'(?m)^  shaders:\n(    .*\n)*', lambda _: block, text)
    for k, g in ASSETS.items():
        text = re.sub(r'(?m)^  %s: \{fileID: 11400000, .*\}$' % k, lambda _: f'  {k}: {{fileID: 11400000, guid: {g}, type: 2}}', text)
    return text


def same_shader(table, kind, name, parts):
    """The GUID of a package's shader of that name, if it has all the properties (a compute shader: kernels) that the shipped one has."""
    guid, has = table.get(kind, {}).get(name, (None, ()))
    return guid if guid and set(parts) <= set(has) else None


def parts_of(kind, tree):
    """(name, properties or kernels) of a shipped shader."""
    if kind == 'compute':
        return tree['m_Name'], {k['name'] for v in tree.get('variants', ()) for k in v.get('kernels', ())}
    form = tree['m_ParsedForm']
    return form['m_Name'], {p['m_Name'] for p in form['m_PropInfo']['m_Props']}


def use_packages(r):
    """The project uses a package's shaders where it uses the package, not the copies in the game."""
    known = json.loads((Path(__file__).parent / 'package_shaders.json').read_text(encoding='utf-8'))
    used, todo = set(), list(r.code.packages if r.code else ())
    while todo:                                                          # with what those packages bring in
        p = todo.pop()
        if p not in used:
            used.add(p)
            todo += r.code.table.get(p, {}).get('needs', ())
    tables, moved, differ = {p: known[p] for p in sorted(used & known.keys())}, {}, []
    for f in list(r.files.values()) if tables else ():
        kind = {'.shader': 'shaders', '.compute': 'compute'}.get(Path(f.rel).suffix)
        if f.kind != 'raw' or not kind or not f.objects:
            continue
        at, pid = f.objects[0][:2]
        sf = r.b.side.env.get_cab(at) or r.b.side.file(at)
        tree = broken.tree(sf.objects[pid])
        if tree is None:
            continue
        name, parts = parts_of(kind, tree)
        guid = next((g for t in tables.values() if (g := same_shader(t, kind, name, parts))), None)
        if guid:
            moved[f.guid] = guid
            r.taken.discard(f.rel.lower())
            del r.files[f.guid]
        elif any(name in t.get(kind, ()) for t in tables.values()):
            differ.append(name)
    for k, (fid, guid, kind) in r.at.items():
        if guid in moved:
            r.at[k] = fid, moved[guid], kind
    if moved:
        r.stats['shaders of packages used instead of copies'] += len(moved)
    if differ:
        r.notes['shader differs from the one in its package, recovered copy used'] += differ
    return moved


def own_resources(project, files):
    """Does so for the renderers among the files (project paths). Returns the paths that changed."""
    done = []
    for rel in files:
        p = Path(project) / rel
        if not rel.endswith('.asset') or not p.is_file() or p.stat().st_size > 1 << 20:
            continue
        data = p.read_bytes()
        text = renderer(data.decode('utf-8')) if data.startswith(b'%YAML') and RENDERER.encode() in data else None
        if text is not None and text.encode() != data:
            p.write_bytes(text.encode())
            done.append(rel)
    return done
