# unity-extractor

Turns a built Unity game back into a Unity project you can open, edit and build. Free, and written in Python.

    python unity_extractor.py recover "<game folder>" "<new project folder>"

You get scenes, prefabs, materials, meshes, textures, animations, sounds, shaders, code, packages and project
settings. No existing project is needed. Anything that could not be recovered is listed in
`recovery-report.json` instead of being guessed.

There is a second mode for a project you already have:

    python unity_extractor.py update "<old game>" "<new game>" "<project>" "<work folder>"

It brings a recovered project up to a newer build of the game and edits only what the developers changed, so your own
repairs stay. Everything is staged and checked first; the project is touched only when you add `--apply <backup folder>`.

A third mode exports chosen assets with everything they need:

    python unity_extractor.py package "<project>" tank.unitypackage "Assets/Prefab/T72.prefab"

## What it recovers

| | |
|---|---|
| **Shaders** | Every shipped program becomes readable HLSL inside a ShaderLab file, with Unity's own names put back, from Direct3D 11, Vulkan, Metal, OpenGL or OpenGL ES code. Compute shaders too, except from Metal. A build step keeps exactly the shipped variants. Direct3D needs [d3dasm](#shader-decompiler), the others nothing extra |
| **Static meshes** | Objects merged by static batching get their original mesh back when the game still ships it. Otherwise their part is cut out of the merged mesh and shared by every object that has the same geometry |
| **Prefab instances** | A build turns every prefab in a scene into loose objects. They are matched with the game's prefabs again, and only the values that differ are kept, as overrides. `--new-prefabs` also makes a prefab for anything that repeats in the scenes and has none |
| **Duplicate assets** | Copies that several bundles contain become one file, but only when type, name, size and complete content agree |
| **Packages** | Unity packages the game was built with are recognised from their classes and go into `Packages/manifest.json` instead of being decompiled |
| **Code** | The game's own assemblies become source. Common decompiler mistakes are repaired, every result is compiled, every shipped type must be there, and each script must serialize the same fields as the shipped one. An assembly that fails stays a DLL, with its source beside it for reading |
| **Asset paths** | `--paths overrides.json` decides where assets go. Paths that the game itself records (Resources, Addressables, scenes) are used automatically |
| **Animation** | Clips keep the exact shipped keys, humanoid muscle curves included. Controllers come back with layers, masks, sub state machines, blend trees and behaviours |
| **Sound** | Vorbis audio goes back into `.ogg` without being encoded again |
| **Audio mixers** | Groups, effects, snapshots and exposed parameters |
| **Addressables** | Groups and addresses, with the developers' own asset GUIDs |

Textures and meshes keep their shipped bytes; nothing is converted to PNG and compressed a second time.

Names that a build keeps only as a hash (animator parameters, mixer parameters, animated paths) are looked for in the
game's code and hierarchies, and are used only when the hash matches.

## Status

Work in progress. It has been developed on **one game**: Unity 2022.3, Mono, Built-in Render Pipeline, Windows x64,
Addressables. Expect other games and Unity versions to need changes.

Not there yet:

- **Il2Cpp** games (experimental): assemblies are rebuilt from `global-metadata.dat` and the x64 machine code. On one
  game converted for testing, 87 % of the methods of its main assembly came back; the rest throw an exception that says
  why. Tested only on libraries built with Clang for Linux, not yet on a released game or a whole recovery
- **Nested prefabs**: a prefab that contained other prefabs comes back as one
- **Shaders**: geometry and tessellation programs come back from Direct3D 11 only; from the other graphics APIs such a
  shader keeps just its properties. A game that ships only OpenGL or OpenGL ES code has OpenGL's depth direction built
  into some programs (shadow casters, mobile fog), so those are right on OpenGL and can be off elsewhere

## Setup

Python 3.11 or newer, then:

    pip install -r requirements.txt

| Also needed | For |
|---|---|
| The Unity editor version the game was made with | Recovering code as source |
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

Then set `D3DASM` to `coconutbird/d3dasm/target/release/d3dasm`, or put it on your `PATH`. d3dasm is MIT licensed, see `d3dasm/LICENSE`.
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

Use this only on games you own, and don't share what you extract. No game files are included here.
