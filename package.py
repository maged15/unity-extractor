#!/usr/bin/env python3
"""Export part of a project as a .unitypackage.

  package.py <Unity project> <out.unitypackage> <asset, folder or pattern>... [--alone] [--no-scripts] [--list]

Patterns are matched against project paths: "Assets/Units/**", "*.mat", "Assets/Prefab/T72.prefab". Everything the
chosen assets refer to comes along, to any depth, unless --alone is given. Scripts from Unity packages cannot be part of
a .unitypackage; the packages needed are listed instead."""
import argparse, fnmatch, gzip, io, json, os, posixpath, re, sys, tarfile, time
from pathlib import Path

import project_files

GUID = re.compile(rb'guid: ([0-9a-f]{32})')
HIDDEN = '_programs~/'                                             # the programs of a rebuilt shader, which Unity does not import
TEXT = {'.unity', '.prefab', '.asset', '.mat', '.controller', '.overridecontroller', '.anim', '.mixer', '.shader', '.compute', '.spriteatlas', '.lighting', '.terrainlayer', '.playable', '.mask', '.fontsettings', '.guiskin',
        '.flare', '.rendertexture', '.physicmaterial', '.physicsmaterial2d', '.shadervariants', '.asmdef', '.asmref', '.brush', '.signal', '.preset', '.cubemap', '.meta'}


def scan(project):
    """{guid: path} and {path: guid} of everything under Assets."""
    at = {}
    for folder, _, names in os.walk(project / 'Assets'):
        for n in names:
            if n.endswith('.meta'):
                p = os.path.join(folder, n)
                with open(p, 'rb') as f:
                    m = GUID.search(f.read(400))
                if m:
                    at[m[1].decode()] = os.path.relpath(p[:-5], project).replace(os.sep, '/')
    return at, {p: g for g, p in at.items()}


def references(project, path):
    """GUIDs an asset and its import settings name."""
    found = set()
    for p in (project / path, project / (path + '.meta')):
        if p.is_file() and p.suffix.lower() in TEXT:
            with open(p, 'rb') as f:
                if p.suffix != '.meta' and f.read(5) == b'%YAML' or p.suffix.lower() in ('.shader', '.compute', '.asmdef', '.asmref', '.meta'):
                    f.seek(0)
                    found.update(x.decode() for x in GUID.findall(f.read()))
                    f.seek(0)
                    if p.suffix.lower() in ('.asmdef', '.asmref'):
                        found.update(x.decode() for x in re.findall(rb'GUID:([0-9a-f]{32})', f.read()))
    if path.endswith(('.shader', '.compute')):                   # a decompiled shader includes files beside it
        text = (project / path).read_text(encoding='utf-8', errors='replace')
        found.update(f'path:{posixpath.normpath(posixpath.join(posixpath.dirname(path), i))}' for i in re.findall(r'#include "([^"]+)"', text))
    return found


def choose(paths, patterns, project):
    out = set()
    for p in patterns:
        p = p.replace('\\', '/').rstrip('/')
        if (project / p).is_dir():
            hit = {x for x in paths if x.startswith(p + '/')}
        else:
            hit = {x for x in paths if fnmatch.fnmatch(x, p) or fnmatch.fnmatch(x.rsplit('/', 1)[-1], p)}
        if not hit:
            raise SystemExit(f'nothing matches {p}')
        out |= hit
    return {x for x in out if not (project / x).is_dir()}


def assembly_of(project, by_path, path):
    """The assembly definition a script belongs to, so that it compiles where it is imported."""
    d = os.path.dirname(path)
    while d:
        for n in by_path:
            if n.endswith('.asmdef') and os.path.dirname(n) == d:
                return n
        d = os.path.dirname(d)
    return None


class Code:
    """Which scripts and assemblies of a project a script needs. Scripts name each other by type, not by GUID; every file that
    declares something of that name comes along, so there may be a few more than needed."""
    WORD = re.compile(r'[A-Za-z_]\w*')
    TYPE = re.compile(r'\b(?:class|struct|interface|enum|record|delegate\s+[\w.<>\[\], ?]+?)\s+([A-Za-z_]\w*)')
    EXTENDS = re.compile(r'\b([A-Za-z_]\w*)\s*(?:<[^<>()]*>)?\s*\(\s*this\s')

    def __init__(self, project, paths):
        self.project, self.declares, self.assemblies = project, {}, {}
        for p in paths:
            if p.endswith('.cs'):
                text = self.text(p)
                for n in {*self.TYPE.findall(text), *self.EXTENDS.findall(text)}:
                    self.declares.setdefault(n, set()).add(p)
            elif p.endswith('.asmdef'):
                self.assemblies[self.data(p).get('name')] = p
        self.libraries = {p.rsplit('/', 1)[-1].lower(): p for p in paths if p.lower().endswith('.dll')}
        self.missing = set()

    def text(self, path):
        text = (self.project / path).read_text(encoding='utf-8-sig', errors='replace')
        return re.sub(r'//[^\n]*|/\*.*?\*/|@"(?:[^"]|"")*"|"(?:\\.|[^"\\\n])*"', ' ', text, flags=re.S)

    def data(self, path):
        try:
            return json.loads((self.project / path).read_text(encoding='utf-8-sig'))
        except ValueError:
            return {}

    def needs(self, path):
        if path.endswith('.cs'):
            return {q for n in set(self.WORD.findall(self.text(path))) for q in self.declares.get(n, ())} - {path}
        data = self.data(path)
        out = {self.libraries[n.lower()] for n in data.get('precompiledReferences') or () if n.lower() in self.libraries}
        for n in [*(data.get('references') or ()), *([data['reference']] if data.get('reference') else ())]:
            if not n.startswith('GUID:'):                              # those are found like any other GUID
                if n in self.assemblies:
                    out.add(self.assemblies[n])
                else:
                    self.missing.add(n)
        return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('project', type=Path)
    p.add_argument('out', type=Path)
    p.add_argument('assets', nargs='+')
    p.add_argument('--alone', action='store_true', help='only the chosen assets')
    p.add_argument('--no-scripts', action='store_true', help='leave out scripts and DLLs')
    p.add_argument('--list', action='store_true', help='show what would be exported, write nothing')
    a = p.parse_args()
    at, by_path = scan(a.project)
    if a.out.exists() and not a.list:
        raise SystemExit(f'{a.out} exists already')
    todo = list(choose(by_path, a.assets, a.project))
    chosen, outside, programs, asmdefs = set(todo), set(), set(), [n for n in by_path if n.endswith('.asmdef')]
    code = None
    while todo and not a.alone:
        path = todo.pop()
        if path.endswith(('.cs', '.asmdef', '.asmref')) and not a.no_scripts:
            code = code or Code(a.project, by_path)
            for q in code.needs(path) - chosen:
                chosen.add(q)
                todo.append(q)
        for g in references(a.project, path):
            q = g[5:] if g.startswith('path:') else at.get(g)
            if q and g.startswith('path:') and HIDDEN in q and (a.project / q).is_file():
                programs.add(q)
                continue
            if q is None or q not in by_path:
                outside.add(g)
            elif q not in chosen and not (a.project / q).is_dir():
                chosen.add(q)
                todo.append(q)
        if path.endswith('.cs'):
            q = assembly_of(a.project, asmdefs, path)
            if q and q not in chosen:
                chosen.add(q)
                todo.append(q)
    if a.no_scripts:
        chosen = {c for c in chosen if not c.endswith(('.cs', '.dll', '.asmdef', '.asmref', '.rsp'))}
    folders = {os.path.dirname(c) for c in chosen}
    folders |= {f.rsplit('/', n)[0] for f in folders for n in range(1, f.count('/') + 1)}
    size = sum((a.project / c).stat().st_size for c in chosen | programs)
    print(f'{len(chosen)} assets{f" and {len(programs)} shader programs" * bool(programs)}, {size / 1e6:.1f} MB; {len(outside)} references to Unity itself or to packages')
    if code and code.missing:
        print('assemblies that are not part of the project, from packages it needs: ' + ', '.join(sorted(code.missing)))
    if a.list:
        print('\n'.join(sorted(chosen)))
        return
    now = int(time.time())
    part = a.out.with_name(a.out.name + '.part')                  # an export that is stopped leaves no package that looks complete
    with open(part, 'wb') as raw, gzip.GzipFile('', 'wb', 6, raw, now) as z, tarfile.open(fileobj=z, mode='w', format=tarfile.USTAR_FORMAT) as t:
        def put(name, data):
            i = tarfile.TarInfo(name)
            i.size, i.mtime = len(data), now
            t.addfile(i, io.BytesIO(data))
        for c in sorted(chosen | {f for f in folders if f in by_path}):
            g = by_path[c]
            if (a.project / c).is_file():
                data = (a.project / c).read_bytes()
                put(f'{g}/asset', data.replace(HIDDEN.encode(), b'_programs/') if c.endswith('.shader') else data)
            put(f'{g}/asset.meta', (a.project / (c + '.meta')).read_bytes())
            put(f'{g}/pathname', c.encode())
        for q in sorted(programs):                                # in the other project they are ordinary files, which Unity can bring along
            c = q.replace(HIDDEN, '_programs/')
            g = project_files.guid_for(c)
            put(f'{g}/asset', (a.project / q).read_bytes())
            put(f'{g}/asset.meta', f'fileFormatVersion: 2\nguid: {g}\nShaderIncludeImporter:\n  externalObjects: {{}}\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n'.encode())
            put(f'{g}/pathname', c.encode())
    os.replace(part, a.out)
    print(f'{a.out}: {a.out.stat().st_size / 1e6:.1f} MB')


if __name__ == '__main__':
    main()
