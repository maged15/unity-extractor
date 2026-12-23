#!/usr/bin/env python3
"""Rebuild the shaders that are new or changed in the new game version, into the staging folder.

Uses the port's own shader rebuild (every program decompiled by d3dasm) and then proves each program
equivalent to the shipped one. Shaders keep their project GUID. The variant whitelist and the
shader variant collection are staged with the new entries.
Usage: stage_shaders.py <new game> <port root> <ExportedProject> <run dir> <staged dir> [--gate]
"""
import collections, json, pickle, re, sys, time
from pathlib import Path

import UnityPy

game, port, project, run, staged = (Path(p).resolve() for p in sys.argv[1:6])
sys.path[:0] = [str(port / 'tools/shader-rebuild'), str(port / 'tools/scripts')]
import convert, rebuild  # noqa: E402
import unity_shader as us  # noqa: E402


def main():
    d = pickle.load(open(run / 'merge.pkl', 'rb'))
    index = pickle.load(open(run / 'project-index.pkl', 'rb'))
    guid_of = {rel: g for g, rel in index.items()}
    jobs = {}
    for t, rel, name, q, _ in d['todo'].get('changed, imported file', ()):
        if t == 'Shader':
            jobs.setdefault(rel, []).append((name, q))
    for name, q, title in d['todo'].get('Shader', ()):
        if (name, q) in d['made']:
            jobs.setdefault(d['planned'][d['made'][(name, q)][1]], []).append((name, q))
    files, dump = {}, run / 'shaders/dxbc'
    dump.mkdir(parents=True, exist_ok=True)

    def load(name):
        if name not in files:
            if name.upper().startswith('CAB-'):
                for b in (game / 'GHPC_Data/StreamingAssets/aa').rglob('*.bundle'):
                    env = UnityPy.load(str(b))
                    for o in env.objects:
                        files.setdefault(o.assets_file.name, {})[o.path_id] = o
            else:
                files[name] = {o.path_id: o for o in UnityPy.load(str(game / 'GHPC_Data' / name)).objects}
        return files[name]
    stamp, entries, removed, report = rebuild._tool_stamp(), {}, [], collections.Counter()
    for rel, where in sorted(jobs.items()):
        t0 = time.time()
        old = project / rel
        if old.exists() and convert.REBUILT_MARK not in old.read_text(errors='replace')[:2000]:
            print(f'KEPT {rel}: the project has its own source for it', flush=True)
            report['kept source'] += 1
            continue
        plain = [w for w in where if not w[0].upper().startswith('CAB-')] or where
        tree = load(plain[0][0])[plain[0][1]].read_typetree()
        out = staged / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            entry = rebuild.rebuild(tree, out, staged / 'Assets', stamp)
        except Exception as e:  # noqa: BLE001 -- reported, project file stays as it is
            print(f'FAILED {rel}: {type(e).__name__}: {str(e)[:300]}', flush=True)
            report['failed'] += 1
            continue
        for p in tree['m_ParsedForm']['m_SubShaders']:
            pass
        guid = guid_of.get(rel) or next(g for g, r in d['planned'].items() if r == rel)
        Path(f'{out}.meta').write_text(rebuild.meta_shader(guid))
        entry['guid'] = guid
        entries[guid] = entry
        new, was = {p.name for p in (out.parent / f'{out.stem}_programs').iterdir()}, old.parent / f'{old.stem}_programs'
        if was.exists():
            removed += [str((was / n).relative_to(project)) for n in sorted({p.name for p in was.iterdir()} - new)]
        blob = us.ShaderBlob(tree)
        for ss in tree['m_ParsedForm']['m_SubShaders']:
            for p in ss['m_Passes']:
                if p['m_Type'] == 0:
                    plan = rebuild.planning.plan_pass(blob, p, tree['m_ParsedForm']['m_KeywordNames'], tree['m_ParsedForm']['m_KeywordFlags'])
                    for vs in (plan.stages.values() if plan else ()):
                        for v in vs:
                            if v.dxbc:
                                (dump / f'{v.digest}.dxbc').write_bytes(v.dxbc)
        report['rebuilt'] += 1
        print(f'rebuilt {rel}: {entry["programs"]} programs, {time.time() - t0:.0f}s', flush=True)
    rel = convert.WHITELIST.relative_to(convert.PROJECT)
    white = {e['guid']: e for e in json.loads((project / rel).read_text())['shaders']}
    white.update(entries)
    (staged / rel).parent.mkdir(parents=True, exist_ok=True)
    (staged / rel).write_text(json.dumps({'shaders': list(white.values())}, indent=0))
    svc = convert.SVC.relative_to(convert.PROJECT)
    (staged / svc).parent.mkdir(parents=True, exist_ok=True)
    convert.SVC = staged / svc
    print('variant collection entries:', convert.write_svc(white))
    if (project / f'{svc}.meta').exists():
        Path(f'{staged / svc}.meta').unlink(missing_ok=True)
    (run / 'removed-files.json').write_text(json.dumps(removed, indent=0))
    (run / 'shaders/entries.json').write_text(json.dumps(sorted(jobs)))
    print(dict(report), 'old program files no longer used:', len(removed))


if __name__ == '__main__':
    main()
