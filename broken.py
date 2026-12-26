"""An object that cannot be read costs only itself.

What needs one object's data asks tree(), which answers with nothing and keeps a line for the report. A GameObject or a
Transform cannot just be missing, since the hierarchy hangs on it: install() answers for an unreadable one with a stand-in
made from what the objects around it say about it, so names and values of its own are lost but nothing below it.
"""
import collections

from UnityPy.files.ObjectReader import ObjectReader

STAND_IN = 'Unreadable object '
bad = set()         # (file, path id) of every object that could not be read
pending = []        # ((file, path id), report line) not yet handed over
_around = {}        # id(file) -> what its readable objects say about each other


def note(obj, error):
    key = obj.assets_file.name, obj.path_id
    if key not in bad:
        bad.add(key)
        why = ''.join(c if c.isprintable() else '.' for c in str(error)[:120])         # a misread value can be in it
        why = f'{type(error).__name__} {why}'
        if isinstance(error, AttributeError) and "'EndianBinaryReader" in why:          # a file read as bytes, not as objects
            why = 'a file it refers to is cut short or damaged'
        pending.append((key, f'{obj.type.name} {obj.path_id} in {key[0]}: {why}'))


def take():
    """What was noted since the last time, to be handed from a worker process to the one that writes the report."""
    out = pending[:]
    pending.clear()
    return out


def forget():
    """Lets go of the files that were looked at."""
    _around.clear()


def add(notes):
    for key, line in notes:
        if key not in bad:
            bad.add(key)
            pending.append((key, line))


def tree(obj, default=None):
    """obj.read_typetree(), or `default` for an object that cannot be read; None for obj is an object that is not there."""
    if obj is None:
        return default
    try:
        return obj.read_typetree()
    except Exception as e:  # noqa: BLE001 -- whatever is wrong with it, it is named and the rest goes on
        note(obj, e)
        return default


def ptr(pid):
    return {'m_FileID': 0, 'm_PathID': pid}


def around(sf):
    """({GameObject: components}, {Transform: its GameObject}, {Transform: father}, {GameObject: the Transform that names it})"""
    if id(sf) not in _around:
        parts, listed, father, of = collections.defaultdict(list), {}, {}, {}
        for pid, o in sorted(sf.objects.items()):
            t = o.type.name
            try:
                if t == 'GameObject':
                    for c in o.plain_tree()['m_Component']:
                        listed[(c['component'] if 'component' in c else c)['m_PathID']] = pid
                    continue
                if t == 'MonoBehaviour':
                    go = o.parse_monobehaviour_head().m_GameObject.m_PathID
                else:
                    v = o.plain_tree()
                    go = v['m_GameObject']['m_PathID'] if 'm_GameObject' in v else 0
                    if t in ('Transform', 'RectTransform'):
                        of[go] = pid
                        father.update((c['m_PathID'], pid) for c in v['m_Children'])
                        father.setdefault(pid, v['m_Father']['m_PathID'])
                if go:
                    parts[go].append(pid)
            except Exception:  # noqa: BLE001 -- it is noted when something needs it
                continue
        _around[id(sf)] = parts, listed, father, of
    return _around[id(sf)]


def stand_in(obj):
    sf, pid = obj.assets_file, obj.path_id
    parts, listed, father, of = around(sf)
    if obj.type.name == 'GameObject':
        own = sorted(parts.get(pid, ()), key=lambda p: (p != of.get(pid), p))
        return {'m_Component': [{'component': ptr(p)} for p in own], 'm_Layer': 0, 'm_Name': f'{STAND_IN}{pid}', 'm_Tag': 0, 'm_IsActive': True}
    kids = sorted(k for k, f in father.items() if f == pid and k != pid)
    return {'m_GameObject': ptr(listed.get(pid, 0)), 'm_LocalRotation': {'x': 0.0, 'y': 0.0, 'z': 0.0, 'w': 1.0}, 'm_LocalPosition': dict.fromkeys('xyz', 0.0),
            'm_LocalScale': dict.fromkeys('xyz', 1.0), 'm_Children': [ptr(k) for k in kids], 'm_Father': ptr(father.get(pid, 0))}


def install():
    """From here on a plain read of an unreadable GameObject or Transform gives its stand-in."""
    if hasattr(ObjectReader, 'plain_tree'):
        return
    ObjectReader.plain_tree = plain = ObjectReader.read_typetree

    def read_typetree(self, *a, **k):
        try:
            return ObjectReader.plain_tree(self, *a, **k)
        except Exception as e:  # noqa: BLE001
            if a or k or self.type.name not in ('GameObject', 'Transform', 'RectTransform'):
                raise
            note(self, e)
            return stand_in(self)
    ObjectReader.read_typetree = read_typetree


def headers_only():
    """For a game whose code cannot be had: a MonoBehaviour whose data nothing lays out is read as the fields every one has,
    so that its name and place come back. Data that carries its own layout is still read in full."""
    before = ObjectReader.read_typetree

    def read_typetree(self, *a, **k):
        try:
            return before(self, *a, **k)
        except Exception:  # noqa: BLE001
            if a or k or self.type.name != 'MonoBehaviour':
                raise
            h = self.parse_monobehaviour_head()
            g = lambda p: {'m_FileID': p.m_FileID, 'm_PathID': p.m_PathID}
            return {'m_GameObject': g(h.m_GameObject), 'm_Enabled': h.m_Enabled, 'm_Script': g(h.m_Script), 'm_Name': h.m_Name}
    ObjectReader.read_typetree = read_typetree


def unlisted(text, gone):
    """A GameObject's document without the components that could not be written, so that Unity finds what it lists."""
    for fid in gone:
        text = text.replace(f'  - component: {{fileID: {fid}}}\n', '')
    return text
