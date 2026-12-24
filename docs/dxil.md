# Direct3D 12 shaders with shader model 6

Unity compiles shaders for Direct3D 12 the same way as for Direct3D 11, unless a shader asks for the newer compiler with
`#pragma use_dxc` or needs something only that one has, such as wave operations. Those programs are stored as DXIL. Reading
them needs [dxil-spirv](https://github.com/HansKristian-Work/dxil-spirv) as a library. The downloads bring it.

To build it yourself you need CMake, Ninja and a C++ compiler:

    git clone https://github.com/HansKristian-Work/dxil-spirv
    cd dxil-spirv
    git checkout 5544e4080ad9d13863be6c2809b627a183d99c6e
    git submodule update --init third_party/spirv-headers subprojects/dxbc-spirv
    cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DDXIL_SPIRV_CLI=OFF
    ninja -C build

Then set `DXIL_SPIRV` to the library in `build` (`libdxil-spirv-c-shared.so`, or `dxil-spirv-c-shared.dll` on Windows). It is
MIT licensed. Without it, a shader of that kind is written with its properties only, and the report says so.

A recovered shader asks for what it uses with `#pragma use_dxc` and `#pragma require`. Unity compiles that for Direct3D only on
Windows.

## How it was tested

The programs of 112 test shaders and of compute shaders were compiled to DXIL, put into builds in place of Direct3D 11 code,
recovered, and drawn beside their originals on Vulkan and OpenGL. Compute shaders and a pixel shader with wave, quad and lane operations ran beside
theirs on Vulkan and gave the same results. What is missing: a game that ships DXIL, and a run on Direct3D 12 itself.
