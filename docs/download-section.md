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
