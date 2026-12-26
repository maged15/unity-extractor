"""Find a player's data folder, and unpack the single data.unity3d archive that compressed builds keep everything in."""
import os, shutil, struct
from pathlib import Path

import project_files

ARCHIVE = 'data.unity3d'
LOOSE = ('globalgamemanagers', 'mainData')


class NoGame(SystemExit):
    pass


def in_use(out):
    """Whether a folder holds something, other than the unpacked game that a stopped run left in it."""
    own = out / '.unity-extractor'
    return out.exists() and (not out.is_dir() or any(p not in (own, own / 'unpacked') for d in (out, own) if d.is_dir() for p in d.iterdir()))


def is_data(p):
    return any((p / n).is_file() for n in (*LOOSE, ARCHIVE))


def data_dir(game):
    """The folder with globalgamemanagers: <Name>_Data on Windows and Linux, inside the .app on macOS, or `game` itself."""
    game = Path(game)
    if is_data(game):
        return game
    apps = [game] if game.suffix == '.app' else sorted(game.glob('*.app'))
    for p in [*sorted(game.glob('*_Data')), *(a / 'Contents/Resources/Data' for a in apps)]:
        if p.is_dir() and is_data(p):
            return p
    raise NoGame(f'no Unity game in {game}: expected a folder whose name ends in _Data, with globalgamemanagers or {ARCHIVE} in it')


def game_name(data):
    if data.name.endswith('_Data'):
        return data.name[:-5]
    return next((p.stem for p in data.parents if p.suffix == '.app'), data.parent.name)


class Reader:
    def __init__(self, f):
        self.f = f

    def get(self, code):
        return struct.unpack('>' + code, self.f.read(struct.calcsize('>' + code)))

    def text(self):
        out = bytearray()
        while (c := self.f.read(1)) not in (b'\0', b''):
            out += c
        return out.decode()


def plain(raw, size, kind):
    from UnityPy.helpers import CompressionHelper as ch         # here: the window looks at games before UnityPy is installed
    if kind == 0:
        return raw
    if kind == 1:
        return ch.decompress_lzma(raw)
    if kind in (2, 3):
        return ch.decompress_lz4(raw, size)
    raise ValueError(f'unknown compression {kind}')


def archive(path, to):
    """Write the files of a UnityFS archive into `to`, one block in memory at a time. Returns their names."""
    with open(path, 'rb') as f:
        r = Reader(f)
        if r.text() != 'UnityFS':
            raise ValueError(f'{path.name} is not a UnityFS archive')
        version, = r.get('I')
        r.text(), r.text()
        size, packed, full, flags = r.get('qIII')
        if version >= 7:
            f.seek((f.tell() + 15) // 16 * 16)
        start = f.tell()
        if flags & 0x80:                                              # the table of contents is at the end
            f.seek(size - packed)
        table = plain(f.read(packed), full, flags & 0x3f)
        at = 16
        count, = struct.unpack_from('>I', table, at)
        at += 4
        blocks = [struct.unpack_from('>IIH', table, at + 10 * i) for i in range(count)]
        at += 10 * count
        count, = struct.unpack_from('>I', table, at)
        at += 4
        nodes = []
        for _ in range(count):
            offset, length, _ = struct.unpack_from('>qqI', table, at)
            end = table.index(b'\0', at + 20)
            nodes.append((offset, length, table[at + 20:end].decode()))
            at = end + 1
        if not flags & 0x80:
            start += packed
        if flags & 0x200:                                             # blocks start on a 16 byte boundary
            start = (start + 15) // 16 * 16
        f.seek(start)
        files = {}
        for offset, length, name in nodes:
            if not name or project_files.leads_out(name):
                raise ValueError(f'unsafe name {name} in {path.name}')
            (to / name).parent.mkdir(parents=True, exist_ok=True)
            if (to / name).is_symlink():                              # writing through a link would change the game's file
                (to / name).unlink()
            files[name] = open(to / name, 'wb')
        try:
            done = 0
            for full, packed, how in blocks:
                data = memoryview(plain(f.read(packed), full, how & 0x3f))
                if len(data) != full:
                    raise ValueError(f'damaged block in {path.name}')
                for offset, length, name in nodes:
                    a, b = max(offset, done), min(offset + length, done + full)
                    if a < b:
                        files[name].write(data[a - done:b - done])
                done += full
        finally:
            for x in files.values():
                x.close()
    for offset, length, name in nodes:
        if (to / name).stat().st_size != length:
            raise ValueError(f'{name} in {path.name} is incomplete')
    return [n for _, _, n in nodes]


def link(p, to):
    """`to` as a stand-in for `p`: folders are real and only their files are links. A linked folder is not walked into,
    which hides what is in it, and writing the archive's files into it would write into the game."""
    if p.is_dir():
        to.mkdir(exist_ok=True)
        for q in p.iterdir():
            link(q, to / q.name)
        return
    try:
        os.symlink(p.resolve(), to)
    except OSError:
        shutil.copyfile(p, to)


def loose(game, work):
    """A player folder with loose files for `game`: itself, or a copy under `work` with its archive unpacked.
    Everything beside the archive is linked, not copied, where the system allows that."""
    data = data_dir(game)
    if any((data / n).is_file() for n in LOOSE):
        return Path(game)
    to = Path(work) / f'{game_name(data)}_Data'
    shutil.rmtree(to, True)
    to.mkdir(parents=True)
    for p in data.iterdir():
        if p.name != ARCHIVE:
            link(p, to / p.name)
    archive(data / ARCHIVE, to)
    return to.parent
