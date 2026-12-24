"""The renderer settings of the Universal Render Pipeline.

A renderer and its PostProcessData name shaders that belong to the pipeline's code. A build has copies of them, which only go with the
version of the package that the game was made with. The recovered settings name the package's own, as the game's project did, so the
project also draws after Unity has moved it to a newer package."""
import re
from pathlib import Path

RENDERER = 'de640fe3d0db1804a85f9fc8f5cadab6'                       # ForwardRendererData up to version 11, UniversalRendererData from 12 on
SHADERS = {'blitPS': 'c17132b1f77d20942aa75f8429c0f8bc', 'copyDepthPS': 'd6dae50ee9e1bfa4db75f19f99355220', 'samplingPS': '04c410c9937594faa893a11dceb85f7e',
           'stencilDeferredPS': 'e9155b26e1bc55942a41e518703fe304', 'fallbackErrorPS': 'e6e9a19c3678ded42a3bc431ebef7dbd', 'materialErrorPS': '5fd9a8feb75a4b5894c241777f519d4e',
           'coreBlitPS': '93446b5c5339d4f00b85c159e1159b7c', 'coreBlitColorAndDepthPS': 'd104b2fc1ca6445babb8e90b0758136b',
           'cameraMotionVector': 'c56b7e0d4c7cb484e959caeeedae9bbf', 'objectMotionVector': '7b3ede40266cd49a395def176e1bc486'}      # Unity fills in the others
ASSETS = {'postProcessData': '41439944d30ece34e96484bdb6645b55', 'xrSystemData': '60e1133243b97e347b653163a8c01b64'}


def renderer(text):
    """The settings of a renderer with the package's own resources, or None for any other file."""
    if not re.search(r'\n  m_Script: \{fileID: 11500000, guid: %s,' % RENDERER, text):
        return None
    block = '  shaders:\n' + ''.join(f'    {k}: {{fileID: 4800000, guid: {g}, type: 3}}\n' for k, g in SHADERS.items())
    text = re.sub(r'(?m)^  shaders:\n(    .*\n)*', lambda _: block, text)
    for k, g in ASSETS.items():
        text = re.sub(r'(?m)^  %s: \{fileID: 11400000, .*\}$' % k, lambda _: f'  {k}: {{fileID: 11400000, guid: {g}, type: 2}}', text)
    return text


def own_resources(project, files):
    """Does so for the renderers among the files (project paths). Returns the paths that changed."""
    done = []
    for rel in files:
        p = Path(project) / rel
        if not rel.endswith('.asset') or not p.is_file() or p.stat().st_size > 1 << 20:
            continue
        data = p.read_bytes()
        text = renderer(data.decode('utf-8')) if data.startswith(b'%YAML') and RENDERER.encode() in data else None
        if text and text.encode() != data:
            p.write_bytes(text.encode())
            done.append(rel)
    return done
