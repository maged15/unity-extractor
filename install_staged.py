#!/usr/bin/env python3
"""Check staged files and, with --apply, put them into the Unity project.

Checks: every reference points at a file that exists (project or staged) and, inside a file, at an
object that exists; no GUID used twice; no leftover placeholders; every new file has a .meta.
With --apply each file that would be replaced is first copied to <backup dir>, and every copied file
is read back and compared. New scenes are added to the build list.
Usage: install_staged.py <staged dir> <ExportedProject> <run dir> [--apply <backup dir>]
"""
import collections, filecmp, json, pickle, re, shutil, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import changes  # noqa: E402

REF = re.compile(rb'\{fileID: (-?\d+)(?:, guid: ([0-9a-f]{32}), type: \d)?\}')
DOC = re.compile(rb'^--- !u!\d+ &(-?\d+)', re.M)
BUILTIN = {b'0' * 32, b'0000000000000000e000000000000000', b'0000000000000000f000000000000000'}


def with_scenes(text, new):
    """The build settings with [(path, guid)] added to the list of scenes."""
    seen, rows = set(), []
    for s, g in new:
        if g not in text and g not in seen:
            seen.add(g)
            rows.append(f'  - enabled: 1\n    path: {s}\n    guid: {g}\n')
    add = ''.join(rows)
    m = re.search(r'(?m)^  m_Scenes:(?: \[\])?\n((?:  - .*\n(?:    .*\n)*)*)', text)
    if not m:
        raise SystemExit('ProjectSettings/EditorBuildSettings.asset has no list of scenes, so the new ones cannot be added')
    return text[:m.start()] + '  m_Scenes:\n' + m[1] + add + text[m.end():] if add else text


def make_native(guids, project, backup, put=None):
    """References to textures that became native assets: their type is 2 now. With the 3 of an imported file Unity finds nothing.
    Returns the project files it changed, so that they are not compared with the staged ones."""
    put = put or changes.Changes(project, backup)
    ref, changed = re.compile(rb'(guid: ([0-9a-f]{32}), type: )3\}'), set()
    for p in sorted((project / 'Assets').rglob('*')):
        if p.suffix == '.meta' or not p.is_file():
            continue
        with open(p, 'rb') as f:
            if f.read(5) != b'%YAML':
                continue
        data = p.read_bytes()
        new = ref.sub(lambda m: m[1] + b'2}' if m[2] in guids else m[0], data)
        if new != data:
            put.write(rel := p.relative_to(project), new)
            changed.add(rel.as_posix())
    return changed


def main():
    staged, project, run = (Path(p) for p in sys.argv[1:4])
    backup = Path(sys.argv[sys.argv.index('--apply') + 1]) if '--apply' in sys.argv else None
    with open(run / 'project-index.pkl', 'rb') as f, open(run / 'merge.pkl', 'rb') as g:
        index = {g.encode(): r.replace('\\', '/') for g, r in pickle.load(f).items()}
        planned = pickle.load(g).get('planned', {})
    files = sorted(p for p in staged.rglob('*') if p.is_file())
    count, bad = collections.Counter(), collections.defaultdict(list)
    swap = json.loads((run / 'replaced-files.json').read_text(encoding='utf-8')) if (run / 'replaced-files.json').exists() and (staged / 'Assets').exists() else []
    swap = [s for s in swap if (staged / s['new']).exists()]
    for s in swap:
        index.pop(s['guid'].encode(), None)
    for p in files:
        if p.suffix == '.meta':
            g, rel = re.search(rb'^guid: ([0-9a-f]{32})', p.read_bytes(), re.M)[1], p.relative_to(staged).as_posix()[:-5]
            if index.get(g, rel) != rel:
                bad['GUID already used'].append((rel, index[g]))
            if (project / (rel + '.meta')).exists() and g not in (project / (rel + '.meta')).read_bytes():
                bad['would change the GUID of a project file'].append(rel)
            index[g] = rel
    for p in files:
        rel = p.relative_to(staged).as_posix()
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
        if blocking:
            sys.exit(3)                                                 # update.py passes it on
        return
    if blocking and '--anyway' not in sys.argv:
        print('not installed: ' + ', '.join(blocking), file=sys.stderr)
        sys.exit(3)
    if backup.exists() and any(backup.iterdir()):
        sys.exit(f'{backup} is not empty')
    if sum(p.stat().st_size for p in files) * 2 > shutil.disk_usage(project).free:
        sys.exit('not enough free space')
    settings, scenes = 'ProjectSettings/EditorBuildSettings.asset', run / 'new-scenes.json'
    build = None
    if scenes.exists():                                               # worked out before anything is touched
        with open(project / settings, encoding='utf-8', newline='') as f:
            text = f.read()
        new = with_scenes(text.replace('\r\n', '\n'), [(s, g) for _, s, g in json.loads(scenes.read_text(encoding='utf-8'))])
        build = (new.replace('\n', '\r\n') if '\r\n' in text else new).encode()
    gone = json.loads((run / 'removed-files.json').read_text(encoding='utf-8')) if (run / 'removed-files.json').exists() else []
    saved = [p for p in files if (project / p.relative_to(staged)).exists()]
    with changes.Changes(project, backup) as put:
        for s in swap:
            for old in (s['old'], s['old'] + '.meta'):
                put.take_out(old)
        for owner, old in gone:                                        # programs a rebuilt shader no longer uses
            if (staged / owner).exists() and (project / old).exists():
                put.take_out(old)
        for p in files:
            put.write(p.relative_to(staged), p)
        if build is not None:
            put.write(settings, build)
        native = {s['guid'].encode() for s in swap}
        touched = make_native(native, project, backup, put) if native else set()
        changes.to_disk([project / p.relative_to(staged) for p in files])
        same = lambda p, q, rel: q.stat().st_size == p.stat().st_size and (rel in touched or filecmp.cmp(p, q, shallow=False))
        wrong = [str(p) for p in files if (rel := p.relative_to(staged).as_posix()) != settings and not same(p, project / rel, rel)]
        if wrong:
            sys.exit(f'{len(wrong)} files read back differently, e.g. {wrong[0]}')
    backup.mkdir(parents=True, exist_ok=True)
    (backup / 'installed.json').write_text(json.dumps({'moved away': [s['old'] for s in swap], 'replaced': [p.relative_to(staged).as_posix() for p in saved], 'new': [p.relative_to(staged).as_posix() for p in files if p not in set(saved)]}, indent=0), encoding='utf-8')
    print(f'installed {len(files)} files, {len(saved)} old versions in {backup}')


if __name__ == '__main__':
    main()
