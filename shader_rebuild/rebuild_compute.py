#!/usr/bin/env python3
"""Rebuild shipped compute shaders as editable .compute + HLSL project sources.

A compute shader kept as a native .asset holds only compiled code, which a Unity build discards and
recompiles from (absent) source, emitting empty kernels. Here each shipped kernel variant is turned
back into HLSL (DXBC by d3dasm, SPIR-V, GLSL and Metal by spirv.py and cross.py), named from the shader's own
reflection data (constant-buffer fields, textures, samplers, SRV and UAV buffers with bind points),
and written to `<name>_kernels/`. The .compute declares each kernel with a per-kernel define and the
kernels' keywords, and selects the recovered code for every shipped (kernel, keywords) variant.
"""
from __future__ import annotations

import hashlib
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cross  # noqa: E402
import dxil  # noqa: E402
import naming  # noqa: E402
import rebuild  # noqa: E402
import spirv  # noqa: E402
import unity_shader as us  # noqa: E402

# Unity's renderer numbers, best source first: Direct3D 11 and 12 (DXBC), Vulkan, OpenGL, Metal, OpenGL ES 3
RENDERERS = {2: 'DXBC', 18: 'DXBC', 21: 'SPIR-V', 17: 'GLSL', 16: 'Metal', 11: 'GLSL'}
UNSET = 0xffffffff


def params_for(variant: dict, unique: dict) -> us.Parameters:
    out = us.Parameters()
    for cb, index in zip(unique['cbs'], unique['cbVariantIndices']):
        src = variant['constantBuffers'][index]
        buf = us.ConstantBuffer(cb['name'], src['byteSize'])
        for p in src['params']:
            matrix = p['rowCount'] > 1
            buf.params[p['name']] = us.Param(name=p['name'], offset=p['offset'],
                                             kind=us.PARAM_TYPES.get(p['type'], 'float'),
                                             rows=p['rowCount'] if matrix else 1, cols=p['colCount'],
                                             array=p['arraySize'], matrix=matrix)
        out.buffers[cb['name']] = buf
        out.bindings[cb['name']] = cb['bindPoint']
    for t in unique['textures']:
        out.textures[t['name']] = dict(index=t['bindPoint'], sampler=t['samplerBindPoint'], dim=t['texDimension'],
                                       multisampled=False)
    for s in unique['builtinSamplers']:
        out.samplers[s['bindPoint']] = s['sampler']
    for b in unique['inBuffers']:
        out.buffers_srv[b['name']] = b['bindPoint']
    for u in unique['outBuffers']:
        out.uavs[u['name']] = u['bindPoint']
    return out


def keyword_condition(keywords: str, universe: list) -> str:
    on = set(keywords.split())
    terms = [f'defined({k})' if k in on else f'!defined({k})' for k in sorted(universe)]
    return ' && '.join(terms) if terms else '1'


def translate(variant: dict, unique: dict, language: str, widened: list) -> str:
    """The HLSL of a kernel that is not Direct3D code."""
    params = params_for(variant, unique)
    if language == 'SPIR-V':
        code = bytes(unique['code'])
        words = list(struct.unpack(f'<{len(code) // 4}I', code[:len(code) & ~3]))
        program = spirv.Vulkan(words, spirv.Names(params))
        widened.append(program.widened)
        return program.finish()
    if language == 'Metal':
        text = bytes(unique['code']).decode('latin1')
        if '#include <metal_stdlib>' not in text:
            raise rebuild.RebuildError('Metal code without its text')
        return cross.Metal(text, 'compute', tuple(unique['threadGroupSize'])).finish()
    program = cross.opengl(bytes(unique['code']).split(b'\0')[0].decode('latin1'))['compute']
    text = program.finish()
    # OpenGL joins texture and sampler: a texture read through several samplers has a joined name for each.
    # The record still knows the texture behind it and the inline sampler on its unit.
    inline = {s['bindPoint']: s['sampler'] for s in unique['builtinSamplers'] if s['sampler'] & UNSET != UNSET}
    for t in sorted(unique['textures'], key=lambda t: -len(t['generatedName'])):
        name = t['generatedName'] or t['name']
        name = name.removeprefix('hlslcc_zcmp')                     # a texture read with a comparison, declared without that mark
        joined = re.fullmatch(r'.+TEX_with_SMP(sampler\w+)', name)
        sampler = naming._sampler_name(inline[t['bindPoint']]) if t['bindPoint'] in inline else joined[1] if joined else None
        if sampler:
            text = re.sub(rf'(?<!\w)sampler{re.escape(name)}(?!\w)', sampler, text)
        if name != t['name']:
            text = re.sub(rf'(?<!\w){re.escape(name)}(?!\w)', t['name'], text)
    lines, seen = [], set()
    for line in text.split('\n'):
        if re.match(r'(Sampler\w*State|Texture\w+<\w+>) \w+;$', line):
            if line in seen:
                continue
            seen.add(line)
        lines.append(line)
    return '\n'.join(lines)


def kernels(variant: dict) -> list[dict]:
    """The kernels in the layout Unity has since 2022. 2020 and 2021 map each keyword string to a program of its own;
    before that a kernel is one program and has no keywords. Before 2022 a program's constant buffers are found by name."""
    named = {c['name']: i for i, c in reversed(list(enumerate(variant.get('constantBuffers', ()))))}
    out = []
    for k in variant['kernels']:
        if 'variantIndices' not in k:
            programs = list(k['variantMap']) if 'variantMap' in k else [('', k)]
            k = {'name': k['name'], 'uniqueVariants': [p for _, p in programs], 'variantIndices': [(combo, i) for i, (combo, _) in enumerate(programs)],
                 'globalKeywords': k.get('globalKeywords', []), 'localKeywords': k.get('localKeywords', [])}
        k['uniqueVariants'] = [u if 'cbVariantIndices' in u else {**u, 'cbVariantIndices': [named[c['name']] for c in u['cbs']]} for u in k['uniqueVariants']]
        out.append(k)
    return out


def rebuild_compute(tree: dict, target: Path, assets: Path, stamp: str | None) -> dict:
    """`stamp`: what identifies the d3dasm build, or None without one."""
    shipped = {v['targetRenderer']: v for v in tree['variants']}
    newer = {r for r, v in shipped.items() if RENDERERS.get(r) == 'DXBC' and any(dxil.is_dxil(bytes(u['code'])) for k in kernels(v) for u in k['uniqueVariants'])}
    usable = [r for r in RENDERERS if r in shipped and (stamp or r in newer or RENDERERS[r] != 'DXBC')]
    if not usable:
        raise rebuild.RebuildError(f'no usable compute code (renderers {sorted(shipped)}{"" if stamp else ", no d3dasm"})')
    variant, language = shipped[usable[0]], RENDERERS[usable[0]]
    variant = {**variant, 'kernels': kernels(variant)}
    name = tree['m_Name']
    folder_name = f'{target.stem}_kernels'
    folder = target.parent / folder_name
    files, lines, report, widened, needs, refused = {}, [], {'name': name, 'kernels': []}, [], set(), []
    keywords = sorted({k for kernel in variant['kernels'] for k in kernel['globalKeywords'] + kernel['localKeywords']})
    local = sorted({k for kernel in variant['kernels'] for k in kernel['localKeywords']})
    lines += [f'// {name}: rebuilt from the shipped game. Every kernel is the shipped {"DXIL" if usable[0] in newer else language}',
              '// turned back into HLSL, with its reflection names restored.', '']
    for kernel in variant['kernels']:
        lines.append(f'#pragma kernel {kernel["name"]} KERNEL_{kernel["name"]}')
    groups = {}
    for kernel in variant['kernels']:
        for combo, _ in kernel['variantIndices']:
            for k in combo.split():
                groups.setdefault('local' if k in local else 'global', set()).add(k)
    # the shipped compute keywords are exclusive per kernel (MicroVerse's _COUNT_n)
    for scope, kws in sorted(groups.items()):
        directive = '#pragma multi_compile_local' if scope == 'local' else '#pragma multi_compile'
        lines.append(f'{directive} _ ' + ' '.join(sorted(kws)))
    lines.append('')
    for i, kernel in enumerate(variant['kernels']):
        lines.append(f'#{"if" if i == 0 else "elif"} defined(KERNEL_{kernel["name"]})')
        universe = sorted(set(kernel['globalKeywords']) | set(kernel['localKeywords']))
        chosen = []
        made, wants, wide = {}, set(), []
        try:
            for combo, index in kernel['variantIndices']:
                unique = kernel['uniqueVariants'][index]
                code = bytes(unique['code'])
                if language == 'DXBC' and dxil.is_dxil(code):
                    program = dxil.Dxil(code, params_for(variant, unique))
                    wants.update(program.needs)
                    wide.append(program.widened)
                    named = program.finish()
                elif language == 'DXBC':
                    hlsl = rebuild.decompile(code, stamp)
                    named, _ = naming.name_program(hlsl, params_for(variant, unique))
                    named = cross.plain_elements(named)
                else:
                    named = translate(variant, unique, language, wide)
                header = (f'// {name}, kernel {kernel["name"]} for keywords [{combo}]\n'
                          f'// shipped {"DXIL" if dxil.is_dxil(code) else language} sha256 {hashlib.sha256(code).hexdigest()}; names from Unity\n')
                text = header + named.replace('// ===== shader #0 =====\n// Decompiled by d3dasm-decompiler.\n', '')
                text, count = re.subn(r'\bvoid (main|comp)\(', f'void {kernel["name"]}(', text)
                if count != 1:
                    raise rebuild.RebuildError(f'{kernel["name"]}: {count} entry points')
                key = hashlib.sha256(text.split('\n', 2)[2].encode()).hexdigest()[:16]
                fname = f'{kernel["name"]}_{key}.hlsl'
                made.setdefault(fname, text)
                chosen.append((combo, fname))
        except Exception as e:  # noqa: BLE001     one program that cannot be read costs its kernel, not the others
            refused.append((kernel['name'], f'{type(e).__name__} {e}'))
            lines += ['\t// This kernel was not recovered: it does nothing.', '\t[numthreads(1, 1, 1)]', f'\tvoid {kernel["name"]}() {{}}']
            continue
        files.update((k, v) for k, v in made.items() if k not in files)
        needs.update(wants)
        widened += wide
        for j, (combo, fname) in enumerate(chosen):
            lines.append(f'\t#{"if" if j == 0 else "elif"} {keyword_condition(combo, universe)}')
            lines.append(f'\t\t#include "{folder_name}/{fname}"')
        lines += ['\t#else', f'\t\t#include "{folder_name}/{chosen[0][1]}"', '\t#endif']
        report['kernels'].append({'name': kernel['name'], 'variants': len(chosen)})
    lines.append('#endif')
    if len(refused) == len(variant['kernels']):
        raise rebuild.RebuildError('; '.join(f'{n}: {why}' for n, why in refused[:3]) or 'no kernels')
    report['refused'] = refused
    if needs:
        at = lines.index('') + 1
        lines[at:at] = ['#pragma use_dxc', '#pragma require ' + ' '.join(sorted(needs))]
    folder.mkdir(parents=True, exist_ok=True)
    rel_folder = folder.relative_to(assets).as_posix()
    (folder.parent / (folder.name + '.meta')).write_text(rebuild.meta_folder(rebuild.guid_for(rel_folder)), encoding='utf-8', newline='\n')
    for existing in folder.glob('*.hlsl'):
        if existing.name not in files:
            existing.unlink()
            existing.with_name(existing.name + '.meta').unlink(missing_ok=True)
    for fname, text in files.items():
        (folder / fname).write_text(text, encoding='utf-8', errors='surrogateescape', newline='\n')
        (folder / (fname + '.meta')).write_text(rebuild.meta_include(rebuild.guid_for(f'{rel_folder}/{fname}')), encoding='utf-8', newline='\n')
    target.write_text('\n'.join(lines) + '\n', encoding='utf-8', errors='surrogateescape', newline='\n')
    report['programs'] = len(files)
    if any(widened):
        report['precision_widened'] = True
    return report

