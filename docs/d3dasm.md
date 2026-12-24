# Building the shader decompiler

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
