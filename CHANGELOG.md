# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). What is proven and what is not is in the
[README](README.md#what-has-been-tested).

## 0.4.1 - 2026-12-31

### Fixed

- `--scenes` with a range written backwards, such as `1-0`, was read as no scenes: the run ended with exit code 0 and a project
  without its scenes. Such a range stops with a message now, in the command and in the window.
- Paths that a game records (the table of Resources, Addressables ids and `--originals` releases) kept names that Windows
  cannot write: `con`, `aux`, `nul`, `com1` and the like with any extension, and a dot or space at the end of a part. They get
  the same per-part scrub as names of objects now. `--paths` refuses such a path with the message it had for paths that cannot
  be written.
- Update in place: when a changed texture became a native asset, the read-back of the staged files compared only sizes,
  because `make_native` rewrites the staged references from type 3 to the 2 of a native asset. Only the files it changed are
  compared by size now; every other staged file is read back and compared byte for byte again.
- `--apply` took a backup folder inside the project. Old files and their `.meta` files went under `Assets/`, where Unity imports
  them and meets the GUIDs of the files they back up. A backup folder inside the project is refused now, in the three-way and in
  the in-place update.

### Changed

- Prefab outlining keeps its reference check per layout in `functools.lru_cache` instead of a default dict keyed by `id`.
- In the in-place update, the condition that decides what "the rest in place" clears writes its `and` in parentheses.

## 0.4.0 - 2026-12-27

### Added

- Compute shaders come back from Metal code too: structured, raw and typed buffers, counters, group memory, atomics,
  barriers, inline samplers and constant tables. The 21 test kernels were compiled for Metal, recovered, and compared with
  their originals on Vulkan and OpenGL. All but one give the same bytes; in that one Unity's own Metal code shifts a signed
  number as if it had no sign, and the recovered kernel does the same. Nothing was run on a Mac.
- Games built for macOS: native plugins (`.dylib`, `.bundle`) come back. They were left out without a word before. The small
  test game's macOS build was recovered, opened in Unity and built for macOS again, with the same plugins and only the usual
  differences.
- Addressables catalogs in the binary form of newer versions (`catalog.bin`), and catalogs packed into a bundle
  (`catalog.bundle`): the assets get their recorded paths, addresses, groups, labels and the developers' GUIDs, as from
  `catalog.json`. Tested with made-up catalogs in the three known versions of the form; none that Unity wrote was at hand.

### Changed

- A source checkout installs fixed versions of its Python packages, those of the download, so that a new release of one of them
  cannot break it.
- Sounds compressed as ADPCM are decoded about 40 times faster, to the same bytes.
- Il2Cpp: divisions by a constant come back as divisions in many more cases: `a / 7`, `a % 360`, `a / 2`, `a % 8`, `a % 7 == 0`
  and the like were right but written as the products and shifts that compilers make of them. Tables of floats and floats that
  meet from several ways are written as floats, no longer as whole numbers read through a pointer.
- Il2Cpp: methods that divide 8- and 16-bit numbers, or keep only the lower part of a 64-bit division, are recovered.

### Fixed

- **The downloads recovered no code of Il2Cpp games**, in every version up to 0.3.1: the library that reads machine code
  (Capstone) was left out of them. Such projects came back without scripts and without the values of their components, and
  the report said "the Capstone library was not found". It is in the downloads now. Who ran the tool from source had it.
- Shaders from Direct3D 11, the code of nearly every Windows game: **code could be lost.** Where a `switch` or an `if` held a loop
  that ends in two places (its condition and a `break`), what follows it was written into the `break` alone, so every other way
  through the program skipped it, without an error. In other places the same fault refused the shader ("control flow did not
  structure"). The fix is in the shader decompiler: who runs from source has to build d3dasm again (`docs/d3dasm.md`). Found with
  537 made-up compute programs: 6 came back wrong and 23 not at all before, none now.
- Shaders marked `[earlydepthstencil]` lost it, on every graphics API. Pixels behind something else then write to buffers as well.
- Shaders from Vulkan and OpenGL, found by running made-up programs and what came back of them side by side on a software GPU:
  - Vulkan: a `continue` in a loop that counts on at its end did not skip the rest of the turn.
  - Vulkan compiled by DXC (`#pragma use_dxc vulkan`): values handed from one block to the next were often wrong or read too
    late, and every second loop was refused. The program flow is now written the way it already was for Direct3D 12.
  - `sign(x)` came back as the bits of an integer (`1.4e-45` for `1`) where its register also holds integers.
  - Comparisons with the result of `findMSB` and `findLSB` went wrong for negative numbers.
  - Recovered code that does not compile: constant tables whose values share a register with integers, tables that are changed
    later, `mod` of vectors, bits of a reduced precision (`mediump`) result, bit fields of a literal, `discard` at the end of a
    `switch` case.
  - Programs with an empty array, or a loop of a single block, were refused or never finished.
  - OpenGL: `textureOffset` with a bias had its last two arguments the wrong way round, and a shadow lookup with a bias or
    gradients lost them without a word. The first is right now, the second is refused.
- Shaders from Metal: `ctz` and `clz` of signed numbers gave results that later comparisons read without their sign, and bit
  fields of a literal did not compile.
- Compute shaders: keywords that the game turns on together were declared in one `multi_compile` line, which can only turn on one
  of them. Those programs were never built. They are declared apart now, as for other shaders.
- Shaders from Direct3D 11: an array element was named although only a part of its index was scaled (`a + b * 4`) or the index
  changed again before it was used. Such reads go by register now.
- Compute shaders from Direct3D 11 code: a signed minimum or maximum in a buffer of single numbers counted without its sign when
  the recovered shader was run on OpenGL. Such buffers are now declared as plain numbers.
- Compute shaders from OpenGL code: a texture read with an inline comparison sampler got a name of its own and stayed empty.
- A recovery waited for ever when one of its processes was ended from outside: by Linux when the memory ran out, or by a crash in
  a library. What that process was doing is now done again, with fewer processes if the memory ran out. A scene, asset or
  Il2Cpp assembly that ends its process a second time is left out and named in the report.
- Updating a project of another tool failed whenever the new build had a new scene. Its step had fallen behind the code it
  shares with a recovery from scratch. Objects of a new scene that cannot be read are now named in its log.
- `--paths` with such a project took only an older form of the file, not the one in the documentation, and stopped with an error.
  Both forms work everywhere now, and a mistake in the file is named before anything is done.
- Paths that a game's data records could lead out of the new project, and on Windows an archive's could too: a prepared "game"
  could write anywhere. They stay inside now. Two scenes from outside `Assets` with one name no longer overwrite each other.
- After a run that was stopped, or refused for a wrong scene number, the same folder was called "not empty".
- Windows: the unpacked copy of a game that ships in one archive stayed in the project's `.unity-extractor` folder, because its
  files were still open when it was to be deleted.
- Assets named like a Windows device (`aux`, `con`, `nul`) get an underscore; Windows cannot write such files.
- Windows: updating a project of another tool looked for its files under paths written with `\`, which it does not have; folders
  and streaming files got other GUIDs than on Linux and macOS; run from source, a shader with a name outside the Windows code
  page came back as a property list only.
- One bundle that lies in no folder no longer costs the whole Addressables catalog.
- Updating a project of another tool: new prefabs and textures of a bundle could be written under the name of the original
  file (`.fbx`, `.png`), which Unity cannot import. New assets that code loads by their Resources path did not go into a
  `Resources` folder. New assets now also get the folders, capitals and GUIDs that the game's catalog records.
- Updating a project of another tool whose static objects have meshes of their own again: the mesh of one object was
  overwritten with the whole merged mesh of the new build, others drew the wrong part of theirs, and new objects got the
  mesh of another one. Now an object keeps its mesh unless the developers changed it, and new and changed ones get theirs
  cut out of the merged mesh, in new scenes too.
- A merged mesh that is stored in the scene itself no longer stays there once every object has its own mesh.
- An export to a `.unitypackage` that fails leaves no half-written file that looks finished.
- Il2Cpp: some methods came back with other results than the game's. A division by a constant was made of products that only look
  like one, or lost upper bits; half of a register that was already overwritten got its old value back where two ways meet; 8- and
  16-bit shifts by more than the width kept bits. Methods with more than 32 values at once on the stack could not run at all.
- Il2Cpp: a table looked up with a byte was read as 256 entries, past its end, whatever the code before it had checked.
- Own copies of packages (`--originals`): a folder with a `.git` in it was read with its whole history; one `package.json` or
  assembly definition that cannot be read stopped everything; two versions whose folders have one name counted as one. A method
  with `int[,]` among its parameters was never found. A package with long chains of small methods could take for ever, or stop
  with an error. Newer editors' reference assemblies were not found, and symbols like `UNITY_6000_1_OR_NEWER` and `NETSTANDARD2_1`
  were not set, so that such packages were refused. A definition no longer names an assembly that is not in the project.
- The window recovered the whole game when "Only scenes" held something other than numbers, such as `0;3`. It now says so and does
  not start. It also warns before an export replaces a file whose name was typed without `.unitypackage`.

### Tested

- Every push is checked for names that do not exist and for imports and values that nobody uses, and what this found is gone.
- A download is not published unless it can read Il2Cpp machine code. The tests that need Capstone fail without it now; they
  were skipped before.
- The Il2Cpp recovery of plain calculations, against the processor: `tests/il2cpp_fuzz/run.py` writes random methods, compiles them
  with clang or gcc, recovers them and compares what both return. In the last runs none of about 25,000 recovered methods differed.
  519 of them are kept with their machine code and run as unit tests. Objects, strings and calls are not part of this.
- Whole recoveries and an update in place run as tests now, on small games that are made up on the spot.
- Compute shaders from Unity 2020.3, with builds made by that version: all 21 test kernels come back, from Vulkan and from OpenGL
  code, and return what the shipped programs returned. Unity 2020.3 itself compiles `firstbithigh` for Vulkan and OpenGL to another
  number than later versions do, and does so again with the recovered code: a kernel that uses it gives the game's numbers in
  Unity 2022.3, not in 2020.3.

## 0.3.1 - 2026-12-26

### Fixed

- Windows: a missing script layout could stop the entire recovery. Redirecting output to NUL closed the handle the
  native layout generator used to print its errors. The generator now keeps its output handle on Windows.
- A missing layout is looked up only once per generator until more code is loaded. A scene with many instances of
  the same missing class no longer repeats the native error for each one.
- Linux and macOS: trying to hide the generator's output when the process was almost out of file descriptors could
  use up its last one.

## 0.3.0 - 2026-12-25

### Changed

- Il2Cpp support is no longer called experimental. A small released Il2Cpp game, recovered and built again, plays like the
  original for as long as it was played. Its limits stay in the README: some methods do not come back, some can be wrong, and
  two larger games do not get past their start yet.

### Added

- Il2Cpp: most async methods, also with `try` and `catch` inside each other; fields that each thread has for itself
  (`[ThreadStatic]`); structs that the compiler copied in overlapping pieces; copies of a method that the compiler built in
  another way than the method itself, taken for it only when both decode to exactly the same code; constructors that set a
  field twice.
- Il2Cpp: private members of one library that the compiler built into another one. The recovered library makes those few
  `internal` and names the other as a friend (`InternalsVisibleTo`), so both compile.
- Il2Cpp, Windows builds: places on the stack that several variables share, one after the other: `this`, a caught exception,
  what a `finally` block holds back. Values with a flag (`DateTime?`) that are copied in pieces of odd sizes.
- Il2Cpp: calls on a value whose type is a type parameter (`T item; item.Step()`); interface calls whose search for the method
  the compiler built into the caller; `catch` blocks that share their end in Linux builds.
- Il2Cpp: `try` blocks that the compiler split into several parts; structs without fields; arrays pinned with `fixed`; handles
  (`SafeHandle`) passed to native functions; elements of arrays with several dimensions whose place is worked out in more
  than one way; loops that are entered at one place only by way of a check before them.
- Il2Cpp: `checked` arithmetic, `await` on a plain `Task`, static properties with a hidden setter.
- Il2Cpp: generic code of Linux builds with exactly eight assemblies was not found.
- Recovered source is compiled against the full class library of an installed Unity editor, where there is one.
- 47 more Unity packages are known (input system, 2D animation and sprite shape, Cinemachine, visual scripting, netcode, XR,
  purchasing 5, authentication 3, remote config and others), so a project gets Unity's own package in place of a recovered copy.
  A package that the game has in a newer version than the table is noticed by its interfaces, and the newest version for that
  Unity version is taken.
- Il2Cpp: methods of .NET's own interfaces that a build left out because nothing called them are written again as methods that
  throw a clear error; without them .NET refuses to load the class.

### Fixed

- Il2Cpp, **wrong result**: the check of an array's range was left out when the same array was used again later, even at
  another place, so an `IndexOutOfRangeException` could get lost. 0.2.0 has this fault.
- Il2Cpp, **wrong result**: an error behind a comparison like `x == 24 ? null : y` could leave the `try` block it belongs to,
  so its `catch` did not get it, when the same number was handed to a method right after. 0.2.0 has this fault.
- Il2Cpp, **wrong result**: generic methods used with classes and with structs could lose the copy that `T old = item;` makes of
  a struct, so a later change showed in both. The code for classes cannot show such a copy; now the code for a struct decides,
  and where that cannot be read the method is refused. 0.2.0 has this fault.
- Il2Cpp, **wrong result**: in a loop around `try` and `finally`, a variable that the `finally` block works out anew for the next
  round could be worked out twice. 0.2.0 has this fault.
- Il2Cpp: a place on the stack that first held an object and is then used for a number, by another variable, no longer costs the
  method.
- Games with Burst code: the machine code library that Unity makes at build time (`lib_burst_generated`) was copied into the
  project as a plugin for Linux and macOS games, and the project's next Linux build failed over it. For Windows games it was
  already left out.
- Il2Cpp: internal errors that cost a method, and methods with thousands of blocks took longer than they had to.
- Il2Cpp: a pointer or number and an object could stand in for each other in recovered code, which crashed Unity's Mono at run
  time. Known null values are written right now; the rest is refused with an error that says so.
- Small text, curve and file name faults: evaluating a stepped animation curve right on a keyframe returned the previous key's
  value; quoted keys with colons, escaped quotes or braces in flow maps, nested flow lists, escaped backslashes in quoted
  strings, blank lines in single-quoted folded strings, and trailing spaces or dots in file names were mishandled; duplicate new
  scenes could be added twice to build settings; and custom modifiers on array elements of `IntPtr`/`UIntPtr` fields were missed.
- Managed DLLs that contain the bytes `BSJB` before their metadata were read as empty, an unknown base class could have its late
  `base._002Ector()` call removed, a constructor that changed a parameter before calling another one could pass the old value
  on, and in-place `--apply` with broken links exited with code 1 instead of 3.

## 0.2.0 - 2026-12-25

### Added

- A new window: a light and a dark theme, a check of what a game needs before the start, the results as numbers, and the
  command that does the same.
- Drop a game's folder on `unity-extractor.bat`, or give it as the only argument, and the window opens with that game.
- A logo, and pages of their own for [building the shader decompiler](docs/d3dasm.md) and for
  [original releases of libraries](docs/originals.md).
- Script fields of the types `RectInt`, `SphericalHarmonicsL2`, `Hash128` and fixed size buffers are read, and
  `Matrix4x4` values get the names Unity reads.
- The report names the prefab copies that one unreadable object cost.
- `--version`. The report and the window say the version too.
- Every recovery lists where each asset went, in the form `--paths` takes, and the documentation says
  [how to choose other places](docs/recovery.md#choose-where-assets-go).
- The background pictures of the splash screen come back and are chosen in Player Settings.
- `PropertyName` fields of scripts get their name back where the build holds it, and otherwise a made-up one with the same
  number, which the report lists.
- Normal maps, masks and other secondary textures of sprites packed in an atlas.
- Sprites whose atlas keeps their alpha in a second texture (tried on invented data only).
- For contributors: a test that builds small C# cases with Il2Cpp, recovers them and runs both beside each other.
- Geometry and tessellation programs from Vulkan and OpenGL.
- Shaders and compute shaders of Direct3D 12 with shader model 6 (DXIL), among them wave and quad operations and 16 and 64 bit
  numbers. The library [dxil-spirv](https://github.com/HansKristian-Work/dxil-spirv) reads them; the downloads bring it.
- Reduced precision (`min16float`, `min16int` and the like) is kept in shaders from Direct3D 11.
- Shaders from Direct3D 11 with geometry instancing, hull programs that change their control points, a triangle corner or control
  point picked by a computed number, a `switch` inside a loop, and `SV_DepthGreaterEqual` and `SV_DepthLessEqual`. Of 113
  test shaders 29 did not come back before, now all do.
- Shaders of games made with Unity 2019.4, compute shaders included.
- Il2Cpp: arrays with more than one dimension, the exception functions of a C++ library that a Linux game has built in (they
  have no names there), and loops that the compiler gave two entrances. Together with helper functions that are now told apart
  by what they do and with the fixes below, 12,000 more of 55,400 methods come back in one released game, and 2,500 more of
  33,300 in another.
- Il2Cpp: `finally` blocks come back as `finally` where the tool can show that it does the same.
- A project with Addressables sets up its groups by itself when it is opened first.
- The Universal Render Pipeline's own shaders come from its package instead of the copies in the game, and its renderer
  settings are brought into the form of the installed version. Shadows were missing without that.
- Original releases of libraries bring along the native plugins that the game's own build has none of. `--skip-plugins` keeps
  any out, by file or bundle name, wherever they come from.
- The package mode takes the code along that a script needs: other scripts, their assembly definitions and libraries. Assemblies
  that come from Unity packages are named.
- The report and the shader file name shaders that other graphics APIs draw differently or upside down, or that lost reduced
  precision or sampler states. The report says when a program is Metal tessellation.
- Several processes on Windows and macOS too. With a small Il2Cpp game five of them took 74 seconds and one 192 (measured on
  Linux with the same kind of processes). Each opens the game itself, so only as many are started as fit into the free
  memory; `--jobs`, or "Parts at once" in the window, sets the most.

### Fixed

- Il2Cpp: most recovered methods that gave a wrong result without an error are now right or refused with the reason
  ([issue 26](https://github.com/maged15/unity-extractor/issues/26)): an exception lost on its way out of a `finally` or
  `catch` block, a struct taken for its first field, a property that gives only part of a number read as the whole number, and
  `ref` and `out` variables that lost what was written before an exception. Some library methods that came back before are
  refused for it.
- **Update mode:** a work folder used for another build before could bring that older build into the project. Every kept step
  now knows what it was made from, and is done again when the game, the project, the tool or an option is another.
- **Update mode:** files that something in your project still needs through other files were taken out.
- **Update mode:** when something fails while a project is changed, every file is put back. The editing in place also works on
  Windows and with a project that has no scenes in its build settings yet, where it stopped halfway.
- **Update mode:** code that both sides added at one place could be put in twice and not compile, an explicit `null` in a JSON
  file was dropped, and a comparison that found broken links was shown as ready.
- Vulkan shaders: a loop that is left from inside a `switch` went on, without a warning.
- One kernel that cannot be read no longer costs the whole compute shader: it is left empty and named in the report.
- OpenGL shaders that promise which way their depth goes (`layout(depth_less)`) got an output that Unity refuses.
- Il2Cpp: a number that a loop with a `finally` block counts kept its first value, a cast that fails could leave the `try`
  block it was made in, a `finally` block could miss code that belongs to it, a field of a struct could get lost where the
  machine code uses one place for two variables, and merging a string with a variable that was only ever null gave a method
  that does not run. An error on a missing object inside a `try` could skip its `finally`, a `ref` into a static struct could
  name the field of its neighbour, and of several methods that share one piece of machine code one with the wrong argument
  types could be called (`==` of `TimeSpan` in place of `==` of `Type`). A variable that is only handed on by reference
  could lose what was written to it before an exception, and a loop in a `finally` block could lose its counter and never end.
  A `finally` block that always throws could be left out with all it did, and a null reference was raised in its place.
- Il2Cpp in Windows builds: delegates that share their constructor's code, and `finally` blocks that pass an exception on the
  way newer Unity versions do it, no longer cost the whole method. Loops that are entered at more than one place are read
  whatever their form.
- Il2Cpp: writes to a part of a field, to fields that share their bytes and to the unused bytes between fields, structs that
  are copied in other pieces than their fields (`decimal`, `Guid`, `BigInteger`), and `async` methods whose awaiter is a
  single hidden field come back. So do large structs that are copied with one instruction, structs copied across the border of
  two variables, conversions of `ulong` and `uint` to `float` and `double`, and code that uses internals of another assembly
  that allows it.
- Il2Cpp: an array element that is read and never used leaves only its range check behind, and the error of that check went
  past the `finally` or `catch` around it. A `finally` in a loop that is nothing but a `try` block ran once instead of on every
  round. A small method that the compiler copied into another file could be taken for a function of the runtime, and its call
  left out.
- Il2Cpp: one read after a choice between two places (`a ? X.first : Y.second`), arithmetic with pointers in unsafe code,
  numbers that are put together from two halves, divisions of `long` and `ulong` by a constant, and arguments that the called
  method ignores come back.
- Il2Cpp: virtual calls of generic methods, tables of numbers and strings, `async` state machines that are started from
  shared code, and helpers of C++ libraries come back in many more methods.
- Il2Cpp: a clean-up loop without an end made the tool hang, `0.0` and `-0.0` counted as the same when copies of code were
  compared, and a helper could be taken for another one where two ways through a method meet.
- A few large methods took minutes to read, and now take seconds.
- Shaders from Direct3D 12: a matrix or array read at a computed place could give another value, and gaps that a constant
  buffer has on purpose were closed when Unity compiled the shader with DXC.
- A shader with the largest number a `float` can hold stopped the recovery of that shader.
- A shader with a version for another graphics API only got an empty stand-in for it, which Unity then drew with. Of the
  post-processing package that was colour grading and vignette.
- Linux builds use Vulkan before OpenGL where recovered shaders need its depth direction and the game does not say otherwise.
- The report warns of physics objects that newer Unity versions place differently when a script moves them in the frame they
  are made in.
- Shaders from Direct3D 11 where two values share a register, without an error before: a geometry or hull program lost one of two
  whole numbers, and tessellation passed the second value on as zero. Geometry programs that make lines or points were
  written as if they made triangles.
- Tessellation shaders from Direct3D 11 could crash the graphics driver when the editor runs on Vulkan.
- Shaders from Direct3D 11 could draw wrong colours when the editor runs on Vulkan, as it can on Linux.
- A shader that reads an array of constants with an offset (`_Array[i - 1]`) could read another constant without an error.
- Arrays handed from one stage to the next (`float2 uv[5] : TEXCOORD0`) did not compile for Vulkan and OpenGL.
- A game that ships only OpenGL or OpenGL ES code: shadow bias, point light shadows, fog and depth texture comparisons hold
  on the other graphics APIs too, and a shader with another depth use says so instead of drawing something wrong.
- A geometry program carried the outputs of other keyword combinations, which could pass Direct3D's limit, and one that reads
  `SV_PrimitiveID` did not compile.
- A pass macro among a game's keywords (`UNITY_PASS_SHADOWCASTER`) stopped other variants from compiling.
- `ZTest Disabled` was written in a form ShaderLab does not accept.
- Whole numbers that Vulkan, OpenGL and Direct3D code keeps in registers for fractions lost their value, which made loops,
  bit tricks and compute shaders wrong without an error.
- Textures of ordinary shaders from Vulkan code came back with reduced precision, which moved the edges of cut-out effects.
- Varyings from Direct3D 11 lost `noperspective`, `centroid` and `nointerpolation`.
- Stepped animation keys came back as smooth curves.
- Pictures cut out of a tightly packed atlas could take pixels of a neighbouring sprite.
- The exposed references of a `PlayableDirector` came back in a form that Unity read as empty.
- Unity's import can drop a terrain tree that stands at the far edge. It is now written one step inside, and trees of a kind
  the terrain does not list are reported.
- Blend trees without motions were left out of animator controllers.
- Names with emoji and other characters beyond the first Unicode plane came back empty, and names with combining marks
  kept their whole assembly from becoming source.
- Fields that Unity does not save, such as an array of a generic type given a `float[,]` or a class of the game's own in
  a `System` namespace, made their object unreadable.
- Games packed in one `data.unity3d`: objects that use a built-in script of the engine could not be read, and the engine's
  `unity_builtin_extra` could be written into the game's own folder.
- A game whose Il2Cpp metadata cannot be read ended with a traceback. It is now recovered without its code, and the report
  says why.
- Il2Cpp games: objects of the engine's own scripts, such as tiles and style sheets, could not be read.
- Assets of the engine's own scripts went into a folder named after a number instead of their class.
- A MonoBehaviour whose layout cannot be had was dropped from its GameObject. It keeps its name and place.
- The layout library no longer prints errors that name nothing; the report names what could not be read.
- Vorbis sounds whose header today's libvorbis no longer makes were turned into WAV. The header is now taken from the
  FMOD library that UnityPy brings, where it has it.
- A name in the game's code that is not valid text ended the run while the report was written.
- Il2Cpp: some methods were written in another, equal form when the number of processes was another. The same game now gives
  the same files every time, and the report lists its lines in a fixed order.
- Scripts that derive from a class with `[SerializeReference]` fields could not be read.
- The contents of the game's own asset bundles under `StreamingAssets` were left out without a word. A bundle that is cut
  short, damaged, or holds files with the names of the game's own is named in the report and does not stand in for them.

## 0.1.0 - 2026-12-23

The first release.

### Added

**Recovery and modes**

- A complete Unity project from a built game: scenes, prefabs, assets, code, packages and project settings.
- Updating a recovered project to a newer build: a three-way merge for projects made by this tool, editing in place for
  others. Changed texts, sounds, fonts, videos and shaders are part of it.
- Exporting chosen assets, with everything they need, as a `.unitypackage`.
- A window for all three, and an MIT licence.

**Scenes, prefabs and assets**

- Copies in scenes turned back into prefab instances, prefabs inside prefabs and prefab variants, with added and removed
  objects and components.
- Static batching undone.
- Copies of one asset that a build put into several files joined again.
- Sprite atlases with a source texture for every packed sprite.
- Addressables catalog, groups and the developers' GUIDs.
- Sounds, audio mixers, animator controllers and animation clips, including legacy clips and additive reference poses.

**Shaders and code**

- Shaders from Direct3D 11, Vulkan, Metal, OpenGL and OpenGL ES; compute shaders from Direct3D 11, Vulkan and OpenGL.
- `--originals`: a third-party library's original release is used where it proves to be the version in the game.
- Il2Cpp games (experimental): assemblies rebuilt from the metadata and the x64 machine code of libraries built by Clang
  or by Microsoft's compiler, with `try` and `finally` blocks, generic methods and extern methods.

**Unity versions and packaging**

- Unity 2020.3, 2023.2 and 6000.6 files, and builds packed into `data.unity3d`.
- Release archives for Windows and Linux that need no Python.
- Tests on invented data, run on every push on Linux and Windows.

### Changed

- Shader programs are kept in folders that Unity does not import, which makes the first import of a project much shorter.
- Recovering code as source no longer needs the editor the game was made with: the .NET SDK, or any Unity
  editor from 2021.2 on, does.
- Projects record the version of the tool, and an update says when it differs.

### Fixed

- Sounds keep the shipped quality when a project is built again.
- Assets keep their file names when a name is taken; fonts keep their fallbacks; terrain probe hashes are kept.
- Shaders that the build adds by itself are not listed; a subshader without passes is valid source.
- An object that cannot be read costs only its own copy, not the whole recovery.
- Text is read and written as UTF-8 on every system.
- A game with Vorbis sounds no longer stops the recovery when `ffmpeg` is missing.
- Work folders that hold other files are refused.
- Script layouts: fields that Unity does not save (arrays of several dimensions, `IntPtr`, `UIntPtr`), names outside
  ASCII and assemblies that are missing but not needed no longer spoil a layout; a failed layout says what it may lack.
- A hang of forked workers in the layout library.
- New prefabs are only made of copies that can be read whole, and a renderer that cannot be read keeps the merged mesh it
  may draw from.
- The comparison with the shipped game lays out each build by its own Unity version.
