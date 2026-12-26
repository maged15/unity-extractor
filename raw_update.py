#!/usr/bin/env python3
"""Update mode: texts, sounds, fonts, videos and shaders that are new or changed in the newer build.

merge_assets.py lists them, because Unity imports them from a file format of their own; here they are written
with the same code as in a recovery from scratch. A changed file keeps its path and GUID, and its import settings unless it is a sound.
What the project has changed itself (a text that differs from the old build, a shader that was not rebuilt by this
tool) is left alone and listed.
Usage: raw_update.py <old game> <new game> <reference types> <project> <run dir> <staged dir> [--no-shaders]"""
import collections, json, pickle, re, shutil, sys, time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_player_data as cpd, game_settings, project_files as pf  # noqa: E401,E402
import raw_files  # noqa: E402
from pairing import Build  # noqa: E402

RAW = ('TextAsset', 'AudioClip', 'Font', 'VideoClip', 'Shader', 'ComputeShader')
VARIANTS = 'Assets/Editor/UnityExtractor/shipped-variants.json'


class Update:
    """What raw_files needs to know about a run."""

    def __init__(self, build, project, out, shaders):
        self.b, self.project, self.out = build, project, out
        self.w = pf.Writer(out)
        self.a = SimpleNamespace(no_shaders=not shaders)
        self.files, self.stats, self.notes, self.t0 = {}, collections.Counter(), collections.defaultdict(list), time.time()

    def log(self, text):
        print(f'[{time.time() - self.t0:.0f}s] {text}', flush=True)

    def free(self, rel):
        p, n = Path(rel), 0
        while (self.project / rel).exists() or (self.out / rel).exists():
            n += 1
            rel = p.with_name(f'{p.stem}_{n}{p.suffix}').as_posix()
        return rel


def main():
    before_game, game, types, project, run, out = sys.argv[1:7]
    project, run, out = Path(project), Path(run), Path(out)
    merge = pickle.load(open(run / 'merge.pkl', 'rb'))
    guids = {rel: g for g, rel in pickle.load(open(run / 'project-index.pkl', 'rb')).items()}
    changes = {}
    for x in sorted(merge['todo'].get('changed, imported file', ()), key=lambda x: (x[2].upper().startswith('CAB-'), x[1:4])):
        changes.setdefault(x[1], x)                                   # bundles hold further copies of the same asset
    packed = any(x[2].upper().startswith('CAB-') for x in changes.values()) or any(x[0].upper().startswith('CAB-') for t in RAW for x in merge['todo'].get(t, ()))
    r = Update(Build(game, types, packed), project, out, '--no-shaders' not in sys.argv)
    find = lambda name: r.b.side.env.get_cab(name) if name.upper().startswith('CAB-') else r.b.side.file(name)
    todo, changed, old, heard, sounds = merge['todo'], set(), {}, set(), {}

    def edited(rel, name, pid):
        """Whether the project's text is no longer the one of the old build."""
        o = merge['pairs'].get((name, pid))
        if not o:
            return True
        packed = o[0].upper().startswith('CAB-')
        if packed not in old:
            old[packed] = cpd.Side(Path(before_game), packed, game_settings.unity_version(cpd.data_dir(Path(before_game))))
        sf = old[packed].env.get_cab(o[0]) if packed else old[packed].file(o[0])
        plain = lambda b: b.removeprefix(b'\xef\xbb\xbf').replace(b'\r\n', b'\n').rstrip(b'\n')
        return plain((project / rel).read_bytes()) != plain(raw_files.raw_text(sf.objects[o[1]].read_typetree()))

    def own_source(rel):
        head = (project / rel).read_text(encoding='utf-8', errors='replace')[:20000].lower()
        return not any(x in head for x in ('rebuilt from the shipped game', 'were not recovered'))

    for t in RAW:
        for name, pid, _ in todo.get(t, ()):
            made = merge['made'].get((name, pid))
            rel = merge['planned'].get(made[1]) if made else None
            if rel:
                r.files[(name, pid)] = SimpleNamespace(rel=rel, guid=made[1], kind='raw', objects=[(name, pid, 0)])
            else:
                r.notes['new, no place for it'].append(f'{t} {name} {pid}')
    for t, rel, name, pid, diff in changes.values():
        content = {'AudioClip': 'm_Resource', 'VideoClip': 'm_ExternalResources', 'Font': 'm_FontData', 'TextAsset': 'm_Script'}.get(t)
        ext = raw_files.EXTENSION[t](r.b, find(name), pid) if t in raw_files.EXTENSION else Path(rel).suffix
        if t not in RAW or content and content not in diff:
            r.notes['changed, only import settings or an unsupported type: check by hand'].append(f'{rel}: {", ".join(diff)}')
        elif ext != Path(rel).suffix and (t != 'TextAsset'):
            r.notes['changed, but the new data has another file format: replace by hand'].append(f'{rel}: now {ext}')
        elif rel not in guids or not (project / rel).exists():
            r.notes['changed, project file unknown'].append(rel)
        elif t == 'TextAsset' and edited(rel, name, pid) or t in ('Shader', 'ComputeShader') and own_source(rel):
            r.notes["changed by the developers and in the project too: the project's own version stays"].append(rel)
        else:
            changed.add(rel)
            if t == 'AudioClip':
                heard.add(rel)
            r.files[(name, pid)] = SimpleNamespace(rel=rel, guid=guids[rel], kind='raw', objects=[(name, pid, 0)])
    had = set(out.rglob('*.meta'))
    raw_files.prepare(r)
    r.visible_programs = not (project / 'Assets/Editor/UnityExtractor/ShaderPrograms.cs').exists()      # only that script notices changes in hidden folders
    for (name, pid), f in sorted(r.files.items(), key=lambda x: x[1].rel):
        want, before = f.rel, sum(map(len, r.notes.values()))
        try:
            raw_files.write(r, find(name), pid, f)
        except Exception as e:  # noqa: BLE001
            r.notes['not written'].append(f'{f.rel}: {type(e).__name__} {str(e)[:160]}')
        failed = sum(map(len, r.notes.values())) > before
        if want in changed:
            meta = out / f'{f.rel}.meta'
            if want in heard and meta.exists() and not failed:              # quality and format belong to the new data
                keep = dict(re.findall(r'(?m)^  (userData|assetBundleName|assetBundleVariant):(.*)$', (project / f'{want}.meta').read_text(encoding='utf-8')))
                text = re.sub(r'(?m)^guid: .*$', f'guid: {f.guid}', meta.read_text(encoding='utf-8'), count=1)
                sounds[want] = re.sub(r'(?m)^  (userData|assetBundleName|assetBundleVariant):.*$', lambda m: f'  {m[1]}:{keep.get(m[1], "")}', text)
            for p in (meta, *([out / f.rel] if failed else [])):                   # else the project's own .meta stays; a poorer copy never replaces a file
                p.unlink(missing_ok=True)
        r.stats['changed files' if want in changed else 'new files'] += (out / f.rel).exists()
    gone = []
    for f in r.files.values():                                      # programs the rebuilt shader no longer has
        now, was = ((root / f.rel).with_name(Path(f.rel).stem + ('_programs' if r.visible_programs else '_programs~')) for root in (out, project))
        if f.rel in changed and (out / f.rel).exists() and now.is_dir() and was.is_dir():
            keep = {p.name.removesuffix('.meta') for p in now.iterdir()}
            gone += [(f.rel, p.relative_to(project).as_posix()) for p in sorted(was.iterdir()) if p.name.removesuffix('.meta') not in keep]
    (run / 'removed-files.json').write_text(json.dumps(gone, indent=1), encoding='utf-8')
    for p in set(out.rglob('*.meta')) - had:                       # what the project has already keeps its GUID
        if (project / p.relative_to(out)).exists():
            p.unlink()
    for rel, text in sounds.items():
        (out / f'{rel}.meta').write_text(text, encoding='utf-8', newline='\n')
    entries = [json.loads(p.read_text(encoding='utf-8')) for p in sorted((out / '.unity-extractor/shaders').glob('*.json'))]
    shutil.rmtree(out / '.unity-extractor', ignore_errors=True)
    if entries and (project / VARIANTS).exists():                   # a project of this tool: its list of shipped variants follows
        every = {s['guid']: s for s in json.loads((project / VARIANTS).read_text(encoding='utf-8'))['shaders']}
        every.update({s['guid']: s for s in entries})
        (out / VARIANTS).parent.mkdir(parents=True, exist_ok=True)
        (out / VARIANTS).write_text(json.dumps({'shaders': [every[g] for g in sorted(every)]}, indent=0), encoding='utf-8')
        at = Path('Assets/Resources/ShippedShaderVariants.shadervariants')
        text = raw_files.collection(every.values())
        if text and (project / at).exists():
            (out / at).parent.mkdir(parents=True, exist_ok=True)
            (out / at).write_text(text, encoding='utf-8')
    r.log(dict(r.stats))
    for k, v in r.notes.items():
        print(f'{len(v)} {k}: {v[:5]}')


if __name__ == '__main__':
    main()
