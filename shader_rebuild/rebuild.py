#!/usr/bin/env python3
"""Rebuild shipped shaders as editable ShaderLab + HLSL project sources.

For each shipped shader: the ShaderLab structure comes from its parsed form (shaderlab.py), each
pass's keyword plan from its shipped variants (plan.py), and every shipped program is decompiled by
d3dasm -- whose output is proven semantically equivalent to the original by recompiling it and
executing both in its reference interpreter -- then given Unity's parameter names (naming.py) so the
engine binds it. Programs live one per file in `<shader>_programs~/`, selected per stage and keyword
combination from the .shader, which keeps its GUID so materials bind unchanged.

The shipped keyword combinations of every rebuilt pass go to a whitelist the editor build stripper
(VanillaVariantStripper.cs) enforces, so a plain Unity build compiles exactly the shipped variants.
"""
from __future__ import annotations

import struct
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import UnityPy

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cross  # noqa: E402
import gl_depth  # noqa: E402
import naming  # noqa: E402
import plan as planning  # noqa: E402
import shaderlab as sl  # noqa: E402
import unity_shader as us  # noqa: E402

D3DASM = Path(os.environ.get('D3DASM') or shutil.which('d3dasm') or HERE / 'd3dasm')
CACHE = Path(os.environ.get('SHADER_CACHE') or Path.home() / '.cache/unity-extractor/shaders')
UnityPy.config.FALLBACK_UNITY_VERSION = '2022.3.62f2'
PREFIX = {'progVertex': 'vs', 'progFragment': 'ps', 'progGeometry': 'gs', 'progHull': 'hs',
          'progDomain': 'ds'}


# A subshader may not be empty in source; it is in a build when all its passes were only for the editor. This one is left out of builds too.
EDITOR_ONLY = ['\t\tPass', '\t\t{', '\t\t\tName "SceneSelectionPass"', '\t\t\tTags { "LightMode"="SceneSelectionPass" }', '\t\t\tColorMask 0', '\t\t\tZWrite Off', '\t\t}']

CUBE_SHADOWS = '''#if !defined(SHADER_API_D3D11) && defined(SHADER_STAGE_FRAGMENT) // OpenGL, Vulkan and Metal lack this lookup for cube maps
#define SampleCmpLevelZero SampleCmp
#endif
'''


def cube_shadows(text: str) -> str:
    return CUBE_SHADOWS + text if re.search(r'^TextureCube\w*<[^;]*> (\w+)[^;]*;(?=[\s\S]*\b\1\.SampleCmpLevelZero\()', text, re.M) else text


PLAIN_BUFFERS = '''#if defined(SHADER_API_D3D11)
#define BUFFER(name, slot) cbuffer name : register(slot) {
#define AT(place) : packoffset(place)
#define END_BUFFER };
#else // OpenGL and Vulkan want a buffer laid out the same in all programs of a pass, and these hold only what each uses
#define BUFFER(name, slot)
#define AT(place)
#define END_BUFFER
#endif
'''
# Unity's newer compiler puts loose constants of all programs of a pass into one buffer on Vulkan: each gets its own instead
STAGE_BUFFERS = '''#elif defined(UNITY_COMPILER_DXC)
#if defined(SHADER_STAGE_FRAGMENT)
#define BUFFER(name, slot) cbuffer name##_fragment : register(slot) {
#elif defined(SHADER_STAGE_GEOMETRY)
#define BUFFER(name, slot) cbuffer name##_geometry : register(slot) {
#elif defined(SHADER_STAGE_DOMAIN)
#define BUFFER(name, slot) cbuffer name##_domain : register(slot) {
#elif defined(SHADER_STAGE_HULL)
#define BUFFER(name, slot) cbuffer name##_hull : register(slot) {
#else
#define BUFFER(name, slot) cbuffer name##_program : register(slot) {
#endif
#define AT(place) : packoffset(place)
#define END_BUFFER };
'''
BUFFER_BLOCK = re.compile(r'^cbuffer (?!UnityInstancing)(\w+) : register\((b\d+)\)\n\{\n((?:    (?!struct\b)[^\n]* : packoffset\([\w.]+\);\n)+)\};$', re.M)


def plain_buffers(text: str, newer: bool = False) -> str:
    text, n = BUFFER_BLOCK.subn(lambda m: f'BUFFER({m[1]}, {m[2]})\n' + re.sub(r' : packoffset\(([\w.]+)\);\n', r' AT(\1);\n', m[3]) + 'END_BUFFER', text)
    return (PLAIN_BUFFERS.replace('#else', STAGE_BUFFERS + '#else', 1) if newer else PLAIN_BUFFERS) + text if n else text


class RebuildError(Exception):
    pass


def _tool_stamp() -> str:
    return hashlib.sha256(D3DASM.read_bytes()).hexdigest()[:12]


def without_names(dxbc: bytes) -> bytes:
    """The program without its reflection chunk. Only shaders built with debug symbols still have one, and names
    from there would be used instead of the plain registers that `naming` replaces with Unity's own names."""
    count = struct.unpack_from('<I', dxbc, 28)[0]
    chunks = [dxbc[at:at + 8 + struct.unpack_from('<I', dxbc, at + 4)[0]] for at in struct.unpack_from(f'<{count}I', dxbc, 32)]
    if any(c[:4] == b'DXIL' for c in chunks):          # the same container, with LLVM bitcode inside
        raise RebuildError('a DXIL program where bytecode of shader model 4 or 5 was expected')
    kept = [c for c in chunks if c[:4] not in (b'RDEF', b'SDBG', b'SPDB', b'STAT')]
    if len(kept) == count:
        return dxbc
    offsets, at = [], 32 + 4 * len(kept)
    for c in kept:
        offsets.append(at)
        at += len(c)
    return dxbc[:24] + struct.pack(f'<II{len(kept)}I', at, len(kept), *offsets) + b''.join(kept)


def plain_loops(text: str) -> str:
    """Without the `continue`s after which nothing of the loop's turn is left anyway. Unity's translator to GLSL and SPIR-V writes
    broken code for some of them; the program is the same without. Braces are on lines of their own, as d3dasm writes them."""
    lines = text.split('\n')
    code = [x.strip() for x in lines]
    opened, stack = {}, []                              # line of a `}` -> line of its `{`
    for i, x in enumerate(code):
        if x == '{':
            stack.append(i)
        elif x.startswith('}') and stack:
            opened[i] = stack.pop()
    closes = {a: b for b, a in opened.items()}

    def last(i):
        j = i + 1
        while j < len(code):
            if not code[j]:
                j += 1
                continue
            if j not in opened:
                return False
            head = code[opened[j] - 1]
            if re.match(r'(\[\w+(\(\w+\))?\] )?(while|for)\b|do$', head):
                return True
            if not (head.startswith(('if', 'else')) or head == '{' or head.endswith((';', '}'))):
                return False                            # a switch or one of its cases: it would fall through
            j += 1
            while j < len(code) and code[j].startswith('else'):     # the other ways of the same `if`
                j = closes.get(j + 1, len(code)) + 1
        return False
    return '\n'.join(x for i, x in enumerate(lines) if code[i] != 'continue;' or not last(i))


def decompile(dxbc: bytes, stamp: str) -> str:
    dxbc = without_names(dxbc)
    if stamp is None:
        raise RebuildError('Direct3D 11 programs need d3dasm')
    sha = hashlib.sha256(dxbc).hexdigest()
    folder = CACHE / stamp
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f'{sha}.hlsl'
    if not out.exists():
        src, part = folder / f'{sha}.{os.getpid()}.dxbc', folder / f'{sha}.{os.getpid()}.part'   # other workers may be at the same program
        try:
            src.write_bytes(dxbc)
            result = subprocess.run([str(D3DASM), str(src), '--emit', 'hlsl', '-o', str(part)],
                                    capture_output=True, encoding='utf-8', errors='replace', timeout=120)
            if result.returncode:
                raise RebuildError(f'd3dasm failed on {sha}: {result.stderr[:300]}')
            os.replace(part, out)
        finally:
            src.unlink(missing_ok=True)
            part.unlink(missing_ok=True)
    text = out.read_text(encoding='utf-8')
    if 'not decompiled' in text:
        raise RebuildError(f'{sha[:12]}: ' + re.search(r'not decompiled: (.*)', text).group(1))
    return plain_loops(text)


READ_MODE = re.compile(r'\b(nointerpolation|noperspective centroid|noperspective sample|noperspective|centroid|sample) \w+ _i\w+ : (\w+)')


def interpolated(text: str, readers) -> str:
    """The program in front of the fragment program, its outputs interpolated as `readers`, the fragment programs, declare
    them. Only values of one mode share a register and a compiled output says none, so fxc would pack them in another way
    than the next stage reads them."""
    modes = {}
    for reader in readers:
        for mode, semantic in READ_MODE.findall(reader):
            modes.setdefault(semantic, set()).add(mode)
    for semantic, found in modes.items():
        if len(found) == 1 and not semantic.startswith('SV_'):          # a system value has its own register
            text = re.sub(rf'(?<!\w)(?:nointerpolation )?((?:min\d+)?(?:float|int|uint)[234]? _o\w+ : {semantic})\b', rf'{min(found)} \1', text)
    return text


def loose_patch_function(text: str) -> str:
    """The patch constant function without `precise` outside Direct3D: the converter Unity uses for Vulkan and OpenGL keeps
    such registers inside the first of the pieces fxc cuts the function into, and the others read them there. The Vulkan code
    is invalid then, and a graphics driver can crash on it."""
    at = re.search(r'^HsConstants constants\(', text, re.M)
    if not at or 'precise ' not in text[at.start():]:
        return text
    return (text[:at.start()] + '#if !defined(SHADER_API_D3D11) // the code Unity makes for Vulkan is invalid with it\n#define precise\n#endif\n'
            + text[at.start():].rstrip('\n') + '\n#undef precise\n')


def body(text: str, stage: str, header: str) -> str:
    entry = sl.ENTRY[stage]
    text = re.sub(r'^// ===== shader #0 =====\n// Decompiled by d3dasm-decompiler\.\n', '', text)
    text = loose_patch_function(text)
    # hull entries return their control point (HsControlPoint, or HsInput when pass-through)
    text, n = re.subn(r'\b(void|HsControlPoint|HsInput) main\(', lambda m: f'{m.group(1)} {entry}(', text)
    if n != 1:
        raise RebuildError(f'expected one entry point, found {n}')
    text = text.replace('"main"', f'"{entry}"')  # hull patch-constant attribute references
    return header + text


def meta_folder(guid: str) -> str:
    return (f'fileFormatVersion: 2\nguid: {guid}\nfolderAsset: yes\nDefaultImporter:\n  externalObjects: {{}}\n'
            f'  userData: \n  assetBundleName: \n  assetBundleVariant: \n')


def meta_include(guid: str) -> str:
    return (f'fileFormatVersion: 2\nguid: {guid}\nShaderIncludeImporter:\n  externalObjects: {{}}\n'
            f'  userData: \n  assetBundleName: \n  assetBundleVariant: \n')


def meta_shader(guid: str) -> str:
    return (f'fileFormatVersion: 2\nguid: {guid}\nShaderImporter:\n  externalObjects: {{}}\n'
            f'  defaultTextures: []\n  nonModifiableTextures: []\n  preprocessorOverride: 0\n'
            f'  userData: \n  assetBundleName: \n  assetBundleVariant: \n')


def guid_for(path: str) -> str:
    return hashlib.md5(('unity-extractor/' + path).encode()).hexdigest()


def is_translated(plan) -> bool:
    """Whether the programs of a pass are translated, not decompiled from Direct3D 11 bytecode."""
    return any(v.program is not None for vs in plan.stages.values() for v in vs)


def linked(plan) -> tuple[dict, dict]:
    """({stage: [(keywords, all keywords they are picked from, variant, text)]}, {stage: fallback text}) of translated programs.
    The varyings between stages are agreed for each keyword combination by itself, so a program carries only what its partners there
    use: all of a pass together can be more than a geometry program may write. A program that comes out the same in every combination
    of its stage's keywords is picked by those, else by the whole combination."""
    own = {s: {} for s in plan.stages}
    for s, variants in plan.stages.items():
        for v in variants:
            own[s].setdefault(v.keywords, v)
    every = set().union(*plan.relevant.values())
    written, texts, fallback = {}, {s: {} for s in plan.stages}, {}
    for combo in sorted(plan.combos, key=sorted):
        here = {s: own[s][combo & plan.relevant[s]] for s in plan.stages}
        key = tuple(id(v.program) for v in here.values())
        if key not in written:
            shared = cross.links({us.STAGE_NAMES[s]: [v.program] for s, v in here.items()})
            written[key] = {s: v.program.finish(shared) for s, v in here.items()}
        for s, v in here.items():
            texts[s].setdefault(v.keywords, {})[combo] = written[key][s]
            fallback.setdefault(s, written[key][s])            # of one combination for all stages, so they fit each other
    out = {}
    for s, groups in texts.items():
        out[s] = []
        for keywords, by_combo in groups.items():
            if len(set(by_combo.values())) == 1:
                out[s].append((keywords, plan.relevant[s], own[s][keywords], next(iter(by_combo.values()))))
            else:
                out[s] += [(combo, every, own[s][keywords], text) for combo, text in by_combo.items()]
    return out, fallback


def other_apis_only(form: dict, plans: dict) -> set:
    """Subshaders whose passes all lack programs for the graphics API the shader is rebuilt from: they are for other APIs (`#pragma
    exclude_renderers`). Written without programs they would draw nothing, and Unity takes the first subshader that it can."""
    own = {si: [plans[(si, pi)] is not None for pi, p in enumerate(ss['m_Passes']) if p['m_Type'] == 0] for si, ss in enumerate(form['m_SubShaders'])}
    if not any(map(any, own.values())):
        return set()
    return {si for si, x in own.items() if x and not any(x)}


def rebuild(tree: dict, shader_path: Path, assets: Path, stamp: str, more=(), visible=False) -> dict:
    """Write `shader_path` (.shader) and its programs folder. Returns the whitelist entry.
    `more`: other copies of the shader in the game, which may hold variants this one lacks.
    `visible`: the folder is called `_programs`, and Unity imports every program as an asset of its own."""
    failed = []
    for platform in us.platforms(tree):
        try:
            return rebuild_from(tree, shader_path, assets, stamp, platform, [t for t in more if platform in us.platforms(t)], visible)
        except Exception as e:  # noqa: BLE001
            failed.append(f'{us.PLATFORMS[platform]}: {type(e).__name__} {e}')
    raise RebuildError('; '.join(failed) or f'no programs for a known graphics API ({tree["platforms"]})')


def rebuild_from(tree: dict, shader_path: Path, assets: Path, stamp: str, platform: int, more=(), visible=False) -> dict:
    pf = tree['m_ParsedForm']
    blob = us.ShaderBlob(tree, platform)
    api = us.PLATFORMS[platform]
    names, flags = us.keywords(pf)
    more = [(us.ShaderBlob(t, platform), t['m_ParsedForm']) for t in more]
    stem = shader_path.stem
    folder_name = f'{stem}_programs' + ('' if visible else '~')      # Unity leaves folders ending in ~ alone
    folder = shader_path.parent / folder_name
    files: dict[str, str] = {}
    lines = [f'Shader {sl.quote(pf["m_Name"])}', '{']
    at = len(lines)
    lines += ['\t// Rebuilt from the shipped game: every program is the shipped Direct3D code',
              '\t// decompiled by d3dasm (proven equivalent) with Unity\'s parameter names restored.'] if platform == us.D3D11 else \
             [f'\t// Rebuilt from the shipped game: every program is translated from the shipped {api} code.']
    lines += ['\tProperties', '\t{'] + [f'\t\t{sl.prop_line(p)}' for p in pf['m_PropInfo']['m_Props']] + ['\t}']
    if not visible:                          # Unity's cache of compiled shaders does not see the programs; editor/ShaderPrograms.cs changes this number after an edit
        lines += ['\tHLSLINCLUDE', '\t#define PROGRAMS_VERSION 0', '\tENDHLSL']
    whitelist = {'name': pf['m_Name'], 'passes': []}
    plans = {}
    for si, ss in enumerate(pf['m_SubShaders']):
        for pi, p in enumerate(ss['m_Passes']):
            if p['m_Type'] == 0:
                plans[(si, pi)] = planning.plan_pass(blob, p, names, flags, [(b, q['m_SubShaders'][si]['m_Passes'][pi], *us.keywords(q)) for b, q in more])
    newer = [is_translated(pl) for pl in plans.values() if pl]
    if platform == us.D3D11 and any(newer):
        lines[at:at + 2] = ['\t// Rebuilt from the shipped game: ' + ('every program is translated from the shipped Direct3D 12 code (DXIL).' if all(newer) else
                            'the programs are the shipped Direct3D code, decompiled by d3dasm or, for Direct3D 12 (DXIL), translated.')]
    used = set().union(*[set().union(*pl.combos) | pl.defined for pl in plans.values() if pl])
    every = dict(zip(names, flags))
    for _, q in more:
        every = {**dict(zip(*us.keywords(q))), **every}
    unused = planning.unused_keyword_declarations([*every], [*every.values()], used)
    elsewhere = other_apis_only(pf, plans)
    written = -1
    for si, ss in enumerate(pf['m_SubShaders']):
        if si in elsewhere:
            continue
        written += 1
        lines += ['\tSubShader', '\t{']
        tag = sl.tags_line(ss['m_Tags'])
        if tag:
            lines.append(f'\t\t{tag}')
        if ss['m_LOD']:
            lines.append(f'\t\tLOD {ss["m_LOD"]}')
        if not ss['m_Passes']:
            lines += EDITOR_ONLY
        for pi, p in enumerate(ss['m_Passes']):
            if p['m_Type'] == 1:
                lines.append(f'\t\tUsePass {sl.quote(p["m_UseName"])}')
                continue
            state = p['m_State']
            inner = []
            if state['m_Name']:
                inner.append(f'Name {sl.quote(state["m_Name"])}')
            tag = sl.tags_line(state['m_Tags']) or sl.tags_line(p['m_Tags'])
            if tag:
                inner.append(tag)
            if state['m_LOD']:
                inner.append(f'LOD {state["m_LOD"]}')
            inner += sl.state_lines(state)
            if p['m_Type'] == 2:
                grab = f'GrabPass {{ {sl.quote(p["m_TextureName"]) if p["m_TextureName"] else ""} }}'
                lines.append(f'\t\t{grab}')
                continue
            plan = plans[(si, pi)]
            if plan is not None:
                inner += ['', 'HLSLPROGRAM']
                inner += [f'#pragma {sl.PRAGMA[s]} {sl.ENTRY[s]}' for s in plan.stages]
                instanced = any(getattr(v.program, 'instances', 1) > 1 for v in plan.stages.get('progGeometry', ()))     # shader model 5
                inner += (['#pragma target 5.0'] if instanced or plan.stages.get('progHull') else plan.targets) + plan.declarations + unused
                unused = []
                first = True
                translated, fallback = linked(plan) if is_translated(plan) else ({}, {})
                for stage, variants in sorted(plan.stages.items(), key=lambda s: s[0] == 'progVertex'):       # last: with `use_dxc` on Vulkan its macro is there in every stage
                    inner.append(f'#{"if" if first else "elif"} defined({sl.STAGE_MACRO[stage]})')
                    first = False
                    chosen = {}

                    def store(v, named):
                        header = (f'// {pf["m_Name"]}, pass {si}.{pi} {state["m_Name"] or ""} {stage[4:].lower()} '
                                  f'program for keywords [{" ".join(sorted(v.keywords))}]\n'
                                  + (f'// shipped DXBC sha256 {v.digest}; decompiled by d3dasm, names from Unity\n' if v.program is None else
                                     f'// translated from {"Direct3D 12" if platform == us.D3D11 else api} code, sha256 {v.digest}\n'))
                        text = body(named, stage, header) if v.program is None else header + named
                        key = hashlib.sha256(text.split('\n', 2)[2].encode()).hexdigest()[:16]
                        fname = f'{PREFIX[stage]}_{key}.hlsl'
                        files.setdefault(fname, text)
                        return fname

                    for keywords, relevant, v, named in translated.get(stage, ()):
                        chosen.setdefault((keywords, frozenset(relevant)), store(v, named))
                    feeds = not translated and stage == next((s for s in ('progGeometry', 'progDomain', 'progVertex') if s in plan.stages), None)
                    readers = [decompile(v.dxbc, stamp) for v in plan.stages.get('progFragment', ())] if feeds else []
                    for v in variants if not translated else ():
                        named, report = naming.name_program(decompile(v.dxbc, stamp), v.params)
                        named = cube_shadows(plain_buffers(interpolated(named, readers)))
                        chosen.setdefault((v.keywords, frozenset(plan.relevant[stage])), store(v, named))
                    for i, ((kws, relevant), fname) in enumerate(sorted(chosen.items(), key=lambda kv: sorted(kv[0][0]))):
                        inner.append(f'\t#{"if" if i == 0 else "elif"} {planning.condition(kws, relevant)}')
                        inner.append(f'\t\t#include "{folder_name}/{fname}"')
                    inner.append('\t#else')
                    last = store(variants[0], fallback[stage]) if fallback else next(iter(chosen.values()))
                    inner.append(f'\t\t#include "{folder_name}/{last}"')
                    inner.append('\t#endif')
                inner += ['#endif', 'ENDHLSL']
                whitelist['passes'].append({'subshader': written, 'pass': pi,
                                            'combos': sorted(' '.join(sorted(c)) for c in plan.combos),
                                            'shader_feature': plan.shader_feature,
                                            'lightmode': dict(state['m_Tags']['tags']).get('LIGHTMODE', '')})
            lines += ['\t\tPass', '\t\t{'] + [f'\t\t\t{x}' if x else '' for x in inner] + ['\t\t}']
        lines.append('\t}')
    depth = sorted(blob.__dict__.get('depth_notes', ()))
    if depth:
        lines.insert(2, f'\t// Only OpenGL draws all of this shader: the OpenGL code it comes from has a depth use that was not recognised ({"; ".join(depth)}).')
        whitelist['depth_not_recognised'] = depth
    elif platform not in (us.GLCORE, us.GLES3, us.GLES2):       # D3D, Vulkan and Metal all reverse depth
        uses = sorted(set().union(*map(gl_depth.one_way, files.values())))
        if uses:
            lines.insert(2, f'\t// Made for a reversed depth buffer. OpenGL and OpenGL ES draw it differently: it uses {", ".join(uses)}.')
            whitelist['reversed_depth_only'] = uses
    if any(getattr(v.program, 'widened', False) for plan in plans.values() if plan is not None for vs in plan.stages.values() for v in vs):
        lines.insert(2, '\t// Not all reduced precision comes back: some values that the shipped code takes as reduced are computed at full precision.')
        whitelist['precision_widened'] = True
    if platform in (us.GLCORE, us.GLES3, us.GLES2) and any(map(cross.sampled_twice, files.values())):
        lines.insert(2, '\t// Direct3D, Vulkan and Metal may draw this differently: the shipped OpenGL code names no sampler states, and it samples a\n'
                        '\t// texture twice in the same way, as only two different states would. Both take the state of the texture here.')
        whitelist['sampler_states_lost'] = True
    turned = sorted(set().union(*(gl_depth.fixed_direction(x, platform in (us.GLCORE, us.GLES3, us.GLES2)) for x in files.values())))
    if turned:
        other = 'Direct3D, Vulkan and Metal' if platform in (us.GLCORE, us.GLES3, us.GLES2) else 'OpenGL and OpenGL ES'
        lines.insert(2, f'\t// {other} may draw this upside down: the compiler fixed which way textures run. It has {", ".join(turned)}.')
        whitelist['fixed_texture_direction'] = turned
    if pf['m_FallbackName']:
        lines.append(f'\tFallback {sl.quote(pf["m_FallbackName"])}')
    for dep in pf['m_Dependencies']:  # {'from': 'BaseMapShader', 'to': 'Hidden/..._Base...'}
        lines.append(f'\tDependency {sl.quote(dep["from"])} = {sl.quote(dep["to"])}')
    if pf['m_CustomEditorName']:
        lines.append(f'\tCustomEditor {sl.quote(pf["m_CustomEditorName"])}')
    for entry in pf.get('m_CustomEditorForRenderPipelines', ()):       # since Unity 2021.2
        lines.append(f'\tCustomEditorForRenderPipeline {sl.quote(entry["customEditorName"])} '
                     f'{sl.quote(entry["renderPipelineType"])}')
    lines.append('}')

    folder.mkdir(parents=True, exist_ok=True)
    rel_folder = folder.relative_to(assets).as_posix()
    if visible:
        (folder.parent / (folder.name + '.meta')).write_text(meta_folder(guid_for(rel_folder)), encoding='utf-8', newline='\n')
    for existing in folder.glob('*.hlsl'):
        if existing.name not in files:
            existing.unlink()
            existing.with_name(existing.name + '.meta').unlink(missing_ok=True)
    for fname, text in files.items():
        (folder / fname).write_text(text, encoding='utf-8', errors='surrogateescape', newline='\n')
        if visible:
            (folder / (fname + '.meta')).write_text(meta_include(guid_for(f'{rel_folder}/{fname}')), encoding='utf-8', newline='\n')
    shader_path.write_text('\n'.join(lines) + '\n', encoding='utf-8', errors='surrogateescape', newline='\n')
    whitelist['programs'] = len(files)
    whitelist['api'] = api
    return whitelist
