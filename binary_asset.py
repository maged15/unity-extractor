"""Read project assets that Unity saved in binary form (terrain, lighting data) through the same
interface as project_text.Asset: order, kind, tree(file id) with references as {fileID, guid, type}."""
import UnityPy

MAGIC = b'%YAML'


def is_binary(path):
    with open(path, 'rb') as f:
        return f.read(5) != MAGIC


def guid_text(raw):
    """Unity prints a GUID with the two hex digits of every byte swapped."""
    return bytes(raw).hex() and ''.join(h[1] + h[0] for h in (f'{b:02x}' for b in bytes(raw)))


class BinaryAsset:
    def __init__(self, path):
        self.path = path
        env = UnityPy.Environment()
        self.sf = env.load_file(path.read_bytes(), name=path.name)
        self.objects = self.sf.objects
        self.order = list(self.objects)
        self.kind = {p: o.type.value for p, o in self.objects.items()}
        self.docs = dict.fromkeys(self.order, b'm_Script: {guid: ')      # always worth following

    def convert(self, v):
        if isinstance(v, dict):
            if len(v) == 2 and 'm_PathID' in v and 'm_FileID' in v:
                if v['m_FileID'] == 0:
                    return {'fileID': str(v['m_PathID'])}
                x = self.sf.externals[v['m_FileID'] - 1]
                g = x.guid
                return {'fileID': str(v['m_PathID']), 'guid': guid_text(g.bytes if hasattr(g, 'bytes') else g), 'type': str(x.type)}
            return {k: self.convert(x) if isinstance(x, (dict, list, tuple)) else x for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [self.convert(x) if isinstance(x, (dict, list, tuple)) else x for x in v] if v and isinstance(v[0], (dict, list, tuple)) else v
        return v

    def tree(self, fid):
        return self.convert(self.objects[fid].read_typetree())
