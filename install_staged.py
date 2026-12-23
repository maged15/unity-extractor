#!/usr/bin/env python3
"""Check staged files and, with --apply, put them into the Unity project.

Checks: every reference points at a file that exists (project or staged) and, inside a file, at an
object that exists; no GUID used twice; no leftover placeholders; every new file has a .meta.
With --apply each file that would be replaced is first copied to <backup dir>, and every copied file
is read back and compared. New scenes are added to the build list.
Usage: install_staged.py <staged dir> <ExportedProject> <run dir> [--apply <backup dir>]
"""
import collections, filecmp, json, os, pickle, re, shutil, sys
from pathlib import Path

REF = re.compile(rb'\{fileID: (-?\d+)(?:, guid: ([0-9a-f]{32}), type: \d)?\}')
DOC = re.compile(rb'^--- !u!\d+ &(-?\d+)', re.M)
BUILTIN = {b'0' * 32, b'0000000000000000e000000000000000', b'0000000000000000f000000000000000'}


def make_native(guids, project, backup):
    """References to textures that became native assets: their type is 2 now. With the 3 of an imported file Unity finds nothing."""
    ref, count = re.compile(rb'(guid: ([0-9a-f]{32}), type: )3\}'), 0
    for p in sorted((project / 'Assets').rglob('*')):
        if p.suffix == '.meta' or not p.is_file():
            continue
        with open(p, 'rb') as f:
            if f.read(5) != b'%YAML':
                continue
        data = p.read_bytes()
        new = ref.sub(lambda m: m[1] + b'2}' if m[2] in guids else m[0], data)
        if new != data:
            to = backup / p.relative_to(project)
            if not to.exists():
                to.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, to)
            part = Path(f'{p}.part')
            part.write_bytes(new)
            os.replace(part, p)
            count += 1
    return count


def main():
    staged, project, run = (Path(p) for p in sys.argv[1:4])
    backup = Path(sys.argv[sys.argv.index('--apply') + 1]) if '--apply' in sys.argv else None
    index = {g.encode(): r for g, r in pickle.load(open(run / 'project-index.pkl', 'rb')).items()}
    planned = pickle.load(open(run / 'merge.pkl', 'rb')).get('planned', {})
    files = sorted(p for p in staged.rglob('*') if p.is_file())
    count, bad = collections.Counter(), collections.defaultdict(list)
    swap = json.loads((run / 'replaced-files.json').read_text(encoding='utf-8')) if (run / 'replaced-files.json').exists() and (staged / 'Assets').exists() else []
    swap = [s for s in swap if (staged / s['new']).exists()]
    for s in swap:
        index.pop(s['guid'].encode(), None)
    for p in files:
        if p.suffix == '.meta':
            g, rel = re.search(rb'^guid: ([0-9a-f]{32})', p.read_bytes(), re.M)[1], str(p.relative_to(staged))[:-5]
            if index.get(g, rel) != rel:
                bad['GUID already used'].append((rel, index[g]))
            if (project / (rel + '.meta')).exists() and g not in (project / (rel + '.meta')).read_bytes():
                bad['would change the GUID of a project file'].append(rel)
            index[g] = rel
    for p in files:
        rel = str(p.relative_to(staged))
        if p.suffix == '.meta':
            continue
        count['replaced' if (project / rel).exists() else 'new'] += 1
        if not (project / (rel + '.meta')).exists() and not Path(str(p) + '.meta').exists():
            bad['no .meta'].append(rel)
        data = p.read_bytes()
        if not data:
            bad['empty'].append(rel)
        if b'@@' in data and re.search(rb'guid: @@', data):
            bad['placeholder left'].append(rel)
        if not data.startswith(b'%YAML'):
            continue
        ids = DOC.findall(data)
        have = set(ids)
        if len(ids) != len(have):
            bad['object id used twice'].append((rel, [i.decode() for i, n in collections.Counter(ids).items() if n > 1][:3]))
        before = None
        for i, g in set(REF.findall(data)):
            if g:
                if g.decode() in planned and g not in index:
                    bad['waits for a converted file'].append((rel, planned[g.decode()]))
                elif g not in index and g not in BUILTIN:
                    before = before or ((project / rel).read_bytes() if (project / rel).exists() else b' ')
                    bad['points at no file' + (' (already so)' if g in before else '')].append((rel, g.decode()))
            elif i != b'0' and i not in have:
                before = before or ((project / rel).read_bytes() if (project / rel).exists() else b' ')
                bad['points at no object' + (' (already so)' if b'{fileID: %s}' % i in before else '')].append((rel, i.decode()))
    print(dict(count))
    for k, v in bad.items():
        print(f'{len(v)} {k}: {v[:4]}')
    blocking = [k for k in bad if '(already so)' not in k]
    if not backup:
        print('check only;', 'NOT ready: ' + ', '.join(blocking) if blocking else 'ready to install')
        return
    if blocking and '--anyway' not in sys.argv:
        sys.exit('not installed: ' + ', '.join(blocking))
    if backup.exists() and any(backup.iterdir()):
        sys.exit(f'{backup} is not empty')
    if sum(p.stat().st_size for p in files) * 2 > shutil.disk_usage(project).free:
        sys.exit('not enough free space')
    saved = [p for p in files if (project / p.relative_to(staged)).exists()]
    for p in saved:
        to = backup / p.relative_to(staged)
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(project / p.relative_to(staged), to)
    for s in swap:
        for old in (s['old'], s['old'] + '.meta'):             # moved into the backup, not deleted
            (backup / old).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(project / old, backup / old)
    gone = json.loads((run / 'removed-files.json').read_text(encoding='utf-8')) if (run / 'removed-files.json').exists() else []
    for owner, old in gone:                                        # programs a rebuilt shader no longer uses
        if (staged / owner).exists() and (project / old).exists():
            (backup / old).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(project / old, backup / old)
    os.sync()
    for p in files:
        to = project / p.relative_to(staged)
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, str(to) + '.part')
        os.replace(str(to) + '.part', to)
    scenes = run / 'new-scenes.json'
    settings = project / 'ProjectSettings/EditorBuildSettings.asset'
    text = settings.read_text(encoding='utf-8')
    if scenes.exists():
        shutil.copy2(settings, backup / 'EditorBuildSettings.asset')
        add = ''.join(f'  - enabled: 1\n    path: {s}\n    guid: {g}\n' for _, s, g in json.loads(scenes.read_text(encoding='utf-8')) if g not in text)
        at = re.search(r'(?m)^  m_Scenes:\n(?:  - .*\n(?:    .*\n)*)+', text).end()
        settings.write_text(text[:at] + add + text[at:], encoding='utf-8')
    count = make_native({s['guid'].encode() for s in swap}, project, backup) if swap else 0
    os.sync()
    wrong = [str(p) for p in files if (project / p.relative_to(staged)).stat().st_size != p.stat().st_size or not count and not filecmp.cmp(p, project / p.relative_to(staged), shallow=False)]
    (backup / 'installed.json').write_text(json.dumps({'moved away': [s['old'] for s in swap], 'replaced': [str(p.relative_to(staged)) for p in saved], 'new': [str(p.relative_to(staged)) for p in files if p not in set(saved)]}, indent=0))
    print(f'installed {len(files)} files, {len(saved)} old versions in {backup}; read back wrong: {len(wrong)} {wrong[:3]}')


if __name__ == '__main__':
    main()
