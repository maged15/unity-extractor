# unity-extractor

[![tests](https://github.com/maged15/unity-extractor/actions/workflows/tests.yml/badge.svg)](https://github.com/maged15/unity-extractor/actions/workflows/tests.yml)
[![licence: MIT](https://img.shields.io/badge/licence-MIT-blue)](LICENSE)
[![download](https://img.shields.io/github/v/release/maged15/unity-extractor?label=download)](https://github.com/maged15/unity-extractor/releases/latest)
![Python 3.11 or newer](https://img.shields.io/badge/python-3.11%2B-blue)

**Turns a built Unity game back into a Unity project you can open, edit and build.** Free, and written in Python.
It reads the folder of a game built for Windows, Linux or macOS (macOS untested). Android and web builds are not supported.

![Before: the folder of a built game with its .assets and level files. Then the tool runs and prints what it finds. After: the folders of the recovered Unity project, and its scene "Main" rendered by Unity.](docs/images/before-after.gif)

*Real output for a small game made for testing. The camera was moved for the last picture.*

**98.5 % of 2,387,157 scene objects were identical** to the shipped game after the recovered project of a large released
game (166 scenes) was built again in Unity and compared. That was measured once, on one game. It has not been measured
again since the fixes that followed, and nobody has played that build. Games built with Il2Cpp (their C# turned into
machine code) are experimental. See
[what has been tested](#what-has-been-tested) and [what is not there yet](#not-there-yet).

## Download

The archives on the [releases page](https://github.com/maged15/unity-extractor/releases) need no Python. Each is for
64-bit x86 computers.

- **Windows:** unpack the `.zip` and double-click `unity-extractor.bat`.
- **Linux:** unpack the `.tar.gz` and run `./unity-extractor.sh`.

Python, ILSpy, the shader decompiler and the Python packages except `fmod_toolkit` are inside. Not inside:

- Recovering the game's code as source still needs a Unity editor or the [.NET SDK](https://dotnet.microsoft.com/download).
- Most Vorbis sounds need [ffmpeg](https://ffmpeg.org) with libvorbis on your `PATH`.
- Vorbis sounds that ffmpeg cannot make again need the Python package `fmod_toolkit`. It holds FMOD, which has a licence
  of its own. `START-HERE.txt` has the command that adds it.

Without one of these the rest still works.

The programs are not signed, so your system may warn you before it runs them. Each archive has a `.sha256` file beside it
to check the download with. `START-HERE.txt` inside says the rest.

## Run from source

Python 3.11 or newer:

    git clone https://github.com/maged15/unity-extractor
    cd unity-extractor
    python3 -m venv .venv
    . .venv/bin/activate
    pip install -r requirements.txt
    python unity_extractor.py

On Windows, use `py` in place of `python3`, and `.venv\Scripts\activate` in place of the line that starts with a dot.

The last command opens a window: choose the game's folder, choose an empty folder for the project, press Start. The window
needs Python's `tkinter`; on Ubuntu and Debian that is the package `python3-tk`. Or do the same in one command, without a
window:

    python unity_extractor.py recover "<game folder>" "<new project folder>"

Code as source, Vorbis sounds and Direct3D 11 shaders need other programs too: see [Setup](#setup). Without one of them
the rest still works, and the report says what is missing.

Use this only on games you own, and don't share what you extract. No game files are included here.

If it helped you, please give the repository a star.

## What it recovers

No existing project is needed. Anything that could not be recovered is listed in `recovery-report.json` instead of being
guessed. The [detailed list](docs/recovery.md) says how each part is done.

| | What you get | Limits |
|---|---|---|
| **Scenes and prefabs** | Scenes, prefabs, prefabs inside prefabs, variants | Which prefab a variant was made from is judged, not read. Added and removed objects and components are kept from Unity 2022.2 on |
| **Meshes and textures** | The shipped bytes, not compressed a second time. Objects merged by static batching get a mesh again | Where the game no longer ships the original mesh, it is cut out of the merged one |
| **Sprite atlases** | Settings, list of packed sprites, a source texture for each | Sprites packed turned by 90 degrees, scaled down or with alpha in a second texture are reported instead |
| **Shaders** | HLSL inside ShaderLab files, from Direct3D 11, Vulkan, Metal, OpenGL or OpenGL ES | No Direct3D 12, no compute shaders from Metal. Direct3D 11 needs `d3dasm`. See [Not there yet](#not-there-yet) |
| **Code** | The game's own code as C# source, compiled as a check; third-party code stays as DLLs unless you ask for source; Unity packages go into `Packages/manifest.json` | An assembly that fails stays a DLL, with its source beside it for reading |
| **Animation** | Clips with the exact shipped keys, controllers with layers, masks, blend trees | |
| **Sound** | Vorbis back into `.ogg` without encoding again; audio mixers | Needs `ffmpeg` |
| **The rest** | Materials, fonts, texts, videos, Addressables groups and addresses, project settings, streaming files | |

Names keep every character, also outside ASCII. An object that cannot be read costs only itself: it is left out, or kept
as far as it could be read, and the file around it is still written. A few objects are used by many others, though. Without
a script's own entry, for example, every component of that class comes back without its script, and a prefab with an
unreadable object can leave its copies in scenes as plain objects.

The programs of `Tank.shader` are in `Tank_programs~` beside it, a folder that Unity skips. If you use Git, check that no
ignore rule like `*~` leaves these folders out.

## The window

<p>
<img src="docs/images/app-ready.png" width="49%" alt="The window before a run: the game folder, the new project folder, a list of the tools that were found, and a Start button.">
<img src="docs/images/app-done.png" width="49%" alt="The window after a run: the test game is recovered, with counts of scenes, prefabs, asset files and shader programs, and the log below.">
</p>
<p>
<img src="docs/images/app-options.png" width="49%" alt="The window in its dark theme with the options open: how to recover code, shaders, meshes, prefabs, and which scenes.">
</p>

## Updating and exporting

There is a second mode, for a project you already have:

    python unity_extractor.py update "<old game>" "<new game>" "<project>" "<work folder>"

It brings a recovered project up to a newer build of the game and keeps what you changed in it. Everything is staged and
checked first; the project is touched only when you add `--apply <backup folder>`, and every file it replaces or takes out
is kept there.

- **A project made by this tool** gets a three-way merge: both builds are recovered, and the difference between them is
  brought into your project. Files only one side changed are taken from that side. Scenes, prefabs and assets both sides
  changed are merged object by object and value by value, code and texts line by line. Where both changed the same thing
  yours stays; `update-report.json` lists it and the shipped version is put into `conflicts`.
- **A project made by another tool** is edited in place: only the values the developers changed, plus new scenes and
  assets. Code, packages and project settings are left to you there.

A third mode exports chosen assets with everything they need:

    python unity_extractor.py package "<project>" tank.unitypackage "Assets/Prefab/T72.prefab"

## What has been tested

Work in progress, and not everything below is proven yet:

- **A small game made for testing** (Unity 2022.3) was recovered from nothing, opened and built in Unity, and the result
  compared with the original.
- **One large released game** (Unity 2022.3, Mono, Built-in Render Pipeline, Windows x64, Addressables, 166 scenes) is
  recovered completely, without a reference that leads nowhere. Unity opened the project and built it with all 166 scenes.
  Every object of that build was compared with the shipped game: 98.8 % of the 309,523 objects in its bundles and 98.5 %
  of the 2,387,157 in its scenes are identical. The mistakes found that way are fixed since (empty sprite
  atlases, lost font fallbacks, shaders listed twice, names that got a number), each proven in a small test game. **The large
  game has not been built again with these fixes, and nobody has played the build yet.** Unity's own import drops one of its
  16,070 terrain trees, for a reason not found yet
- **A small released Il2Cpp game** (Unity 2020.3, Universal Render Pipeline, Windows x64, Addressables) comes back as a whole
  project in 75 seconds: scenes, prefabs, sounds, all 29 of its shaders and its own code as C# source. **It was opened and
  built in Unity 2022.3, not in the 2020.3 it was made with, and nobody has played the result yet.**
- **A small released Mono game** (Unity 2019.4, Built-in Render Pipeline, Windows x64) was recovered, opened and built in Unity
  2022.3 without errors or missing scripts, and compared object by object with the shipped game. Most differences come from the
  newer Unity version; the mistakes found that way are fixed since. Its shaders come back as property lists only, and nobody
  has played the build yet

The three-way update was tried on a small game made for it, in two versions and with edits of every kind in between; the
result was opened and built in Unity and compared with the real newer version. Editing in place was used to bring the
one large game from one release to the next.

Two more were recovered but not opened in Unity: a Universal Render Pipeline game made with Unity 2023.2 (complete) and
a build made with Unity 6000.6 (some scenes and all shaders). Values in four of their scenes were compared with the
shipped ones. Every Direct3D 11 shader of both could be decompiled, and a random sample of 640 programs gave the same
results as the shipped ones. Expect other games and versions to need changes.

Works with a game folder from Windows, Linux or macOS (macOS untested), and with builds packed into one `data.unity3d`.
Android and web packages are not supported.

## Not there yet

- **Il2Cpp** games (experimental): assemblies are rebuilt from `global-metadata.dat` and the x64 machine code, whether it
  was built by Clang or by Microsoft's compiler. Two builds are used for testing. In a game converted for the purpose
  (Clang, Unity 2022.3), 97 % of the methods of its main assembly come back, `try` blocks and generic methods included.
  In the small released game (Microsoft, Unity 2020.3) the recovered project needs 6,534 methods, and 98.2 % of them come back
  (6,418); the 116 others are all in third-party libraries, none in the game's own code. Another 11,633 methods belong to
  Unity packages, which the project gets from Unity itself; of those 96.7 % would come back.
  Whatever does not come back throws an exception that says why, never a guess. A `finally` block, also the hidden one of
  `using` and many `foreach` loops, comes back as a `catch` that does the same and throws the error on. `[DllImport]` and `[MarshalAs]` are read back from
  the code: in the converted game all 2,264 of them do the same as in the original. Generic methods that nothing in
  the game used are not in a build at all, and the report names them. In the converted game, some
  9,800 recovered methods were run side by side with the originals and gave the same results, errors included. Scenes and assets of the
  converted game came back the same as from its Mono build
- **Which prefab a variant was made from** is not in a build. It is judged from names and shared objects, so the recovered
  project builds the same objects, but can be arranged differently from the developers' own. Copies whose components or
  children are in another order stay plain objects, and a prefab that the game ships only inside others comes back only
  with `--new-prefabs`, when it repeats often enough. Variants were proven object by object in a small test game; in the
  large game 122 of them were found, but that project has not been built in Unity again since
- **`PropertyName` fields** of scripts come back empty, because a build keeps only a number made from the name. The report
  lists them. The same goes for the background image of the splash screen
- **Shaders**: reduced precision (`min16float`) becomes full precision. Direct3D 12 programs are not read. Geometry and tessellation programs come back from Direct3D 11 only; from the other graphics APIs such a
  shader keeps just its properties. A game that ships only OpenGL or OpenGL ES code has OpenGL's depth direction built
  into some programs (shadow casters, mobile fog), so those are right on OpenGL and can be off elsewhere

## Setup

Beside Python and the packages in `requirements.txt` (see [Run from source](#run-from-source)):

| Also needed | For |
|---|---|
| The [.NET SDK](https://dotnet.microsoft.com/download), or any Unity editor from 2021.2 on | Recovering code as source: every file is compiled again as a check |
| [ILSpy's command line tool](https://www.nuget.org/packages/ilspycmd) (`ilspycmd`) | Recovering code as source |
| `ffmpeg` with libvorbis | Vorbis sounds |
| `d3dasm` | Direct3D 11 shaders |

Without one of them the rest still works, and the report says what is missing.

### Shader decompiler

Direct3D 11 shaders need [d3dasm](https://github.com/coconutbird/d3dasm) and the
[cfglib](https://github.com/napbat/cfglib) it is built on, both with the changes in `d3dasm/`. The two folders have to
sit beside each other as below. You need Rust to build it:

    git clone https://github.com/coconutbird/d3dasm coconutbird/d3dasm
    git clone https://github.com/napbat/cfglib napbat/cfglib
    git -C coconutbird/d3dasm checkout a292206a15daf0723d945a475c6254413eda8551
    git -C napbat/cfglib checkout 1a81fbeafc2e64c42134416ff6ece2b8e5926bcc
    git -C coconutbird/d3dasm apply <this repository>/d3dasm/changes.patch
    git -C napbat/cfglib apply <this repository>/d3dasm/cfglib.patch
    cargo build --release --manifest-path coconutbird/d3dasm/Cargo.toml

Then set `D3DASM` to `coconutbird/d3dasm/target/release/d3dasm`, or put it on your `PATH`. Both are MIT licensed, see the licence files in `d3dasm/`.
A shader that cannot be decompiled is written with its properties only, so materials still keep every value.

## Command line

    python unity_extractor.py recover "<game folder>" "<new project folder>"
    python unity_extractor.py update "<old game>" "<new game>" "<project>" "<work folder>"
    python unity_extractor.py package "<project>" out.unitypackage "Assets/Prefab/Tank.prefab"

Add `--help` to any of them for the options. On Windows files are written one at a time, which takes longer.
`--paths overrides.json` decides where assets go; paths that the game itself records (Resources, Addressables, scenes)
are used automatically. The window also checks which of the tools under [Setup](#setup) are there (and can install the
Python packages).

`python -m unittest discover tests` checks an installation without needing a game.

## Original releases of libraries

If you have the original release of an open-source library that a game uses, name it, and the project gets the real source
with its own GUIDs instead of the DLL:

    python unity_extractor.py recover "<game folder>" "<new project folder>" --originals Library.unitypackage,Other.zip

A release replaces a DLL only when it matches in everything that can be checked: types, fields, signatures and constants,
the strings its methods use, the library's fields they write, the calls they make, and members that a build could not have
removed. What an Il2Cpp build leaves undecided, mostly single numbers and virtual calls, is listed by name in the report: a
match is strong evidence, not proof. Of two versions that both nearly match, the closer one is used. This needs an installed
Unity editor, whichever version. In the small released game all 12 third-party assemblies matched their releases. Eight
releases that were a little older or newer were tried as well: each time, the assemblies that differ were refused.

## Help and contribute

[CONTRIBUTING.md](CONTRIBUTING.md) says how to report a game that does not recover without sending its files, and how to
work on the code. [ROADMAP.md](ROADMAP.md) says what comes next, [CHANGELOG.md](CHANGELOG.md) what has changed.

## Licence

[MIT](LICENSE). The patches in `d3dasm` are for two MIT projects, whose licences are beside them. The licence covers this
tool, not what you recover with it: a game's code and assets still belong to the people who made it.
