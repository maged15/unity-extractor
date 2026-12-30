"""Changes to a project that can be taken back, and what the kept steps of an update were made from."""
import hashlib, json, os, shutil
from pathlib import Path


def to_disk(files):
    """Waits until what was written is on the disk; not every system can be asked for all files at once."""
    if hasattr(os, 'sync'):
        os.sync()
    elif hasattr(os, 'fsync'):
        for p in files:
            with open(p, 'rb+') as f:
                os.fsync(f.fileno())


class Changes:
    """Replaces, adds and takes out files of a project. What was there goes to a backup folder first; as a context, everything is
    put back when something fails on the way."""
    def __init__(self, project, backup):
        self.project, self.backup = Path(project), Path(backup)
        here, there = self.project.resolve(), self.backup.resolve()
        if there == here or here in there.parents:                    # Unity imports what lies under Assets/ and Packages/, old .meta files and all
            raise SystemExit(f'{backup} lies inside the project; choose a folder outside it')
        self.saved, self.added, self.folders = {}, [], []               # {path in the project: whether its place was taken over by nothing}

    def keep(self, rel):
        rel = Path(rel)
        if rel in self.saved or rel in self.added or not (self.project / rel).exists():
            return
        (self.backup / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.project / rel, self.backup / rel)
        self.saved[rel] = True

    def write(self, rel, data):
        """`data`: bytes, or the file to copy. The old file stays whole until the new one is."""
        rel = Path(rel)
        self.keep(rel)
        to = self.project / rel
        if rel not in self.saved and rel not in self.added:
            self.added.append(rel)
        for p in reversed([p for p in to.parents if self.project in p.parents and not p.exists()]):
            p.mkdir()
            self.folders.append(p)
        part = Path(f'{to}.part')
        if isinstance(data, bytes):
            part.write_bytes(data)
        else:
            shutil.copyfile(data, part)
        os.replace(part, to)

    def take_out(self, rel):
        """Moved into the backup, not deleted."""
        rel = Path(rel)
        (self.backup / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.move(self.project / rel, self.backup / rel)
        self.saved[rel] = True

    def undo(self):
        for rel in self.added:
            (self.project / rel).unlink(missing_ok=True)
            Path(f'{self.project / rel}.part').unlink(missing_ok=True)
        for rel in self.saved:
            Path(f'{self.project / rel}.part').unlink(missing_ok=True)
            (self.project / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.backup / rel, self.project / rel)
        for p in reversed(self.folders):
            if p.is_dir() and not any(p.iterdir()):
                p.rmdir()

    def __enter__(self):
        return self

    def __exit__(self, kind, error, trace):
        if kind is not None:
            self.undo()
            print('Something went wrong, so every file of the project was put back as it was.', flush=True)
        return False


def not_yet(work):
    """A comparison begins: what the last one found cannot be installed any more."""
    (Path(work) / 'ready.json').unlink(missing_ok=True)


def ready_for(work, *folders):
    """The comparison of these folders can be installed; the window offers Apply for them."""
    (Path(work) / 'ready.json').write_text(json.dumps([str(Path(f).resolve()) for f in folders]), encoding='utf-8')


def is_ready(work, *folders):
    try:
        return json.loads((Path(work) / 'ready.json').read_text(encoding='utf-8')) == [str(Path(f).resolve()) for f in folders]
    except (OSError, ValueError):
        return False


def fingerprint(folder, content=True, only=()):
    """What a folder holds: names, sizes and times of its files, and (content) the start and the end of each. `only`: endings of names."""
    h, folder = hashlib.sha256(), Path(folder)
    for p in sorted(folder.rglob('*')) if folder.is_dir() else [folder]:
        if p.is_file() and (not only or p.name.endswith(only)):
            s = p.stat()
            h.update(f'{p.relative_to(folder).as_posix()}|{s.st_size}|{s.st_mtime_ns}\n'.encode())
            if content:
                with open(p, 'rb') as f:
                    h.update(f.read(1 << 16))
                    if s.st_size > 1 << 16:
                        f.seek(max(s.st_size - (1 << 16), 1 << 16))
                        h.update(f.read())
    return h.hexdigest()


class Made:
    """work/made-from.json: for each kept step the inputs it was made from. A step whose inputs are others now is done again."""
    def __init__(self, work):
        self.file = Path(work) / 'made-from.json'
        try:
            self.known = json.loads(self.file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            self.known = {}

    def same(self, step, inputs):
        """Whether what is there of a step was made from these inputs. From here on it counts as made from them."""
        inputs = json.loads(json.dumps(inputs))
        if self.known.get(step) == inputs:
            return True
        self.known[step] = inputs
        self.file.write_text(json.dumps(self.known, indent=1), encoding='utf-8')
        return False
