"""Recover a Mono game's code so the project compiles and every script reference resolves.

Each shipped assembly becomes one of:
  package   it belongs to a Unity package: the package goes into Packages/manifest.json and references
            use the GUIDs of the package's own scripts;
  original  a third-party library of which the user named the release and it proved to be the game's version
            (libraries.py): the release's source goes into the project and references use its GUIDs;
  source    decompiled C#, kept only after it compiled without errors against the game's assemblies
            and its scripts serialize the same fields as shipped;
  library   the shipped DLL itself, for anything that could not be proven in source form.
So the project opens without compile errors either way.
"""
import collections, json, os, re, shutil, subprocess, tempfile, unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pipeline
import project_files as pf
import unity_fileid
from package_table import SPACE, TYPE
from package_versions import choose, order, unity

GENERATED = ('__JobReflectionRegistrationOutput__*.cs', '-BurstDirectCallInitializer.cs', 'UnitySourceGeneratedAssemblyMonoScriptTypes_v1.cs')
SYSTEM = re.compile(r'(System($|\.)|mscorlib$|netstandard$|Mono\.|Microsoft\.(CSharp|Win32)|WindowsBase$|Accessibility$|I18N|UnityEngine($|\.)|UnityEditor)')
SERIALIZED = ('UnityEngine', 'System', 'mscorlib', 'netstandard', 'Mono.', 'Microsoft.')


def hubs():
    return Path.home() / 'Unity/Hub/Editor', Path('/opt/unity/editors'), Path('C:/Program Files/Unity/Hub/Editor'), Path('/Applications/Unity/Hub/Editor')


def find_editor(version, given=None):
    """The Data folder of an installed editor of this version (or the one given)."""
    places = [Path(given)] if given else []
    for root in hubs():
        places += [root / version / 'Editor', root / version]
    for p in places:
        for q in (p, p / 'Data', p / 'Unity.app/Contents'):
            if (q / 'Managed/UnityEngine').is_dir():
                return q
    return None


def find_compiler(editor=None):
    """[command] of a C# compiler: from this editor, from any other installed one, or from the .NET SDK. The game's own assemblies are what it compiles against."""
    others = [q for r in hubs() if r.is_dir() for p in sorted(r.iterdir(), reverse=True) for q in (p / 'Editor/Data', p / 'Unity.app/Contents')]
    for d in [editor] * bool(editor) + others:
        for host in d / 'NetCoreRuntime/dotnet', d / 'NetCoreRuntime/dotnet.exe':
            if host.is_file() and (d / 'DotNetSdkRoslyn/csc.dll').is_file():
                return [str(host), str(d / 'DotNetSdkRoslyn/csc.dll')]
    host = shutil.which('dotnet')
    if host:
        r = subprocess.run([host, '--list-sdks'], capture_output=True, text=True, env={**os.environ, 'DOTNET_CLI_TELEMETRY_OPTOUT': '1'})
        rows = [m for m in re.finditer(r'^((\d+)\S*) \[(.*)\]$', r.stdout, re.M)]
        for m in sorted(rows, key=lambda m: order(m[1]), reverse=True):
            csc = Path(m[3]) / m[1] / 'Roslyn/bincore/csc.dll'
            if csc.is_file():
                return [host, str(csc)]
    return None


def language(version):
    """The C# version that a Unity version understands."""
    v = unity(version)
    return '9.0' if v >= (2021, 2) else '8.0' if v >= (2020, 2) else '7.3'


# in every editor from 2019.2 on; a name that an editor does not know would keep the project from opening
MODULES = ('ai androidjni animation assetbundle audio cloth director imageconversion imgui jsonserialize particlesystem physics physics2d screencapture terrain '
           'terrainphysics tilemap ui uielements umbra unityanalytics unitywebrequest unitywebrequestassetbundle unitywebrequestaudio unitywebrequesttexture '
           'unitywebrequestwww vehicles video vr wind xr').split()
UNITYS_OWN = 'Assembly-CSharp', 'Assembly-CSharp-firstpass'
# Simple names that both the full .NET class library and the engine have as public types: {name: (.NET namespace, engine namespace)}.
# A game's class library is cut down to what it uses, so the decompiler sees no clash where a compiler in Unity finds one.
CLASHES = {n: (a, b) for n, a, b in (row.split() for row in (
    'AsyncOperation System.ComponentModel UnityEngine', 'Component System.ComponentModel UnityEngine', 'CompressionLevel System.IO.Compression UnityEngine',
    'Cookie System.Net UnityEngine.Experimental.GlobalIllumination', 'Debug System.Diagnostics UnityEngine', 'DefaultValueAttribute System.ComponentModel UnityEngine.Internal',
    'Directory System.IO UnityEngine.Windows', 'EventProvider System.Diagnostics.Eventing UnityEngine', 'File System.IO UnityEngine.Windows',
    'Label System.Reflection.Emit UnityEngine.UIElements', 'Matrix4x4 System.Numerics UnityEngine', 'NotNullAttribute System.Diagnostics.CodeAnalysis JetBrains.Annotations',
    'Object System UnityEngine', 'Ping System.Net.NetworkInformation UnityEngine', 'Plane System.Numerics UnityEngine', 'PureAttribute System.Diagnostics.Contracts JetBrains.Annotations',
    'Quaternion System.Numerics UnityEngine', 'Random System UnityEngine', 'Range System UnityEngine.SocialPlatforms', 'ReadOnlyAttribute System.ComponentModel Unity.Collections',
    'ThreadPriority System.Threading UnityEngine', 'Vector2 System.Numerics UnityEngine', 'Vector3 System.Numerics UnityEngine', 'Vector4 System.Numerics UnityEngine'))}
QUOTED = re.compile(r'//[^\n]*|/\*.*?\*/|@"(?:""|[^"])*"|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])+\'', re.S)
TABLE_FROM = (2022, 3)         # the Unity version whose packages package_scripts.json was made from


def file_names(folder, names):
    """Gives files and folders back the names that the decompiler wrote with '-' for such a character."""
    dashed = collections.defaultdict(set)
    for written, name in names.items():
        dashed[re.sub(r'_[0-9A-F]{4}', '-', written)].add(name)
    for path in sorted(folder.rglob('*'), key=lambda p: -len(p.parts)):          # the contents before their folder
        stem, suffix = (path.name[:-3], '.cs') if path.name.endswith('.cs') else (path.name, '')
        new = '.'.join(next(iter(dashed[x])) if len(dashed.get(x, ())) == 1 else x for x in stem.split('.')) + suffix
        if new != path.name and not path.with_name(new).exists():
            path.rename(path.with_name(new))


def escaped_names(data):
    """{what the decompiler writes: the name} for the names in an assembly that hold a character C# allows in a name and
    the decompiler does not know to: combining marks, as in a decomposed é or in Indic scripts, and their like."""
    plain = lambda c: c == '_' or unicodedata.category(c) in ('Lu', 'Ll', 'Lt', 'Lm', 'Lo', 'Nd')
    part = lambda c: plain(c) or unicodedata.category(c) in ('Mn', 'Mc', 'Pc', 'Cf', 'Nl')
    words = set()
    for s in set(data.split(b'\0')):
        if not s.isascii():
            words.update(''.join(c if part(c) else ' ' for c in s.decode('utf-8', 'ignore')).split())
    out = {''.join(c if plain(c) else f'_{ord(c):04X}' for c in w): w for w in words if not all(map(plain, w))}
    return {k: w for k, w in out.items() if b'\0' + k.encode() + b'\0' not in data}      # a name that really is written so stays


class Scripts:
    version, listed = '2022.3', {}

    def __init__(self, data, generator, monoscripts, writer, editor=None, mode='auto', versions=None, log=print):
        self.managed, self.gen, self.w, self.editor, self.mode, self.log = data, generator, writer, editor, mode, log
        self.monos = monoscripts                      # [(assembly without .dll, namespace, class, execution order)]
        self.table = json.loads((Path(__file__).parent / 'package_scripts.json').read_text(encoding='utf-8'))
        self.listed = json.loads((Path(__file__).parent / 'package_versions.json').read_text(encoding='utf-8'))
        self.versions = versions or {}
        self.fate, self.why, self.packages, self.compared = {}, {}, {}, {}
        self.refs = {}
        self.work = Path(tempfile.mkdtemp(prefix='recover-scripts-'))

    # ---- which assembly comes from where -------------------------------------------------------
    def sort_out(self):
        # a package may add files to an assembly of another one; its entry for that assembly is empty then
        owner = {a: p for full in (False, True) for p, v in self.table.items() for a, c in v['assemblies'].items() if bool(c) == full}
        lib = {d: p for p, v in self.table.items() for d in v['libraries']}
        jit = {f'{n}.dll' for n in (Path(__file__).parent / 'framework_dlls.txt').read_text(encoding='utf-8').split()}
        if self.editor:
            jit = {p.name for d in ('unityjit-win32', 'unityjit-win32/Facades') for p in (self.editor / 'MonoBleedingEdge/lib/mono' / d).glob('*.dll')}
            jit |= {p.name for p in (self.editor / 'Managed/UnityEngine').glob('*.dll')}
        used = collections.defaultdict(set)
        for a, ns, c, _ in self.monos:
            used[a].add((ns + '.' if ns else '') + c)
        for dll in sorted(self.managed.glob('*.dll')):
            a = dll.stem
            p = owner.get(a)
            if p and self.table[p]['assemblies'][a]:
                unknown = used[a] - self.table[p]['assemblies'][a].keys()
                if unknown and len(unknown) > len(used[a]) // 4:
                    self.fate[a], self.why[a] = 'library', f'{p} in the table lacks {len(unknown)} of its {len(used[a])} scripts'
                else:
                    self.fate[a], self.packages[p] = 'package', None
                    if unknown:
                        self.why[a] = f'not in the package table: {", ".join(sorted(unknown)[:5])}'
            elif dll.name in jit:
                self.fate[a] = 'engine'
            elif p or dll.name in lib:
                self.fate[a], self.packages[p or lib[dll.name]] = 'package', None
            elif SYSTEM.match(a) and a.startswith('UnityEngine'):
                self.fate[a] = 'engine'
            else:
                self.fate[a] = 'own'
        for p in {owner.get(a) for a, f in self.fate.items() if f == 'library'} - {None}:            # all of a package, or nothing of it
            self.packages.pop(p, None)
            for a, f in self.fate.items():
                if owner.get(a) == p and f == 'package':
                    self.fate[a], self.why[a] = 'library', f'the rest of {p} differs from the table'
        recommended = {}
        if self.editor:
            f = self.editor / 'Resources/PackageManager/Editor/manifest.json'
            if f.exists():
                recommended = json.loads(f.read_text(encoding='utf-8'))['packages']
        for p in self.packages:
            whole = all(used[a] <= c.keys() for a, c in self.table[p]['assemblies'].items() if c)
            t, near = self.table[p], unity(self.version) == TABLE_FROM
            given = None if p.startswith('com.unity.render-pipelines.') and unity(self.version) >= (2021, 2) else choose(self.listed.get(p, {}), self.version)      # those editors bring their own
            self.packages[p] = self.versions.get(p) or t.get('source') or (t['version'] if whole and near else None) or recommended.get(p, {}).get('version') or (None if near else given) or t['version']
        # a package that another one brings in keeps the version that one asks for, unless it needs a newer one
        return self

    # ---- source ---------------------------------------------------------------------------------
    def decompile(self, a):
        tool = shutil.which('ilspycmd') or str(Path.home() / '.dotnet/tools/ilspycmd')
        out = self.work / a
        env = {**os.environ, 'DOTNET_ROLL_FORWARD': 'Major', 'DOTNET_CLI_TELEMETRY_OPTOUT': '1'}
        for _ in range(3):
            shutil.rmtree(out, ignore_errors=True)
            r = subprocess.run([tool, '--disable-updatecheck', '-p', '-lv', 'CSharp' + language(self.version).replace('.', '_'), '-r', str(self.managed), '-o', str(out), str(self.managed / f'{a}.dll')], capture_output=True, encoding='utf-8', errors='replace', env=env)
            files = list(out.rglob('*.cs'))
            if r.returncode == 0 and (out / f'{a}.csproj').exists() and files and all(f.stat().st_size for f in files):       # it can stop half way and leave empty files
                return out
        raise RuntimeError(f'decompiler failed: {(r.stderr or r.stdout).strip()[-200:]}')

    def types(self, path):
        """Names of all types in an assembly, without the ones compilers make."""
        tool = shutil.which('ilspycmd') or str(Path.home() / '.dotnet/tools/ilspycmd')
        r = subprocess.run([tool, '--disable-updatecheck', '-l', 'cisde', str(path)], capture_output=True, encoding='utf-8', errors='replace', env={**os.environ, 'DOTNET_ROLL_FORWARD': 'Major', 'DOTNET_CLI_TELEMETRY_OPTOUT': '1'})
        if r.returncode or not r.stdout.strip():
            raise RuntimeError(f'types of {path.name} not readable: {r.stderr.strip()[-120:]}')
        return {l.split(' ', 1)[1].strip() for l in r.stdout.splitlines() if re.match(r'(Class|Struct|Interface|Delegate|Enum) ', l) and not re.search(r'[<$]|__JobReflection|UnitySourceGenerated|\.BurstDirectCall|PostfixBurstDelegate|BurstCompilerInitialize|^\w+ (Microsoft\.CodeAnalysis|System\.Runtime\.CompilerServices)\.', l)}

    def framework(self):
        """True when the project used the .NET Framework profile: its code then refers to mscorlib, otherwise to netstandard."""
        own = [self.managed / f'{a}.dll' for a, f in self.fate.items() if f == 'source' or a.startswith('Assembly-CSharp')]
        return any(b'\0mscorlib\0' in p.read_bytes() for p in own if p.exists())

    def tidy(self, a, folder):
        """Remove what Unity's own build steps added, and give every component class a file of its own."""
        import restore_burst
        names = escaped_names((self.managed / f'{a}.dll').read_bytes())
        if names:
            written = re.compile(r'(?<!\w)(' + '|'.join(sorted(names, key=len, reverse=True)) + r')(?!\w)')
            for f in folder.rglob('*.cs'):
                t = f.read_text(encoding='utf-8-sig')
                new = written.sub(lambda m: names[m[1]], t)
                if new != t:
                    f.write_text(new, encoding='utf-8')
            file_names(folder, names)
        notes = restore_burst.restore(folder)
        for pattern in GENERATED:
            for p in folder.glob(pattern):
                p.unlink()
        info = folder / 'Properties/AssemblyInfo.cs'
        if info.exists():
            t = info.read_text(encoding='utf-8-sig')
            keep = [l for l in t.split('\n') if not re.search(r'RegisterGenericJobType|AssemblyVersion|StaticTypeReinit|AssemblyFileVersion|AssemblyInformationalVersion|TargetFramework|CompilationRelaxations|RuntimeCompatibility|Debuggable|SecurityPermission|\[module:', l)]
            info.write_text('\n'.join(keep), encoding='utf-8')
        for f in folder.rglob('*.cs'):
            t = f.read_text(encoding='utf-8-sig')
            new, names = self.aliased(t)
            if names:
                f.write_text(new, encoding='utf-8')
                notes.append(f'{f.stem}: said which {", ".join(names)} is meant')
        mine = {(ns, c) for x, ns, c, _ in self.monos if x == a}
        where = {}
        for f in folder.rglob('*.cs'):
            t = f.read_text(encoding='utf-8-sig')
            ns = SPACE.search(t)
            for c in TYPE.findall(t):
                where.setdefault((ns[1] if ns else '', c), []).append(f)
        for (ns, c) in sorted(mine):
            at = where.get((ns, c), [])
            if at and not any(f.stem == c for f in at) and self.split(at[0], c):
                notes.append(f'{c}: moved to its own file')
        return notes

    @staticmethod
    def split(path, cls):
        lines = path.read_text(encoding='utf-8-sig').split('\n')
        ind = '\t' if any(l.startswith('namespace ') for l in lines) else ''
        decl = re.compile(rf'^{ind}(?:(?:public|internal|abstract|sealed|static|partial|unsafe)\s+)*class {cls}(?![^\s:{{(])')
        start = next((i for i, l in enumerate(lines) if decl.match(l)), None)
        if start is None:
            return False
        end = next(i for i in range(start, len(lines)) if lines[i] == ind + '}')
        while start and lines[start - 1].startswith(ind + '['):
            start -= 1
        space = next((l for l in lines if l.startswith('namespace ')), None)
        body = [l for l in lines if l.startswith('using ')] + [''] + ([space, '{'] if space else []) + lines[start:end + 1] + (['}', ''] if space else [''])
        to = path.parent / f'{cls}.cs'
        if to.exists() or any(p.name.lower() == to.name.lower() for p in path.parent.iterdir()):
            to = path.parent / cls / f'{cls}.cs'
            to.parent.mkdir(exist_ok=True)
        to.write_text('\n'.join(body), encoding='utf-8')
        path.write_text('\n'.join(lines[:start] + lines[end + 1:]), encoding='utf-8')
        return True

    def compile(self, a, folder):
        """[(file, line, code, message)] of the compile errors."""
        out = self.work / 'built' / f'{a}.dll'
        out.parent.mkdir(exist_ok=True)
        rsp = self.work / f'{a}.rsp'
        rows = ['-nologo -target:library -langversion:' + language(self.version) + ' -optimize+ -deterministic -unsafe -nostdlib -noconfig -warn:0', f'-out:"{out}"']
        rows += [f'-r:"{p}"' for p in sorted(self.managed.glob('*.dll')) if p.stem != a] + [f'"{p}"' for p in sorted(folder.rglob('*.cs'))]
        rsp.write_text('\n'.join(rows), encoding='utf-8')
        r = subprocess.run([*self.compiler, '-noconfig', '-utf8output', f'@{rsp}'], capture_output=True, encoding='utf-8', errors='replace', env={**os.environ, 'DOTNET_CLI_TELEMETRY_OPTOUT': '1'})
        bad = [(m[1], int(m[2]), m[3], m[4]) for m in re.finditer(r'^(.*?)\((\d+),\d+\): error (CS\d+): (.*)$', r.stdout, re.M)]
        if r.returncode and not bad:
            raise RuntimeError(f'compiler failed: {(r.stdout + r.stderr).strip()[-300:]}')
        return bad

    def repair(self, bad):
        """Known slips of the decompiler, fixed where the compiler points. True when something changed."""
        done = False
        for f, group in _by(bad, 0).items():
            path = Path(f)
            lines = path.read_text(encoding='utf-8-sig').split('\n')
            for _, n, code, message in group:
                l = lines[n - 1]
                m = re.match(r'^(\s*return )(?!unchecked)(.*);\s*$', l)
                clash = re.match(r"'(\w+)' is a namespace but is used like a type", message)
                part = re.match(r"The type or namespace name '(\w+)' does not exist in the namespace '(?:[\w.]+\.)?(\w+)'", message)
                if code == 'CS0234' and part and self.engine_type(part[2]) and re.search(rf'(?<![\w.]){part[2]}\.{part[1]}\b', l):
                    lines[n - 1], done = re.sub(rf'(?<![\w.]){part[2]}\.{part[1]}\b', f'UnityEngine.{part[2]}.{part[1]}', l), True
                elif code == 'CS0118' and clash and self.engine_type(clash[1]):
                    new = re.sub(rf'(?<![\w.]){clash[1]}\b(?!\.)', f'UnityEngine.{clash[1]}', l)
                    if new != l:
                        lines[n - 1], done = new, True
                elif code == 'CS0117' and re.match(r"'(MonoBehaviour|ScriptableObject|StateMachineBehaviour)' does not contain a definition for '_002Ector'", message) and l.strip() == 'base._002Ector();':
                    lines[n - 1], done = '', True                  # C# calls it by itself, before everything else, and to these classes the order means nothing
                elif code == 'CS0220' and m:                       # constants fold in a checked context, the shipped code ran unchecked
                    lines[n - 1], done = f'{m[1]}unchecked({m[2]});', True
            path.write_text('\n'.join(lines), encoding='utf-8')
        return done

    def engine_type(self, name):
        if not hasattr(self, 'engine_names'):
            blob = b''.join(p.read_bytes() for p in self.managed.glob('UnityEngine.*Module.dll'))
            self.engine_names = set(re.findall(rb'(?<=\0)[A-Z]\w{2,40}(?=\0)', blob))
        return name.encode() in self.engine_names

    def has_type(self, full):
        """True when one of the game's assemblies contains this type."""
        if not hasattr(self, 'contents'):
            self.contents, self.blobs = {}, {p: p.read_bytes() for p in sorted(self.managed.glob('*.dll'))}
        name = b'\0' + full.rsplit('.', 1)[-1].encode() + b'\0'
        for p, blob in self.blobs.items():
            if name in blob:
                if p not in self.contents:
                    try:
                        self.contents[p] = self.types(p)
                    except RuntimeError:          # one that only passes names on has no types of its own
                        self.contents[p] = set()
                if full in self.contents[p]:
                    return True
        return False

    def aliased(self, text):
        """(the source with an alias for every name that would be ambiguous in Unity, those names).

        Only when the game has exactly one of the two types, and no third one that the file could mean."""
        imports = re.findall(r'^using ([\w.]+);', text, re.M)
        code = QUOTED.sub(' ', re.sub(r'^using [^\n]*;', '', text, flags=re.M))
        around = [ns.rsplit('.', i)[0] for ns in SPACE.findall(code) for i in range(ns.count('.') + 1)]
        out = {}
        for name, pair in CLASHES.items():
            short = name.removesuffix('Attribute')
            if not all(n in imports for n in pair) or re.search(rf'^using {name} =', text, re.M):
                continue
            if not re.search(rf'(?<![\w.]){name}\b' + (rf'|\[\s*{short}\b' if short != name else ''), code):
                continue
            meant = [n for n in pair if self.has_type(f'{n}.{name}')]
            if len(meant) == 1 and not self.has_type(name) and not any(self.has_type(f'{n}.{name}') for n in {*imports, *around} - set(pair)):
                out[name] = meant[0]
        if out:
            at = list(re.finditer(r'^using [^\n]*;[^\n]*\n', text, re.M))[-1].end()
            text = text[:at] + ''.join(f'using {n} = {ns}.{n};\n' for n, ns in out.items()) + text[at:]
        return text, list(out)

    def layouts(self, a, folder):
        """Serialized fields of every script, shipped against compiled. Puts dropped [field: SerializeField] marks back."""
        import layouts
        other = layouts.ShippedLayouts(self.version)
        both = self.work / 'check' / a
        both.mkdir(parents=True, exist_ok=True)
        for p in self.managed.glob('*.dll'):
            to = both / p.name
            if not to.exists():
                os.symlink(self.work / 'built' / p.name if p.stem == a else p, to)
        other.load_local_dll_folder(str(both))
        flat = lambda g, full: [(n.m_Level, n.m_Type, n.m_Name) for n in g.get_nodes(a + '.dll', full)]
        lost, marks = [], 0
        self.compared[a] = 0
        for x, ns, c, _ in self.monos:
            if x != a:
                continue
            full = (ns + '.' if ns else '') + c
            try:
                was = flat(self.gen, full)
            except Exception:                                        # interfaces and the like: nothing is saved of them
                continue
            self.compared[a] += 1
            try:
                now = flat(other, full)
            except Exception:
                lost.append((full, 'no layout'))
                continue
            gone = collections.Counter(was) - collections.Counter(now)
            more = collections.Counter(now) - collections.Counter(was)
            if gone or more:
                lost.append((full, sorted({n for _, _, n in gone})[:4], sorted({n for _, _, n in more})[:4]))
        fields = {m[1] for l in lost if len(l) == 3 for n in l[1] for m in [re.match(r'<([^<>]+)>k__BackingField$', n)] if m}
        for f in folder.rglob('*.cs') if fields else ():
            t = f.read_text(encoding='utf-8-sig')
            new = t
            for name in fields:
                new = re.sub(rf'(?m)^(?P<i>[ \t]*)(?P<d>(?:public|internal|protected|private)[^=;(){{}}\n]* {name}\s*(?:\{{ get;.*)?)$(?<!SerializeField\]\n)',
                             lambda m: m[0] if t[:m.start()].rstrip().endswith('SerializeField]') or '(' in m['d'] or 'interface' in m['d'] or not self.auto(t, m) else f"{m['i']}[field: UnityEngine.SerializeField]\n{m[0]}", new)
            if new != t:
                f.write_text(new, encoding='utf-8')
                marks += 1
        return lost, marks

    @staticmethod
    def auto(text, m):
        rest = text[m.start():m.start() + 400]
        return bool(re.match(r'[^{;=]*\{\s*(?:\[[^\]]*\]\s*)*get;', rest))

    def source(self, a):
        folder = self.decompile(a)
        notes = self.tidy(a, folder)
        for _ in range(4):
            bad = self.compile(a, folder)
            if not bad:
                break
            if not self.repair(bad):
                return folder, f'{len(bad)} compile errors, first: {Path(bad[0][0]).name}:{bad[0][1]} {bad[0][2]} {bad[0][3][:90]}', notes
        absent = sorted(self.types(self.managed / f'{a}.dll') - self.types(self.work / 'built' / f'{a}.dll'))
        if absent:
            return folder, f'{len(absent)} types are missing from the source, first: {absent[0]}', notes
        lost, marks = self.layouts(a, folder)
        if marks:
            notes.append(f'{marks} files: dropped [field: SerializeField] put back')
            bad = self.compile(a, folder)
            for p in (self.work / 'check' / a).glob('*.dll'):
                p.unlink()
            lost, _ = self.layouts(a, folder) if not bad else (lost, 0)
        notes.append(f'{self.compared[a]} scripts serialize the same fields as shipped')
        if any(x == a for x, *_ in self.monos) and not self.compared[a]:
            return folder, 'serialized fields could not be compared', notes
        if lost:
            return folder, f'{len(lost)} scripts serialize different fields, first: {lost[0]}', notes
        return folder, None, notes

    # ---- output ---------------------------------------------------------------------------------
    def run(self, version):
        self.version, self.defines = version, set()
        self.sort_out()
        own = [a for a, f in self.fate.items() if f == 'own']
        results = {}
        self.compiler = find_compiler(self.editor) if self.mode != 'libraries' or self.originals else None
        if (self.mode != 'libraries' or self.originals) and not self.compiler:
            self.log('scripts: no C# compiler found (install the .NET SDK or any Unity 2021.2 or newer), so code stays as DLLs')
        refused = self.use_originals(own) if self.originals and self.compiler else {}
        own = [a for a in own if self.fate[a] == 'own']
        if self.compiler and self.mode != 'libraries':
            pick = own if self.mode == 'all' else [a for a in own if a.startswith('Assembly-CSharp') or self.is_game_code(a)]
            with ThreadPoolExecutor(3) as ex:
                for a, r in zip(pick, ex.map(self.attempt, pick)):
                    results[a] = r
        for a in own:
            folder, problem, notes = results.get(a, (None, 'kept as shipped', []))
            if folder is not None and problem is None:
                self.fate[a] = 'source'
                self.install_source(a, folder)
            else:
                self.fate[a] = 'library'
                if folder is not None:
                    shutil.copytree(folder, self.w.root / 'DecompiledForReading' / a, dirs_exist_ok=True)
            self.why[a] = problem or '; '.join(notes)
            if a in refused:
                self.why[a] = f'original not used: {refused[a]}; {self.why[a]}'
        self.renamed = [a for a in UNITYS_OWN if self.fate.get(a) == 'library']
        for a, f in self.fate.items():
            if f == 'library':
                self.install_library(a)
            elif f == 'package':
                self.link_package(a)
        self.defines = {d for d in self.defines if not re.match(r'DEBUG$|TRACE$|DEVELOPMENT_BUILD$|ENABLE_|UNITY_(EDITOR|ASSERTIONS|STANDALONE|DOTS_DEBUG|\d)', d)}
        self.manifest()
        shutil.rmtree(self.work, ignore_errors=True)
        c = collections.Counter(self.fate.values())
        first = f"{c['original']} assemblies from original releases, " if self.originals else ''
        self.log(f"scripts: {first}{c['source']} assemblies as source, {c['library']} as shipped DLLs, {c['package']} from {len(self.packages)} packages")
        return self

    originals, skip_plugins, native_files = (), (), ()      # releases of third-party libraries the user has, plugin files to leave out, native ones the game has
    libraries = {}                         # {assembly replaced by its original: release, version, licence}

    def use_originals(self, own):
        """Puts in the releases that match; {assembly: why its release was not used}."""
        import libraries
        found = libraries.Originals(self, self.originals)
        results = found.choose([a for a in own if not a.startswith('Assembly-CSharp') and not self.is_game_code(a)])
        refused, self.libraries = {}, {}
        for a, (d, problem, notes) in sorted(results.items()):
            if d:
                version, licence = found.about(d)
                self.fate[a], self.why[a] = 'original', '; '.join(notes)
                self.libraries[a] = {'release': d.release, 'version': version, 'licence file': licence, **found.details.get(a, {})}
                self.log(f'scripts: {a} from {d.release}' + (f', version {version}' if version else '') + ('' if licence else ', no licence file found'))
            else:
                refused[a] = problem
                self.log(f'scripts: {a} stays as it is: {problem[:300]}')
        found.install(self.skip_plugins, self.native_files)
        return refused

    def attempt(self, a):
        try:
            return self.source(a)
        except Exception as e:  # noqa: BLE001 -- the shipped DLL is used instead, and the report says why
            return self.work / a if (self.work / a).exists() else None, f'{type(e).__name__}: {str(e)[:200]}', []

    def is_game_code(self, a):
        """Assemblies named after the product or company are the game's own; the rest is third-party middleware."""
        own = {re.sub(r'\W', '', s).lower() for s in self.names if len(s) > 2}
        return re.sub(r'\W', '', a.split('.')[0]).lower() in own

    names = ()
    defines = frozenset()       # symbols the project was compiled with, as far as the code shows them

    def orders(self, a):
        return {(ns + '.' if ns else '') + c: o for x, ns, c, o in self.monos if x == a and o}

    def install_source(self, a, folder):
        first = a == 'Assembly-CSharp-firstpass'
        root = 'Assets/Plugins/Assembly-CSharp-firstpass' if first else f'Assets/Scripts/{a}'
        orders = self.orders(a)
        made = {}
        for f in sorted(folder.rglob('*.cs')):
            t = f.read_text(encoding='utf-8-sig')
            if f.name == 'AssemblyInfo.cs' and not re.search(r'(?m)^\[assembly:', t):
                continue
            rel = f'{root}/' + '/'.join(re.sub(r'(?i)\.(meta|tmp)$', r'_\1', x) for x in f.relative_to(folder).parts)      # Unity takes "Name.Meta" for a file of its own
            self.defines.update(re.findall(r'(?m)^#define (\w+)', t))
            ns = SPACE.search(t)
            g = pf.guid_for(rel)
            full = (ns[1] + '.' if ns else '') + f.stem
            for c in TYPE.findall(t):
                k = (ns[1] if ns else '', c)
                if k not in made or f.stem == c:
                    made[k] = g
            self.w.put(rel, t, pf.script(g, orders.get(full, 0)))
        for (ns, c), g in made.items():
            self.refs[(a, ns, c)] = '{fileID: 11500000, guid: %s, type: 3}' % g
        if a not in ('Assembly-CSharp', 'Assembly-CSharp-firstpass'):
            refs = re.findall(r'<Reference Include="([^"]+)"', (folder / f'{a}.csproj').read_text(encoding='utf-8-sig'))
            d = {'name': a, 'rootNamespace': '', 'references': sorted(r for r in refs if self.fate.get(r) in ('own', 'source', 'package', 'original') and not r.startswith('Assembly-CSharp')),
                 'includePlatforms': [], 'excludePlatforms': [], 'allowUnsafeCode': True, 'overrideReferences': False, 'precompiledReferences': [], 'autoReferenced': True,
                 'defineConstraints': [], 'versionDefines': [], 'noEngineReferences': False}
            self.w.put(f'{root}/{a}.asmdef', json.dumps(d, indent=4), pf.assembly_definition(pf.guid_for(f'{root}/{a}.asmdef')))
        else:
            self.w.put('Assets/csc.rsp', '-unsafe\n-nowarn:0618,0612,0108,0114,0162,0168,0219,0414,0649,0169,0067,1998,4014,0659,0660,0661\n', pf.default(pf.guid_for('Assets/csc.rsp')))

    renamed = ()

    def in_dll(self, data):
        """Unity leaves the components of a DLL out of a build when it has the name of an assembly Unity makes itself.
        So such a DLL is called Assembly_CSharp: as long as before, so nothing in the file moves."""
        for a in self.renamed:
            for code in 'utf-8', 'utf-16-le':
                old, more = a.encode(code), '-firstpass'.encode(code)
                data = re.sub(re.escape(old) + b'(?!' + re.escape(more) + b')', a.replace('-', '_', 1).encode(code), data)
        return data

    def in_text(self, text):
        """The same for names of types in scenes and assets."""
        for a in self.renamed:
            text = re.sub(rf'(?<=, ){a}(?=[,\]"\'\n])|(?<= asm: ){a}(?=[,}}])', a.replace('-', '_', 1), text)
        return text

    def install_library(self, a):
        rel = f'Assets/Plugins/Managed/{a.replace("-", "_", 1) if a in self.renamed else a}.dll'
        g = pf.guid_for(rel)
        self.w.put(rel, self.in_dll((self.managed / f'{a}.dll').read_bytes()), pf.library(g, self.orders(a)))
        for x, ns, c, _ in self.monos:
            if x == a:
                self.refs[(a, ns, c)] = '{fileID: %d, guid: %s, type: 3}' % (unity_fileid.file_id(ns, c), g)

    def former(self, p, c):
        """The GUID a class had in the version of the package that the project gets, where another class has taken it over since."""
        if (p, c) == ('com.unity.render-pipelines.universal', 'ForwardRendererData') and int(re.match(r'\d*', str(self.packages.get(p, '')))[0] or 99) < 12:
            return pipeline.RENDERER                               # from version 12 on UniversalRendererData, so Unity takes the old settings over

    def link_package(self, a):
        for p, v in self.table.items():
            classes = v['assemblies'].get(a)
            if classes:
                for x, ns, c, _ in self.monos:
                    g = (self.former(p, c) or classes.get((ns + '.' if ns else '') + c)) if x == a else None
                    if g:
                        self.refs[(a, ns, c)] = '{fileID: 11500000, guid: %s, type: 3}' % g
            elif f'{a}.dll' in v['libraries']:
                for x, ns, c, _ in self.monos:
                    if x == a:
                        self.refs[(a, ns, c)] = '{fileID: %d, guid: %s, type: 3}' % (unity_fileid.file_id(ns, c), v['libraries'][f'{a}.dll'])

    def manifest(self):
        modules = [p.stem for p in self.managed.glob('UnityEngine.*Module.dll')]
        have = {}
        root = self.editor / 'Resources/PackageManager/BuiltInPackages' if self.editor else None
        for d in sorted(root.glob('com.unity.modules.*')) if root else ():
            if d.is_dir():
                have[d.name] = '1.0.0'
        have = have or {f'com.unity.modules.{m}': '1.0.0' for m in MODULES}
        inner = {d for p in self.packages for d in self.table[p]['needs']}
        deps = {**have, **{p: v for p, v in self.packages.items() if p not in inner or p in self.versions or '://' in str(v)}}
        self.direct = {p: self.packages[p] for p in self.packages}
        for p in self.packages:
            deps.setdefault(p, self.packages[p])
        self.w.put('Packages/manifest.json', json.dumps({'dependencies': dict(sorted(deps.items()))}, indent=2) + '\n')
        return len(modules)

    def ref(self, assembly, ns, cls):
        a = assembly[:-4] if assembly.endswith('.dll') else assembly
        return self.refs.get((a, ns, cls))


def _by(rows, i):
    out = collections.defaultdict(list)
    for r in rows:
        out[r[i]].append(r)
    return out
