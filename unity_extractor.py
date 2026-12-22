#!/usr/bin/env python3
"""unity-extractor: a built Unity game back into a Unity project.

  unity_extractor.py recover <game folder> <new project folder> [options]
      A complete project from nothing but the game.

  unity_extractor.py update <old game> <new game> <project> <work folder> [options]
      A project that already exists, brought up to a newer build without losing the work done on it.

  unity_extractor.py package <project> <out.unitypackage> <asset, folder or pattern>... [options]
      Part of a project, with everything it needs, as a Unity package.

  unity_extractor.py
      All of this in a window (app.py).

Add --help to any of them for the options."""
import runpy, sys
from pathlib import Path

if __name__ == '__main__':
    mode = sys.argv[1] if len(sys.argv) > 1 else 'app'
    if mode not in ('recover', 'update', 'package', 'app'):
        raise SystemExit(__doc__)
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    sys.argv[:2] = [f'{here / mode}.py']
    runpy.run_path(sys.argv[0], run_name='__main__')
