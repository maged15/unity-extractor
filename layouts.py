"""Correct MonoBehaviour layouts for shipped player data.

TypeTreeGeneratorAPI builds a class's layout from the game's assemblies, with two mistakes that make
UnityPy misread real objects:
  - a string[] / List<string> field is typed "string" instead of a vector, so the reader takes the
    array for one string and loses everything after it (WeaponAudio, Rewired joystick maps, ...);
  - m_Enabled is not marked aligned, though the data pads it to 4 bytes, so m_Script reads three
    bytes early and any object with a name (every ScriptableObject) can come out scrambled.
The nodes are fixed before UnityPy builds its tree: its C reader copies the flags at construction, so
changing a finished node does nothing.
"""
from UnityPy.helpers.TypeTreeGenerator import TypeTreeGenerator
from UnityPy.helpers.TypeTreeNode import TypeTreeNode

ALIGN = 0x4000


class ShippedLayouts(TypeTreeGenerator):
    def get_nodes_up(self, assembly, fullname):
        key = (assembly, fullname)
        if key not in self.cache:
            raw = self.get_nodes(assembly if assembly.endswith('.dll') else assembly + '.dll', fullname)
            nodes = []
            for i, n in enumerate(raw):
                kind, flag = n.m_Type, n.m_MetaFlag
                if n.m_Level == 1 and n.m_Name == 'm_Enabled':
                    flag |= ALIGN
                if kind == 'string' and i + 3 < len(raw) and raw[i + 1].m_Name == 'Array' \
                        and raw[i + 3].m_Name == 'data' and raw[i + 3].m_Type == 'string':
                    kind = 'vector'
                nodes.append(TypeTreeNode(n.m_Level, kind, n.m_Name, 0, 0, m_MetaFlag=flag))
            self.cache[key] = TypeTreeNode.from_list(nodes)
        return self.cache[key]


def install(module):
    """Make a module that imported TypeTreeGenerator by name use the corrected one."""
    module.TypeTreeGenerator = ShippedLayouts


# ---- [SerializeReference] element layouts ------------------------------------------------------
# Player files omit them; the Addressables bundles of the same build list them in each file's
# reference-type table. They are dumped once per game version and looked up by class.
def dump_reference_types(game_data, out):
    import glob, json, os
    import UnityPy
    types = {}
    for bundle in sorted(glob.glob(os.path.join(str(game_data), 'StreamingAssets/aa/*/*.bundle'))):
        env = UnityPy.load(bundle)
        for sf in {id(o.assets_file): o.assets_file for o in env.objects}.values():
            for r in sf.ref_types or []:
                if r.m_ClassName and r.node is not None:
                    flat, stack = [], [r.node]
                    while stack:
                        n = stack.pop()
                        flat.append([n.m_Level, n.m_Type, n.m_Name, n.m_ByteSize, n.m_Version, n.m_MetaFlag])
                        stack.extend(reversed(n.m_Children))
                    types['|'.join((r.m_AssemblyName, r.m_NameSpace, r.m_ClassName))] = flat
    with open(out, 'w') as fh:
        json.dump(types, fh)
    return len(types)


def use_reference_types(path):
    import json
    from UnityPy.helpers import TypeTreeHelper
    with open(path) as fh:
        table = {k: TypeTreeNode.from_list([TypeTreeNode(lv, t, n, size, ver, m_MetaFlag=flag)
                                            for lv, t, n, size, ver, flag in v]) for k, v in json.load(fh).items()}

    def ref_node(ref_object, assetfile):
        typ = ref_object['type']
        get = typ.get if isinstance(typ, dict) else lambda k: getattr(typ, k)
        if get('class') == '':
            return None
        key = '|'.join((get('asm'), get('ns'), get('class')))
        if key not in table:
            raise ValueError(f'Referenced type not found: {key}')
        return table[key]

    TypeTreeHelper.get_ref_type_node = ref_node
