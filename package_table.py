#!/usr/bin/env python3
"""Build package_scripts.json: which Unity package an assembly comes from, and the GUID of every script in it.

A recovered project uses real packages instead of decompiled copies of them, so references must carry
the GUIDs the packages' own .meta files have. They do not change between versions of a package.
Usage: package_table.py [--manifest manifest.json] <package folder> [<package folder> ...] <out.json>
       package_table.py --later <package folder> [<package folder> ...] <out.json>
       --later: adds newer versions of packages to a table that is there; it then says from which version an assembly is known
       package_table.py --shaders <package folder> [<package folder> ...] <out.json>
       --shaders: package_shaders.json instead, the same for the shaders and compute shaders
       --manifest: take the address of packages that come from git, not from Unity's registry
       (a package folder holds one folder per package: Library/PackageCache, BuiltInPackages)
"""
import json, re, sys
from pathlib import Path

GUID = re.compile(r'^guid: ([0-9a-f]{32})', re.M)
SPACE = re.compile(r'^[ \t]*namespace\s+([^\s;{]+)', re.M)                     # not \w: it lacks the combining marks of names
TYPE = re.compile(r'^[ \t]*(?:\[[^\]\n]*\]\s*)*(?:(?:public|internal|private|protected|abstract|sealed|static|partial|unsafe|readonly|new)\s+)*(?:class|struct|interface|record)\s+([^\s<>:;,.(){}\[\]=]+)', re.M)


def guid_of(path):
    meta = Path(f'{path}.meta')
    m = GUID.search(meta.read_text(encoding='utf-8', errors='replace')) if meta.exists() else None
    return m[1] if m else None


def package(folder):
    """{assembly: {class: guid}} of one package, plus its precompiled libraries: {dll name: guid}."""
    owners, sources, dlls = {}, {}, {}
    for f in folder.rglob('*'):
        if any(part.endswith('~') for part in f.relative_to(folder).parts):
            continue
        if f.suffix == '.asmdef':
            d = json.loads(f.read_text(encoding='utf-8-sig'))
            if d.get('includePlatforms') != ['Editor']:
                owners[f.parent] = d['name']
            else:
                owners[f.parent] = None
        elif f.suffix == '.asmref':
            owners[f.parent] = json.loads(f.read_text(encoding='utf-8-sig'))['reference']
        elif f.suffix == '.dll':
            dlls[f.name] = guid_of(f)
    for f in folder.rglob('*.cs'):
        if any(part.endswith('~') for part in f.relative_to(folder).parts):
            continue
        at = next((p for p in f.parents if p in owners), None)
        name, g = owners.get(at), guid_of(f)
        if not name or not g:
            continue
        t = f.read_text(encoding='utf-8-sig', errors='replace')
        t = re.sub(r'/\*.*?\*/', '', t, flags=re.S)
        ns = SPACE.search(t)
        table = sources.setdefault(name, {})
        for c in dict.fromkeys(TYPE.findall(t)):
            full = (ns[1] + '.' if ns else '') + c
            if full not in table or f.stem == c:
                table[full] = g
    return sources, {k: v for k, v in dlls.items() if v}


NAMED = re.compile(r'^\s*Shader\s*"([^"]+)"', re.M)
KERNEL = re.compile(r'^\s*#pragma\s+kernel\s+(\w+)', re.M)
PROPERTY = re.compile(r'^\s*(?:\[[^\n]*?\]\s*)*(\w+)\s*\(\s*"', re.M)


def shaders(folder):
    """{name: [guid, its properties]} of the shaders in one package; a compute shader has its file's name and its kernels."""
    out = {}
    for f in sorted(folder.rglob('*')):
        if f.suffix not in ('.shader', '.compute') or any(part.endswith('~') for part in f.relative_to(folder).parts) or not guid_of(f):
            continue
        if f.suffix == '.compute':
            out.setdefault('compute', {})[f.stem] = [guid_of(f), sorted(set(KERNEL.findall(f.read_text(encoding='utf-8-sig', errors='replace'))))]
            continue
        t = re.sub(r'/\*.*?\*/|//[^\n]*', '', f.read_text(encoding='utf-8-sig', errors='replace'), flags=re.S)
        name = NAMED.search(t)
        if name:
            out.setdefault('shaders', {})[name[1]] = [guid_of(f), sorted(set(PROPERTY.findall(t.split('SubShader')[0])))]
    return out


def shader_table(args):
    out = {}
    for root in map(Path, args[:-1]):
        for folder in sorted(p for p in root.iterdir() if (p / 'package.json').exists()):
            name = json.loads((folder / 'package.json').read_text(encoding='utf-8-sig'))['name']
            if name not in out and (found := shaders(folder)):
                out[name] = found
    Path(args[-1]).write_text(json.dumps(out, indent=0, sort_keys=True), encoding='utf-8')
    print(len(out), 'packages,', sum(len(p.get('shaders', ())) for p in out.values()), 'shaders,', sum(len(p.get('compute', ())) for p in out.values()), 'compute shaders')


def later(table, new):
    """Newer versions of packages put into a table: their assemblies that it lacks, with the version, and new classes of the others."""
    for p, v in new.items():
        if p not in table:
            table[p] = v
            continue
        t = table[p]
        t['needs'] = {**t['needs'], **v['needs']}
        for a, classes in v['assemblies'].items():
            if a not in t['assemblies']:
                t.setdefault('since', {})[a] = v['version']
            t['assemblies'][a] = {**classes, **t['assemblies'].get(a, {})}
        for d, g in v.get('libraries', {}).items():
            if d not in t.get('libraries', {}):
                t.setdefault('since', {})[d.removesuffix('.dll')] = v['version']
            t.setdefault('libraries', {}).setdefault(d, g)
    return table


def main():
    if sys.argv[1] == '--shaders':
        return shader_table(sys.argv[2:])
    args, sources_of, out = sys.argv[1:], {}, {}
    more = args[0] == '--later'
    args = args[more:]
    if args[0] == '--manifest':
        sources_of = {k: v for k, v in json.loads(Path(args[1]).read_text(encoding='utf-8'))['dependencies'].items() if '://' in v}
        args = args[2:]
    for root in map(Path, args[:-1]):
        for folder in sorted(p for p in root.iterdir() if (p / 'package.json').exists()):
            info = json.loads((folder / 'package.json').read_text(encoding='utf-8-sig'))
            if info['name'].startswith('com.unity.modules.') or info['name'] in out:
                continue
            sources, dlls = package(folder)
            out[info['name']] = {'version': info['version'], 'needs': info.get('dependencies', {}), 'assemblies': sources, 'libraries': dlls,
                                 **({'source': sources_of[info['name']]} if info['name'] in sources_of else {})}
    if more:
        out = later(json.loads(Path(args[-1]).read_text(encoding='utf-8')), out)
    Path(args[-1]).write_text(json.dumps(out, indent=0, sort_keys=True), encoding='utf-8')
    print(len(out), 'packages,', sum(len(p['assemblies']) for p in out.values()), 'assemblies,', sum(len(t) for p in out.values() for t in p['assemblies'].values()), 'classes')


if __name__ == '__main__':
    main()
