<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/banner-dark.svg">
  <img src="docs/images/banner-light.svg" alt="unity-extractor: turns a built Unity game back into a project you can open and edit" width="100%">
</picture>

<p align="center">
  <a href="https://github.com/maged15/unity-extractor/releases/latest"><img src="https://img.shields.io/github/v/release/maged15/unity-extractor?label=download&color=2f5bd8" alt="download the latest release"></a>
  <a href="https://github.com/maged15/unity-extractor/actions/workflows/tests.yml"><img src="https://github.com/maged15/unity-extractor/actions/workflows/tests.yml/badge.svg" alt="tests"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-2f5bd8" alt="licence: MIT"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-2f5bd8" alt="Python 3.11 or newer">
</p>

<p align="center">
  <a href="#download">Download</a> ·
  <a href="#what-it-recovers">What it recovers</a> ·
  <a href="#what-has-been-tested">What has been tested</a> ·
  <a href="#not-there-yet">Not there yet</a> ·
  <a href="https://github.com/maged15/unity-extractor/discussions">Discussions</a>
</p>

Point it at the folder of a built Unity game and at an empty folder. You get a Unity project with scenes, prefabs, assets,
shaders and C# code that opens in the editor. It is free and open source, and it works without the original project.

- **Shipped data stays as it is.** Textures and meshes keep their bytes, and sounds are not encoded a second time.
- **What a build throws away is put back together:** prefab instances and variants, merged static meshes, sprite atlases,
  Unity packages, shader source.
- **It tells you what is missing.** What it could not recover is listed in a report.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/app-dark.png">
  <img src="docs/images/app-light.png" alt="The window: a game is chosen, its Unity version and size are shown, and beside it stands what is ready and the command that does the same.">
</picture>

## Download

Unpack and start. Python and the shader decompiler are inside; nothing has to be installed to open it.

| | Get | Start |
|---|---|---|
| **Windows** (64-bit x86) | the `.zip` from the [latest release](https://github.com/maged15/unity-extractor/releases/latest) | double-click `unity-extractor.bat` |
| **Linux** (64-bit x86) | the `.tar.gz` from the [latest release](https://github.com/maged15/unity-extractor/releases/latest) | run `./unity-extractor.sh` |
| **Anything else, or the newest state** | [run from source](#run-from-source) | `python unity_extractor.py` |

Some parts need another program, which the download cannot include. Without it the rest still works:

- The game's code as C# source: any Unity editor from 2021.2 on, or the [.NET SDK](https://dotnet.microsoft.com/download).
- Most Vorbis sounds: [ffmpeg](https://ffmpeg.org) with libvorbis on your `PATH`. Those that ffmpeg cannot make again need the
  Python package `fmod_toolkit`, which has a licence of its own; `START-HERE.txt` has the command that adds it.

The programs are not signed, so your system may warn you before it runs them. Each archive has a `.sha256` file beside it to
check the download with.

Use this only on games you own, and don't share what you extract. No game files are included here.

## What comes out

![Before: the folder of a built game with its .assets and level files. Then the tool runs and prints what it finds. After: the folders of the recovered Unity project, and its scene "Main" rendered by Unity.](docs/images/before-after.gif)

*Real output for a small game made for testing. The camera was moved for the last picture.*

When it is done, the window counts what came back. The same numbers, and everything that did not come back, are in
`recovery-report.json`.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/app-done-dark.png">
  <img src="docs/images/app-done-light.png" alt="The window after a run: the test game is recovered, with the numbers of scenes, prefabs, asset files, shader programs and assemblies, and the log below.">
</picture>

## What it recovers

The [detailed list](docs/recovery.md) says how each part is done.

| | What you get | Limits |
|---|---|---|
| **Scenes and prefabs** | Scenes, prefabs, prefabs inside prefabs, variants | Which prefab a variant was made from is judged, not read. Added and removed objects and components are kept from Unity 2022.2 on |
| **Meshes and textures** | The shipped bytes, not compressed a second time. Objects merged by static batching get a mesh again | Where the game no longer ships the original mesh, it is cut out of the merged one |
| **Sprite atlases** | Settings, list of packed sprites, a source texture for each, their normal maps and masks | Sprites packed turned by 90 degrees or scaled down are reported instead. Alpha kept in a second texture is only tried on invented data |
| **Shaders** | HLSL inside ShaderLab files, from Direct3D 11, Direct3D 12 with shader model 6 (DXIL), Vulkan, Metal, OpenGL or OpenGL ES | No tessellation from Metal. Direct3D needs `d3dasm`, shader model 6 `dxil-spirv`; the downloads bring both. See [Not there yet](#not-there-yet) |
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

## What it reads

| | Works | Not yet |
|---|---|---|
| **Game folders** | Windows and Linux, also builds packed into one `data.unity3d`. From macOS only the small test game (Mono) was tried | Android, web and console builds |
| **Unity versions** | 2022.3, which most of the work was done with. 2019.4 with two games, 2020.3 with one. 2023.2 with one game, not opened in Unity yet | 6000.3: recovered without its code. 6000.6: only some scenes came back. Other versions are untried |
| **Code** | Mono. Il2Cpp for 64-bit x86, with [limits](#not-there-yet): not every method comes back, and some can be wrong | Il2Cpp for ARM |
| **Shaders** | Direct3D 11, Direct3D 12, Vulkan, Metal, OpenGL, OpenGL ES | Some features of shader model 6, listed [below](#not-there-yet). DXIL was tested with shaders made for it, not yet with a game that ships it |
| **Render pipelines** | Built-in, Universal | The High Definition pipeline is untried |

## What has been tested

| Game | Unity | What was done | Result |
|---|---|---|---|
| **Large released game** (Mono, 166 scenes) | 2022.3 | Recovered, built again in Unity, every object compared with the shipped game | **98.5 %** of 2,387,157 scene objects and 98.8 % of 309,523 bundled objects identical |
| **Small released game** (Il2Cpp) | 2020.3 | Recovered, opened and built in Unity 2022.3 | **98.7 %** of the 6,534 methods the project needs come back, all 29 shaders |
| **Small released game** (Mono) | 2019.4 | Recovered, opened and built in Unity 2022.3, compared | No errors or missing scripts. All shaders come back as code |
| **Two larger released games** (Il2Cpp) | 2022.3 | Recovered, built again in Unity and started | **Not playable yet.** 98.3 % of the 40,408 and 98.2 % of the 21,026 methods the project needs. They build without errors and start; one stays on its loading screen, the other cannot load its save data. The first is obfuscated |
| **Small released game** (Mono) | 2019.4 | Recovered, not opened in Unity yet | Complete, all 34 shaders as code, no reference that leads nowhere |
| **Released game** (Il2Cpp) | 6000.3 | Recovered without its code | Scenes and assets come back, script values do not |
| **Test game** made for this | 2022.3 | Recovered, built again, compared | Used for every change |

**No person has played these builds yet.** Two of the small games were played by a script, next to the original and for a
short time. The large game has not been built again since the last fixes. In detail:

- **A small game made for testing** (Unity 2022.3) was recovered from nothing, opened and built in Unity, and the result
  compared with the original. Its macOS build (Mono, Metal shaders, two native plugins) too; nothing was run on a Mac.
- **One large released game** (Unity 2022.3, Mono, Built-in Render Pipeline, Windows x64, Addressables, 166 scenes) is
  recovered completely, without a reference that leads nowhere. Unity opened the project and built it with all 166 scenes.
  Every object of that build was compared with the shipped game: 98.8 % of the 309,523 objects in its bundles and 98.5 %
  of the 2,387,157 in its scenes are identical. The mistakes found that way are fixed since (empty sprite
  atlases, lost font fallbacks, shaders listed twice, names that got a number), each proven in a small test game. **The large
  game has not been built again with these fixes, and nobody has played the build yet.** Unity's import dropped one of its
  16,070 terrain trees, the one that stands exactly on the terrain's far edge. Such a tree is now written the smallest
  possible step inside, which kept them all in tests
- **A small released Il2Cpp game** (Unity 2020.3, Universal Render Pipeline, Windows x64, Addressables) comes back as a whole
  project in 75 seconds: scenes, prefabs, sounds, all 29 of its shaders and its own code as C# source. It was opened and
  built in Unity 2022.3, not in the 2020.3 it was made with. With the original releases of its three open-source libraries, a
  Linux build of it was played by a script beside the original for 43 seconds, and looked and played the same. Let Unity finish opening the
  project before you build: it brings the game's older render settings up to date a moment later, and a build started by a script
  before that shows menus but no 3D world. **Longer play,
  other menus, saving and multiplayer were not tried.**
- **A small released Mono game** (Unity 2019.4, Built-in Render Pipeline, Linux x64) was recovered, opened and built in Unity
  2022.3 without errors or missing scripts, and compared object by object with the shipped game. Most differences come from the
  newer Unity version; the mistakes found that way are fixed since. All 47 of its
  shaders and 12 compute shaders come back as code and compile without an error. **The same script then played the original
  and the rebuilt game side by side**, both on Linux with Vulkan: menu, making a world, walking, chopping, mining, crafting,
  building, eating and a fight. The world was the same, object for object, and up to the fight everything the script recorded
  went the same way, hit by hit, with positions a few centimetres apart; pictures without moving parts in them look the same.
  In the fight the two drift apart. One thing had to be set aside for that: Unity 2022.3 ignores a script that moves an
  interpolated physics object in the frame it is made in, so what the game drops lands in the wrong place, and the report now
  warns of it. On OpenGL its picture is wrong. Multiplayer, saving and longer play were not tried

**Shaders on Direct3D itself:** test shaders made for this, recovered from Direct3D 11 code and put into a build beside their
originals, were drawn on a Windows machine with Microsoft's software renderer. On Direct3D 11 all 236 pictures are the same bit
for bit, on Direct3D 12 231 are. In four of the other five the original reads values that nobody set and changes from run to
run, and in one the last digits of `min16float` differ. No graphics card and no DXIL was part of that.

The three-way update was tried on a small game made for it, in two versions and with edits of every kind in between; the
result was opened and built in Unity and compared with the real newer version. Editing in place was used to bring the
one large game from one release to the next.

Two more were recovered but not opened in Unity: a Universal Render Pipeline game made with Unity 2023.2 (complete) and
a build made with Unity 6000.6 (some scenes and all shaders). Values in four of their scenes were compared with the
shipped ones. Every Direct3D 11 shader of both could be decompiled, and a random sample of 640 programs gave the same
results as the shipped ones. Expect other games and versions to need changes.

Works with a game folder from Windows, Linux or macOS (from macOS only a small test game was tried), and with builds packed into one `data.unity3d`.
Android and web packages are not supported.

## Not there yet

Work in progress. This list is meant to be complete; the [issues](https://github.com/maged15/unity-extractor/issues) follow each point.

- **Il2Cpp** code does not come back completely. The C# was turned into machine code; it is read back from there and from
  `global-metadata.dat`, for 64-bit x86 built by Clang or by Microsoft's compiler.
  - *How much comes back:* 98 % of the methods of the main assembly in a game converted for this test (Clang, Unity 2022.3). In
    the small released game (Microsoft, Unity 2020.3), 6,450 of the 6,534 methods the project needs; the 84 others are all in
    third-party libraries. Another 11,633 belong to Unity packages, which the project gets from Unity itself; of those 98.0 %
    would come back. In two larger released games (Clang and Microsoft, Unity 2022.3) 39,725 of 40,408 and 20,649 of 21,026
    needed methods do. Both projects build without errors in Unity, but **neither game can be played yet**, because some of the
    game's own methods are among the lost: one of them makes the first save of the one game, another reads the save data of the other. Other games can do worse. A method that does not come back throws an exception that says why.
  - ***Wrong results:*** **a recovered method can run without an error and still give a wrong result**
    ([issue 26](https://github.com/maged15/unity-extractor/issues/26)). Such methods are searched for with random C# methods, made
    to be difficult, that are compiled with Il2Cpp, recovered and run next to the originals. New sets still show a fault now
    and then. All that were found are fixed, but expect that some are left. In six sets run with version 0.2.0, 14,800 methods, 7,584 came
    back and 97 of those behaved differently for some inputs. In 87 a whole number is divided by zero: Il2Cpp leaves C#'s check for that
    out of a build unless the project asks for it, so it cannot come back. The other 10 were looked at one by one and come from the
    build or from the test, such as a negative `float` turned into a `uint`, which C# leaves open. Il2Cpp
    also builds `checked` conversions to an unsigned or smaller type with the upper limit alone: `checked((uint)-1)` raises nothing in
    the game, and neither does what comes back. Version 0.1.0 got 828 of 2,414
    wrong, so don't use it for an Il2Cpp game any more. A [test of small cases](CONTRIBUTING.md#il2cpp-behaviour-test) finds none. In the
    converted game, some 9,800 recovered methods were run side by side with the originals and none gave a wrong value. **All of
    this was done with Linux builds.** What is read in another way in Windows builds could not be compared with originals
  - *What looks different:* a `finally` block, also the hidden one of `using`, `foreach` and `lock`, comes back as `finally` where
    the tool can show that it does the same, and elsewhere as a `catch` that runs the same code and throws the error on. Generic methods that nothing in the game used are not in a build at all; the
    report names them.
- **Which prefab a variant was made from** is not in a build. It is judged from names and shared objects, so the recovered
  project builds the same objects, but can be arranged differently from the developers' own. Copies whose components or
  children are in another order stay plain objects, and a prefab that the game ships only inside others comes back only
  with `--new-prefabs`, when it repeats often enough. Variants were proven object by object in a small test game; in the
  large game 122 of them were found, but that project has not been built in Unity again since
- **`PropertyName` fields** of scripts: a build keeps only a number made from the name. The name comes back when it is found
  among the build's texts; otherwise a made-up name with the same number is written, so the rebuilt game finds the same
  things, and the report lists it
- **The splash screen's background** comes back as the picture the build keeps, and a rebuild shows the same. Its original
  name and import settings are lost, and a blur is part of the picture
- **Shaders** that do not come back; the report names each:
  - from Direct3D 12 with shader model 6 (`use_dxc`, DXIL): ray tracing and ray queries, mesh shaders, arrays of textures or
    buffers and the descriptor heap, register spaces, 16 and 64 bit values in buffers, prefix operations over chosen lanes,
    sampler feedback, and gradients in a compute program. Programs compiled to DXBC, Unity's default, are read like Direct3D 11
  - from Metal: tessellation, and compute shaders that write a typed buffer with several values in each element
    (`RWBuffer<float4>`), because Unity's Metal code keeps only the last value, or that use one buffer for both signed and
    unsigned minima or maxima
  - from Vulkan and OpenGL: programs with clip distances (`SV_ClipDistance`), and shadow lookups with a bias, gradients or a
    chosen mip level
  - from Vulkan code of the newer compiler (`#pragma use_dxc vulkan`): programs that read whole matrices
- **Compute shaders of Unity 2020.3 that use `firstbithigh`:** that version compiles it for Vulkan and OpenGL to another number,
  and does it again with recovered code. They give the game's numbers in Unity 2022.3, not in 2020.3
- **Shaders that can draw differently.** On the graphics API they come from, recovered shaders drew the same as their originals
  in nearly every test. On another one there are limits:
  - ***Wrong without a note:*** compiled code does not say that `#if UNITY_UV_STARTS_AT_TOP` was in the source, so an effect
    that uses it **can be upside down on the other kind of graphics API**; an effect that reads the screen behind it
    (`GrabPass`) can be too, but is named in most cases. OpenGL code does not say which sampler states a shader named for
    itself; only some of these shaders can be told and are named
  - *Precision:* reduced precision (`min16float`) is kept from Direct3D 11. From Vulkan some of it is lost, which the shader and
    the report say. OpenGL code does not hold it at all
  - *Depth direction:* compiled code has the depth direction of its graphics API built in. For a game that ships only OpenGL
    code, Unity's own shadow bias, point light shadows, fog and depth texture comparisons are put right for the others, and a
    shader with another depth use stops there with an error that says so. Shaders from Direct3D 11, Vulkan or Metal are not
    rewritten for OpenGL; the report names those that can look different there
  - *Universal Render Pipeline:* its own shaders come from the installed package. A game's own shaders written for version 10 or
    older of it can lose their shadows in newer versions, which pass them on differently
  - *How it was tested:* recovered shaders were drawn beside their originals on Vulkan and OpenGL, with small test shaders on
    one NVIDIA card. Those from Direct3D 11 were also drawn on Direct3D 11 and 12, but only
    with Microsoft's software renderer ([results](#what-has-been-tested)). No DXIL shader was drawn on Direct3D 12, and
    nothing was run on Metal or OpenGL ES: what comes from Metal code was compared on Vulkan and OpenGL

## How it works

1. **Read.** The game's files are read with the layout of its own Unity version. Script fields are laid out from its assemblies;
   for an Il2Cpp game those are first rebuilt from its metadata and machine code.
2. **Plan.** Every object gets its place: scene, prefab, asset, package, project setting. Copies of one asset are joined, and
   objects in scenes are matched with the prefabs they came from.
3. **Write.** Scenes, prefabs and assets are written as the files Unity itself would save. Shader programs are decompiled
   into HLSL and put back into ShaderLab files.
4. **Check the code.** C# is compiled again, and each script has to store the same fields as the shipped one. An assembly
   that fails stays a DLL.
5. **Report.** References that lead nowhere and everything that was left out are listed.

## Updating and exporting

There is a second mode, for a project you already have:

    python unity_extractor.py update "<old game>" "<new game>" "<project>" "<work folder>"

It brings a recovered project up to a newer build of the game and keeps what you changed in it. Everything is staged and
checked first; the project is touched only when you add `--apply <backup folder>`. Every file it replaces or takes out is kept
there, and if something goes wrong on the way, the project is put back as it was. If a link would lead nowhere, nothing is
installed and the command ends with exit code 3.

- **A project made by this tool** gets a three-way merge: both builds are recovered, and the difference between them is
  brought into your project. Files only one side changed are taken from that side. Scenes, prefabs and assets both sides
  changed are merged object by object and value by value, code and texts line by line. Where both changed the same thing
  yours stays; `update-report.json` lists it and the shipped version is put into `conflicts`.
- **A project made by another tool** is edited in place: only the values the developers changed, plus new scenes and
  assets. Code, packages and project settings are left to you there.

A third mode exports chosen assets with everything they need:

    python unity_extractor.py package "<project>" tank.unitypackage "Assets/Prefab/T72.prefab"

Scripts bring the scripts and libraries they need along, found by name, so a few more than needed can be among them.

## Run from source

Python 3.11 or newer:

    git clone https://github.com/maged15/unity-extractor
    cd unity-extractor
    python3 -m venv .venv
    . .venv/bin/activate
    pip install -r requirements.txt
    python unity_extractor.py

On Windows, use `py` in place of `python3`, and `.venv\Scripts\activate` in place of the line that starts with a dot. The last
command opens the window, which needs Python's `tkinter`; on Ubuntu and Debian that is the package `python3-tk`.

### Setup

| Also needed | For |
|---|---|
| The [.NET SDK](https://dotnet.microsoft.com/download), or any Unity editor from 2021.2 on | Recovering code as source: every file is compiled again as a check |
| [ILSpy's command line tool](https://www.nuget.org/packages/ilspycmd) (`ilspycmd`) | Recovering code as source |
| `ffmpeg` with libvorbis | Vorbis sounds |
| `d3dasm`, [built with the changes in this repository](docs/d3dasm.md) | Direct3D 11 shaders |
| `dxil-spirv`, [built as a library](docs/dxil.md) | Direct3D 12 shaders with shader model 6, which few games have |

Without one of them the rest still works. The window shows which are there, and the report says what is missing.

## Command line

| Command | What it does |
|---|---|
| `recover "<game folder>" "<new project folder>"` | A complete project from nothing but the game |
| `update "<old game>" "<new game>" "<project>" "<work folder>"` | Brings a project up to a newer build of its game |
| `package "<project>" out.unitypackage "Assets/Prefab/Tank.prefab"` | Exports assets with everything they need |

Each goes after `python unity_extractor.py`, or after `unity-extractor.bat` or `./unity-extractor.sh` in a download. Without
a command the window opens. Some options of `recover`; `--help` lists all of them:

| Option | |
|---|---|
| `--scripts auto`, `all` or `libraries` | The game's own code as source (the default), source for everything, or DLLs only |
| `--scenes 0,3,7-9` | Only these scenes |
| `--no-shaders`, `--no-assets` | Leave out what takes longest |
| `--new-prefabs` | Also make prefabs for objects that repeat but have none in the game |
| `--originals Library.unitypackage,Other.zip` | Use the [original releases](docs/originals.md) of open-source libraries where they match |
| `--paths overrides.json` | Decide [where assets go](docs/recovery.md#choose-where-assets-go). Paths the game itself records are used automatically |
| `--jobs 2` | How many parts of the work are done at once (4 if not given). On Windows and macOS each opens the game itself, so only as many are started as fit into the free memory |

`python -m unittest discover -s tests` checks an installation without needing a game.

## Help and contribute

- A game does not come back? [Open an issue](https://github.com/maged15/unity-extractor/issues/new/choose).
  [CONTRIBUTING.md](CONTRIBUTING.md) says how to report it without sending its files, and how to work on the code.
- Questions, results and ideas go into the [Discussions](https://github.com/maged15/unity-extractor/discussions).
- [ROADMAP.md](ROADMAP.md) says what comes next, [CHANGELOG.md](CHANGELOG.md) what has changed.

If it helped you, please give the repository a star.

## Thanks

[UnityPy](https://github.com/K0lb3/UnityPy) reads Unity's files. [ILSpy](https://github.com/icsharpcode/ILSpy) writes C# from
assemblies. [d3dasm](https://github.com/coconutbird/d3dasm) and [cfglib](https://github.com/napbat/cfglib) turn Direct3D
programs into HLSL. [dxil-spirv](https://github.com/HansKristian-Work/dxil-spirv) reads those of shader model 6.
How [Rewind](https://github.com/ratman-bit/Rewind-IL2CPP-Decompiler) goes about Il2Cpp gave ideas for that part.

## Licence

[MIT](LICENSE). The patches in `d3dasm` are for two MIT projects, whose licences are beside them. The licence covers this
tool, not what you recover with it: a game's code and assets still belong to the people who made it.
