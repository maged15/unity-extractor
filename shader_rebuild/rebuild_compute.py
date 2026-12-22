#!/usr/bin/env python3
"""Rebuild shipped compute shaders as editable .compute + HLSL project sources.

AssetRipper has no ComputeShader decompiler; its native .asset exports keep the compiled code, which a
Unity build discards and recompiles from (absent) source, emitting empty kernels. Here each shipped
kernel variant's DXBC is decompiled by d3dasm (proven equivalent), named from the ComputeShader's own
reflection data (constant-buffer fields, textures, samplers, SRV and UAV buffers with bind points),
and written to `<name>_kernels/`. The .compute declares each kernel with a per-kernel define and the
kernels' keywords, and selects the recovered code for every shipped (kernel, keywords) variant.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import naming  # noqa: E402
import rebuild  # noqa: E402
import unity_shader as us  # noqa: E402

D3D11_RENDERER = 2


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


def rebuild_compute(tree: dict, target: Path, assets: Path, stamp: str) -> dict:
    variant = next(v for v in tree['variants'] if v['targetRenderer'] == D3D11_RENDERER)
    name = tree['m_Name']
    folder_name = f'{target.stem}_kernels'
    folder = target.parent / folder_name
    files, lines, report = {}, [], {'name': name, 'kernels': []}
    keywords = sorted({k for kernel in variant['kernels'] for k in kernel['globalKeywords'] + kernel['localKeywords']})
    local = sorted({k for kernel in variant['kernels'] for k in kernel['localKeywords']})
    lines += [f'// {name}: rebuilt from the shipped game. Every kernel is the shipped',
              '// DXBC decompiled by d3dasm (proven equivalent) with its reflection names restored.', '']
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
        for combo, index in kernel['variantIndices']:
            unique = kernel['uniqueVariants'][index]
            code = bytes(unique['code'])
            hlsl = rebuild.decompile(code, stamp)
            named, _ = naming.name_program(hlsl, params_for(variant, unique))
            header = (f'// {name}, kernel {kernel["name"]} for keywords [{combo}]\n'
                      f'// shipped DXBC sha256 {hashlib.sha256(code).hexdigest()}; decompiled by d3dasm, names from Unity\n')
            text = header + named.replace('// ===== shader #0 =====\n// Decompiled by d3dasm-decompiler.\n', '')
            count = text.count('void main(')
            if count != 1:
                raise rebuild.RebuildError(f'{kernel["name"]}: {count} entry points')
            text = text.replace('void main(', f'void {kernel["name"]}(')
            key = hashlib.sha256(text.split('\n', 2)[2].encode()).hexdigest()[:16]
            fname = f'{kernel["name"]}_{key}.hlsl'
            files.setdefault(fname, text)
            chosen.append((combo, fname))
        for j, (combo, fname) in enumerate(chosen):
            lines.append(f'\t#{"if" if j == 0 else "elif"} {keyword_condition(combo, universe)}')
            lines.append(f'\t\t#include "{folder_name}/{fname}"')
        lines += ['\t#else', f'\t\t#include "{folder_name}/{chosen[0][1]}"', '\t#endif']
        report['kernels'].append({'name': kernel['name'], 'variants': len(chosen)})
    lines.append('#endif')

    folder.mkdir(parents=True, exist_ok=True)
    rel_folder = str(folder.relative_to(assets))
    (folder.parent / (folder.name + '.meta')).write_text(rebuild.meta_folder(rebuild.guid_for(rel_folder)))
    for existing in folder.glob('*.hlsl'):
        if existing.name not in files:
            existing.unlink()
            existing.with_name(existing.name + '.meta').unlink(missing_ok=True)
    for fname, text in files.items():
        (folder / fname).write_text(text)
        (folder / (fname + '.meta')).write_text(rebuild.meta_include(rebuild.guid_for(f'{rel_folder}/{fname}')))
    target.write_text('\n'.join(lines) + '\n')
    report['programs'] = len(files)
    return report

