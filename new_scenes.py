#!/usr/bin/env python3
"""Update mode: scenes that exist only in the newer build, written complete with the writer of a recovery from scratch.

Objects keep their shipped path id as file id; meshes and materials that live in the scene stay in it; lighting data,
sky reflection and light probes go into a folder beside the scene. Assets are the project's own files. A scene gets the
GUID the developers gave it when the game ships a table of them.
Usage: new_scenes.py <new game> <reftypes> <ExportedProject> <run dir> <out dir>   (after merge_assets.py)
"""
import collections, json, pickle, sys, time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import broken, editor_forms as ef, game_settings, project_files as pf, recover  # noqa: E401,E402
from merge_assets import Merge  # noqa: E402
from pairing import Build, Hierarchy  # noqa: E402


class NewScenes(recover.Recover):
    """A recovery whose shared assets are already in the project."""
    def __init__(self, new, project, run, out):
        self.t0, self.b, self.project = time.time(), new, project
        self.a = SimpleNamespace(text=False, no_shaders=False, jobs=1)
        self.data, self.managed = new.side.data, new.side.data / 'Managed'
        self.version = game_settings.unity_version(self.data)
        self.w = pf.Writer(out)
        self.missing, self.stats, self.notes = collections.Counter(), collections.Counter(), collections.defaultdict(list)
        self.names, self.words, self.field_names, self.files, self.batched, self.prefabs = ef.PathNames(), {}, {}, {}, {}, {}
        self.lists_roots = tuple(int(x) for x in self.version.split('.')[:2]) >= (2022, 2)
        d = pickle.load(open(run / 'merge.pkl', 'rb'))
        links = pickle.load(open(run / 'links.pkl', 'rb'))['links']
        self.index = pickle.load(open(run / 'project-index.pkl', 'rb'))
        self.at = {n: links[o] for n, o in d['pairs'].items() if o in links} | d['made']
        self.taken = {rel.lower() for rel in self.index.values()} | {p.relative_to(out).as_posix().lower() for p in out.rglob('*')}
        self.code, self.codeless, self.loops, self.folders = None, False, set(), {}      # the project has its code already; looping clips are assets
        for rel in self.index.values():                                     # its folders keep their spelling
            for at in (i for i, c in enumerate(rel) if c == '/'):
                self.folders.setdefault(rel[:at].lower(), rel[:at])
        self.m = m = Merge.__new__(Merge)                                   # knows which project file a script is
        m.new, m.project, m.index, m.scripts = new, project, self.index, {}

    def script(self, sf, pid):
        s = self.m.script(sf, pid)
        if s is None:
            self.missing[f"script {sf.objects[pid].read_typetree()['m_ClassName']}"] += 1
        return s or '{fileID: 0}'

    def write_scene(self, i):
        sf = self.b.side.file(f'level{i}')
        if any(o.type.name in ('AnimationClip', 'AnimatorController') for o in sf.objects.values()):
            self.names.add(Hierarchy(self.b, sf))
            ef.learn_names(self.names, self.words, [sf], self.strings)
        super().write_scene(i)


def main():
    game, reftypes, project, run, out = sys.argv[1], sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5])
    new = Build(game, reftypes, True)
    scenes = next(o for o in new.side.file('globalgamemanagers').objects.values() if o.type.name == 'BuildSettings').read_typetree()['scenes']
    known = {line.split(':', 1)[1] for line in (run / 'scenes-old.txt').read_text(encoding='utf-8').splitlines()}
    given = game_settings.scene_guids([new.side.file(p.name) for p in sorted(new.side.data.glob('*.assets'))])
    r = NewScenes(new, project, run, out)
    added = [(i, s, given.get(s) or pf.guid_for(s)) for i, s in enumerate(scenes) if s not in known]
    for _, s, g in added:
        if g in r.index:
            raise SystemExit(f'the GUID of {s} is already used by {r.index[g]}')
    r.scene_files = {i: (s, g) for i, s, g in added}
    for i, s, _ in added:
        t = time.time()
        r.write_scene(i)
        r.w.folder(Path(s).parent)
        print(f'level{i} {s}: {time.time() - t:.0f}s', flush=True)
    for p in sorted(out.rglob('*.meta')):                                   # folders the project has keep their GUIDs
        rel = p.relative_to(out)
        if (project / rel).exists() and (out / str(rel)[:-5]).is_dir():
            p.unlink()
    (run / 'new-scenes.json').write_text(json.dumps([[i, s, g] for i, s, g in added], indent=1), encoding='utf-8')
    print(dict(r.stats))
    r.notes['object not readable'] += [line for _, line in broken.take()]
    for k, v in r.notes.items():
        if v:
            print(len(v), k, v[:3])
    print('references without a project file:', sum(r.missing.values()), dict(r.missing.most_common(25)))


if __name__ == '__main__':
    main()
