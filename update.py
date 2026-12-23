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
import argparse, json, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import compare_player_data as cpd, game_settings, layouts, unpack  # noqa: E402


def scenes(game):
    side = cpd.Side(game, version=game_settings.unity_version(cpd.data_dir(game)))
    return next(o for o in side.file('globalgamemanagers').objects.values() if o.type.name == 'BuildSettings').read_typetree()['scenes']


def three_ways(a, work, options):
    import three_way
    more = [x for k, v in options.items() for x in ([f'--{k.replace("_", "-")}'] if v is True else [f'--{k.replace("_", "-")}', str(v)])]
    for name, game in (('base', a.old), ('theirs', a.new)):
        done, out = work / f'{name}.done', work / name
        if done.exists():
            print(f'{name}: already recovered', flush=True)
            continue
        if out.exists():                                                # the rest of an interrupted run of this step
            shutil.rmtree(out)
        t = time.time()
        with open(work / f'{name}.log', 'w') as log:
            code = subprocess.run([sys.executable, str(HERE / 'recover.py'), str(game), str(out), '--jobs', str(a.jobs), *more, *(['--paths', a.paths] if a.paths else [])], stdout=log, stderr=subprocess.STDOUT).returncode
        if code:
            raise SystemExit(f'recovering the {"old" if name == "base" else "new"} build failed, see {work / name}.log')
        done.touch()
        print(f'{"old" if name == "base" else "new"} build recovered: {time.time() - t:.0f}s', flush=True)
    merge = three_way.ThreeWay(work / 'base', work / 'theirs', a.project.resolve(), work, lambda s: print(s, flush=True))      # always anew: the project may have changed since
    ready = merge.run()
    (work / 'assets.done').touch()                                       # the window offers Apply from here on
    if not a.apply:
        print('ready to install' if ready else 'NOT ready: see broken links in update-report.json')
    elif ready:
        merge.apply(Path(a.apply).resolve())
    else:
        raise SystemExit('not installed: some links lead nowhere, see update-report.json')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for a in ('old', 'new', 'project', 'work'):
        p.add_argument(a, type=Path)
    p.add_argument('--apply', metavar='BACKUP', help='install into the project, keeping replaced files in this new folder')
    p.add_argument('--jobs', type=int, default=2, help='scenes compared at the same time (keep it low on a hard disk)')
    p.add_argument('--paths', help='JSON with the paths some assets should get')
    a = p.parse_args()
    work = a.work.resolve()
    (work / 'patches').mkdir(parents=True, exist_ok=True)
    a.old, a.new = unpack.loose(a.old.resolve(), work / 'unpacked-old'), unpack.loose(a.new.resolve(), work / 'unpacked-new')
    versions = [game_settings.unity_version(cpd.data_dir(g)) for g in (a.old, a.new)]
    if versions[0] != versions[1]:
        raise SystemExit(f'the builds were made with different Unity versions ({versions[0]}, {versions[1]}): recover the new one from scratch instead')
    report = a.project / 'recovery-report.json'
    if report.exists() and 'assemblies' in (made := json.loads(report.read_text())):
        three_ways(a, work, made.get('options', {}))
        return
    before, after = scenes(a.old), scenes(a.new)
    (work / 'scenes-old.txt').write_text(''.join(f'{i}:{s}\n' for i, s in enumerate(before)))
    types = work / 'reference-types.json'
    if not types.exists():
        layouts.dump_reference_types(cpd.data_dir(a.new), types)

    def step(name, done, *args, note=None):
        mark = work / f'{done}.done'
        if mark.exists():
            print(f'{name}: already done', flush=True)
            return
        t = time.time()
        with open(work / f'{done}.log', 'w') as log:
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
    with ThreadPoolExecutor(max(a.jobs, 1)) as ex:
        list(ex.map(lambda k: step(f'scenes, part {k + 1} of {a.jobs}', f'scenes-{k}of{a.jobs}', HERE / 'patch_scenes.py', a.old, a.new, types, a.project, work / 'patches', *both[k::a.jobs]), range(a.jobs)))
    step('linking assets', 'links', HERE / 'link_assets.py', a.old, types, a.project, work)
    step('changed and new assets', 'assets', HERE / 'merge_assets.py', a.old, a.new, types, a.project, work, work / 'staged', *(['--paths', a.paths] if a.paths else []))
    step('changed and new texts, sounds and shaders', 'raw', HERE / 'raw_update.py', a.old, a.new, types, a.project, work, work / 'staged')
    if set(after) - set(before):
        step('new scenes', 'new-scenes', HERE / 'new_scenes.py', a.new, types, a.project, work, work / 'staged')
    cmd = [sys.executable, str(HERE / 'install_staged.py'), str(work / 'staged'), str(a.project), str(work)] + (['--apply', a.apply] if a.apply else [])
    raise SystemExit(subprocess.run(cmd).returncode)


if __name__ == '__main__':
    main()
