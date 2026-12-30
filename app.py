#!/usr/bin/env python3
"""unity-extractor with a window: choose the game, choose a folder, press Start.

  python app.py [<game folder>]

It runs the same commands as unity_extractor.py and shows how far they are. Nothing but Python itself is needed to
open it; what the extractor needs is checked here, and the Python packages can be installed with one button."""
import json, os, queue, re, shutil, signal, subprocess, sys, threading, time, webbrowser
from pathlib import Path

import changes
import theme
import unpack
from version import VERSION

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:
    raise SystemExit('This Python has no window toolkit. On Ubuntu or Debian: sudo apt install python3-tk') from None

HERE = Path(__file__).resolve().parent
WINDOWS, MAC = sys.platform == 'win32', sys.platform == 'darwin'
KEEP = Path(os.environ.get('APPDATA') or (Path.home() / 'Library/Application Support' if MAC else os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')) / 'unity-extractor' / 'app.json'
VENV = HERE / '.venv' / ('Scripts/python.exe' if WINDOWS else 'bin/python')
# Started by a double click there is no console, and every program started from such a process would open one of its own.
PYTHON = str(Path(sys.executable).with_name('python.exe')) if sys.executable.lower().endswith('pythonw.exe') else sys.executable
HIDDEN = {'creationflags': 0x08000000} if WINDOWS else {}
CODE = (('auto', "The game's own code as source, other libraries as DLLs (recommended)"), ('all', 'Try source for everything'), ('libraries', 'Keep all code as DLLs (fastest)'))
HOME = 'https://github.com/maged15/unity-extractor'


# ---- what is in a folder ---------------------------------------------------------------------------
def game_folder(path):
    """(folder, its _Data folder) for whatever of a game was chosen: the folder, the _Data folder or the program."""
    p = Path(path).expanduser()
    if p.is_file():
        p = p.parent
    if not p.is_dir():
        return None, None
    if p.name.endswith('_Data') and unpack.is_data(p):
        return p.parent, p
    for q in (p, *sorted(x for x in p.iterdir() if x.is_dir())):
        try:
            return q, unpack.data_dir(q)
        except unpack.NoGame:
            pass
    return None, None


def scene_list(text):
    """The typed scene numbers as the command takes them ('' for all), or None when they are not written like 0,3,7-9."""
    parts = [re.sub(r'\s', '', x) for x in text.split(',') if x.strip()]

    def ok(x):
        m = re.fullmatch(r'(\d+)(?:-(\d+))?', x)
        return m and (m[2] is None or int(m[2]) >= int(m[1]))
    return ','.join(parts) if all(ok(x) for x in parts) else None


def package_file(text):
    """The file that an export under this name writes, or None while there is no name yet."""
    p = Path(text).expanduser()
    return None if not p.name else p if p.suffix == '.unitypackage' else p.with_name(p.name + '.unitypackage')


def look(path):
    """What can be said about a game without reading all of it."""
    folder, data = game_folder(path)
    if not folder:
        return None
    got = {'folder': folder, 'data': data, 'name': unpack.game_name(data), 'archive': False, 'il2cpp': (folder / 'GameAssembly.dll').exists() or (folder / 'GameAssembly.so').exists() or (data / 'il2cpp_data').exists()}
    for n in ('globalgamemanagers', 'mainData', 'data.unity3d'):
        if (data / n).exists():
            with open(data / n, 'rb') as f:
                m = re.search(rb'(\d{1,4}\.\d+\.\d+[abfpx]\d+)', f.read(4096))
            got['unity'], got['archive'] = m[1].decode() if m else None, n == 'data.unity3d'
            break
    return got


def size(folder):
    n = 0
    for root, _, files in os.walk(folder, followlinks=True):
        for f in files:
            try:
                n += os.stat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return n


def nice(n):
    return f'{n / 1e9:.1f} GB' if n >= 1e9 else f'{n / 1e6:.0f} MB' if n >= 1e6 else f'{n / 1e3:.0f} KB'


def free(path):
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    return shutil.disk_usage(p).free


def editor(version, given=None):
    sys.path.insert(0, str(HERE))
    from scripts import find_editor
    return find_editor(version, given)


def direct3d12():
    """Whether the library that reads shader model 6 is there."""
    sys.path[:0] = [p for p in (str(HERE), str(HERE / 'shader_rebuild')) if p not in sys.path]
    try:
        import dxil
        return bool(dxil.library_path())
    except ImportError:
        return False


def compiler(editor):
    from scripts import find_compiler
    return find_compiler(editor)


def dark():
    try:
        if WINDOWS:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as k:
                return not winreg.QueryValueEx(k, 'AppsUseLightTheme')[0]
        cmd = ['defaults', 'read', '-g', 'AppleInterfaceStyle'] if MAC else ['gsettings', 'get', 'org.gnome.desktop.interface', 'color-scheme']
        return 'dark' in subprocess.run(cmd, capture_output=True, encoding='utf-8', errors='replace', timeout=3).stdout.lower()
    except Exception:  # noqa: BLE001 -- a matter of taste only
        return False


def show(path):
    if WINDOWS:
        os.startfile(path)  # noqa: S606
    else:
        subprocess.Popen(['open' if MAC else 'xdg-open', str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def version():
    """The version, as the changelog has it. What came after the last release has no number yet."""
    try:
        heads = re.findall(r'^## (.+)$', (HERE / 'CHANGELOG.md').read_text(encoding='utf-8'), re.M)
    except OSError:
        return ''
    number = next((h.split(' ')[0] for h in heads if h[0].isdigit()), '')
    return f'{number} and later changes' if heads and not heads[0][0].isdigit() else number


class Run:
    """One command in the background. Its lines arrive in a queue; the last entry is its exit code."""
    def __init__(self, args, env=None):
        self.lines, self.stopped = queue.Queue(), False
        more = {'creationflags': 0x08000200} if WINDOWS else {'start_new_session': True}      # no console, a process group of its own
        self.p = subprocess.Popen([str(a) for a in args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, encoding='utf-8', errors='replace', bufsize=1,
                                  env={**os.environ, 'PYTHONUNBUFFERED': '1', 'PYTHONIOENCODING': 'utf-8', 'UNITY_EXTRACTOR_PROGRESS': '1', **(env or {})}, **more)
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        for l in self.p.stdout:
            self.lines.put(l.rstrip('\n'))
        self.lines.put(self.p.wait())

    def stop(self):
        self.stopped = True
        if self.p.poll() is None:
            if WINDOWS:
                subprocess.run(['taskkill', '/T', '/F', '/PID', str(self.p.pid)], capture_output=True, **HIDDEN)
            else:
                os.killpg(self.p.pid, signal.SIGTERM)


# ---- the window --------------------------------------------------------------------------------------
class App:
    def __init__(self, root, game=None):
        self.root, self.run, self.after, self.t0 = root, None, None, 0
        try:
            self.kept = json.loads(KEEP.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            self.kept = {}
        if game:
            self.kept.update(game=str(game), out='')
        self.python = str(VENV) if VENV.exists() else os.environ.get('UNITY_EXTRACTOR_PYTHON') or PYTHON
        self.ready, self.found, self.sizes, self.compilers, self.game = None, {}, {}, {}, None
        root.title(f'unity-extractor {VERSION}')
        self.build(self.kept.get('dark', dark()))
        px = self.t.px
        root.geometry(f'{min(px(1140), root.winfo_screenwidth() - 40)}x{min(px(750), root.winfo_screenheight() - 90)}')
        root.minsize(min(px(1130), root.winfo_screenwidth() - 40), min(px(690), root.winfo_screenheight() - 90))
        root.protocol('WM_DELETE_WINDOW', self.close)
        threading.Thread(target=self.check_python, daemon=True).start()
        self.tick()

    def build(self, is_dark, page='recover'):
        """Everything in the window, in one theme. Also called when the theme is changed."""
        root = self.root
        for w in root.winfo_children():
            w.destroy()
        self.dark = tk.BooleanVar(root, value=bool(is_dark))
        t = self.t = theme.Theme(root, bool(is_dark))
        self.c, self.vars, self.page, self.listed = t.c, {}, None, None
        side = ttk.Frame(root, style='Side.TFrame', padding=(t.px(16), t.px(22), t.px(16), t.px(16)))
        side.pack(side='left', fill='y')
        head = ttk.Frame(side, style='Side.TFrame')
        head.pack(fill='x', pady=(0, t.px(22)))
        self.logo = None
        try:
            self.logo = tk.PhotoImage(master=root, file=HERE / 'look/icon.png')
            root.iconphoto(True, self.logo)
            if WINDOWS:
                root.iconbitmap(default=str(HERE / 'look/icon.ico'))
            self.small = tk.PhotoImage(master=root, file=HERE / f'look/icon-{min((36, 54, 72), key=lambda n: abs(n - t.px(36)))}.png')
            ttk.Label(head, image=self.small, style='Name.TLabel').pack(side='left', padx=(t.px(4), t.px(10)))
        except tk.TclError:
            pass                                    # a window without its picture is still a window
        ttk.Label(head, text='unity-extractor', style='Name.TLabel').pack(side='left')
        self.tabs = ttk.Frame(side, style='Side.TFrame')
        self.tabs.pack(fill='x')
        self.mode = tk.StringVar(root, value=page)
        for k, text in (('recover', 'Recover a game'), ('update', 'Update a project'), ('package', 'Export assets'), ('about', 'About')):
            ttk.Radiobutton(self.tabs, text=f'  {text}', value=k, variable=self.mode, style='Nav.Toolbutton', compound='left', command=self.turn,
                            image=(t.icon(k, 'soft', 'side'), 'selected', t.icon(k, 'main', 'pick'), 'disabled', t.icon(k, 'off', 'side'), 'active', t.icon(k, 'text', 'chip'))).pack(fill='x', pady=(0, t.px(4)))
        self.shade = ttk.Checkbutton(side, text='  Dark', variable=self.dark, style='Side.TCheckbutton', command=self.repaint)
        self.shade.pack(side='bottom', anchor='w', padx=t.px(4))
        page_frame = lambda: ttk.Frame(root, padding=(t.px(26), t.px(20), t.px(26), t.px(20)))
        self.pages = {k: page_frame() for k in ('recover', 'update', 'package', 'about', 'work')}
        for k, f in self.pages.items():
            getattr(self, f'build_{k}')(f)
        self.turn()

    def repaint(self):
        if self.run is None:
            self.save()
            self.kept['dark'] = self.dark.get()
            self.build(self.dark.get(), self.mode.get())

    # ---- pieces -------------------------------------------------------------------------------------
    def heading(self, page, title, text):
        ttk.Label(page, text=title, style='Title.TLabel').pack(anchor='w')
        ttk.Label(page, text=text, style='PageSoft.TLabel').pack(anchor='w', pady=(self.t.px(2), self.t.px(14)))

    def halves(self, page):
        """A wide column for what is chosen and a narrow one for what comes of it."""
        px = self.t.px
        right = ttk.Frame(page, width=px(318))
        right.pack(side='right', fill='y', padx=(px(16), 0))
        right.pack_propagate(False)
        left = ttk.Frame(page)
        left.pack(side='left', fill='both', expand=True)
        return left, right

    def card(self, page, title=None, grow=False, note=None):
        px = self.t.px
        f = ttk.Frame(page, style='Card.TFrame', padding=(px(18), px(14), px(18), px(15)))
        f.pack(fill='both' if grow else 'x', expand=grow, pady=(0, px(12)))
        if title:
            row = ttk.Frame(f, style='In.TFrame')
            row.pack(fill='x', pady=(0, px(8)))
            ttk.Label(row, text=title, style='Head.TLabel').pack(side='left')
            if note:
                ttk.Label(row, text=note, style='SmallSoft.TLabel').pack(side='left', padx=(px(10), 0))
            f.head = row
        return f

    def words(self, parent, text='', style='Soft', **pack):
        """Text that breaks its lines where its place ends."""
        l = ttk.Label(parent, style=f'{style}.TLabel', justify='left')
        l.place_in = {'anchor': 'w', 'fill': 'x', **pack}
        l.bind('<Configure>', lambda e: l.configure(wraplength=e.width - self.t.px(6)))
        self.say(l, text)
        return l

    def chooser(self, f, key, kind, changed, note=None):
        """A path with a button to choose it, and a line below that says what it is."""
        px, v = self.t.px, tk.StringVar(self.root, value=self.kept.get(key, ''))
        self.vars[key] = v
        row = ttk.Frame(f, style='In.TFrame')
        row.pack(fill='x')
        ttk.Button(row, text='Browse...', command=lambda: self.ask(kind, v)).pack(side='right')
        ttk.Entry(row, textvariable=v).pack(side='left', fill='x', expand=True, padx=(0, px(8)))
        l = self.words(f, note or '', pady=(px(7), 0))
        v.trace_add('write', lambda *_: self.later(changed))
        return l

    def later(self, f):
        """Run a check once typing has paused."""
        if self.after:
            self.root.after_cancel(self.after)
        self.after = self.root.after(250, f)

    def ask(self, kind, v):
        """The desktop's own dialog where Tk's is a poor one."""
        start = Path(v.get()).expanduser() if v.get() else Path.home()
        while not start.is_dir() and start != start.parent:
            start = start.parent
        title = {'folder': 'Choose a folder', 'game': 'Choose the game folder', 'save': 'Save as'}[kind]
        if not WINDOWS and not MAC and shutil.which('zenity'):
            cmd = ['zenity', '--file-selection', f'--title={title}', f'--filename={start}/' + ('assets.unitypackage' if kind == 'save' else '')] + (['--save'] if kind == 'save' else ['--directory'])
            box = Run(cmd)

            def wait(got=''):
                while not box.lines.empty():
                    x = box.lines.get()
                    if isinstance(x, int):
                        return v.set(got) if x == 0 and got else None
                    got = x if x.startswith('/') else got
                self.root.after(80, wait, got)
            return wait()
        got = filedialog.asksaveasfilename(title=title, initialdir=start, defaultextension='.unitypackage', filetypes=[('Unity package', '*.unitypackage')]) if kind == 'save' else filedialog.askdirectory(title=title, initialdir=start)
        if got:
            v.set(got)

    def say(self, label, text, style=None):
        """Change such a text. Without words it takes no room."""
        label.configure(text=text, **({'style': f'{style}.TLabel'} if style else {}))
        if text:
            label.pack(**label.place_in)
        else:
            label.pack_forget()

    def turn(self, to=None):
        to = to or self.mode.get()
        if self.page:
            self.pages[self.page].pack_forget()
        self.page = to
        self.pages[to].pack(fill='both', expand=True)
        for b in (*self.tabs.winfo_children(), self.shade):
            b.state(['disabled' if to == 'work' else '!disabled'])
        if to in ('recover', 'update', 'package'):
            getattr(self, f'check_{to}')()

    # ---- recover ------------------------------------------------------------------------------------
    def build_recover(self, page):
        px = self.t.px
        self.heading(page, 'Recover a game', 'Turns a built Unity game back into a project you can open, edit and build.')
        left, right = self.halves(page)
        f = self.card(left, 'Game', note="the folder with the game's program in it")
        self.game_note = self.chooser(f, 'game', 'game', self.check_recover)
        self.chips = ttk.Frame(f, style='In.TFrame')
        self.out_note = self.chooser(self.card(left, 'New project', note='a new or empty folder'), 'out', 'folder', self.check_recover)
        o = self.card(left, 'Options')
        self.code = ttk.Combobox(o, state='readonly', values=[t for _, t in CODE])
        self.code.current(next((i for i, (k, _) in enumerate(CODE) if k == self.kept.get('code')), 0))
        self.code.pack(fill='x')
        self.code.bind('<<ComboboxSelected>>', lambda _: (self.code.selection_clear(), self.tell()))
        self.flags = {}
        grid = ttk.Frame(o, style='In.TFrame')
        grid.pack(fill='x', pady=(px(9), 0))
        for i, (k, flag, on, text) in enumerate((('shaders', '--no-shaders', True, 'Decompile shaders'), ('assets', '--no-assets', True, 'Recover assets too'), ('separate', '--no-separate', True, 'Take merged meshes apart'),
                                                 ('outline', '--no-outline', True, 'Link prefab copies in scenes'), ('join', '--no-join', True, 'Join identical assets'), ('prefabs', '--new-prefabs', False, 'New prefabs for repeats'))):
            v = tk.BooleanVar(self.root, value=self.kept.get(k, on))
            self.flags[k] = (v, flag)
            ttk.Checkbutton(grid, text=f'  {text}', variable=v, command=self.tell).grid(row=i // 2, column=i % 2, sticky='w', padx=(0, px(26)), pady=px(3))
        row = ttk.Frame(o, style='In.TFrame')
        row.pack(fill='x', pady=(px(9), 0))
        ttk.Label(row, text='Parts at once', style='Card.TLabel').pack(side='left', padx=(0, px(6)))
        most = max(os.cpu_count() or 4, 1)
        self.jobs = tk.StringVar(self.root, value=str(self.kept.get('jobs', min(4, most))))

        def step(by):
            self.jobs.set(str(min(max(int(self.number(self.jobs.get())) + by, 1), most)))
            self.tell()
        ttk.Button(row, image=self.t.icon('less', 'soft', 'card'), style='Flat.TButton', command=lambda: step(-1)).pack(side='left')
        ttk.Label(row, textvariable=self.jobs, style='Bold.TLabel', width=3, anchor='center').pack(side='left')
        ttk.Button(row, image=self.t.icon('more', 'soft', 'card'), style='Flat.TButton', command=lambda: step(1)).pack(side='left')
        self.scenes = tk.StringVar(self.root)
        ttk.Entry(row, textvariable=self.scenes, width=12).pack(side='right')
        ttk.Label(row, text='Only scenes (0,3,7-9)', style='Card.TLabel').pack(side='right', padx=(0, px(8)))
        self.scenes.trace_add('write', lambda *_: (self.tell(), self.later(self.check_recover)))
        self.words(left, "Use this only with games you own, and don't share what you extract.", 'PageSoft', side='bottom')

        self.start_recover = ttk.Button(right, text='Start', style='Main.TButton', command=self.go_recover)
        self.start_recover.pack(side='bottom', fill='x')
        self.tools = ttk.Frame(self.card(right, 'Ready to start?'), style='In.TFrame')
        self.tools.pack(fill='x')
        f = self.card(right, 'As a command')
        ttk.Button(f.head, image=self.t.icon('copy', 'soft', 'card'), style='Flat.TButton', command=self.copy).pack(side='right')
        well = ttk.Frame(f, style='Well.TFrame', padding=px(9))
        well.pack(fill='both', expand=True)
        self.command = self.log(well, height=5, font=self.t.fonts['mono'])
        self.command.pack(fill='both', expand=True)

    def log(self, parent, **more):
        return tk.Text(parent, **{**dict(state='disabled', wrap='word', relief='flat', borderwidth=0, highlightthickness=0, background=self.c['field'], foreground=self.c['soft'], insertbackground=self.c['text'], selectbackground=self.c['main'], selectforeground=self.c['on'], font='TkFixedFont'), **more})

    def recover_args(self):
        """What to add to `recover <game> <project>`, without what is so anyway."""
        kind, jobs, scenes = CODE[self.code.current()][0], self.number(self.jobs.get()), scene_list(self.scenes.get())
        args = ['--scripts', kind] if kind != 'auto' else []
        args += [flag for v, flag in self.flags.values() if v.get() == (flag == '--new-prefabs')]
        args += ['--jobs', jobs] if jobs != '4' else []
        args += ['--scenes', self.scenes.get().strip() if scenes is None else scenes] if scenes != '' else []
        return args + (['--editor', self.kept['editor']] if self.kept.get('editor') else [])

    def tell(self):
        """The command that does what the page says, for a terminal or a script."""
        quote = lambda x: f'"{x}"' if re.search(r'[^\w@%+=:,./\\-]', x) or not x else x
        start = ('unity-extractor.bat' if WINDOWS else './unity-extractor.sh') if (HERE / 'bundled').is_dir() else 'python unity_extractor.py'
        self.line = ' '.join([start, 'recover', *(quote(self.vars[k].get().strip() or f'<{t}>') for k, t in (('game', 'game folder'), ('out', 'new project folder'))), *map(quote, self.recover_args())])
        self.command.configure(state='normal')
        self.command.delete('1.0', 'end')
        self.command.insert('1.0', self.line)
        self.command.configure(state='disabled')

    def copy(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.line)

    def check_python(self):
        """Whether the Python packages the extractor needs are there."""
        need = list(dict.fromkeys(re.findall(r'(?m)^\w[\w-]*', (HERE / 'requirements.txt').read_text(encoding='utf-8'))))         # the names alone; one can have a line for older Pythons too
        code = 'import importlib.util as u, os, sys; sys.path += [p for p in [os.environ.get("UNITY_EXTRACTOR_NUMPY")] if p]; print(",".join(n for n in sys.argv[1:] if u.find_spec({"Pillow": "PIL"}.get(n, n)) is None))'
        try:
            r = subprocess.run([self.python, '-c', code, *need], capture_output=True, encoding='utf-8', errors='replace', timeout=60, **HIDDEN)
            self.ready = [x for x in r.stdout.strip().split(',') if x] if r.returncode == 0 else need
        except (OSError, subprocess.SubprocessError):
            self.ready = need

    def list_tools(self, rows):
        """What the work needs, one below the other: (name, state, a word beside it, a line below it, a button)."""
        if [r[:4] for r in rows] == self.listed:
            return
        self.listed, px = [r[:4] for r in rows], self.t.px
        for w in self.tools.winfo_children():
            w.destroy()
        for name, state, word, text, button in rows:
            row = ttk.Frame(self.tools, style='In.TFrame')
            row.pack(fill='x', pady=px(2))
            ttk.Label(row, image=self.t.icon(state.lower(), state.lower(), 'card', 18, 2.2), style='Card.TLabel').pack(side='left', anchor='n', padx=(0, px(8)))
            if button:
                ttk.Button(row, text=button[0], command=button[1], padding=(px(10), px(3))).pack(side='right', anchor='n')
            body = ttk.Frame(row, style='In.TFrame')
            body.pack(side='left', fill='x', expand=True)
            line = ttk.Frame(body, style='In.TFrame')
            line.pack(fill='x')
            ttk.Label(line, text=name, style='Card.TLabel').pack(side='left')
            if word:
                ttk.Label(line, text=word, style='SmallSoft.TLabel').pack(side='right')
            if text:
                self.words(body, text, 'SmallBad' if state == 'Bad' else 'SmallSoft')

    def check_recover(self):
        px = self.t.px
        g = self.game = look(self.vars['game'].get()) if self.vars['game'].get().strip() else None
        ok = bool(g)
        for w in self.chips.winfo_children():
            w.destroy()
        self.chips.pack_forget()
        self.say(self.game_note, '')
        if not g:
            typed = bool(self.vars['game'].get().strip())
            self.say(self.game_note, 'There is no Unity game in this folder. It should hold a folder whose name ends in _Data.' if typed else 'Nothing in it is changed.', 'Bad' if typed else 'Soft')
        else:
            k = str(g['folder'])
            if k not in self.sizes:
                self.sizes[k] = 0
                threading.Thread(target=lambda: self.sizes.update({k: size(k)}), daemon=True).start()
                self.root.after(1500, self.check_recover)
            for text in (g['name'], f"Unity {g.get('unity') or 'version unknown'}", 'IL2CPP' if g['il2cpp'] else 'Mono', nice(self.sizes[k]) if self.sizes[k] else None):
                if text:
                    ttk.Label(self.chips, text=text, style='Chip.TLabel').pack(side='left', padx=(0, px(7)))
            self.chips.pack(anchor='w', pady=(px(10), 0))
            notes = ['Its files are packed in one archive. It is unpacked into the project folder while the work runs, which needs room for a while.'] * g['archive'] + ['IL2CPP: the code is read back from machine code. Methods that cannot be recovered throw an error that says why, and others can still be wrong.'] * g['il2cpp']
            self.say(self.game_note, '\n'.join(notes), 'Warn' if g['il2cpp'] else 'Soft')
            if not self.vars['out'].get().strip():
                self.vars['out'].set(str(Path.home() / f"{g['name']} project"))
        out = self.vars['out'].get().strip()
        if not out:
            self.say(self.out_note, 'The Unity project is written there.')
            ok = False
        else:
            p = Path(out).expanduser()
            inside = g and (p.resolve() == g['folder'].resolve() or g['folder'].resolve() in p.resolve().parents)
            if inside:
                self.say(self.out_note, 'Choose a place outside the game\'s own folder.', 'Bad')
                ok = False
            elif unpack.in_use(p):
                self.say(self.out_note, 'This folder is not empty. Choose a new or empty one.', 'Bad')
                ok = False
            else:
                have, need = free(p), 2.5 * self.sizes.get(str(g['folder']), 0) if g else 0
                self.say(self.out_note, f'{nice(have)} free' + (f'. A project can need about {nice(need)}, so this may not be enough.' if need > have else ''), 'Warn' if need > have else 'Soft')
        rows = []
        if scene_list(self.scenes.get()) is None:                       # leaving them out would recover the whole game instead
            rows.append(('Only scenes', 'Bad', '', 'Write their numbers like 0,3,7-9, or nothing for all scenes.', None))
            ok = False
        if self.ready is None:
            rows.append(('Python packages', 'Soft', 'looking', '', None))
            self.root.after(300, lambda: self.page == 'recover' and self.check_recover())
            ok = False
        elif self.ready:
            rows.append(('Python packages', 'Bad', '', 'missing: ' + ', '.join(self.ready), ('Install', self.install)))
            ok = False
        else:
            rows.append(('Python packages', 'Good', 'installed', '', None))
        if g:
            e = self.found['editor'] = editor(g['unity'], self.kept.get('editor')) if g.get('unity') else None
            rows.append(('Unity editor', 'Good', g['unity'], '', None) if e else ('Unity editor', 'Soft', '', f"{g.get('unity')} not found. You need it to open the project.", ('Locate', self.locate_editor)))
            if e not in self.compilers:
                self.compilers[e] = compiler(e)
            il = shutil.which('ilspycmd') or next((str(p) for p in (Path.home() / '.dotnet/tools').glob('ilspycmd*')), None)
            lacks = [] if self.compilers[e] else ['the .NET SDK or a Unity editor']
            lacks += [] if il else ['ILSpy (dotnet tool install -g ilspycmd)']
            rows.append(('Code as C#', 'Warn', '', f"needs {' and '.join(lacks)}. Without it code stays as DLLs.", None) if lacks else ('Code as C#', 'Good', 'ready', '', None))
            d = self.kept.get('d3dasm') or os.environ.get('D3DASM') or shutil.which('d3dasm') or (HERE / 'shader_rebuild' / 'd3dasm')
            self.found['d3dasm'] = d if Path(d).is_file() else None
            rows.append(('Shaders', 'Good', 'ready', '', None) if self.found['d3dasm'] else ('Shaders', 'Warn', '', 'd3dasm not found. Direct3D shaders keep only their properties.', ('Locate', self.locate_d3dasm)))
            if self.found['d3dasm'] and not direct3d12():
                rows.append(('Direct3D 12', 'Soft', '', 'dxil-spirv not found. Only few games need it, for shader model 6.', None))
            rows.append(('Sounds', 'Good', 'ready', '', None) if shutil.which('ffmpeg') else ('Sounds', 'Warn', '', 'ffmpeg not found. Some sounds are left out. Get it from ffmpeg.org.', None))
        self.list_tools(rows)
        self.tell()
        self.start_recover.state(['!disabled' if ok else 'disabled'])

    def locate_editor(self):
        got = filedialog.askdirectory(title='Folder of the Unity editor')
        if got:
            if editor(self.game['unity'], got):
                self.kept['editor'] = got
            else:
                messagebox.showwarning('unity-extractor', 'There is no Unity editor in this folder.')
            self.check_recover()

    def locate_d3dasm(self):
        got = filedialog.askopenfilename(title='The d3dasm program')
        if got:
            self.kept['d3dasm'] = got
            self.check_recover()

    def install(self):
        if not messagebox.askokcancel('unity-extractor', 'This downloads the Python packages in requirements.txt from pypi.org and puts them into a folder named .venv beside this program. Continue?'):
            return
        steps = [[PYTHON, '-m', 'venv', str(HERE / '.venv')], [str(VENV), '-m', 'pip', 'install', '--disable-pip-version-check', '-r', str(HERE / 'requirements.txt')]]

        def done(code):
            if code == 0 and steps:
                return self.begin('Installing Python packages', steps.pop(0), done, keep=True)
            if code == 0:
                self.python, self.ready = str(VENV), None
                threading.Thread(target=self.check_python, daemon=True).start()
                return self.finish('Python packages installed', 'Go back and press Start.', 'Good')
            self.finish('The packages could not be installed', 'The last lines below say why.', 'Bad')
        self.begin('Installing Python packages', steps.pop(0), done)

    def go_recover(self):
        g, out = self.game, Path(self.vars['out'].get().strip()).expanduser()
        args = [self.python, HERE / 'unity_extractor.py', 'recover', g['folder'], out, *self.recover_args()]
        self.kept.update({k: v.get() for k, (v, _) in self.flags.items()}, code=CODE[self.code.current()][0], jobs=int(self.number(self.jobs.get())))
        self.begin(f"Recovering {g['name']}", args, lambda code: self.done_recover(code, out), {'D3DASM': str(self.found['d3dasm'])} if self.found.get('d3dasm') else None, where=out)

    def number(self, text):
        return str(min(max(int(text), 1), 64)) if text.strip().isdigit() else '4'

    def done_recover(self, code, out):
        f = out / 'recovery-report.json'
        if code or not f.exists():
            return self.finish('The recovery did not finish', 'The last lines below say why. ' + ('The folder keeps what was written so far; empty it before you try again.' if unpack.in_use(out) else ''), 'Bad', out)
        r = json.loads(f.read_text(encoding='utf-8'))
        w, a = r['written'], collections_of(r['assemblies'])
        rows = [(w.get('scenes', 0), 'scenes'), (w.get('prefab files', 0), 'prefabs'), (w.get('native files', 0) + sum(v for k, v in w.items() if k.startswith('raw ')), 'asset files'), (w.get('shader programs decompiled', 0), 'shader programs'),
                (a.get('source', 0), 'C# assemblies'), (a.get('library', 0), 'DLLs'), (a.get('package', 0), 'from packages')]
        text = f"Open the folder with Unity {r['unity']}."
        bad = sum(len(v) for v in r['problems'].values()) + sum(r['references without a target'].values())
        if bad:
            text += f' {bad:,} things could not be recovered. They are listed in recovery-report.json, by kind: ' + ', '.join(f'{k} ({len(v)})' for k, v in list(r['problems'].items())[:5]) + '.'
        self.finish(f"{r['game']} is recovered", text, 'Warn' if bad else 'Good', out, f, [x for x in rows if x[0]])

    # ---- update -------------------------------------------------------------------------------------
    def build_update(self, page):
        px, self.up = self.t.px, {}
        self.heading(page, 'Update a project', 'Brings a recovered project up to a newer build of its game and keeps what you changed.')
        left, right = self.halves(page)
        for key, title, hint, note in (('old', 'Old build', 'the one the project was made from', ''), ('new', 'New build', 'the one to bring in', ''), ('project', 'Unity project', 'yours, closed in Unity', ''),
                                       ('work', 'Work folder', 'for what comes in between', 'Can be used again to carry on after a stop.')):
            self.up[key] = self.chooser(self.card(left, title, note=hint), f'update-{key}', 'folder', self.check_update, note)
        self.apply = ttk.Button(right, text='Apply to the project...', style='Main.TButton', command=lambda: self.go_update(True))
        self.apply.pack(side='bottom', fill='x')
        self.compare = ttk.Button(right, text='Compare the builds', style='Main.TButton', command=lambda: self.go_update(False))
        self.compare.pack(side='bottom', fill='x', pady=(0, px(10)))
        self.lacking = self.words(right, '', 'PageBad', side='bottom', pady=(0, px(12)))
        self.steps(right, 'How it goes', ('Compare. Both builds are read, and what the developers changed is put into the work folder. Your project is not touched.', 'Look through the result if you like. A list names everything both sides changed; there your version stays.', 'Apply. Every file that is replaced or taken out is kept in a backup folder first.'))

    def steps(self, page, title, texts):
        f, px = self.card(page, title), self.t.px
        for i, text in enumerate(texts):
            row = ttk.Frame(f, style='In.TFrame')
            row.pack(fill='x', pady=(px(8) if i else 0, 0))
            ttk.Label(row, text=str(i + 1), style='Chip.TLabel').pack(side='left', anchor='n', padx=(0, px(10)))
            box = ttk.Frame(row, style='In.TFrame')
            box.pack(side='left', fill='x', expand=True)
            self.words(box, text)

    def check_update(self):
        get = lambda k: self.vars[f'update-{k}'].get().strip()
        ok, unity = self.ready == [], {}
        self.say(self.lacking, 'Python packages are missing: press Install under "Recover a game" first.' if self.ready else '')
        for k in ('old', 'new'):
            g = look(get(k)) if get(k) else None
            unity[k] = g and g.get('unity')
            self.say(self.up[k], f"{g['name']}   ·   Unity {g.get('unity')}" if g else 'There is no Unity game in this folder.' if get(k) else '', 'Good' if g else 'Bad')
            ok = ok and bool(g)
        if unity['old'] and unity['new'] and unity['old'] != unity['new']:
            self.say(self.up['new'], f"Made with Unity {unity['new']}, the old one with {unity['old']}. Recover the new build from scratch instead.", 'Bad')
            ok = False
        p = Path(get('project')).expanduser() if get('project') else None
        real = bool(p) and (p / 'Assets').is_dir() and (p / 'ProjectSettings').is_dir()
        busy = real and (p / 'Temp/UnityLockfile').exists()
        self.say(self.up['project'], 'The project seems to be open in Unity. Close it before you press Apply.' if busy else 'Found' if real else 'This is not a Unity project: it has no Assets and ProjectSettings folders.' if p else '', 'Warn' if busy else 'Good' if real else 'Bad')
        w = Path(get('work')).expanduser() if get('work') else None
        try:
            taken = bool(w) and (w.is_file() or w.is_dir() and not (w / 'unity-extractor-work.txt').exists() and any(w.iterdir()))
        except OSError:
            taken = True
        inside = bool(w and p) and (w == p or p in w.parents)
        self.say(self.up['work'], 'This folder already holds other files. Choose a new or empty one.' if taken else 'Choose a folder outside the project.' if inside else 'Can be used again to carry on after a stop.', 'Bad' if taken or inside else 'Soft')
        ok = ok and real and bool(w) and not taken and not inside
        self.compare.state(['!disabled' if ok else 'disabled'])
        self.apply.state(['!disabled' if ok and not busy and self.compared(get) else 'disabled'])
        if self.ready is None:
            self.root.after(300, lambda: self.page == 'update' and self.check_update())

    @staticmethod
    def compared(get):
        old, new = (look(get(k)) for k in ('old', 'new'))
        return changes.is_ready(Path(get('work')).expanduser(), old['folder'], new['folder'], Path(get('project')).expanduser())

    def go_update(self, apply):
        get = lambda k: Path(self.vars[f'update-{k}'].get().strip()).expanduser()
        work = get('work')
        args = [self.python, HERE / 'unity_extractor.py', 'update', look(get('old'))['folder'], look(get('new'))['folder'], get('project'), work, '--jobs', min(int(self.number(self.jobs.get())), 4)]
        if apply:
            backup = work / time.strftime('backup-%Y%m%d-%H%M%S')
            if not messagebox.askokcancel('unity-extractor', f'This changes files in\n{get("project")}\n\nEvery file it replaces is kept in\n{backup}\n\nContinue?'):
                return
            args += ['--apply', backup]
        self.begin('Applying the update' if apply else 'Comparing the two builds', args, lambda code: self.finish(
            ('The project is up to date' if apply else 'The changes are ready') if code == 0 else 'These changes would break something' if code == 3 else 'The update did not finish',
            (f'Replaced files are in {backup}.' if apply else 'Look through the staged folder if you like, then go back and press Apply.') if code == 0 else 'Nothing was installed. update-report.json in the work folder lists the links that would lead nowhere.' if code == 3 else 'The last lines below say why. Start it again to carry on from the last finished step.', 'Good' if code == 0 else 'Bad', get('project') if apply else work))

    # ---- package ------------------------------------------------------------------------------------
    def build_package(self, page):
        px = self.t.px
        self.heading(page, 'Export assets', 'Makes a .unitypackage from parts of a recovered project, to import into another one.')
        left, right = self.halves(page)
        self.pack_note = self.chooser(self.card(left, 'Unity project'), 'pack-project', 'folder', self.check_package)
        c = self.card(left, 'Assets', grow=True, note='one per line: files, folders or patterns inside the project')
        ttk.Button(c, text='Add files...', command=self.add_assets).pack(side='bottom', anchor='w', pady=(px(10), 0))
        well = ttk.Frame(c, style='Well.TFrame', padding=px(9))
        well.pack(fill='both', expand=True)
        self.assets = self.log(well, height=4, state='normal', foreground=self.c['text'])
        self.assets.pack(fill='both', expand=True)
        self.assets.bind('<KeyRelease>', lambda _: self.later(self.check_package))
        self.save_note = self.chooser(self.card(left, 'Save as'), 'pack-out', 'save', self.check_package)
        self.start_package = ttk.Button(right, text='Export', style='Main.TButton', command=self.go_package)
        self.start_package.pack(side='bottom', fill='x')
        self.steps(right, 'How it goes', ('Name what you want, for example Assets/Prefab/Tank.prefab or Assets/Material/*.mat', 'Everything it uses comes along: meshes, textures, materials, shaders, scripts.', 'Import the package in Unity with Assets > Import Package.'))
        f = self.card(right, 'Options')
        self.alone, self.code_too = tk.BooleanVar(self.root, value=False), tk.BooleanVar(self.root, value=True)
        ttk.Checkbutton(f, text='  Include scripts', variable=self.code_too).pack(anchor='w')
        ttk.Checkbutton(f, text='  Without what they need', variable=self.alone).pack(anchor='w')

    def picked(self):
        return [l.strip() for l in self.assets.get('1.0', 'end').splitlines() if l.strip()]

    def add_assets(self):
        base = Path(self.vars['pack-project'].get().strip() or '.').expanduser()
        for f in filedialog.askopenfilenames(title='Assets', initialdir=base / 'Assets' if (base / 'Assets').is_dir() else base):
            try:
                self.assets.insert('end', Path(f).resolve().relative_to(base.resolve()).as_posix() + '\n')
            except ValueError:
                messagebox.showwarning('unity-extractor', f'{f} is not inside the project.')
        self.check_package()

    def check_package(self):
        t = self.vars['pack-project'].get().strip()
        real = bool(t) and (Path(t).expanduser() / 'Assets').is_dir()
        self.say(self.pack_note, 'Found' if real else 'This is not a Unity project: it has no Assets folder.' if t else '', 'Good' if real else 'Bad')
        out = self.vars['pack-out'].get().strip()
        to = package_file(out)
        self.say(self.save_note, f'{to.name} exists and will be replaced.' if to and to.exists() else '', 'Warn')
        self.start_package.state(['!disabled' if real and to and self.picked() else 'disabled'])

    def go_package(self):
        out = package_file(self.vars['pack-out'].get().strip())
        args = [self.python, HERE / 'unity_extractor.py', 'package', Path(self.vars['pack-project'].get().strip()).expanduser(), out, *self.picked()] + (['--alone'] if self.alone.get() else []) + ([] if self.code_too.get() else ['--no-scripts'])
        self.begin('Exporting assets', args, lambda code: self.finish('The package is ready' if code == 0 else 'The export did not finish', f'{out}   ·   {nice(out.stat().st_size)}' if code == 0 and out.exists() else 'The last lines below say why.', 'Good' if code == 0 else 'Bad', out.parent))

    # ---- work ---------------------------------------------------------------------------------------
    def build_work(self, page):
        px = self.t.px
        bar = ttk.Frame(page)
        bar.pack(fill='x', side='bottom')
        top = ttk.Frame(page)
        top.pack(fill='x')
        self.percent = ttk.Label(top, style='Percent.TLabel')
        self.percent.pack(side='right')
        self.job = ttk.Label(top, style='Title.TLabel')
        self.job.pack(side='left')
        self.bar = ttk.Progressbar(page, mode='indeterminate', maximum=1000)
        self.bar.pack(fill='x', pady=(px(10), px(10)))
        self.now = self.words(page, 'Starting...', 'PageSoft', pady=(0, px(12)))
        self.tiles = ttk.Frame(page)
        c = self.details = self.card(page, 'Details', grow=True)
        well = ttk.Frame(c, style='Well.TFrame', padding=px(10))
        well.pack(fill='both', expand=True)
        self.text = self.log(well)
        s = ttk.Scrollbar(well, command=self.text.yview)
        self.text.configure(yscrollcommand=s.set)
        s.pack(side='right', fill='y', padx=(px(8), 0))
        self.text.pack(side='left', fill='both', expand=True)
        self.back = ttk.Button(bar, text='Back', style='Page.TButton', command=self.turn)
        self.halt = ttk.Button(bar, text='Stop', style='Page.TButton', command=self.stop)
        self.see = ttk.Button(bar, text='Open report', style='Page.TButton')
        self.open = ttk.Button(bar, text='Open folder', style='Main.TButton')

    def count(self, rows):
        """The numbers of a finished run, a card for each."""
        px = self.t.px
        for w in self.tiles.winfo_children():
            w.destroy()
        self.tiles.pack_forget()
        for i, (n, text) in enumerate(rows):
            f = ttk.Frame(self.tiles, style='Card.TFrame', padding=(px(16), px(9), px(10), px(11)))
            f.grid(row=0, column=i, sticky='nswe', padx=(px(10) if i else 0, 0))
            self.tiles.columnconfigure(i, weight=1, uniform='tile')
            ttk.Label(f, text=f'{n:,}', style='Number.TLabel').pack(anchor='w')
            ttk.Label(f, text=text, style='SmallSoft.TLabel').pack(anchor='w')
        if rows:
            self.tiles.pack(fill='x', pady=(0, px(12)), before=self.details)

    # ---- about --------------------------------------------------------------------------------------
    def build_about(self, page):
        px = self.t.px
        self.heading(page, 'About', 'Free and open source, under the MIT licence.')
        f = self.card(page)
        if self.logo:
            ttk.Label(f, image=self.logo, style='Card.TLabel').pack(side='left', anchor='n', padx=(0, px(20)))
        body = ttk.Frame(f, style='In.TFrame')
        body.pack(side='left', fill='x', expand=True)
        ttk.Label(body, text='unity-extractor', style='Head.TLabel').pack(anchor='w')
        self.words(body, f'Version {version()}' if version() else '', 'Soft', pady=(0, px(8)))
        self.words(body, 'Turns a built Unity game back into a Unity project: scenes, prefabs, assets, shaders and code. What cannot be recovered is listed in a report instead of being guessed.', 'Card', pady=(0, px(12)))
        row = ttk.Frame(body, style='In.TFrame')
        row.pack(anchor='w')
        for text, url in (('Project page', HOME), ('What is new', f'{HOME}/blob/main/CHANGELOG.md'), ('Report a problem', f'{HOME}/issues/new/choose')):
            ttk.Button(row, text=text, command=lambda u=url: webbrowser.open(u)).pack(side='left', padx=(0, px(8)))
        f = self.card(page, 'Made with')
        self.words(f, 'UnityPy reads the game\'s files. ILSpy writes C# from its libraries. d3dasm and cfglib turn Direct3D programs into HLSL, ffmpeg and FMOD write sounds. Each has its own licence.', 'Soft')
        f = self.card(page, 'Before you share anything')
        self.words(f, 'A game\'s code and assets belong to the people who made it. Use this only with games you own, for your own learning, modding or repair, and don\'t pass on what you extract.', 'Soft')

    # ---- work, while it runs ------------------------------------------------------------------------
    def begin(self, title, args, done, env=None, keep=False, where=None):
        self.where = where
        self.save()
        self.turn('work')
        self.job.configure(text=title)
        self.count([])
        self.percent.configure(text='')
        self.say(self.now, 'Starting...', 'PageSoft')
        self.name, self.done, self.share, self.what = title, done, 0, 'Starting...'
        if not keep:
            self.text.configure(state='normal')
            self.text.delete('1.0', 'end')
            self.text.configure(state='disabled')
            self.t0 = time.time()
        for b in (self.back, self.see, self.open):
            b.pack_forget()
        self.halt.configure(text='Stop')
        self.halt.state(['!disabled'])
        self.halt.pack(side='right')
        self.bar.configure(mode='indeterminate')
        self.bar.start(14)
        try:
            self.run = Run(args, env)
        except OSError as e:
            self.write(str(e))
            done(1)

    def write(self, line):
        end = self.text.yview()[1] > 0.99
        self.text.configure(state='normal')
        self.text.insert('end', line + '\n')
        if int(self.text.index('end').split('.')[0]) > 4000:
            self.text.delete('1.0', '1000.0')
        self.text.configure(state='disabled')
        if end:
            self.text.see('end')

    def tick(self):
        """Take in what the running command said."""
        run, code = self.run, None
        for _ in range(300):
            if run is None or run.lines.empty():
                break
            x = run.lines.get()
            if isinstance(x, int):
                code = x
                break
            m = re.match(r'@(\d\.\d+) (.*)', x)
            if m:
                self.share, self.what = float(m[1]), m[2]
                self.bar.stop()
                self.bar.configure(mode='determinate', value=1000 * self.share)
                self.percent.configure(text=f'{int(100 * self.share)} %')
            elif x.strip():
                self.write(x)
        if run is not None and code is None:
            s = int(time.time() - self.t0)
            self.say(self.now, f'{self.what}   ·   {s // 3600}:{s // 60 % 60:02}:{s % 60:02}' if s >= 3600 else f'{self.what}   ·   {s // 60}:{s % 60:02}', 'PageSoft')
        if code is not None:
            self.run = None
            if run.stopped:
                self.finish('Stopped', 'What was written so far stays where it is.', 'Warn', self.where)
            else:
                self.done(code)
        self.root.after(100, self.tick)

    def finish(self, title, text, style, folder=None, report=None, numbers=()):
        whole = style != 'Bad' and title != 'Stopped'
        self.bar.stop()
        self.bar.configure(mode='determinate', value=1000 if whole else 1000 * self.share)
        self.percent.configure(text='100 %' if whole else '')
        self.count(numbers)
        self.job.configure(text=title)
        self.say(self.now, text, f'Page{style}')
        self.halt.pack_forget()
        if folder and Path(folder).exists():
            self.open.configure(command=lambda: show(folder))
            self.open.pack(side='right')
        if report:
            self.see.configure(command=lambda: show(report))
            self.see.pack(side='right', padx=(0, self.t.px(10)))
        self.back.pack(side='left')

    def stop(self):
        if self.run and messagebox.askokcancel('unity-extractor', 'Stop now? What was written so far stays, but the work cannot be continued from there.' if self.name.startswith('Recovering') else 'Stop now?'):
            self.halt.state(['disabled'])
            self.halt.configure(text='Stopping...')
            if self.run:
                self.run.stop()

    def save(self):
        self.kept.update({k: v.get() for k, v in self.vars.items()})
        try:
            KEEP.parent.mkdir(parents=True, exist_ok=True)
            KEEP.write_text(json.dumps(self.kept, indent=1), encoding='utf-8')
        except OSError:
            pass

    def close(self):
        if self.run:
            if not messagebox.askokcancel('unity-extractor', 'The work is still going on. Stop it and close?'):
                return
            self.run.stop()
        self.save()
        self.root.destroy()


def collections_of(assemblies):
    out = {}
    for kind, *_ in assemblies.values():
        out[kind] = out.get(kind, 0) + 1
    return out


def main():
    if WINDOWS:
        import ctypes
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('unity-extractor')        # its own picture in the task bar, not Python's
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    root = tk.Tk(className='unity-extractor')
    App(root, sys.argv[1] if len(sys.argv) > 1 else None)
    root.mainloop()


if __name__ == '__main__':
    main()
