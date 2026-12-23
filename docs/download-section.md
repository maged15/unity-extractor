## Download

The archives on the [releases page](https://github.com/maged15/unity-extractor/releases) need no Python. Each is for
64-bit x86 computers.

- **Windows:** unpack the `.zip` and double-click `unity-extractor.bat`.
- **Linux:** unpack the `.tar.gz` and run `./unity-extractor.sh`.

Python, the Python packages, ILSpy and the shader decompiler are inside. Two things are not:

- Recovering the game's code as source still needs a Unity editor or the [.NET SDK](https://dotnet.microsoft.com/download).
- Most Vorbis sounds need [ffmpeg](https://ffmpeg.org) with libvorbis on your `PATH`.

The programs are not signed, so your system may warn you before it runs them. Each archive has a `.sha256` file beside it
to check the download with. `START-HERE.txt` inside says the rest.
