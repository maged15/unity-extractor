# unity-extractor 0.3.0

**Il2Cpp is no longer called experimental.** A small released Il2Cpp game, recovered and built again in Unity, plays like the
original. That is one game and a short time: two larger ones start and load, but do not reach the point where you can play yet.

## What is better

- **More Unity packages are recognized.** 47 more packages are in the table (input system, 2D animation and sprite shape, Cinemachine, visual scripting, netcode, XR, purchasing 5, authentication 3, remote config and others), so a project gets Unity's own package in place of a recovered copy. A package that the game has in a newer version than the table is noticed by its interfaces, and the newest version for that Unity version is taken.
- **Better code checks.** Recovered source is compiled against the full class library of an installed Unity editor where there is one.
- **Il2Cpp recovers more code.** Most async methods (also with nested `try` and `catch`), `[ThreadStatic]` fields, overlapping struct copies, copies of methods the compiler built differently (when both decode to the same code), and constructors that set a field twice come back. Private members of one library built into another are made `internal` with `InternalsVisibleTo` so both compile. On Windows builds, reused stack slots (`this`, caught exceptions, `finally` values) and nullable values copied in odd-sized pieces are handled. `checked` arithmetic, `await` on a plain `Task`, and static properties with a hidden setter come back. Generic code in Linux builds with exactly eight assemblies is now found. Internal errors were fixed, and methods with thousands of blocks are faster.
- **Il2Cpp loading and run-time fixes.** Methods of .NET's own interfaces that a build left out because nothing called them are written again as methods that throw a clear error, so .NET loads the class. A pointer or number and an object can no longer stand in for each other in recovered code (which crashed Unity's Mono at run time); known null values are written right, and the rest is refused with an error that says so.
- **Games with Burst code build again on Linux and macOS.** The machine code library that Unity makes at build time was copied into the project as a plugin, and the next build failed over it.
- **Small text, curve, file name and update fixes.** Stepped animation curves evaluated right on a keyframe return that key's value. Quoted keys with colons, escaped quotes or braces in flow maps, nested flow lists, escaped backslashes in quoted strings, blank lines in single-quoted folded strings, and trailing spaces or dots in file names are handled right. Duplicate new scenes are not added twice to build settings. Custom modifiers on `IntPtr`/`UIntPtr` array elements are recognized. Managed DLLs with `BSJB` bytes before their metadata are read, unknown base classes keep their late `base._002Ector()` call, constructors that change a parameter before calling another one are left as written, and in-place `--apply` with broken links exits with code 3.

## Wrong-result faults in 0.2.0: update

If you used 0.2.0 for an Il2Cpp game, **update to 0.3.0** and recover it again. 0.2.0 has four faults that can produce wrong results without an error:

1. An array range check was left out when the same array was used again later, even at another place, so an `IndexOutOfRangeException` could get lost.
2. An error behind a comparison like `x == 24 ? null : y` could leave the `try` block it belongs to, so its `catch` did not get it, when the same number was handed to a method right after.
3. Generic methods used with classes and with structs could lose the copy that `T old = item;` makes of a struct, so a later change showed in both.
4. In a loop around `try` and `finally`, a variable that the `finally` block works out anew for the next round could be worked out twice.

## What still does not work

- **Il2Cpp has limits.** ARM builds and Unity 6 code are not supported. Some methods still do not come back and throw an error that says why. Recovered methods can still give wrong results without an error. Everything checked against originals was done with Linux builds; Windows-specific Il2Cpp paths could not be compared with originals.
- **Platforms, Unity versions and pipelines.** Android, web and console builds are not supported. macOS game folders and the High Definition Render Pipeline are untried. Unity 6000.6 only recovers some scenes, and 6000.3 is recovered without its code.
- **Shaders.** Compute shaders and tessellation from Metal do not come back. Some Direct3D 12 shader model 6 (DXIL) features do not come back (ray tracing, ray queries, mesh shaders, arrays of textures or buffers and the descriptor heap, register spaces, 16 and 64 bit values in buffers, prefix operations over chosen lanes, sampler feedback, gradients in compute programs). Shaders used on another graphics API than the one they came from can draw differently or upside down (such as `UNITY_UV_STARTS_AT_TOP`, `GrabPass`, OpenGL sampler states, depth direction and reduced precision).
