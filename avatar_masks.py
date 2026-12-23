#!/usr/bin/env python3
"""Give animator controller layers their avatar masks back.

The player compiles a layer's mask into the controller (m_BodyMask bits and m_SkeletonMask weights), and
exports drop it, so overlay layers move the whole body. This writes each mask as an AvatarMask, reusing
a project mask with the same content, and points the layer at it.
Usage: avatar_masks.py <game> <ExportedProject> <out dir>
"""
import collections, hashlib, re, sys, zlib
from pathlib import Path

import UnityPy

import compare_player_data as cpd
import project_files as pf

FULL = (0xffffffff, 0xffffffff, 0x7ffff)
# bit ranges of the compiled human mask, in the order of the editor's body part list
PARTS = [(0, 1), (1, 9), (10, 12), (22, 8), (30, 8), (38, 9), (47, 9), (60, 1), (61, 1), (56, 1), (57, 1), (58, 1), (59, 1)]


def body_parts(words):
    bits = words[0] | words[1] << 32 | words[2] << 64
    out = []
    for start, n in PARTS:
        part = bits >> start & (1 << n) - 1
        if part not in (0, (1 << n) - 1):
            raise ValueError(f'body part at bit {start} only partly set')
        out.append(int(part != 0))
    return out


def mask_text(name, parts, elements):
    q = lambda s: "'" + s.replace("'", "''") + "'" if re.search(r'''[:#'"\[\]{},&*!|>%@`]|^\s|\s$|^[-?]''', s) else s
    rows = ''.join(f'  - m_Path: {q(p)}'.rstrip() + f'\n    m_Weight: {w:g}\n' for p, w in elements)
    return '%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n--- !u!319 &31900000\nAvatarMask:\n  m_ObjectHideFlags: 0\n  m_CorrespondingSourceObject: {fileID: 0}\n' \
           f'  m_PrefabInstance: {{fileID: 0}}\n  m_PrefabAsset: {{fileID: 0}}\n  m_Name: {q(name)}\n  m_Mask: {"".join(f"{p:02x}000000" for p in parts)}\n' + \
           ('  m_Elements:\n' + rows if rows else '  m_Elements: []\n')


def content(text):
    el = re.findall(r"  - m_Path: ?(.*)\n    m_Weight: (.*)\n", text)
    return re.search(r'm_Mask: (\w*)', text)[1], {p.strip("'"): float(w) for p, w in el}


def main():
    game, project, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    have = {p.stem: (content(p.read_text(encoding='utf-8')), re.search(r'^guid: (\w+)', Path(f'{p}.meta').read_text(encoding='utf-8'), re.M)[1]) for p in (project / 'Assets').rglob('*.mask')}
    bone_names = {zlib.crc32(p.encode()): p for (c, _) in have.values() for p in c[1]}
    found = collections.defaultdict(list)
    for p in (project / 'Assets').rglob('*.controller'):
        found[re.search(r'(?m)^AnimatorController:\n(?:  .*\n)*?  m_Name: (.*)$', p.read_text(encoding='utf-8'))[1].strip('"\'')].append(p)
    data, shipped = cpd.data_dir(game), {}
    for src in [*sorted(data.glob('*.assets')), *sorted(data.rglob('*.bundle'))]:
        for o in UnityPy.load(str(src)).objects:
            if o.type.name != 'AnimatorController':
                continue
            t = o.read_typetree()
            tos, layers = {**bone_names, **dict(t['m_TOS'])}, [x['data'] for x in t['m_Controller']['m_LayerArray']]
            masks = [(tuple(l['m_BodyMask'].values()), tuple((e['m_PathHash'], e['m_Weight']) for e in l['m_SkeletonMask']['data']['m_Data'])) for l in layers]
            shipped.setdefault((t['m_Name'], tuple(tos[l['m_Binding']] for l in layers)), {}).setdefault(tuple(masks), tos)
    for (title, names), versions in sorted(shipped.items()):
        if all(m == (FULL, ()) for v in versions for m in v):
            continue
        if len(versions) > 1:
            print(f'{title}: {len(versions)} controllers of this name have different masks, left alone')
            continue
        (masks, tos), = versions.items()
        paths = {p: p.read_text(encoding='utf-8') for p in found[title]}
        paths = {p: t for p, t in paths.items() if re.findall(r'(?m)^  - serializedVersion: 5\n    m_Name: (.*)$', t) == list(names)}
        if not paths:
            print(f'{title}: no controller with these layers in the project')
        for i, (words, bones) in reversed([*enumerate(masks)]):
            if (words, bones) == (FULL, ()):
                continue
            parts = body_parts(words)
            lost = [h for h, _ in bones if h not in tos]
            if lost:
                raise SystemExit(f'{title}/{names[i]}: {len(lost)} bone paths unknown')
            name = f'{title}_{names[i]}'
            body = mask_text(name, parts, sorted((tos[h], w) for h, w in bones))
            me = content(body)
            same = [(n, g) for n, (c, g) in have.items() if c[0] == me[0] and {k: v for k, v in c[1].items() if k in me[1]} == me[1] and bool(c[1]) == bool(me[1])]
            if same:
                guid, how = same[0][1], f'project mask {same[0][0]}'
            else:
                rel = f'Assets/AvatarMask/{name}.mask'
                guid, how = pf.guid_for(rel), 'new mask'
                p = out / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(body, encoding='utf-8', newline='\n')
                Path(f'{p}.meta').write_text(f'fileFormatVersion: 2\nguid: {guid}\nNativeFormatImporter:\n  externalObjects: {{}}\n  mainObjectFileID: 31900000\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n', encoding='utf-8', newline='\n')
                have[name] = (me, guid)
            for p, text in paths.items():
                at = [*re.finditer(r'(?m)^    m_Mask: .*$', text)][i]
                new = f'    m_Mask: {{fileID: 31900000, guid: {guid}, type: 2}}'
                if '{fileID: 0}' in at[0]:                              # a mask the project already has stays
                    paths[p] = text[:at.start()] + new + text[at.end():]
                    print(f'{p.relative_to(project)} / {names[i]}: {sum(parts)} of {len(parts)} body parts, {len(bones)} bones, {sum(w > 0 for _, w in bones)} on -> {how}')
        for p, text in paths.items():
            if text != p.read_text(encoding='utf-8'):
                to = out / p.relative_to(project)
                to.parent.mkdir(parents=True, exist_ok=True)
                to.write_text(text, encoding='utf-8', newline='\n')


if __name__ == '__main__':
    main()
