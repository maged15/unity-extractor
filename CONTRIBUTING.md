# Contributing

Thank you for helping. The most useful thing is often a good report of a game that does not come back right.

## Report a game that does not recover, without sending its files

**Never attach or paste game files or anything extracted from them**: no assets, code, shaders, pictures of the game's
content or DLLs. Report only games you own.

Open an issue with the form "A game does not recover" or "Wrong result". It asks for two things:

- **The output of the run**: the lines the command prints, or the "Details" box of the window. The last lines and any
  traceback matter most.
- **`recovery-report.json`** from the project folder, if the run got that far. It has the tool's version (`version`), the
  Unity version, counts, `problems` and what happened to each assembly.

Before you send them, open them in a text editor and remove:

- the game's name (`"game"` in the report, the first line of the output, and wherever else it appears)
- every path on your computer, which can hold your user name: in `options`, in the output and in tracebacks
- names of the game's assets, objects, scenes, classes and assemblies, for example in `problems`,
  `references without a target`, `assemblies`, `methods recovered from machine code` (Il2Cpp) and
  `libraries from original releases`. Replace them with `A`, `B`, `C`. Keep the kind of problem, the count and the error
  message

Read what is left once more. If in doubt, take it out and say that you did.

## Set up

Python 3.11 or newer:

    python3 -m venv .venv
    . .venv/bin/activate
    pip install -r requirements.txt

On Windows, use `py` in place of `python3`, and `.venv\Scripts\activate` in place of the second line.

The other programs that a recovery needs (.NET SDK or Unity, `ilspycmd`, `ffmpeg`, `d3dasm`) are listed in the
[README](README.md#setup). The tests do not need them; those that need `ffmpeg` are skipped without it.

## Run the tests

    python -m unittest discover -s tests -v

They need no Unity and no game. GitHub runs them on every push and pull request, on Linux, Windows and macOS, with Python 3.11
and 3.13. It also looks for names that do not exist and things that nobody uses:

    pip install ruff
    ruff check .

### Il2Cpp behaviour test

The unit tests do not show that a lifted method behaves like the original. This test does: it builds the small C# cases in
`tests/il2cpp_behaviour/cases` with Il2Cpp, recovers them, and calls every `T.M<number>(int)` of both. It runs only when
you start it and needs Linux, a Unity editor with Linux Il2Cpp support, `clang` and `dotnet`:

    python tests/il2cpp_behaviour/run.py run                    # this version of the tool
    python tests/il2cpp_behaviour/run.py run --tool ../other    # another checkout
    python tests/il2cpp_behaviour/run.py diff ../before .       # methods both recover, but write differently
    python tests/il2cpp_behaviour/run.py check                  # the test itself

`run` exits with 1 on a difference, and with 2 when a case could not be built or nothing was compared. A method left as a
stub is counted as not recovered (`--strict` fails on it). The editor is searched in the usual places; `--editor` or
`UNITY_EDITOR` names one. Builds are kept in `~/.cache/unity-extractor-behaviour` (`--work`, `BEHAVIOUR_WORK`).

`check` needs only `dotnet`: it shows that the comparison itself still reports each kind of change in `fooled/T.cs`.

A new case is a folder with `T.cs` and, if it needs a second assembly, `Lib.cs`; `T.cs` puts whatever it tests behind
static methods `M0000`, `M0001`, ... of `T` that take one `int`. `diff` also takes two recovered DLLs or folders of them. `build --keep`
leaves the generated C++ and a binary with symbols, to see that a case really compiles to what it is meant to test.

The original that runs is the C# source, not the Il2Cpp build. Where Il2Cpp itself behaves otherwise, a difference is not
the tool's: it writes a NaN literal as the positive NaN, so a case takes NaN from its bits (`Int64BitsToDouble`).

### Il2Cpp fuzz test

`tests/il2cpp_fuzz/run.py` writes random methods, compiles them with `clang` or `gcc`, recovers them and compares what the
machine code and the recovered code return. It needs 64-bit Linux and a compiler, but neither Unity nor .NET: the code around the
methods, and what runs the recovered code, is in `tests/forged.py`. Run it after a change to `machine.py`, `x64.py`, `lift.py` or
`il.py`; it covers numbers, branches, loops and tables, no objects, strings or calls:

    python tests/il2cpp_fuzz/run.py 1 2000                      # seed and number of methods, clang -O2
    python tests/il2cpp_fuzz/run.py 1 2000 --cc gcc --flags=-Os --divisions
    python tests/il2cpp_fuzz/run.py --record                    # write tests/il2cpp_code.json again

It exits with 1 on a difference. A method that went wrong belongs into `KNOWN`; `--record` then keeps its machine code for the
unit tests, which need no compiler.

### Il2Cpp JIT test

`tests/il2cpp_jit/run.py` compiles `Jit.cs` with a Unity editor's C# compiler into a temporary folder and has Unity's
Mono JIT-compile every method of recovered DLLs without running any code. It finds IL that Mono refuses or crashes on,
notes each crash and goes on behind it:

    python tests/il2cpp_jit/run.py path/to/Managed
    python tests/il2cpp_jit/run.py path/to/Managed Assembly-CSharp.dll Lib.dll
    python tests/il2cpp_jit/run.py path/to/Managed --unity /path/to/Unity --jobs 4 --no-inline

Without DLL names it checks every DLL in the folder that contains `"Not recovered from Il2Cpp"`, or all DLLs if none do.
The editor is searched in the usual places; `--unity` or `UNITY_EDITOR` names one. `--no-inline` passes `-O=-inline` to
Mono. A `MissingMethodException` that names `<unknown assembly>` is Unity's internal calls, which do not exist outside
Unity; these are counted apart and are not failures, and neither are methods that were not recovered. The script exits with 0 when nothing failed, 1 when any method was
refused or crashed, and 2 on a setup error.

## Rules of this project

- **Nothing is guessed.** What is not understood is reported, never filled in with a likely value.
- **No copied code** from GPL or other projects whose licence does not fit MIT, and none from Unity's own source.
- **No game files**, no extracted content and no names of games you do not own the rights to, in issues, pull requests or
  tests.
- **Every fix has a test on invented data** that fails without the fix.
- Say what you checked and how. "It compiles" does not show that the data came back right.

## Where things live

Start and modes:

| File | What it does |
|---|---|
| `unity_extractor.py` | The command line: picks `recover`, `update`, `package` or the window |
| `app.py` | The window |
| `recover.py` | A complete project from a built game |
| `update.py` | Brings a project up to a newer build |
| `package.py` | Exports assets as a `.unitypackage` |

Reading a game and writing a project:

| File | What it does |
|---|---|
| `unpack.py` | Finds the data folder; unpacks `data.unity3d` |
| `newer_unity.py` | File formats of recent Unity versions that UnityPy does not read yet |
| `layouts.py` | Corrects the layouts of the game's script objects |
| `signatures.py` | Hides from the layout generator what Unity does not save |
| `broken.py` | Keeps one object that cannot be read from costing more than itself |
| `unity_text.py`, `binary_writer.py` | Write objects as text assets and as binary assets |
| `project_text.py`, `binary_asset.py` | Read project assets back |
| `project_files.py` | Paths, GUIDs and `.meta` files |
| `unity_fileid.py` | The file id of a class inside a DLL |
| `raw_files.py` | Sounds, fonts, texts, videos and shaders as files |
| `audio_clips.py` | Vorbis audio back into `.ogg` |
| `game_settings.py` | Project settings, scene list, lighting data |

Scenes, prefabs and assets:

| File | What it does |
|---|---|
| `outline.py` | Turns copies in scenes back into prefab instances and variants |
| `separate.py`, `static_meshes.py` | Undo static batching |
| `joining.py` | Joins copies of one asset |
| `catalog.py` | Reads the Addressables catalog |
| `words.py`, `animation_names.py`, `muscles.py` | Find the names behind hashes and numbers |
| `animation_clips.py`, `controllers.py`, `avatar_masks.py`, `editor_forms.py` | Animation clips and controllers in the editor's form |
| `mixers.py` | Audio mixers |

Code:

| File | What it does |
|---|---|
| `scripts.py` | Decides for each assembly: package, original release, source or DLL; compiles what it writes |
| `libraries.py` | Proves that a library's original release is the version in the game |
| `restore_burst.py` | Undoes Unity's Burst and Jobs code generation in decompiled code |
| `package_versions.py`, `package_table.py` | Build the tables of Unity packages |
| `il2cpp/metadata.py`, `il2cpp/program.py` | Read what an Il2Cpp build keeps of its code |
| `il2cpp/x64.py`, `il2cpp/machine.py`, `il2cpp/lift.py` | Machine code back to what it did |
| `il2cpp/shapes.py`, `il2cpp/guards.py`, `il2cpp/native.py`, `il2cpp/attributes.py` | Memory layout, `try` blocks, extern methods, attributes |
| `il2cpp/il.py`, `il2cpp/assembly.py`, `il2cpp/managed.py` | Write the .NET assemblies |

Updates:

| File | What it does |
|---|---|
| `three_way.py` | Three-way merge for projects made by this tool |
| `link_assets.py`, `pairing.py`, `patch_scenes.py`, `merge_assets.py` | Editing a project made by another tool in place |
| `new_scenes.py`, `raw_update.py` | New scenes and changed files in an update |
| `install_staged.py` | Checks the staged files and puts them into the project |

Other:

| Folder or file | What it does |
|---|---|
| `shader_rebuild/` | Shader programs back into ShaderLab files |
| `editor/` | Editor scripts that go into the recovered project |
| `compare_player_data.py`, `prove.py` | Check results against the shipped game |
| `d3dasm/` | Patches to the shader decompiler |
| `packaging/` | Builds the release archives |
| `tests/` | Tests on invented data |
| `docs/tools/` | Makes the pictures in the README |

## Pull requests

Keep a pull request to one thing. Say what was wrong, what you changed and how you checked it. By contributing you agree
that your work is under the [MIT licence](LICENSE).
