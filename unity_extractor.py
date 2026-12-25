#!/usr/bin/env python3
"""unity-extractor: a built Unity game back into a Unity project.

  unity_extractor.py recover <game folder> <new project folder> [options]
      A complete project from nothing but the game.

  unity_extractor.py update <old game> <new game> <project> <work folder> [options]
      A project that already exists, brought up to a newer build without losing the work done on it.

  unity_extractor.py package <project> <out.unitypackage> <asset, folder or pattern>... [options]
      Part of a project, with everything it needs, as a Unity package.

  unity_extractor.py [<game folder>]
      All of this in a window (app.py), with the game already chosen if one is named.

Add --help to any of them for the options. --version says which version this is."""
import os, runpy, sys
from pathlib import Path

if __name__ == '__main__':
    mode = sys.argv[1] if len(sys.argv) > 1 else 'app'
    if mode in ('-h', '--help'):
        print(__doc__)
        raise SystemExit
    if mode in ('-V', '--version'):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import version
        print('unity-extractor', version.VERSION)
        raise SystemExit
    if mode not in ('recover', 'update', 'package', 'app'):
        if len(sys.argv) != 2 or not os.path.exists(mode):
            raise SystemExit(__doc__)
        sys.argv.insert(1, 'app')               # a game's folder or program, dropped on the start file
        mode = 'app'
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    if (here / 'bundled').is_dir():             # a release download brings the programs it calls, see packaging/
        os.environ['PATH'] = os.pathsep.join([*map(str, sorted((here / 'bundled').iterdir())), os.environ.get('PATH', '')])
    sys.argv[:2] = [f'{here / mode}.py']
    runpy.run_path(sys.argv[0], run_name='__main__')
