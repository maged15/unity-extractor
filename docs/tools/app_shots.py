#!/usr/bin/env python3
"""Pictures of the window, taken off-screen from a real recovery of a game.

  app_shots.py <repository> <work folder> <game folder> <pictures folder>

Run it under a display of its own (make.sh uses `gamescope --backend headless`), never on the desktop: it takes the
window itself with ImageMagick's `import`. The game is linked into the work folder and both fields hold relative
paths, so no home folder appears in a picture."""
import os, shutil, subprocess, sys, time, tkinter as tk
from pathlib import Path

repo, work, game, out = (Path(p).resolve() for p in sys.argv[1:5])
shutil.rmtree(work, ignore_errors=True)
(work / 'games').mkdir(parents=True)
(work / 'games/Mini').symlink_to(game)
os.environ['XDG_CONFIG_HOME'] = str(work / 'config')
os.chdir(work)
sys.path.insert(0, str(repo))
import app


def window(dark):
    app.KEEP.unlink(missing_ok=True)
    app.dark = lambda: dark
    root = tk.Tk(className='unity-extractor')
    a = app.App(root)
    root.geometry('1140x750+0+0')
    return root, a


def wait(root, done, seconds=60):
    end = time.time() + seconds
    while not done() and time.time() < end:
        root.update()
        time.sleep(.03)
    if not done():
        raise SystemExit('the window did not get there in time')


def pause(root, seconds):
    end = time.time() + seconds
    while time.time() < end:
        root.update()
        time.sleep(.03)


def shot(root, name):
    pause(root, .6)
    subprocess.run(['import', '-window', str(root.winfo_id()), str(out / f'{name}.png')], check=True)


for dark, theme in ((False, 'light'), (True, 'dark')):
    root, a = window(dark)
    wait(root, lambda: a.ready is not None)
    a.vars['game'].set('games/Mini')
    a.vars['out'].set(f'projects/Mini {theme}')
    wait(root, lambda: any(a.sizes.values()) and 'disabled' not in a.start_recover.state())
    pause(root, 2)
    shot(root, f'app-{theme}')
    a.start_recover.invoke()
    wait(root, lambda: a.run is None, 120)
    shot(root, f'app-done-{theme}')
    if '--all' in sys.argv:             # the other pages too, to look at while working on the window
        for page in ('update', 'package', 'about'):
            a.mode.set(page)
            a.turn()
            shot(root, f'app-{page}-{theme}')
    root.destroy()
