#!/usr/bin/env python3
"""Bring a recovered project up to a newer build of its game, keeping what you changed in it.

  update.py <old game> <new game> <Unity project> <work folder> [--apply <backup folder>] [--jobs N] [--paths overrides.json]

A project made by this tool (it has a recovery-report.json) is updated with a three-way merge: both builds are recovered
from scratch and the difference between them is brought into the project, see three_way.py. That covers everything,
code and project settings included.

A project made by another tool is edited in place instead: scenes, prefabs and assets are compared object by object, only
what the developers changed is edited, and new scenes and assets are written from the new build. Code and project
settings are left to you there.

Everything goes to <work folder>/staged first, every link is checked, and the project is touched only with --apply, which
backs up each file it replaces. What has finished is not run again, so an interrupted update can simply be started again."""
import argparse, collections, json, pickle, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import changes, compare_player_data as cpd, game_settings, layouts, project_files, recover, unpack  # noqa: E402

NOT_READY = 3                                                             # exit code: compared, but installing it would break something


def scenes(game):
    side = cpd.Side(game, version=game_settings.unity_version(cpd.data_dir(game)))
    out = next(o for o in side.file('globalgamemanagers').objects.values() if o.type.name == 'BuildSettings').read_typetree()['scenes']
    if wrong := [s for s in out if project_files.leads_out(s)]:             # they are looked up in the project and written to
        raise SystemExit(f'the scene path {wrong[0]} in {game} leads out of the project')
    return out


def work_folder(work, project, *games):
    """Makes the work folder. Parts of it are cleared after an interrupted run, so it has to be one of ours."""
    mark = work / 'unity-extractor-work.txt'
    if work.exists() and not mark.exists() and any(work.iterdir()):
        raise SystemExit(f'{work} already holds other files. Choose an empty folder, or a new one, for the work in between.')
    for other in (project.resolve(), *(g.resolve() for g in games)):
        if work == other or other in work.parents:
            raise SystemExit(f'the work folder must not be inside {other}')
    (work / 'patches').mkdir(parents=True, exist_ok=True)
    mark.write_text('unity-extractor keeps the work of an update here. The folder can be deleted once the update is installed.\n', encoding='utf-8')


def inputs(a, options=None):
    """What the steps of an update depend on: {name: value}."""
    paths = Path(a.paths).read_text(encoding='utf-8-sig') if a.paths else ''
    return {'tool': recover.tool_version(), 'options': options, 'paths': paths}


def three_ways(a, work, options):
    import three_way
    made, common, folders = changes.Made(work), inputs(a, options), getattr(a, 'folders', (a.old, a.new, a.project))
    changes.not_yet(work)
    more = [x for k, v in options.items() for x in ([f'--{k.replace("_", "-")}'] if v is True else [f'--{k.replace("_", "-")}', str(v)])]
    for name, game in (('base', a.old), ('theirs', a.new)):
        done, out = work / f'{name}.done', work / name
        if not made.same(name, {**common, 'game': str(game), 'content': getattr(a, 'content', {}).get(name) or changes.fingerprint(game)}) and done.exists():
            print(f'{name}: recovered from something else before, done again', flush=True)
            done.unlink()
        if done.exists():
            print(f'{name}: already recovered', flush=True)
            continue
        if out.exists():                                                # the rest of an interrupted run of this step
            shutil.rmtree(out)
        t = time.time()
        with open(work / f'{name}.log', 'w', encoding='utf-8') as log:
            code = subprocess.run([sys.executable, str(HERE / 'recover.py'), str(game), str(out), '--jobs', str(a.jobs), *more, *(['--paths', a.paths] if a.paths else [])], stdout=log, stderr=subprocess.STDOUT).returncode
        if code:
            raise SystemExit(f'recovering the {"old" if name == "base" else "new"} build failed, see {work / name}.log')
        done.touch()
        print(f'{"old" if name == "base" else "new"} build recovered: {time.time() - t:.0f}s', flush=True)
    merge = three_way.ThreeWay(work / 'base', work / 'theirs', a.project.resolve(), work, lambda s: print(s, flush=True))      # always anew: the project may have changed since
    ready = merge.run()
    if not ready:
        print('NOT ready, and nothing was installed: some links would lead nowhere, see "broken links" in update-report.json', flush=True)
        raise SystemExit(NOT_READY)
    if a.apply:
        merge.apply(Path(a.apply).resolve())
    else:
        changes.ready_for(work, *folders)
        print('ready to install')


def moved_classes(old, new):
    """Script classes that only changed their namespace: gone in the new build, and one class of that name is new in it."""
    def names(game):
        side, out = cpd.Side(game, version=game_settings.unity_version(cpd.data_dir(game))), set()
        for o in side.file('globalgamemanagers.assets').objects.values():
            if o.type.name == 'MonoScript':
                t = o.read_typetree()
                out.add((t['m_Namespace'] + '.' if t['m_Namespace'] else '') + t['m_ClassName'])
        return out
    a, b = names(old), names(new)
    short = lambda n: n.rsplit('.', 1)[-1]
    gone, come = ([n for n in x if n not in y] for x, y in ((a, b), (b, a)))
    count = collections.Counter(map(short, come))
    left = collections.Counter(map(short, gone))
    to = {short(n): n for n in come}
    return {n: to[short(n)] for n in sorted(gone) if count[short(n)] == 1 == left[short(n)]}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for a in ('old', 'new', 'project', 'work'):
        p.add_argument(a, type=Path)
    p.add_argument('--apply', metavar='BACKUP', help='install into the project, keeping replaced files in this new folder')
    p.add_argument('--jobs', type=int, default=2, help='scenes compared at the same time (keep it low on a hard disk)')
    p.add_argument('--paths', help='JSON with the paths some assets should get')
    a = p.parse_args()
    a.jobs = max(a.jobs, 1)
    if a.paths:
        project_files.chosen_paths(a.paths)                       # a mistake in it is said now, not after the first game
    work = a.work.resolve()
    work_folder(work, a.project, a.old, a.new)
    a.folders = a.old, a.new, a.project
    a.content = {name: changes.fingerprint(g) for name, g in (('base', a.old), ('theirs', a.new))}        # of the build itself, before anything is unpacked
    a.old, a.new = unpack.loose(a.old.resolve(), work / 'unpacked-old'), unpack.loose(a.new.resolve(), work / 'unpacked-new')
    versions = [game_settings.unity_version(cpd.data_dir(g)) for g in (a.old, a.new)]
    if versions[0] != versions[1]:
        raise SystemExit(f'the builds were made with different Unity versions ({versions[0]}, {versions[1]}): recover the new one from scratch instead')
    report = a.project / 'recovery-report.json'
    if report.exists() and 'assemblies' in (made := json.loads(report.read_text(encoding='utf-8'))):
        three_ways(a, work, made.get('options', {}))
        now = json.loads((work / 'base/recovery-report.json').read_text(encoding='utf-8')).get('tool')
        if made.get('tool') != now:
            print('Note: the project was made by another version of this tool. Where the two write something differently it counts as your change and stays.')
        return
    changes.not_yet(work)
    made, builds = changes.Made(work), {**inputs(a), 'games': [str(a.old), str(a.new)], 'content': a.content, 'project': str(a.project.resolve())}
    scene_files = changes.fingerprint(a.project / 'Assets', False, ('.unity',))
    others = [changes.fingerprint(a.project / x, False) for x in ('Assets', 'ProjectSettings')]
    if not made.same('scenes in place', {**builds, 'files': scene_files}):      # comparing them takes longest: new scripts are no reason to do it again
        for p in [*work.glob('scenes-*.done'), work / 'moved-classes.json', work / 'reference-types.json']:
            p.unlink(missing_ok=True)
        shutil.rmtree(work / 'patches')
        (work / 'patches').mkdir()
    if not made.same('the rest in place', {**builds, 'files': others}):
        for p in work.iterdir():
            if (p.suffix in ('.done', '.pkl') and not p.name.startswith('scenes-')) or p.name in ('new-scenes.json', 'replaced-files.json', 'removed-files.json'):
                p.unlink()
        shutil.rmtree(work / 'staged', ignore_errors=True)
    before, after = scenes(a.old), scenes(a.new)
    (work / 'scenes-old.txt').write_text(''.join(f'{i}:{s}\n' for i, s in enumerate(before)), encoding='utf-8')
    types = work / 'reference-types.json'
    if not types.exists():
        layouts.dump_reference_types(cpd.data_dir(a.new), types)
    if not (work / 'moved-classes.json').exists():
        (work / 'moved-classes.json').write_text(json.dumps(moved_classes(a.old, a.new), indent=1), encoding='utf-8')

    def step(name, done, *args, note=None):
        mark = work / f'{done}.done'
        if mark.exists():
            print(f'{name}: already done', flush=True)
            return
        t = time.time()
        with open(work / f'{done}.log', 'w', encoding='utf-8') as log:
            code = subprocess.run([sys.executable, *map(str, args)], stdout=log, stderr=subprocess.STDOUT).returncode
        if code:
            raise SystemExit(f'{name} failed, see {work / done}.log')
        mark.touch()
        print(f'{name}: {time.time() - t:.0f}s', flush=True)
    both = [f'{before.index(s)}>{i}:{s}' for i, s in enumerate(after) if s in before and (a.project / s).exists()]
    absent = [s for s in after if s in before and not (a.project / s).exists()]
    if absent:
        print(f'{len(absent)} scenes are not in the project and stay out, e.g. {absent[0]}')
    print(f'{len(both)} scenes to compare, {len(set(after) - set(before))} new, {len(set(before) - set(after))} no longer shipped', flush=True)
    with ThreadPoolExecutor(a.jobs) as ex:
        list(ex.map(lambda k: step(f'scenes, part {k + 1} of {a.jobs}', f'scenes-{k}of{a.jobs}', HERE / 'patch_scenes.py', a.old, a.new, types, a.project, work / 'patches', *both[k::a.jobs]), range(a.jobs)))
    step('linking assets', 'links', HERE / 'link_assets.py', a.old, types, a.project, work)
    step('changed and new assets', 'assets', HERE / 'merge_assets.py', a.old, a.new, types, a.project, work, work / 'staged', *(['--paths', a.paths] if a.paths else []))
    with open(work / 'merge.pkl', 'rb') as f:
        lacking = sorted({k[1] for k in pickle.load(f)['missing'] if isinstance(k, tuple) and k[0] == 'MonoScript'})
    if lacking:
        for name in ('links', 'assets', 'raw', 'new-scenes'):                # they have to see the new files
            (work / f'{name}.done').unlink(missing_ok=True)
        (work / 'project-index.pkl').unlink(missing_ok=True)
        shutil.rmtree(work / 'staged', ignore_errors=True)
        raise SystemExit(f'The project lacks {len(lacking)} scripts of the new build: {", ".join(lacking[:20])}{" ..." if len(lacking) > 20 else ""}.\n'
                         'Bring its code up to date first, then start this again. To get the new code as source:\n'
                         f'  python unity_extractor.py recover "{a.new}" "<empty folder>" --no-assets --scenes ""')
    step('changed and new texts, sounds and shaders', 'raw', HERE / 'raw_update.py', a.old, a.new, types, a.project, work, work / 'staged')
    if set(after) - set(before):
        step('new scenes', 'new-scenes', HERE / 'new_scenes.py', a.new, types, a.project, work, work / 'staged')
    cmd = [sys.executable, str(HERE / 'install_staged.py'), str(work / 'staged'), str(a.project), str(work)] + (['--apply', a.apply] if a.apply else [])
    code = subprocess.run(cmd).returncode
    if not code and not a.apply:
        changes.ready_for(work, *a.folders)
    raise SystemExit(code)


if __name__ == '__main__':
    main()
