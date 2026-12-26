"""Correct MonoBehaviour layouts for shipped player data.

TypeTreeGeneratorAPI builds a class's layout from the game's assemblies, with mistakes that make
UnityPy misread real objects, or nothing at all, or name values as Unity does not:
  - its wrapper sends and reads names as ASCII, so a class or field in another script fails;
  - a float[,] field is laid out as a float and an IntPtr as a type of its own, though Unity saves neither, and a
    RectInt or a fixed size buffer is left out, though Unity saves both (signatures.py settles that in the assemblies
    before the library reads them);
  - RectInt, SphericalHarmonicsL2 and Hash128 then come without their contents, and a fixed size buffer in the form of
    the C# compiler rather than as the array Unity writes;
  - the values of a Matrix4x4 get names of the other order, which Unity does not find;
  - a string[] / List<string> field is typed "string" instead of a vector, so the reader takes the
    array for one string and loses everything after it (WeaponAudio, Rewired joystick maps, ...);
  - the registry of [SerializeReference] objects follows the fields of the class that has them, not the last field;
  - m_Enabled is not marked aligned, though the data pads it to 4 bytes, so m_Script reads three
    bytes early and any object with a name (every ScriptableObject) can come out scrambled.
The nodes are fixed before UnityPy builds its tree: its C reader copies the flags at construction, so
changing a finished node does nothing.
"""
import contextlib, ctypes, os, re, struct, sys, threading

import signatures
from UnityPy.helpers.TypeTreeGenerator import TypeTreeGenerator
from UnityPy.helpers.TypeTreeNode import TypeTreeNode

ALIGN = 0x4000
# The library is a .NET one, and workers are forked with it loaded. A child has no background garbage collector thread, and
# one that then makes a layout can wait for it for ever; read when the library starts, so it is set before that.
os.environ.setdefault('DOTNET_gcConcurrent', '0')

CONTENTS = {'RectInt': [('int', n) for n in ('x', 'y', 'width', 'height')], 'Hash128': [('UInt8', f'bytes[{i}]') for i in range(16)],
            'SphericalHarmonicsL2': [('float', f'sh[{i:2}]') for i in range(27)]}
BUFFER = re.compile(r'<.*>e__FixedBuffer')


def completed(rows):
    """[(level, type, name, flag)] of a layout, with what the library leaves empty or in the compiler's form made as Unity saves it."""
    out, i, rows = [], 0, list(rows)
    while i < len(rows):
        level, kind, name, flag = rows[i]
        leaf = i + 1 == len(rows) or rows[i + 1][0] <= level
        if BUFFER.match(kind) and not leaf:                      # a struct with one element: saved as an array of it
            out += [(level, 'vector', name, flag), (level + 1, 'Array', 'Array', ALIGN), (level + 2, 'int', 'size', 0), (level + 2, rows[i + 1][1], 'data', 0)]
            i += 2
            continue
        out.append(rows[i])
        if kind == 'Matrix4x4' and not leaf and rows[i + 1][2] == 'm00':        # the values come row by row: e01 is what it calls m10
            for j in range(i + 1, i + 17):
                under, k, n, f = rows[j]
                rows[j] = under, k, f'e{n[2]}{n[1]}', f
        if leaf and kind in CONTENTS:
            out += [(level + 1, t, n, 0) for t, n in CONTENTS[kind]]
        i += 1
    return registry_last(out)


def registry_last(rows):
    """[SerializeReference] objects are saved once, behind all fields; the library lists their registry behind the fields
    of each class that has such a field, so also in the middle and twice where a class derives from one."""
    kept, registry, inside = [], [], False
    for row in rows:
        if row[0] <= 1:
            inside = row[1] == 'ManagedReferencesRegistry'
            if inside:
                registry = []
        (registry if inside else kept).append(row)
    return kept + registry


QUIET = threading.Lock()      # the output is the whole process's: two threads putting it back would leave it silenced


@contextlib.contextmanager
def silenced():
    """The library prints its own errors, which name nothing: what fails is raised here, and named by whoever asked."""
    with QUIET, contextlib.ExitStack() as cleanup:
        # On Windows dup2 invalidates the handle cached by NativeAOT's Console.WriteLine.
        if sys.platform != 'win32':
            try:
                sys.stdout.flush()
                kept = os.dup(1)
                cleanup.callback(os.close, kept)
                null = os.open(os.devnull, os.O_WRONLY)
                cleanup.callback(os.close, null)
                os.dup2(null, 1)
                cleanup.callback(os.dup2, kept, 1)
            except (OSError, AttributeError, ValueError):       # no output to speak of, as in a windowed program
                cleanup.close()
        yield


class ShippedLayouts(TypeTreeGenerator):
    codeless = False        # no code was recovered: asking the library would only print an error per object

    def load_dll(self, dll):
        try:
            dll = signatures.saved_only(dll)
        except (ValueError, KeyError, IndexError, struct.error):     # not an assembly as expected: the library gets it as it is
            pass
        name = re.search(rb'\0(UnityEngine\.\w+Module\.dll)\0', dll)
        if name:
            self.__dict__.setdefault('modules', {})[name[1].decode()] = dll
        super().load_dll(dll)
        self.__dict__.pop('missing', None)

    def load_il2cpp(self, il2cpp, metadata):
        super().load_il2cpp(il2cpp, metadata)
        self.__dict__.pop('missing', None)

    def homes(self, assembly, fullname):
        """Where a class may be. The engine's built-in scripts name UnityEngine, which only forwards to its modules, and
        the assemblies rebuilt from Il2Cpp metadata forward nothing: the modules that name the class are asked first."""
        if assembly == 'UnityEngine.dll':
            space, _, cls = fullname.rpartition('.')
            yield from (m for m, data in sorted(self.__dict__.get('modules', {}).items()) if f'\0{cls}\0'.encode() in data and f'\0{space}\0'.encode() in data)
        yield assembly

    def get_nodes(self, assembly, fullname):
        """The library's own, with names in UTF-8, which the library underneath reads and writes."""
        native = sys.modules['TypeTreeGeneratorAPI.TypeTreeGenerator']
        nodes, count = ctypes.POINTER(native.TypeTreeNodeNative)(), ctypes.c_int()
        with silenced():
            # A missing class can have thousands of instances. Ask (and print the native error) only once.
            missing = self.__dict__.setdefault('missing', set())
            key = assembly, fullname
            if key in missing or native.DLL.TypeTreeGenerator_generateTreeNodesRaw(
                    self.ptr, assembly.encode(), fullname.encode(), ctypes.byref(nodes), ctypes.byref(count)):
                missing.add(key)
                raise AssertionError(f'no layout for {fullname}: it or a class it needs is not in the build ({assembly})')
        try:
            array = ctypes.cast(nodes, ctypes.POINTER(native.TypeTreeNodeNative * count.value)).contents
            return [native.TypeTreeNode(n.m_Type.decode(), n.m_Name.decode(), n.m_Level, n.m_MetaFlag) for n in array]
        finally:
            native.DLL.TypeTreeGenerator_freeTreeNodesRaw(nodes, count)

    def get_nodes_up(self, assembly, fullname):
        key = (assembly, fullname)
        if key not in self.cache:
            if self.codeless:
                raise AssertionError(f'no layout for {fullname}: the code of this game was not recovered')
            *first, last = self.homes(assembly if assembly.endswith('.dll') else assembly + '.dll', fullname)
            for home in first:
                with contextlib.suppress(AssertionError):
                    raw = self.get_nodes(home, fullname)
                    break
            else:
                raw = self.get_nodes(last, fullname)
            nodes = []
            for i, n in enumerate(raw):
                kind, flag = n.m_Type, n.m_MetaFlag
                if n.m_Level == 1 and n.m_Name == 'm_Enabled':
                    flag |= ALIGN
                if kind == 'string' and i + 3 < len(raw) and raw[i + 1].m_Name == 'Array' \
                        and raw[i + 3].m_Name == 'data' and raw[i + 3].m_Type == 'string':
                    kind = 'vector'
                nodes.append((n.m_Level, kind, n.m_Name, flag))
            self.cache[key] = TypeTreeNode.from_list([TypeTreeNode(level, kind, name, 0, 0, m_MetaFlag=flag) for level, kind, name, flag in completed(nodes)])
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
    with open(out, 'w', encoding='utf-8') as fh:
        json.dump(types, fh)
    return len(types)


def use_reference_types(path=None, generator=None, files=()):
    """Layouts of [SerializeReference] classes: from a dumped table, the tables inside bundles, or the game's assemblies."""
    import json
    import unity_text
    from UnityPy.helpers import TypeTreeHelper
    table, seen = {}, {}
    if path:
        with open(path, encoding='utf-8') as fh:
            table = {k: TypeTreeNode.from_list([TypeTreeNode(lv, t, n, size, ver, m_MetaFlag=flag)
                                                for lv, t, n, size, ver, flag in v]) for k, v in json.load(fh).items()}

    for sf in files:
        for r in getattr(sf, 'ref_types', None) or []:
            if r.m_ClassName and r.node is not None:
                table.setdefault('|'.join((r.m_AssemblyName, r.m_NameSpace, r.m_ClassName)), r.node)

    def lookup(get):
        if get('class') == '':
            return None
        key = '|'.join((get('asm'), get('ns'), get('class')))
        if key == END:
            raise ValueError('a chained list, which the fast reader does not know')
        if key not in table:
            node = None
            if generator is not None:
                try:
                    node = generator.get_nodes_up(get('asm'), (get('ns') + '.' if get('ns') else '') + get('class'))
                    kids = [k for k in node.m_Children if k.m_Name not in ('m_GameObject', 'm_Enabled', 'm_Script', 'm_Name')]
                    node = TypeTreeNode(0, node.m_Type, 'Base', 0, 1, kids, m_MetaFlag=0)
                except Exception:
                    node = None
            if node is None:
                raise ValueError(f'Referenced type not found: {key}')
            table[key] = node
        return table[key]

    def ref_node(ref_object, assetfile):
        typ = ref_object['type']
        return lookup(typ.get if isinstance(typ, dict) else lambda k: getattr(typ, k))

    def layout(typ):
        key = tuple(typ[k] for k in ('asm', 'ns', 'class'))
        if key not in seen:
            seen[key] = unity_text.script_layout(lookup(typ.get))
        return seen[key]

    TypeTreeHelper.get_ref_type_node = ref_node
    unity_text.REFERENCE_NODE = layout
    if not hasattr(TypeTreeHelper, 'plain_read_value'):
        TypeTreeHelper.plain_read_value = TypeTreeHelper.read_value
        TypeTreeHelper.read_value = read_value


# Unity 2019.3 to 2021.1 writes the referenced objects one after the other, without a count and without numbers: the fields that
# point at them mean "the third one". A type that does not exist marks the end.
END = 'FAKE_ASM|UnityEngine.DMAT|Terminus'


def read_value(node, reader, config):
    from UnityPy.helpers import TypeTreeHelper as helper
    kids = node.m_Children
    if node.m_Type != 'ManagedReferencesRegistry' or len(kids) != 2 or kids[1].m_Name != '00000000':
        return helper.plain_read_value(node, reader, config)
    names, config = {c.m_Type: c for c in kids[1].m_Children}, config.copy()
    config.as_dict = config.has_registry = True
    out = {'version': helper.read_value(kids[0], reader, config), 'chain': []}
    while True:
        kind = helper.read_value(names['ReferencedManagedType'], reader, config)
        if '|'.join((kind['asm'], kind['ns'], kind['class'])) == END:
            return out
        inside = helper.get_ref_type_node({'type': kind}, config.assetsfile)
        out['chain'].append({'type': kind, 'data': helper.read_value(inside, reader, config) if inside else None})
