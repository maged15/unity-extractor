"""Write shipped Unity objects as project text assets, exactly as the 2022.3 editor lays them out.

Layouts come from Unity's own type database (the editor variant, bundled with UnityPy), so field
order, `serializedVersion` and nesting are Unity's. A field the shipped data does not carry is
editor-only: it is left out and Unity fills in its default, rather than being given an invented value.
Data is written losslessly: textures and meshes as the shipped bytes, floats in shortest form that
reads back to the same bits.
"""
import collections, functools, json, math, re, struct

import broken
from UnityPy.helpers import Tpk
from UnityPy.helpers.UnityVersion import UnityVersion

VERSION = UnityVersion.from_str('2022.3.62f2')
INTS = {'bool': '?', 'char': 'b', 'UInt8': 'B', 'SInt8': 'b', 'UInt16': 'H', 'SInt16': 'h', 'unsigned short': 'H',
        'short': 'h', 'int': 'i', 'SInt32': 'i', 'unsigned int': 'I', 'UInt32': 'I', 'Type*': 'I', 'SInt64': 'q',
        'long long': 'q', 'UInt64': 'Q', 'unsigned long long': 'Q', 'FileSize': 'Q'}
FLOATS = {'float', 'double'}
FLOW = {'Vector2f', 'Vector3f', 'Vector4f', 'Quaternionf', 'float2', 'float3', 'float4', 'ColorRGBA', 'Vector2Int',
        'Vector3Int', 'Vector2', 'Vector3', 'Vector4', 'Quaternion', 'Color', 'int2_storage', 'int3_storage'}

ASTRAL = re.compile('([\U00010000-\U0010FFFF])')
# A build keeps a PropertyName as a number made from the name (its CRC32, written out as text), and the editor reads the name.
NAME_OF = None          # set by the recovery: number -> (name that gives it, None or why it is not the original name)
numbered = []           # (field, why) of the names written since the list was cleared that are not the original ones

SEQUENCE_MAPS = {'m_TexEnvs', 'm_Ints', 'm_Floats', 'm_Colors'}      # material properties: "- _MainTex: {...}"


class Node:
    __slots__ = ('type', 'name', 'version', 'children', 'flag')

    def __init__(self, type, name, version, children, flag=0):
        self.type, self.name, self.version, self.children, self.flag = type, name, version, children, flag

    @property
    def array(self):
        """The element node of an array-like field, else None."""
        k = self.children
        return k[0].children[1] if len(k) == 1 and k[0].name == 'Array' and len(k[0].children) == 2 else None


def next_id(*ids):
    """A number for a new object with room above it. Unity gives SceneRoots the highest one there is, and nothing can follow that."""
    return max([0, *(i for i in ids if i < 1 << 62)]) + 1


def set_version(text):
    """Write for the editor version the game was made with."""
    global VERSION
    VERSION = UnityVersion.from_str(text)
    editor_layout.cache_clear()
    builtin_versions.cache_clear()


@functools.lru_cache(None)
def editor_layout(class_id):
    blob = Tpk.get_typetree()
    info = blob.ClassInformation[class_id].getVersionedClass(VERSION)
    root = info.EditorRootNode if info.EditorRootNode is not None else info.ReleaseRootNode

    def build(i):
        n = blob.NodeBuffer[i]
        return Node(blob.StringBuffer[n.TypeName], blob.StringBuffer[n.Name], n.Version,
                    [build(c) for c in n.SubNodes], n.MetaFlag)
    return build(root)


@functools.lru_cache(None)
def builtin_versions():
    """serializedVersion of engine structs that scripts can hold (curves, gradients, layer masks...)."""
    out = {}

    def walk(n):
        if n.version > 1 and n.children:
            out.setdefault(n.type, n.version)
        for c in n.children:
            walk(c)
    for cid in (114, 198, 199, 20, 23, 74, 91, 95, 104, 108, 154, 206, 224):
        try:
            for c in editor_layout(cid).children:   # not the class itself: a script may define its own "Light"
                walk(c)
        except Exception:
            continue
    out.update({'AnimationCurve': 2, 'Keyframe': 3, 'Gradient': 2, 'LayerMask': 2, 'BitField': 2, 'Rectf': 2, 'Rect': 2})
    out['ColorRGBA rgba'] = 2      # Color32: one packed integer, unlike the four-float colour of the same type name
    return out


def script_layout(tree_node):
    """A UnityPy type tree (generated, or from a bundle) as Nodes, engine struct versions restored."""
    versions = builtin_versions()

    def build(n):
        v = n.m_Version if n.m_Version and n.m_Version > 0 else 1
        if v == 1:
            v = versions.get(n.m_Type, 1)
            if n.m_Type in ('ColorRGBA', 'Color32') and [c.m_Name for c in n.m_Children] == ['rgba']:
                v = versions['ColorRGBA rgba']
        return Node(n.m_Type, n.m_Name, v, [build(c) for c in n.m_Children], n.m_MetaFlag or 0)
    return build(tree_node)


def number(kind, v):
    if kind == 'bool':
        return '1' if v else '0'
    if kind not in FLOATS:
        return str(int(v))
    if math.isnan(v):
        return 'NaN'
    if math.isinf(v):
        return 'Infinity' if v > 0 else '-Infinity'
    if v == 0:
        return '-0' if math.copysign(1, v) < 0 else '0'
    if kind == 'float':
        for p in range(6, 10):
            t = f'{v:.{p}g}'
            if struct.pack('<f', float(t)) == struct.pack('<f', v):
                break
    else:
        t = repr(float(v))
    return t[:-2] if t.endswith('.0') else t


def text(s):
    if isinstance(s, (bytes, bytearray)):
        s = bytes(s).decode('utf-8', 'surrogateescape')
    if s == '':
        return ''
    plain = all(c.isalnum() or c in '_./()- ' for c in s) and s[0] not in '- .' and s[-1] != ' ' and s.isascii() \
        and not s[0].isdigit() and s.lower() not in ('null', 'true', 'false', 'yes', 'no', 'on', 'off', 'y', 'n', 'nan')
    if plain:
        return s
    # Unity reads a character beyond the BMP as one \U escape; as the two surrogates of JSON, it drops the whole string
    return '"' + ''.join('\\U%08X' % ord(p) if i % 2 else json.dumps(p, ensure_ascii=True)[1:-1] for i, p in enumerate(ASTRAL.split(s))) + '"'


def guid_text(v):
    """A GUID as the editor writes it: 32 digits, each number's lowest digit first."""
    return v if isinstance(v, str) else ''.join(f'{v[k] >> 4 * i & 15:x}' for k in ('data[0]', 'data[1]', 'data[2]', 'data[3]') for i in range(8))


REFERENCE_NODE = None       # set by layouts: (type dict) -> layout of a [SerializeReference] class, None for "null"


class Emitter:
    """`ref(pptr dict, node) -> '{fileID: ...}'` turns shipped references into project ones."""

    def __init__(self, ref):
        self.ref, self.out = ref, []

    def inline(self, n, v):
        if n.type.startswith('PPtr<'):
            return self.ref(v, n)
        el = n.array
        if n.type == 'PropertyName' and el is None:                    # an array of them may bear the same type name
            return text(self.property_name(n.name, v.get('id', 0)))
        if n.type == 'GUID' and (isinstance(v, str) or 'data[0]' in v):      # a script may have a GUID class of its own
            return guid_text(v)
        if n.type == 'Hash128' and 'bytes[0]' in v:                     # the editor writes it as one word, not as its bytes
            return None
        if n.type == 'string' or (el is not None and el.type == 'char' and isinstance(v, (str, bytes))):
            return text(v)
        if n.type in INTS or n.type in FLOATS:
            return number(n.type, v)
        if el is not None:
            if el.type in INTS and el.array is None:
                if isinstance(v, (bytes, bytearray)):
                    return bytes(v).hex()
                return struct.pack(f'<{len(v)}{INTS[el.type]}', *v).hex()
            if not v:
                return '{}' if n.type == 'map' and self.mapping(el) and n.name not in SEQUENCE_MAPS else '[]'
            return None
        if n.type in FLOW and n.children and all(c.type in INTS or c.type in FLOATS for c in n.children):
            return '{' + ', '.join(f'{c.name}: {number(c.type, v[c.name])}' for c in n.children) + '}'
        return None

    @staticmethod
    def mapping(pair):
        return pair.children[0].type in INTS or pair.children[0].type in ('string', 'GUID')

    @staticmethod
    def property_name(field, number):
        number = int(number)
        if not number:
            return ''
        name, why = NAME_OF(number) if NAME_OF else ('', 'no name is known for the number')
        if why:
            numbered.append((field, why))
        return name

    def references(self, indent, v):
        """The table of a PlayableDirector: the editor reads a list of one-entry maps, keyed by the names themselves."""
        entries = v['m_References'].items() if isinstance(v['m_References'], dict) else v['m_References']
        self.out.append(f'{" " * indent}m_References:' + ('' if entries else ' []'))
        for k, x in entries:
            number = k['id'] if isinstance(k, dict) else k
            name = self.property_name('m_References', number) if str(number).lstrip('-').isdigit() else number
            at = len(self.out)
            self.put(indent + 2, text(name), self.ref(x, None))
            self.out[at] = f'{" " * indent}- ' + self.out[at][indent + 2:]

    def put(self, indent, key, val):
        self.out.append(f'{" " * indent}{key}: {val}' if val != '' else f'{" " * indent}{key}: ')

    def registry(self, indent, key, v):
        """[SerializeReference] objects: each entry has the layout of its own class."""
        pad = ' ' * indent
        chain = 'chain' in v                                                # before Unity 2021.2 the objects have their place in the list as a name
        self.out += [f'{pad}{key}:', f'{pad}  version: {v["version"]}'] + ([] if chain else [f'{pad}  RefIds:' + ('' if v['RefIds'] else ' []')])
        for i, r in enumerate(v['chain'] if chain else v['RefIds']):
            t = r['type'] if isinstance(r['type'], dict) else {k: getattr(r['type'], k) for k in ('class', 'ns', 'asm')}
            self.out += [f'{pad}  {i:08X}:' if chain else f'{pad}  - rid: {r["rid"]}', f'{pad}    type: {{class: {text(t["class"])}, ns: {text(t["ns"])}, asm: {text(t["asm"])}}}']
            node = REFERENCE_NODE(t) if t['class'] else None
            if node is None:
                continue
            at = len(self.out)
            self.out.append(f'{pad}    data:')
            self.members(indent + 6, node, r['data'])
            if len(self.out) == at + 1:
                self.out[at] += ' '

    def field(self, indent, n, v, key=None):
        key = key or n.name
        if n.type == 'ManagedReferencesRegistry':
            self.registry(indent, key, v)
            return
        if n.type == 'TypelessData':
            self.put(indent, key, str(len(v)))
            self.put(indent, '_typelessdata', bytes(v).hex())
            return
        t = self.inline(n, v)
        if t is not None:
            self.put(indent, key, t)
            return
        at = len(self.out)
        self.out.append(f'{" " * indent}{key}:')
        el = n.array
        if el is None:
            self.members(indent + 2, n, v)
            if len(self.out) == at + 1:
                self.out[at] += ' {}'
        elif n.type == 'map' and self.mapping(el) and n.name in SEQUENCE_MAPS:
            for k, x in (v.items() if isinstance(v, dict) else v):
                at = len(self.out)
                self.field(indent + 2, el.children[1], x, text(k))
                self.out[at] = f'{" " * indent}- ' + self.out[at][indent + 2:]
        elif n.type == 'map' and self.mapping(el):
            for k, x in (v.items() if isinstance(v, dict) else v):
                self.field(indent + 2, el.children[1], x, guid_text(k) if el.children[0].type == 'GUID' else text(k) if isinstance(k, str) else number(el.children[0].type, k))
        else:
            for x in (v.items() if isinstance(v, dict) else v):
                self.item(indent, el, x)

    def item(self, indent, n, v):
        t = self.inline(n, v)
        if t is not None:
            self.out.append(f'{" " * indent}- {t}')
            return
        at = len(self.out)
        el = n.array
        if el is not None:
            for x in (v.items() if isinstance(v, dict) else v):
                self.item(indent + 2, el, x)
        else:
            self.members(indent + 2, n, v)
        if len(self.out) == at:
            self.out.append(f'{" " * indent}- {{}}')
        else:
            self.out[at] = f'{" " * indent}- ' + self.out[at][indent + 2:]

    def members(self, indent, n, v):
        if n.type == 'Hash128' and 'bytes[0]' in v:
            self.put(indent, 'serializedVersion', '2')
            self.put(indent, 'Hash', bytes(v[f'bytes[{i}]'] for i in range(16)).hex())
            return
        if n.type == 'ExposedReferenceTable':
            self.references(indent, v)
            return
        if n.version > 1:
            self.put(indent, 'serializedVersion', str(n.version))
        if n.type == 'pair' and isinstance(v, (tuple, list)):
            v = {'first': v[0], 'second': v[1]}
        for c in n.children:
            if c.name in v:
                self.field(indent, c, v[c.name])
            elif c.name == 'component' and not isinstance(v, dict):
                self.field(indent, c, v)


BUILTIN_TAGS = {0: 'Untagged', 1: 'Respawn', 2: 'Finish', 3: 'EditorOnly', 5: 'MainCamera', 6: 'Player', 7: 'GameController'}


def read_tags(ggm_objects):
    """Tag number -> name for a game version (custom tags start at 20000 in TagManager order)."""
    for o in ggm_objects:
        if o.type.name == 'TagManager':
            tags = broken.tree(o)
            if tags is None:                                    # the names of the game's own tags are lost
                return collections.defaultdict(lambda: 'Untagged', BUILTIN_TAGS)
            return {**BUILTIN_TAGS, **{20000 + i: t for i, t in enumerate(tags['tags'])}}
    raise ValueError('no TagManager')


def to_editor(class_name, tree, tags):
    """Shipped-only encodings turned into the editor's fields."""
    if class_name == 'GameObject' and 'm_Tag' in tree:
        tree = {**tree, 'm_TagString': tags[tree['m_Tag']]}
    return tree


HEADER = '%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n'


def field_text(node, value, ref):
    e = Emitter(ref)
    e.field(2, node, value)
    return '\n'.join(e.out) + '\n'


def document(class_id, file_id, node, value, ref, root=None):
    e = Emitter(ref)
    e.out += [f'--- !u!{class_id} &{file_id}', f'{root or node.type}:']
    e.members(2, node, value)
    return '\n'.join(e.out) + '\n'
