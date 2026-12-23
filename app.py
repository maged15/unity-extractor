#!/usr/bin/env python3
"""unity-extractor with a window: choose the game, choose a folder, press Start.

  python app.py

It runs the same commands as unity_extractor.py and shows how far they are. Nothing but Python itself is needed to
open it; what the extractor needs is checked here, and the Python packages can be installed with one button."""
import json, os, queue, re, shutil, signal, subprocess, sys, threading, time
from pathlib import Path

import unpack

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
LIGHT = dict(back='#f4f5f8', card='#ffffff', line='#d9dde5', text='#1c2230', soft='#626c7f', main='#2f5bd8', over='#254bb8', on='#ffffff', good='#17794a', warn='#9a5b00', bad='#b3261e', field='#ffffff')
DARK = dict(back='#15171c', card='#1e2229', line='#343a46', text='#e9ebf1', soft='#9ba4b5', main='#5b82f7', over='#7396ff', on='#0f1115', good='#5ecb95', warn='#e8b04a', bad='#ff8a80', field='#171a20')
CODE = (('auto', "The game's own code as source, other libraries as DLLs (recommended)"), ('all', 'Try source for everything'), ('libraries', 'Keep all code as DLLs (fastest)'))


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


def dark():
    try:
        if WINDOWS:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as k:
                return not winreg.QueryValueEx(k, 'AppsUseLightTheme')[0]
        cmd = ['defaults', 'read', '-g', 'AppleInterfaceStyle'] if MAC else ['gsettings', 'get', 'org.gnome.desktop.interface', 'color-scheme']
        return 'dark' in subprocess.run(cmd, capture_output=True, text=True, timeout=3).stdout.lower()
    except Exception:  # noqa: BLE001 -- a matter of taste only
        return False


def show(path):
    if WINDOWS:
        os.startfile(path)  # noqa: S606
    else:
        subprocess.Popen(['open' if MAC else 'xdg-open', str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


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
    def __init__(self, root):
        self.root, self.run, self.after, self.t0 = root, None, None, 0
        try:
            self.kept = json.loads(KEEP.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            self.kept = {}
        self.python = str(VENV) if VENV.exists() else os.environ.get('UNITY_EXTRACTOR_PYTHON') or PYTHON
        self.ready, self.found, self.sizes = None, {}, {}
        self.c = DARK if dark() else LIGHT
        root.title('unity-extractor')
        root.geometry('900x800')
        root.minsize(760, 620)
        self.style()
        self.top = ttk.Frame(root, padding=(24, 18, 24, 0))
        self.top.pack(fill='x')
        ttk.Label(self.top, text='unity-extractor', style='Title.TLabel').pack(side='left')
        self.tabs = ttk.Frame(self.top)
        self.tabs.pack(side='right')
        self.mode = tk.StringVar(value='recover')
        for k, text in (('recover', 'Recover a game'), ('update', 'Update a project'), ('package', 'Export assets')):
            ttk.Radiobutton(self.tabs, text=text, value=k, variable=self.mode, style='Tab.Toolbutton', command=self.turn).pack(side='left', padx=(6, 0))
        self.pages = {k: ttk.Frame(root, padding=(24, 14, 24, 18)) for k in ('recover', 'update', 'package', 'work')}
        self.vars = {}
        self.build_recover(self.pages['recover'])
        self.build_update(self.pages['update'])
        self.build_package(self.pages['package'])
        self.build_work(self.pages['work'])
        self.page = None
        self.turn()
        root.protocol('WM_DELETE_WINDOW', self.close)
        threading.Thread(target=self.check_python, daemon=True).start()
        self.tick()

    def style(self):
        c, s = self.c, ttk.Style(self.root)
        s.theme_use('clam')
        self.root.configure(background=c['back'])
        import tkinter.font as tf
        base = tf.nametofont('TkDefaultFont')
        base.configure(size=max(abs(base.cget('size')), 10))
        fam, n = base.cget('family'), base.cget('size')
        self.fonts = {'title': (fam, n + 7, 'bold'), 'head': (fam, n + 1, 'bold'), 'small': (fam, n - 1), 'big': (fam, n + 4, 'bold')}
        self.root.option_add('*TCombobox*Listbox.background', c['field'])
        self.root.option_add('*TCombobox*Listbox.foreground', c['text'])
        s.configure('.', background=c['back'], foreground=c['text'], fieldbackground=c['field'], bordercolor=c['line'], lightcolor=c['line'], darkcolor=c['line'], troughcolor=c['line'], focuscolor=c['main'], insertcolor=c['text'], selectbackground=c['main'], selectforeground=c['on'])
        s.configure('Title.TLabel', font=self.fonts['title'])
        s.configure('Card.TFrame', background=c['card'], bordercolor=c['line'], relief='solid', borderwidth=1)
        s.configure('In.TFrame', background=c['card'])
        for name, colour in (('Card', 'text'), ('Soft', 'soft'), ('Good', 'good'), ('Warn', 'warn'), ('Bad', 'bad')):
            s.configure(f'{name}.TLabel', background=c['card'], foreground=c[colour])
        s.configure('Head.TLabel', background=c['card'], font=self.fonts['head'])
        s.configure('Big.TLabel', background=c['card'], font=self.fonts['big'])
        s.configure('TButton', padding=(14, 7), background=c['card'], relief='solid', borderwidth=1, anchor='center')
        s.map('TButton', background=[('disabled', c['back']), ('active', c['line'])], foreground=[('disabled', c['soft'])])
        s.configure('Main.TButton', background=c['main'], foreground=c['on'], bordercolor=c['main'], lightcolor=c['main'], darkcolor=c['main'], padding=(26, 10), font=self.fonts['head'])
        s.map('Main.TButton', background=[('disabled', c['line']), ('active', c['over'])], foreground=[('disabled', c['soft'])], bordercolor=[('disabled', c['line'])])
        s.configure('Tab.Toolbutton', padding=(12, 7), background=c['back'], foreground=c['soft'], relief='flat', borderwidth=0)
        s.map('Tab.Toolbutton', background=[('selected', c['card']), ('active', c['line'])], foreground=[('selected', c['text']), ('disabled', c['soft'])])
        for k in ('TCheckbutton', 'TRadiobutton'):
            s.configure(k, background=c['card'], indicatorbackground=c['field'], indicatorforeground=c['main'], padding=(0, 3))
            s.map(k, background=[('active', c['card'])], indicatorbackground=[('selected', c['field'])])
        s.configure('TEntry', padding=7)
        s.configure('TCombobox', padding=6, arrowcolor=c['text'])
        s.map('TCombobox', fieldbackground=[('readonly', c['field'])], foreground=[('readonly', c['text'])], selectbackground=[('readonly', c['field'])], selectforeground=[('readonly', c['text'])])
        s.configure('TSpinbox', padding=5, arrowcolor=c['text'])
        s.configure('Horizontal.TProgressbar', background=c['main'], troughcolor=c['line'], thickness=10, borderwidth=0)
        s.configure('Vertical.TScrollbar', background=c['line'], troughcolor=c['card'], bordercolor=c['card'], lightcolor=c['line'], darkcolor=c['line'], arrowcolor=c['soft'], gripcount=0, arrowsize=12)
        s.map('Vertical.TScrollbar', background=[('disabled', c['card']), ('active', c['soft'])], arrowcolor=[('disabled', c['card'])])
        s.configure('Fold.TButton', background=c['card'], foreground=c['main'], padding=(0, 4), borderwidth=0, anchor='w')
        s.map('Fold.TButton', background=[('active', c['card'])])

    # ---- pieces -------------------------------------------------------------------------------------
    def card(self, page, title, grow=False):
        f = ttk.Frame(page, style='Card.TFrame', padding=(18, 13))
        f.pack(fill='both' if grow else 'x', expand=grow, pady=(0, 11))
        if title:
            ttk.Label(f, text=title, style='Head.TLabel').pack(anchor='w', pady=(0, 6))
        return f

    def chooser(self, f, key, kind, changed, note=None):
        """A path with a button to choose it, and a line below that says what it is."""
        v = self.vars[key] = tk.StringVar(value=self.kept.get(key, ''))
        row = ttk.Frame(f, style='In.TFrame')
        row.pack(fill='x')
        ttk.Entry(row, textvariable=v).pack(side='left', fill='x', expand=True, padx=(0, 8))
        ttk.Button(row, text='Browse...', command=lambda: self.ask(kind, v)).pack(side='right')
        l = ttk.Label(f, text=note or '', style='Soft.TLabel', wraplength=790, justify='left')
        l.pack(anchor='w', pady=(6, 0))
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

    def say(self, label, text, style='Soft'):
        label.configure(text=text, style=f'{style}.TLabel')

    def turn(self, to=None):
        to = to or self.mode.get()
        if self.page:
            self.pages[self.page].pack_forget()
        self.page = to
        self.pages[to].pack(fill='both', expand=True)
        for b in self.tabs.winfo_children():
            b.state(['disabled' if to == 'work' else '!disabled'])
        if to in ('recover', 'update', 'package'):
            getattr(self, f'check_{to}')()

    # ---- recover ------------------------------------------------------------------------------------
    def build_recover(self, page):
        bar = ttk.Frame(page)
        bar.pack(fill='x', side='bottom')
        self.start_recover = ttk.Button(bar, text='Start', style='Main.TButton', command=self.go_recover)
        self.start_recover.pack(side='right')
        ttk.Label(bar, text='Use this only with games you own, and don\'t share what you extract.', foreground=self.c['soft']).pack(side='left')
        self.game_note = self.chooser(self.card(page, '1.  Game'), 'game', 'game', self.check_recover)
        self.out_note = self.chooser(self.card(page, '2.  New project'), 'out', 'folder', self.check_recover)
        f = self.card(page, '3.  Ready to start?')
        self.tools = ttk.Frame(f, style='In.TFrame')
        self.tools.pack(fill='x')
        self.fold = ttk.Button(f, text='▸  Options', style='Fold.TButton', command=self.unfold)
        self.fold.pack(anchor='w', pady=(8, 0))
        o = self.options = ttk.Frame(f, style='In.TFrame')
        row = ttk.Frame(o, style='In.TFrame')
        row.pack(fill='x', pady=(4, 4))
        ttk.Label(row, text='Code', style='Card.TLabel', width=7).pack(side='left')
        self.code = ttk.Combobox(row, state='readonly', values=[t for _, t in CODE])
        self.code.current(next((i for i, (k, _) in enumerate(CODE) if k == self.kept.get('code')), 0))
        self.code.pack(side='left', fill='x', expand=True)
        self.flags = {}
        grid = ttk.Frame(o, style='In.TFrame')
        grid.pack(fill='x', pady=(4, 0))
        for i, (k, flag, on, text) in enumerate((('shaders', '--no-shaders', True, 'Decompile shaders'), ('separate', '--no-separate', True, 'Take merged static meshes apart'), ('outline', '--no-outline', True, 'Turn copies in scenes back into prefabs'),
                                                 ('prefabs', '--new-prefabs', False, 'Also make prefabs for objects that repeat'), ('join', '--no-join', True, 'Join identical copies of assets'), ('assets', '--no-assets', True, 'Recover assets (off: only scenes, code, settings)'))):
            v = tk.BooleanVar(value=self.kept.get(k, on))
            self.flags[k] = (v, flag)
            ttk.Checkbutton(grid, text=text, variable=v).grid(row=i // 2, column=i % 2, sticky='w', padx=(0, 34))
        row = ttk.Frame(o, style='In.TFrame')
        row.pack(fill='x', pady=(8, 0))
        ttk.Label(row, text='Work on', style='Card.TLabel').pack(side='left')
        most = max(os.cpu_count() or 4, 1)
        self.jobs = tk.StringVar(value=str(self.kept.get('jobs', min(4, most))))
        ttk.Spinbox(row, from_=1, to=most, textvariable=self.jobs, width=4).pack(side='left', padx=8)
        ttk.Label(row, text='parts at once (1 or 2 is best for a hard disk).    Only these scenes:', style='Card.TLabel').pack(side='left')
        self.scenes = tk.StringVar()
        ttk.Entry(row, textvariable=self.scenes, width=16).pack(side='left', padx=8)
        ttk.Label(row, text='numbers, e.g. 0,3,7-9', style='Soft.TLabel').pack(side='left')

    def unfold(self):
        if self.options.winfo_ismapped():
            self.options.pack_forget()
            self.fold.configure(text='▸  Options')
        else:
            self.options.pack(fill='x')
            self.fold.configure(text='▾  Options')

    def check_python(self):
        """Whether the Python packages the extractor needs are there."""
        need = [re.split(r'[=<>]', l)[0].strip() for l in (HERE / 'requirements.txt').read_text(encoding='utf-8').splitlines() if l.strip()]
        code = 'import importlib.util as u, os, sys; sys.path += [p for p in [os.environ.get("UNITY_EXTRACTOR_NUMPY")] if p]; print(",".join(n for n in sys.argv[1:] if u.find_spec({"Pillow": "PIL"}.get(n, n)) is None))'
        try:
            r = subprocess.run([self.python, '-c', code, *need], capture_output=True, text=True, timeout=60, **HIDDEN)
            self.ready = [x for x in r.stdout.strip().split(',') if x] if r.returncode == 0 else need
        except (OSError, subprocess.SubprocessError):
            self.ready = need

    def tool(self, name, state, text, button=None):
        row = ttk.Frame(self.tools, style='In.TFrame')
        row.pack(fill='x', pady=1)
        ttk.Label(row, text={'Good': '✔', 'Warn': '!', 'Bad': '✖', 'Soft': '-'}[state], style=f'{state}.TLabel', width=3).pack(side='left')
        ttk.Label(row, text=name, style='Card.TLabel', width=17).pack(side='left')
        if button:
            ttk.Button(row, text=button[0], command=button[1], padding=(10, 3)).pack(side='right')
        ttk.Label(row, text=text, style='Soft.TLabel' if state != 'Bad' else 'Bad.TLabel', wraplength=500, justify='left').pack(side='left')

    def check_recover(self):
        g = look(self.vars['game'].get()) if self.vars['game'].get().strip() else None
        self.game = g
        ok = bool(g)
        if not self.vars['game'].get().strip():
            self.say(self.game_note, 'The folder with the game\'s program in it.')
        elif not g:
            self.say(self.game_note, 'There is no Unity game in this folder. It should hold a folder whose name ends in _Data.', 'Bad')
        else:
            text = f"{g['name']}   ·   Unity {g.get('unity') or 'version unknown'}   ·   {'IL2CPP' if g['il2cpp'] else 'Mono'}"
            k = str(g['folder'])
            if k in self.sizes:
                text += f'   ·   {nice(self.sizes[k])}' if self.sizes[k] else ''
            else:
                self.sizes[k] = 0
                threading.Thread(target=lambda: self.sizes.update({k: size(k)}), daemon=True).start()
                self.root.after(1500, self.check_recover)
            if g['archive']:
                text += '\nIts files are packed in one archive. It is unpacked into the project folder while the work runs, which needs room for a while.'
            if g['il2cpp']:
                self.say(self.game_note, text + '\nIL2CPP support is experimental: methods that cannot be recovered are marked in the code.', 'Warn')
            else:
                self.say(self.game_note, text, 'Good')
            if not self.vars['out'].get().strip():
                self.vars['out'].set(str(Path.home() / f"{g['name']} project"))
        out = self.vars['out'].get().strip()
        if not out:
            self.say(self.out_note, 'A new or empty folder. The Unity project is written there.')
            ok = False
        else:
            p = Path(out).expanduser()
            inside = g and (p.resolve() == g['folder'].resolve() or g['folder'].resolve() in p.resolve().parents)
            if inside:
                self.say(self.out_note, 'Choose a place outside the game\'s own folder.', 'Bad')
                ok = False
            elif p.is_file() or p.is_dir() and any(p.iterdir()):
                self.say(self.out_note, 'This folder is not empty. Choose a new or empty one.', 'Bad')
                ok = False
            else:
                have, need = free(p), 2.5 * self.sizes.get(str(g['folder']), 0) if g else 0
                self.say(self.out_note, f'{nice(have)} free' + (f'. A project can need about {nice(need)}, so this may not be enough.' if need > have else ''), 'Warn' if need > have else 'Good')
        for w in self.tools.winfo_children():
            w.destroy()
        if self.ready is None:
            self.tool('Python packages', 'Soft', 'looking...')
            self.root.after(300, lambda: self.page == 'recover' and self.check_recover())
            ok = False
        elif self.ready:
            self.tool('Python packages', 'Bad', 'missing: ' + ', '.join(self.ready), ('Install', self.install))
            ok = False
        else:
            self.tool('Python packages', 'Good', 'installed')
        if g:
            if not g['il2cpp']:
                e = editor(g['unity'], self.kept.get('editor')) if g.get('unity') else None
                self.found['editor'] = e
                self.tool('Unity editor', 'Good' if e else 'Warn', f"{g.get('unity')} found" if e else f"{g.get('unity')} not found: code stays as DLLs until you install or locate it", None if e else ('Locate...', self.locate_editor))
                il = shutil.which('ilspycmd') or next((str(p) for p in (Path.home() / '.dotnet/tools').glob('ilspycmd*')), None)
                self.tool('ILSpy', 'Good' if il else 'Warn', 'found' if il else 'not found: code stays as DLLs. Install it with: dotnet tool install -g ilspycmd')
            d = self.kept.get('d3dasm') or os.environ.get('D3DASM') or shutil.which('d3dasm') or (HERE / 'shader_rebuild' / 'd3dasm')
            self.found['d3dasm'] = d if Path(d).is_file() else None
            self.tool('Shader decompiler', 'Good' if self.found['d3dasm'] else 'Warn', 'd3dasm found' if self.found['d3dasm'] else 'd3dasm not found: Direct3D shaders keep their properties only', None if self.found['d3dasm'] else ('Locate...', self.locate_d3dasm))
            self.tool('ffmpeg', 'Good' if shutil.which('ffmpeg') else 'Warn', 'found' if shutil.which('ffmpeg') else 'not found: some sounds cannot be written. Get it from ffmpeg.org and put it on your PATH')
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
        args = [self.python, HERE / 'unity_extractor.py', 'recover', g['folder'], out, '--scripts', CODE[self.code.current()][0], '--jobs', self.number(self.jobs.get())]
        for k, (v, flag) in self.flags.items():
            if v.get() == (flag == '--new-prefabs'):
                args.append(flag)
        if re.fullmatch(r'[\d, -]+', self.scenes.get().strip()):
            args += ['--scenes', self.scenes.get().replace(' ', '')]
        if self.kept.get('editor'):
            args += ['--editor', self.kept['editor']]
        self.kept.update({k: v.get() for k, (v, _) in self.flags.items()}, code=CODE[self.code.current()][0], jobs=int(self.number(self.jobs.get())))
        self.begin(f"Recovering {g['name']}", args, lambda code: self.done_recover(code, out), {'D3DASM': str(self.found['d3dasm'])} if self.found.get('d3dasm') else None, where=out)

    def number(self, text):
        return str(min(max(int(text), 1), 64)) if text.strip().isdigit() else '4'

    def done_recover(self, code, out):
        f = out / 'recovery-report.json'
        if code or not f.exists():
            return self.finish('The recovery did not finish', 'The last lines below say why. ' + ('The folder keeps what was written so far; empty it before you try again.' if out.exists() and any(out.iterdir()) else ''), 'Bad', out)
        r = json.loads(f.read_text(encoding='utf-8'))
        w, a = r['written'], collections_of(r['assemblies'])
        rows = [(w.get('scenes', 0), 'scenes'), (w.get('prefab files', 0), 'prefabs'), (w.get('native files', 0) + sum(v for k, v in w.items() if k.startswith('raw ')), 'asset files'), (w.get('shader programs decompiled', 0), 'shader programs'),
                (a.get('source', 0), 'assemblies as source'), (a.get('library', 0), 'as DLLs'), (a.get('package', 0), 'from Unity packages')]
        text = '   ·   '.join(f'{n:,} {t}' for n, t in rows if n) + f"\nOpen the folder with Unity {r['unity']}."
        bad = sum(len(v) for v in r['problems'].values()) + sum(r['references without a target'].values())
        if bad:
            text += f'\n{bad:,} things could not be recovered. They are listed in recovery-report.json, by kind: ' + ', '.join(f'{k} ({len(v)})' for k, v in list(r['problems'].items())[:5]) + '.'
        self.finish(f"{r['game']} is recovered", text, 'Warn' if bad else 'Good', out, f)

    # ---- update -------------------------------------------------------------------------------------
    def build_update(self, page):
        self.up = {}
        bar = ttk.Frame(page)
        bar.pack(fill='x', side='bottom')
        f = self.card(page, 'Bring a recovered project up to a newer build of its game')
        ttk.Label(f, text='Brings in what the developers changed and keeps what you changed. Nothing in the project is touched before you press Apply.', style='Soft.TLabel', wraplength=790, justify='left').pack(anchor='w')
        for key, title, note in (('old', 'The build the project was made from', ''), ('new', 'The new build', ''), ('project', 'The Unity project', ''), ('work', 'A folder for the work in between', 'Can be used again to carry on after a stop.')):
            ttk.Label(f, text=title, style='Head.TLabel').pack(anchor='w', pady=(12, 5))
            self.up[key] = self.chooser(f, f'update-{key}', 'folder', self.check_update, note)
        self.apply = ttk.Button(bar, text='Apply to the project...', style='Main.TButton', command=lambda: self.go_update(True))
        self.apply.pack(side='right')
        self.compare = ttk.Button(bar, text='Compare', style='Main.TButton', command=lambda: self.go_update(False))
        self.compare.pack(side='right', padx=(0, 10))
        self.lacking = ttk.Label(bar, style='Page.TLabel', wraplength=420, justify='left')
        self.lacking.pack(side='left')

    def check_update(self):
        get = lambda k: self.vars[f'update-{k}'].get().strip()
        ok, unity = self.ready == [], {}
        self.lacking.configure(text='Python packages are missing: press Install under "Recover a game" first.' if self.ready else '')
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
        self.apply.state(['!disabled' if ok and not busy and (Path(get('work') or '.').expanduser() / 'assets.done').exists() else 'disabled'])
        if self.ready is None:
            self.root.after(300, lambda: self.page == 'update' and self.check_update())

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
            ('The project is up to date' if apply else 'The changes are ready') if code == 0 else 'The update did not finish',
            (f'Replaced files are in {backup}.' if apply else 'Look through the staged folder if you like, then go back and press Apply.') if code == 0 else 'The last lines below say why. Start it again to carry on from the last finished step.', 'Good' if code == 0 else 'Bad', get('project') if apply else work))

    # ---- package ------------------------------------------------------------------------------------
    def build_package(self, page):
        bar = ttk.Frame(page)
        bar.pack(fill='x', side='bottom')
        f = self.card(page, 'Export assets with everything they need')
        ttk.Label(f, text='Makes a .unitypackage from parts of a recovered project, to import into another one.', style='Soft.TLabel').pack(anchor='w')
        self.pack_note = self.chooser(self.card(page, '1.  The Unity project'), 'pack-project', 'folder', self.check_package)
        c = self.card(page, '2.  Assets, one per line', grow=True)
        ttk.Label(c, text='Files, folders or patterns inside the project, for example  Assets/Prefab/T72.prefab  or  Assets/Material/*.mat', style='Soft.TLabel').pack(anchor='w', pady=(0, 6))
        self.assets = tk.Text(c, height=6, relief='solid', borderwidth=1, background=self.c['field'], foreground=self.c['text'], insertbackground=self.c['text'], highlightthickness=0, padx=8, pady=6, font='TkFixedFont')
        self.assets.pack(fill='both', expand=True)
        self.assets.bind('<KeyRelease>', lambda _: self.later(self.check_package))
        row = ttk.Frame(c, style='In.TFrame')
        row.pack(fill='x', pady=(8, 0))
        ttk.Button(row, text='Add files...', command=self.add_assets).pack(side='left')
        self.alone, self.code_too = tk.BooleanVar(value=False), tk.BooleanVar(value=True)
        ttk.Checkbutton(row, text='Include scripts', variable=self.code_too).pack(side='right')
        ttk.Checkbutton(row, text='Only these, without what they need', variable=self.alone).pack(side='right', padx=16)
        self.save_note = self.chooser(self.card(page, '3.  Save as'), 'pack-out', 'save', self.check_package)
        self.start_package = ttk.Button(bar, text='Export', style='Main.TButton', command=self.go_package)
        self.start_package.pack(side='right')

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
        there = bool(out) and Path(out).expanduser().exists()
        self.say(self.save_note, 'This file exists and will be replaced.' if there else '', 'Warn')
        self.start_package.state(['!disabled' if real and out and self.picked() else 'disabled'])

    def go_package(self):
        out = Path(self.vars['pack-out'].get().strip()).expanduser()
        if out.suffix != '.unitypackage':
            out = out.with_name(out.name + '.unitypackage')
        args = [self.python, HERE / 'unity_extractor.py', 'package', Path(self.vars['pack-project'].get().strip()).expanduser(), out, *self.picked()] + (['--alone'] if self.alone.get() else []) + ([] if self.code_too.get() else ['--no-scripts'])
        self.begin('Exporting assets', args, lambda code: self.finish('The package is ready' if code == 0 else 'The export did not finish', f'{out}   ·   {nice(out.stat().st_size)}' if code == 0 and out.exists() else 'The last lines below say why.', 'Good' if code == 0 else 'Bad', out.parent))

    # ---- work ---------------------------------------------------------------------------------------
    def build_work(self, page):
        bar = ttk.Frame(page)
        bar.pack(fill='x', side='bottom')
        f = self.card(page, None)
        self.job = ttk.Label(f, style='Big.TLabel', wraplength=790)
        self.job.pack(anchor='w')
        self.bar = ttk.Progressbar(f, mode='indeterminate', maximum=1000)
        self.bar.pack(fill='x', pady=(12, 8))
        self.now = ttk.Label(f, style='Soft.TLabel', wraplength=790, justify='left')
        self.now.pack(anchor='w')
        c = self.card(page, 'Details', grow=True)
        inner = ttk.Frame(c, style='In.TFrame')
        inner.pack(fill='both', expand=True)
        self.text = tk.Text(inner, state='disabled', wrap='word', relief='flat', borderwidth=0, highlightthickness=0, background=self.c['card'], foreground=self.c['soft'], font='TkFixedFont')
        s = ttk.Scrollbar(inner, command=self.text.yview)
        self.text.configure(yscrollcommand=s.set)
        s.pack(side='right', fill='y')
        self.text.pack(side='left', fill='both', expand=True)
        self.back = ttk.Button(bar, text='Back', command=self.turn)
        self.halt = ttk.Button(bar, text='Stop', command=self.stop)
        self.see = ttk.Button(bar, text='Open report')
        self.open = ttk.Button(bar, text='Open folder', style='Main.TButton')

    def begin(self, title, args, done, env=None, keep=False, where=None):
        self.where = where
        self.save()
        self.turn('work')
        self.job.configure(text=title)
        self.say(self.now, 'Starting...')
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
            elif x.strip():
                self.write(x)
        if run is not None and code is None:
            s = int(time.time() - self.t0)
            self.say(self.now, f'{self.what}   ·   {s // 3600}:{s // 60 % 60:02}:{s % 60:02}' if s >= 3600 else f'{self.what}   ·   {s // 60}:{s % 60:02}')
        if code is not None:
            self.run = None
            if run.stopped:
                self.finish('Stopped', 'What was written so far stays where it is.', 'Warn', self.where)
            else:
                self.done(code)
        self.root.after(100, self.tick)

    def finish(self, title, text, style, folder=None, report=None):
        self.bar.stop()
        self.bar.configure(mode='determinate', value=1000 if style != 'Bad' and title != 'Stopped' else 1000 * self.share)
        self.job.configure(text=title)
        self.say(self.now, text, style)
        self.halt.pack_forget()
        if folder and Path(folder).exists():
            self.open.configure(command=lambda: show(folder))
            self.open.pack(side='right')
        if report:
            self.see.configure(command=lambda: show(report))
            self.see.pack(side='right', padx=(0, 10))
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
            KEEP.write_text(json.dumps(self.kept, indent=1))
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
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    root = tk.Tk(className='unity-extractor')
    App(root)
    root.mainloop()


if __name__ == '__main__':
    main()
