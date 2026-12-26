# What it recovers, in detail

This page says how each part is done, not how far each part is proven. Read it together with
[what has been tested](../README.md#what-has-been-tested) and [not there yet](../README.md#not-there-yet). For example:
tessellation programs do not come back from Metal, and which prefab a variant was
made from is judged, not read.

| | |
|---|---|
| **Shaders** | Every shipped program becomes readable HLSL inside a ShaderLab file, with Unity's own names put back, from Direct3D 11, Direct3D 12, Vulkan, Metal, OpenGL or OpenGL ES code. Compute shaders too. Geometry and tessellation programs come back from Direct3D, Vulkan and OpenGL, and reduced precision is kept (not completely from Vulkan, not at all from OpenGL). A game that ships only OpenGL code gets the depth direction of shadow bias, point light shadows, fog and depth texture comparisons put right for the other graphics APIs. A build step keeps exactly the shipped variants. Direct3D needs [d3dasm](d3dasm.md), programs of shader model 6 [dxil-spirv](dxil.md), the others nothing extra |
| **Static meshes** | Objects merged by static batching get their original mesh back when the game still ships it. Otherwise their part is cut out of the merged mesh and shared by every object that has the same geometry |
| **Sprite atlases** | A build keeps only the packed page. The atlas comes back with its settings and the list of what it packs, and every packed sprite gets its source texture cut out of the page, so Unity can pack it again. Secondary textures, such as normal maps and masks, come back the same way. Unity compresses an atlas with a compressed format again when it packs it, which changes its colours slightly; without compression every pixel stays the same. Sprites packed turned by 90 degrees or scaled down are reported instead |
| **Prefab instances and variants** | A build turns prefabs in scenes, prefabs inside prefabs and prefab variants into loose objects. They are matched with the game's prefabs again: instances, nested prefabs and variants (variants of variants too) come back, and only the values that differ are kept, as overrides. From Unity 2022.2 on, added and removed objects and components are kept too. `--new-prefabs` also makes a prefab for anything that repeats in the scenes or inside prefabs and has none |
| **Duplicate assets** | Assets and prefabs that a build put into several files become one again, but only when type, name, content and everything they point at agree. Shaders get the variants of all copies, and of a mesh the copy with the most vertex data is kept |
| **Packages** | Unity packages the game was built with are recognised from their classes and go into `Packages/manifest.json` instead of being decompiled |
| **Code** | The game's own assemblies become source. Common decompiler mistakes are repaired, every result is compiled, every shipped type must be there, and each script must serialize the same fields as the shipped one. An assembly that fails stays a DLL, with its source beside it for reading |
| **Asset paths** | `--paths overrides.json` decides where assets go. Paths that the game itself records (Resources, Addressables, scenes) are used automatically |
| **Animation** | Clips keep the exact shipped keys, humanoid muscle curves included. Controllers come back with layers, masks, sub state machines, blend trees and behaviours |
| **Sound** | Vorbis audio goes back into `.ogg` without being encoded again, and set up so that Unity builds it with the encoder quality the game shipped |
| **Audio mixers** | Groups, effects, snapshots and exposed parameters |
| **Addressables** | Groups and addresses, with the developers' own asset GUIDs, from `catalog.json`, `catalog.bin` or `catalog.bundle` |
| **Asset bundles** | The contents of the game's own bundles under `StreamingAssets` become assets too. The bundle files are copied as shipped and are still what the game loads |

Textures and meshes keep their shipped bytes; nothing is converted to PNG and compressed a second time.

The programs of `Tank.shader` are in `Tank_programs~` beside it. Unity skips folders whose name ends in `~`, so it does not
import thousands of programs one by one. Edit them with any text editor: a small editor script notices it and has the
shader compiled again. If you use Git, check that no ignore rule like `*~` leaves these folders out.

Names that a build keeps only as a hash (animator parameters, mixer parameters, animated paths) are looked for in the
game's code and hierarchies, and are used only when the hash matches.

## Choose where assets go

A build does not say in which folder an asset was, so most of them are sorted by type. `--paths overrides.json` puts them
where you want them:

```json
{
  "sharedassets0.assets/15": "Assets/Vehicles/Tank.prefab",
  "sharedassets0.assets/21": "Assets/Vehicles/Data/Tank.asset"
}
```

On the left is the game's file and the number the object has in it. You don't have to look for them: every recovery writes
the whole list to `.unity-extractor/asset-paths.json` in the new project, in this same form. Copy the lines you want to
change into a file of your own, write the new paths, and recover again into an empty folder. References follow. What the game
loads by its path under `Resources` has to keep that path.

Keep the ending of the file name. The same option works with `update`.
