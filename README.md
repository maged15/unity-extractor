# unity-extractor

Turns a built Unity game back into a Unity project you can open, edit and build. Free, and written in Python.

    python unity_extractor.py recover "<game folder>" "<new project folder>"

You get scenes, prefabs, materials, meshes, textures, animations, sounds, shaders, code, packages and project
settings. No existing project is needed. Anything that could not be recovered is listed in
`recovery-report.json` instead of being guessed.

There is a second mode for a project you already have:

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

## What it recovers

| | |
|---|---|
| **Shaders** | Every shipped program becomes readable HLSL inside a ShaderLab file, with Unity's own names put back, from Direct3D 11, Vulkan, Metal, OpenGL or OpenGL ES code. Compute shaders too, except from Metal. A build step keeps exactly the shipped variants. Direct3D needs [d3dasm](#shader-decompiler), the others nothing extra |
| **Static meshes** | Objects merged by static batching get their original mesh back when the game still ships it. Otherwise their part is cut out of the merged mesh and shared by every object that has the same geometry |
| **Sprite atlases** | A build keeps only the packed page. The atlas comes back with its settings and the list of what it packs, and every packed sprite gets its source texture cut out of the page, so Unity can pack it again. Sprites packed turned by 90 degrees, scaled down or with their alpha in a second texture are reported instead |
| **Prefab instances and variants** | A build turns prefabs in scenes, prefabs inside prefabs and prefab variants into loose objects. They are matched with the game's prefabs again: instances, nested prefabs and variants (variants of variants too) come back, and only the values that differ are kept, as overrides. From Unity 2022.2 on, added and removed objects and components are kept too. `--new-prefabs` also makes a prefab for anything that repeats in the scenes or inside prefabs and has none |
| **Duplicate assets** | Assets and prefabs that a build put into several files become one again, but only when type, name, content and everything they point at agree. Shaders get the variants of all copies, and of a mesh the copy with the most vertex data is kept |
| **Packages** | Unity packages the game was built with are recognised from their classes and go into `Packages/manifest.json` instead of being decompiled |
| **Code** | The game's own assemblies become source. Common decompiler mistakes are repaired, every result is compiled, every shipped type must be there, and each script must serialize the same fields as the shipped one. An assembly that fails stays a DLL, with its source beside it for reading |
| **Asset paths** | `--paths overrides.json` decides where assets go. Paths that the game itself records (Resources, Addressables, scenes) are used automatically |
| **Animation** | Clips keep the exact shipped keys, humanoid muscle curves included. Controllers come back with layers, masks, sub state machines, blend trees and behaviours |
| **Sound** | Vorbis audio goes back into `.ogg` without being encoded again, and set up so that Unity builds it with the encoder quality the game shipped |
| **Audio mixers** | Groups, effects, snapshots and exposed parameters |
| **Addressables** | Groups and addresses, with the developers' own asset GUIDs |

Textures and meshes keep their shipped bytes; nothing is converted to PNG and compressed a second time.

The programs of `Tank.shader` are in `Tank_programs~` beside it. Unity skips folders whose name ends in `~`, so it does not
import thousands of programs one by one. Edit them with any text editor: a small editor script notices it and has the
shader compiled again. If you use Git, check that no ignore rule like `*~` leaves these folders out.

Names that a build keeps only as a hash (animator parameters, mixer parameters, animated paths) are looked for in the
game's code and hierarchies, and are used only when the hash matches.

## Status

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

The three-way update was tried on a small game made for it, in two versions and with edits of every kind in between; the
result was opened and built in Unity and compared with the real newer version. Editing in place was used to bring the
one large game from one release to the next.

Two more were recovered but not opened in Unity: a Universal Render Pipeline game made with Unity 2023.2 (complete) and
a build made with Unity 6000.6 (some scenes and all shaders). Values in four of their scenes were compared with the
shipped ones. Every Direct3D 11 shader of both could be decompiled, and a random sample of 640 programs gave the same
results as the shipped ones. Expect other games and versions to need changes.

Works with a game folder from Windows, Linux or macOS (macOS untested), and with builds packed into one `data.unity3d`.
Android and web packages are not supported.

Not there yet:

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
- **Shaders**: reduced precision (`min16float`) becomes full precision. Direct3D 12 programs are not read. Geometry and tessellation programs come back from Direct3D 11 only; from the other graphics APIs such a
  shader keeps just its properties. A game that ships only OpenGL or OpenGL ES code has OpenGL's depth direction built
  into some programs (shadow casters, mobile fog), so those are right on OpenGL and can be off elsewhere

## Setup

Python 3.11 or newer, then:

    pip install -r requirements.txt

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

## Use

    python unity_extractor.py

opens a window: choose the game's folder, choose an empty folder for the project, press Start. It says which Unity
version the game was made with, checks which of the tools above are there (and can install the Python packages), shows
how far the work is, and lists at the end what could not be recovered. Updating a project and exporting assets as a
`.unitypackage` have their own pages. The window needs Python's `tkinter`; on Ubuntu and Debian that is the package
`python3-tk`.

The same from a command line, with a few more options:

    python unity_extractor.py recover "<game folder>" "<new project folder>"
    python unity_extractor.py update "<old game>" "<new game>" "<project>" "<work folder>"
    python unity_extractor.py package "<project>" out.unitypackage "Assets/Prefab/Tank.prefab"

Add `--help` to any of them for the options. On Windows files are written one at a time, which takes longer.

`python -m unittest discover tests` checks an installation without needing a game.

Use this only on games you own, and don't share what you extract. No game files are included here.

If you have the original release of an open-source library that a game uses, name it, and the project gets the real source
with its own GUIDs instead of the DLL:

    python unity_extractor.py recover "<game folder>" "<new project folder>" --originals Library.unitypackage,Other.zip

A release replaces a DLL only when it matches in everything that can be checked: types, fields, signatures and constants,
the strings its methods use, the library's fields they write, the calls they make, and members that a build could not have
removed. What an Il2Cpp build leaves undecided, mostly single numbers and virtual calls, is listed by name in the report: a
match is strong evidence, not proof. Of two versions that both nearly match, the closer one is used. This needs an installed
Unity editor, whichever version. In the small released game all 12 third-party assemblies matched their releases. Eight
releases that were a little older or newer were tried as well: each time, the assemblies that differ were refused.

## Licence

[MIT](LICENSE). The patches in `d3dasm` are for two MIT projects, whose licences are beside them. The licence covers this
tool, not what you recover with it: a game's code and assets still belong to the people who made it.
