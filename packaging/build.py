#!/usr/bin/env python3
"""Make the release archive for the system this runs on: an official standalone Python with the packages and the
scripts beside it, and the programs they call. The same locally and in GitHub Actions.

  python packaging/build.py --version 0.1 [--work <folder>]

Needs git, the .NET SDK, Rust (cargo) and CMake with a C++ compiler to build with, and nothing of them to run the result. Every download has a
fixed version in pins.json, requirements.lock or d3dasm.lock and is checked against its hash. TypeTreeGeneratorAPI is
built here because its published library holds GPL code and code that Unity allows nobody to pass on; fmod_toolkit
holds the FMOD library and is left out."""
import argparse, hashlib, json, os, re, shutil, subprocess, sys, tarfile, time, urllib.error, urllib.request, xml.etree.ElementTree as ET, zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
WINDOWS = os.name == 'nt'
SYSTEM, RID, EXE = ('windows', 'win-x64', '.exe') if WINDOWS else ('linux', 'linux-x64', '')
PINS = json.loads((HERE / 'pins.json').read_text(encoding='utf-8'))
NUGET = 'https://api.nuget.org/v3-flatcontainer'
MIT = '''Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit
persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the
Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.'''
LICENCE_FILE = re.compile(r'(?i)(licen[cs]e|copying|notice|third.?party)')
FULL_TEXT = re.compile(r'(?i)(licen[cs]e|copying)[^/]*$')             # notices alone are not the licence


def run(*cmd, **more):
    print('+', *cmd, flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **more)


def fetch(cache, url, digest):
    """The file at `url`, from the cache or the net, and only if its hash is the expected one."""
    path = cache / (digest[:24] + '-' + url.rsplit('/', 1)[-1])
    if not path.exists():
        print('downloading', url, flush=True)
        for wait in (5, 20, 60, 120, None):             # a server that is busy for a moment
            try:
                with urllib.request.urlopen(url, timeout=120) as r:
                    data = r.read()
                break
            except OSError as e:
                if wait is None or isinstance(e, urllib.error.HTTPError) and e.code < 500 and e.code != 429:
                    raise
                print(f'  {e}: once more in {wait} s', flush=True)
                time.sleep(wait)
        if hashlib.sha256(data).hexdigest() != digest:
            raise SystemExit(f'{url}: the sha256 is not the expected one')
        path.write_bytes(data)
    return path


def checkout(pin, to):
    """One commit of a repository: its hash is the checksum."""
    to.mkdir(parents=True, exist_ok=True)          # a submodule's folder is there, but empty
    for cmd in (['init', '-q'], ['fetch', '-q', '--depth', '1', pin['repo'], pin['commit']], ['-c', 'core.autocrlf=false', 'checkout', '-q', 'FETCH_HEAD']):
        run('git', '-C', to, *cmd)


class Licences:
    def __init__(self):
        self.parts = {}

    def add(self, title, text):
        self.parts[title] = text.replace('\r\n', '\n').strip()

    def files(self, title, folder, pattern=LICENCE_FILE):
        found = [p for p in sorted(Path(folder).rglob('*')) if p.is_file() and pattern.search(p.name) and p.suffix not in ('.py', '.pyc')]
        for p in found:
            self.add(f'{title} -- {p.relative_to(folder).as_posix()}', p.read_text(encoding='utf-8', errors='replace'))
        return found

    def write(self, to):
        head = 'Licences of everything in this archive. unity-extractor itself: see LICENSE beside this file.\n'
        to.write_text(head + ''.join(f'\n\n{"=" * 100}\n{t}\n{"=" * 100}\n\n{text}\n' for t, text in self.parts.items()), encoding='utf-8')


# ---- Python and its packages ------------------------------------------------------------------------
def python(stage, cache, lic):
    pin = PINS['python'][SYSTEM]
    with tarfile.open(fetch(cache, pin['url'], pin['sha256'])) as t:
        t.extractall(stage, filter='tar')
    exe = stage / ('python/python.exe' if WINDOWS else 'python/bin/python3')
    site = stage / ('python/Lib/site-packages' if WINDOWS else next((stage / 'python/lib').glob('python3.*')).relative_to(stage) / 'site-packages')
    env = {k: v for k, v in os.environ.items() if not k.startswith(('PYTHON', 'PIP_'))}
    lock = (HERE / 'requirements.lock').read_text(encoding='utf-8')
    pip = [exe, '-I', '-m', 'pip', '--disable-pip-version-check', '--cache-dir', cache / 'pip']
    install = [*pip, 'install', '--no-deps', '--require-hashes', '--no-warn-script-location']
    build_tool = stage.parent / 'setuptools.lock'                 # one package is published as source only
    build_tool.write_text(re.search(r'^setuptools==(?:.*\\\n)*.*\n', lock, re.M)[0], encoding='utf-8')
    run(*install, '-r', build_tool, env=env)
    run(*install, '--no-build-isolation', '-r', HERE / 'requirements.lock', env=env)
    run(*pip, 'uninstall', '-y', 'setuptools', env=env)

    if WINDOWS:                 # UnityPy and astc_encoder need it and a fresh Windows may lack it; numpy brings one, under a changed name
        shutil.copy(next(site.glob('numpy.libs/msvcp140-*.dll')), stage / 'python/msvcp140.dll')
        lic.add('Microsoft Visual C++ runtime (vcruntime140*.dll, msvcp140*.dll)', 'Copyright (c) Microsoft Corporation. Distributable code of Microsoft Visual C++, passed on unchanged as part of Python and numpy,\n'
                'under the terms for distributable code of Visual Studio: https://learn.microsoft.com/visualstudio/releases/2022/redistribution')
    lic.add('Python (CPython, PSF licence)', (stage / 'python/LICENSE.txt' if WINDOWS else site.parent / 'LICENSE.txt').read_text(encoding='utf-8'))
    for info in sorted(site.glob('*.dist-info')):
        meta = (info / 'METADATA').read_text(encoding='utf-8', errors='replace')
        name = info.name[:-10].replace('-', ' ')
        if not lic.files(f'Python package {name}', info):
            said = re.search(r'^License(?:-Expression)?: (.*)$', meta, re.M)
            raise SystemExit(f'{name}: no licence file in the package ({said and said[1]})')
    return exe, site


# ---- .NET: TypeTreeGeneratorAPI's library and ilspycmd ------------------------------------------------
def dotnet(work, project, *more):
    (work / 'NuGet.config').write_text('<?xml version="1.0" encoding="utf-8"?>\n<configuration><packageSources><clear /><add key="nuget.org" value="https://api.nuget.org/v3/index.json" /></packageSources></configuration>\n')
    env = {**os.environ, 'DOTNET_CLI_TELEMETRY_OPTOUT': '1', 'DOTNET_NOLOGO': '1'}
    env.setdefault('NUGET_PACKAGES', str(work.parent / 'nuget'))
    out = work / f'{project.stem}-out'
    run('dotnet', 'publish', project, '-c', 'Release', '-r', RID, '-o', out, '-nodeReuse:false', '-p:DebugType=none', '-p:ContinuousIntegrationBuild=true',
        f'-p:PathMap={work}=/build', *more, env=env, cwd=work)
    return out, Path(env['NUGET_PACKAGES'])


def nuspec(path_or_bytes):
    """{licence expression, licence file, copyright, authors} a NuGet package states."""
    root = ET.fromstring(path_or_bytes if isinstance(path_or_bytes, bytes) else Path(path_or_bytes).read_bytes())
    got = {e.tag.split('}')[-1]: (e.text or '').strip() for e in root.iter()}
    lic = next((e for e in root.iter() if e.tag.endswith('}license') or e.tag == 'license'), None)
    return {**got, 'expression': lic.text if lic is not None and lic.get('type') == 'expression' else None}


def stated(lic, cache, title, ident, spec):
    """The text for a package that only names its licence."""
    who = spec.get('copyright') or 'Copyright (c) ' + spec.get('authors', ident)
    if pin := PINS['nuget_licences'].get(ident.lower()):
        lic.add(title, fetch(cache, *pin).read_text(encoding='utf-8'))
    elif spec['expression'] == 'MIT':
        lic.add(title, f'MIT License\n\n{who}\n\n{MIT}')
    elif spec['expression'] == 'Apache-2.0':
        lic.add(title, f'{who}\n\n' + fetch(cache, *PINS['licences']['Rust standard library (Apache-2.0)']).read_text(encoding='utf-8'))
    else:
        raise SystemExit(f'{title}: licence unknown, add it to nuget_licences in pins.json')


def type_tree_generator(work, cache, site, lic):
    pin = PINS['typetreegenerator']
    src = work / 'ttg'
    checkout(pin, src)                  # without the submodules: they are what must not be passed on
    project = src / 'TypeTreeGeneratorAPI/TypeTreeGeneratorAPI.csproj'
    out, packages = dotnet(work, project, '-p:EnableAssetRipper=false', '-p:EnableAssetStudio=false', f'-p:RuntimeFrameworkVersion={pin["runtime"]}')
    home = site / 'TypeTreeGeneratorAPI'
    for old in [*home.glob('*.dll'), *home.glob('*.so')]:
        old.unlink()
    for name in ('TypeTreeGeneratorAPI.dll', 'capstone.dll') if WINDOWS else ('libTypeTreeGeneratorAPI.so', 'libcapstone.so'):
        shutil.copy2(out / name, home / name)       # the second is what il2cpp/machine.py reads machine code with
    lic.add('TypeTreeGeneratorAPI (MIT, built from its source)', (src / 'LICENSE').read_text(encoding='utf-8'))
    assets = json.loads((project.parent / 'obj/project.assets.json').read_text(encoding='utf-8'))
    for key, v in sorted(assets['libraries'].items()):
        if v['type'] == 'package':
            ident, version = key.split('/')
            folder = packages / v['path']
            title = f'In TypeTreeGeneratorAPI: {ident} {version}'
            if not any(FULL_TEXT.search(p.name) for p in lic.files(title, folder)):
                stated(lic, cache, title, ident, nuspec(next(folder.glob('*.nuspec'))))


def ilspy(work, cache, to, lic):
    """ilspycmd with a .NET runtime of its own: an empty program published self-contained, with ilspycmd's files put over it."""
    pin = PINS['ilspycmd']
    host = work / 'host'
    host.mkdir()
    (host / 'ilspycmd.csproj').write_text('<Project Sdk="Microsoft.NET.Sdk">\n  <PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net10.0</TargetFramework>'
                                          '<InvariantGlobalization>true</InvariantGlobalization></PropertyGroup>\n</Project>\n')
    (host / 'Host.cs').write_text('class Host { static void Main() { } }\n')
    out, packages = dotnet(work, host / 'ilspycmd.csproj', '--self-contained', f'-p:RuntimeFrameworkVersion={pin["runtime"]}')
    shutil.copytree(out, to, ignore=shutil.ignore_patterns('*.pdb', '*DiaSymReader.Native*', 'ilspycmd.deps.json', 'createdump*'))
    version = pin['url'].rsplit('/', 2)[-2]
    with zipfile.ZipFile(fetch(cache, pin['url'], pin['sha256'])) as z:
        inside = 'tools/net10.0/any/'
        deps = json.loads(z.read(inside + 'ilspycmd.deps.json'))
        for n in z.namelist():
            rest = n[len(inside):] if n.startswith(inside) else ''
            if rest.endswith('.dll') and '/' not in rest:
                (to / rest).write_bytes(z.read(n))
        stated(lic, cache, f'ilspycmd {version}, ICSharpCode.Decompiler and ILSpyX (ILSpy)', 'ilspycmd', nuspec(z.read('ilspycmd.nuspec')))
    for key, v in sorted(deps['libraries'].items()):
        if v['type'] == 'package':                  # only their licences are read: the files themselves are ilspycmd's
            ident, ver = key.lower().split('/')
            digest = pin['packages'].get(f'{ident}/{ver}') or sys.exit(f'{key}: add it to ilspycmd.packages in pins.json')
            data = fetch(cache, f'{NUGET}/{ident}/{ver}/{ident}.{ver}.nupkg', digest)
            with zipfile.ZipFile(data) as z:
                title = f'With ilspycmd: {key.replace("/", " ")}'
                texts = [n for n in z.namelist() if LICENCE_FILE.search(n.rsplit('/', 1)[-1]) and not n.endswith(('.dll', '.nuspec'))]
                for n in texts:
                    lic.add(f'{title} -- {n}', z.read(n).decode('utf-8-sig', 'replace'))
                if not any(FULL_TEXT.search(n) for n in texts):
                    stated(lic, cache, title, ident, nuspec(z.read(next(n for n in z.namelist() if n.endswith('.nuspec')))))
    for p in (f'microsoft.netcore.app.runtime.{RID}', f'microsoft.netcore.app.host.{RID}'):
        if not lic.files(f'.NET runtime with ilspycmd: {p}', packages / p / pin['runtime']) and 'runtime' in p.split('.'):
            raise SystemExit(f'{p}: no licence file')                   # the host alone may come with the SDK


# ---- the shader decompiler ----------------------------------------------------------------------------
def d3dasm(work, cache, to, lic):
    top, lib = work / 'rs/coconutbird/d3dasm', work / 'rs/napbat/cfglib'        # side by side, as its Cargo.toml expects
    checkout(PINS['d3dasm'], top)
    checkout(PINS['cfglib'], lib)
    for folder, patch in ((top, 'changes.patch'), (lib, 'cfglib.patch')):
        # by way of standard input: a checkout on Windows may have given the patch other line ends than the sources
        run('git', '-C', folder, 'apply', '-', input=(REPO / 'd3dasm' / patch).read_bytes().replace(b'\r\n', b'\n'))
    manifest = top / 'Cargo.toml'
    manifest.write_text(manifest.read_text(encoding='utf-8').replace('    "crates/dxbc/fuzz",\n', ''), encoding='utf-8', newline='\n')
    shutil.copy(HERE / 'd3dasm.lock', top / 'Cargo.lock')
    home = Path(os.environ.get('CARGO_HOME') or Path.home() / '.cargo')
    flags = [f'--remap-path-prefix={home}=cargo', f'--remap-path-prefix={work}=build'] + (['-Ctarget-feature=+crt-static'] if WINDOWS else [])
    env = {**os.environ, 'CARGO_ENCODED_RUSTFLAGS': '\x1f'.join(flags), 'CARGO_TARGET_DIR': str(work / 'rs/target'), 'CARGO_PROFILE_RELEASE_STRIP': 'symbols'}
    run('cargo', 'build', '--release', '--locked', '--manifest-path', manifest, env=env)
    to.mkdir(parents=True)
    shutil.copy2(work / f'rs/target/release/d3dasm{EXE}', to / f'd3dasm{EXE}')
    triple = 'x86_64-pc-windows-msvc' if WINDOWS else 'x86_64-unknown-linux-gnu'
    meta = json.loads(subprocess.run(['cargo', 'metadata', '--locked', '--format-version', '1', '--filter-platform', triple, '--manifest-path', str(manifest)],
                                     check=True, capture_output=True, text=True, encoding='utf-8').stdout)
    used = {n['id'] for n in meta['resolve']['nodes']}
    for p in sorted(meta['packages'], key=lambda p: p['name']):
        if p['id'] in used and p['source']:
            title = f'In d3dasm: Rust crate {p["name"]} {p["version"]} ({p["license"]})'
            if not lic.files(title, Path(p['manifest_path']).parent, re.compile(r'(?i)^(licen[cs]e|copying|notice|unlicense)')):
                raise SystemExit(f'{title}: no licence file')
    for name, folder in (('d3dasm (MIT, with the changes in app/d3dasm)', top), ('cfglib (MIT, with the changes in app/d3dasm)', lib)):
        lic.files(name, folder, re.compile(r'^LICENSE$'))


# ---- the reader of Direct3D 12 programs ---------------------------------------------------------------
def dxil_spirv(work, cache, to, lic):
    pin, top, made = PINS['dxil-spirv'], work / 'dxil-spirv', work / 'dxil-spirv-made'
    checkout(pin, top)
    for folder, part in pin['parts'].items():
        checkout(part, top / folder)
    # its own C++ runtime stays its own: seen from outside, it would mix with the one that NumPy and others load
    shown = work / 'dxil-spirv.map'
    shown.write_text('{ global: dxil_spv_*; local: *; };\n', encoding='ascii')
    flags = ['-DCMAKE_POLICY_DEFAULT_CMP0091=NEW', '-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded'] if WINDOWS else \
        [f'-DCMAKE_SHARED_LINKER_FLAGS=-static-libstdc++ -static-libgcc -s -Wl,--version-script={shown}', *(f'-DCMAKE_{x}_FLAGS=-ffile-prefix-map={work}=build' for x in ('C', 'CXX'))]
    run('cmake', '-S', top, '-B', made, '-DCMAKE_BUILD_TYPE=Release', '-DDXIL_SPIRV_CLI=OFF', *flags)
    run('cmake', '--build', made, '--config', 'Release', '--parallel', '--target', 'dxil-spirv-c-shared')
    name = 'dxil-spirv-c-shared.dll' if WINDOWS else 'libdxil-spirv-c-shared.so'
    to.mkdir(parents=True)
    shutil.copy2(next(p for p in sorted(made.rglob(name)) if p.is_file()), to / name)       # follows the link to the versioned file
    for title, path in (('dxil-spirv (MIT)', 'LICENSE.MIT'), ('In dxil-spirv: SPIRV-Headers', 'third_party/spirv-headers/LICENSE'), ('In dxil-spirv: dxbc-spirv', 'subprojects/dxbc-spirv/LICENSE')):
        lic.add(title, (top / path).read_text(encoding='utf-8'))
    for title, path, end in (('In dxil-spirv: glslang (BSD)', 'glslang-spirv/SpvBuilder.cpp', 'POSSIBILITY OF SUCH DAMAGE.'), ('In dxil-spirv: bc-decoder (MIT)', 'bc-decoder/llvm_decoder.cpp', 'THE SOFTWARE.')):
        text = (top / 'third_party' / path).read_text(encoding='utf-8')          # their licence is the head of each file
        lic.add(title, re.sub(r'(?m)^(?://| \*|/\*+) ?', '', text[:text.index(end) + len(end)]))


# ---- the archive --------------------------------------------------------------------------------------
def scripts(to):
    listed = subprocess.run(['git', '-C', str(REPO), 'ls-files', '-z'], check=True, capture_output=True).stdout.decode('utf-8').split('\0')
    for rel in filter(None, listed):
        if not rel.startswith(('.', 'packaging/')):
            (to / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / rel, to / rel)


def trim(stage, site):
    """What nothing at run time needs, and what would name the folders of the machine that built it."""
    py = stage / 'python'
    for p in (py / 'include', py / 'share/man', py / 'Scripts', *site.glob('numpy/**/tests'), *site.glob('*.dist-info/direct_url.json')):
        shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
    if not WINDOWS:
        for p in (py / 'bin').iterdir():
            if not p.name.startswith('python'):
                p.unlink()                          # scripts whose first line is the build folder
    for p in stage.rglob('__pycache__'):
        shutil.rmtree(p, ignore_errors=True)


def pack(stage, out):
    if WINDOWS:
        with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for p in sorted(stage.rglob('*')):
                if p.is_file():
                    z.write(p, (Path(stage.name) / p.relative_to(stage)).as_posix())
        return
    def plain(t):
        t.uid = t.gid = 0
        t.uname = t.gname = ''
        return t
    with tarfile.open(out, 'w:gz') as t:
        t.add(stage, stage.name, filter=plain)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--version', default='dev')
    p.add_argument('--work', default=Path.home() / '.cache/unity-extractor-release', help='downloads are kept in <work>/cache, the archive is written to <work>/out')
    a = p.parse_args()
    base = Path(a.work).resolve()
    name = f'unity-extractor-{a.version}-{SYSTEM}-x64'
    cache, work, out = base / 'cache', base / 'build', base / 'out'
    shutil.rmtree(work, ignore_errors=True)
    stage = work / name
    for d in (cache, stage, out):
        d.mkdir(parents=True, exist_ok=True)
    lic = Licences()
    for title, pin in PINS['licences'].items():
        lic.add(title, fetch(cache, *pin).read_text(encoding='utf-8', errors='replace'))

    exe, site = python(stage, cache, lic)
    scripts(stage / 'app')
    (stage / 'app/version.py').write_text(f'VERSION = {a.version.removeprefix("v")!r}\n', encoding='utf-8')
    type_tree_generator(work, cache, site, lic)
    d3dasm(work, cache, stage / 'app/bundled/d3dasm', lic)
    dxil_spirv(work, cache, stage / 'app/bundled/dxil-spirv', lic)
    ilspy(work, cache, stage / 'app/bundled/ilspy', lic)

    shutil.copytree(HERE / 'stubs', stage / 'python/stubs')
    (site / 'unity-extractor.pth').write_text(os.path.relpath(stage / 'python/stubs', site).replace(os.sep, '/') + '\n', encoding='utf-8')
    for f in (['unity-extractor.bat'] if WINDOWS else ['unity-extractor.sh']) + ['START-HERE.txt']:
        text = (HERE / 'start' / f).read_text(encoding='utf-8')
        (stage / f).write_text(text, encoding='utf-8', newline='\r\n' if WINDOWS else '\n')
    if not WINDOWS:
        (stage / 'unity-extractor.sh').chmod(0o755)
    shutil.copy(REPO / 'LICENSE', stage / 'LICENSE')
    lic.write(stage / 'THIRD-PARTY-LICENSES.txt')

    trim(stage, site)
    run(exe, '-I', '-B', '-m', 'compileall', '-f', '-q', '-j', '0', '--invalidation-mode', 'checked-hash', '-s', stage, '-p', name, site.parent, stage / 'app')      # not all of python/: Tix on Windows brings a script for Python 2
    archive = out / (name + ('.zip' if WINDOWS else '.tar.gz'))
    archive.unlink(missing_ok=True)
    pack(stage, archive)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (out / (archive.name + '.sha256')).write_text(f'{digest}  {archive.name}\n', encoding='ascii', newline='\n')
    print(f'{archive}  {archive.stat().st_size / 1e6:.0f} MB, {sum(f.stat().st_size for f in stage.rglob("*") if f.is_file() and not f.is_symlink()) / 1e6:.0f} MB unpacked\nsha256 {digest}')


if __name__ == '__main__':
    main()
