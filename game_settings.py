"""Project settings, scene list, lighting data and loose files of a recovered project."""
import io, json, re, shutil
from pathlib import Path

import UnityPy

import broken, compare_player_data as cpd
import project_files as pf
import unity_text as ut

FILES = {'PlayerSettings': 'ProjectSettings', 'PhysicsManager': 'DynamicsManager', 'NavMeshProjectSettings': 'NavMeshAreas'}
PLAIN = {'InputManager', 'TagManager', 'AudioManager', 'GraphicsSettings', 'TimeManager', 'QualitySettings', 'Physics2DSettings', 'UnityConnectSettings', 'VFXManager', 'MemorySettings', 'ClusterInputManager'}
NONE = {'m_FileID': 0, 'm_PathID': 0}
ADDRESSABLES = '''using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.AddressableAssets;
using UnityEditor.AddressableAssets.Settings;
using UnityEditor.AddressableAssets.Settings.GroupSchemas;
using UnityEngine;

namespace UnityExtractor
{
    /// <summary>Sets up Addressables the way the shipped game had it: same groups, addresses, labels and GUIDs
    /// (listed in AddressableAssets.tsv in the project folder). The editor does it when it first opens the project; a build
    /// from the command line has to call Run before. Tools > Recovered project does it again.</summary>
    public static class AddressablesSetup
    {
        const string Unfinished = "AddressableAssets.unfinished";      // there while it runs: an editor that is closed on the way starts over

        static bool Needed => !AddressableAssetSettingsDefaultObject.SettingsExists || File.Exists(Unfinished);

        [InitializeOnLoadMethod]
        static void Once()
        {
            if (Needed)
                EditorApplication.delayCall += () => { if (Needed) Run(); };
        }

        [MenuItem("Tools/Recovered project/Set up Addressables")]
        public static void Run()
        {
            File.WriteAllText(Unfinished, "");
            AddressableAssetSettings settings = AddressableAssetSettingsDefaultObject.GetSettings(true);
            settings.BuildAddressablesWithPlayerBuild = AddressableAssetSettings.PlayerBuildOption.BuildWithPlayer;
            int added = 0, missing = 0;
            foreach (string[] c in File.ReadAllLines("AddressableAssets.tsv").Skip(1).Select(l => l.Split('\\t')).Where(c => c.Length >= 5))
            {
                string guid = AssetDatabase.AssetPathToGUID(c[0]);
                if (string.IsNullOrEmpty(guid) || (c[4].Length > 0 && guid != c[4]))
                {
                    Debug.LogError($"[AddressablesSetup] {c[0]}: {(string.IsNullOrEmpty(guid) ? "not in the project" : "has another GUID than shipped")}");
                    missing++;
                    continue;
                }
                AddressableAssetGroup group = settings.FindGroup(c[2]) ?? settings.CreateGroup(c[2], false, false, false, null, typeof(BundledAssetGroupSchema), typeof(ContentUpdateGroupSchema));
                var schema = group.GetSchema<BundledAssetGroupSchema>();
                schema.BundleMode = BundledAssetGroupSchema.BundlePackingMode.PackTogether;
                schema.BuildPath.SetVariableByName(settings, AddressableAssetSettings.kLocalBuildPath);
                schema.LoadPath.SetVariableByName(settings, AddressableAssetSettings.kLocalLoadPath);
                AddressableAssetEntry entry = settings.CreateOrMoveEntry(guid, group, false, false);
                entry.SetAddress(c[1], false);
                foreach (string label in c[3].Split('|').Where(s => s.Length > 0))
                {
                    settings.AddLabel(label, false);
                    entry.SetLabel(label, true, false, false);
                }
                added++;
            }
            settings.SetDirty(AddressableAssetSettings.ModificationEvent.BatchModification, null, true, true);
            AssetDatabase.SaveAssets();
            File.Delete(Unfinished);
            Debug.Log($"[AddressablesSetup] {added} entries, {missing} missing");
        }
    }
}
'''


def unity_version(data):
    for name in ('globalgamemanagers', 'mainData'):
        if (data / name).exists():
            return next(iter(UnityPy.load(str(data / name)).objects)).assets_file.unity_version
    raise SystemExit(f'no globalgamemanagers in {data}: not a Unity game folder?')


def product(b):
    o = next(o for o in b.side.file('globalgamemanagers').objects.values() if o.type.name == 'PlayerSettings')
    try:
        p, _ = cpd.settings_tree(o)
    except Exception as e:  # noqa: BLE001 -- the names only help to tell the game's own code apart
        broken.note(o, e)
        return ()
    return (p['productName'], p['companyName'], p['companyName'].split(' ')[0])


def scene_guids(files):
    """{scene path: GUID} when the game carries such a table (Eflatun.SceneReference keeps one)."""
    out = {}
    for sf in files:
        for o in sf.objects.values():
            if o.type.name == 'TextAsset':
                try:
                    if 'SceneGuidToPathMap' in (o.peek_name() or ''):
                        out.update({v: k for k, v in json.loads(o.read_typetree()['m_Script']).items()})
                except Exception as e:  # noqa: BLE001 -- a table that cannot be read only costs the scenes their original ids
                    broken.note(o, e)
    return out


def probe_hash(t):
    """A terrain's light probe set hash (player data only; 16 numbers), or None when it has none."""
    h = t.get('m_ExplicitProbeSetHash')
    return h if h and any(h.values()) else None


def lit(t, kind, lightmapped):
    """Whether the bake has an entry for a renderer: it is on a lightmap, or a terrain whose tree probes have a hash."""
    return lightmapped and t.get('m_LightmapIndex', 65535) not in (65535, 65534) or kind == 'Terrain' and probe_hash(t) is not None


def lighting(b, sf, sky, settings, guid):
    """LightingData fields of a scene, from what the shipped scene keeps of its bake."""
    renderers = [(p, o.type.name, broken.tree(o)) for p, o in sf.objects.items() if o.type.name in ('MeshRenderer', 'Terrain')]
    baked = {t['m_GameObject']['m_PathID']: p for p, kind, t in renderers if t and lit(t, kind, bool(settings.get('m_Lightmaps')))}
    data, ids = [], []
    for p in baked.values():
        t = sf.objects[p].read_typetree()
        data.append({'uvMesh': t.get('m_AdditionalVertexStreams', NONE), 'terrainDynamicUVST': dict.fromkeys('xyzw', 0.0), 'terrainChunkDynamicUVST': dict.fromkeys('xyzw', 0.0),
                     'lightmapIndex': t['m_LightmapIndex'], 'lightmapIndexDynamic': t.get('m_LightmapIndexDynamic', 65535), 'lightmapST': t.get('m_LightmapTilingOffset'),
                     'lightmapSTDynamic': t.get('m_LightmapTilingOffsetDynamic'), 'explicitProbeSetHash': probe_hash(t) or {f'bytes[{i}]': 0 for i in range(16)}})
        ids.append({'targetObject': p, 'targetPrefab': 0})
    cube = sky.get('m_GeneratedSkyboxReflection') or NONE
    probes = [(p, broken.tree(o, {})) for p, o in sf.objects.items() if o.type.name == 'ReflectionProbe']
    held = [(p, t['m_BakedTexture']) for p, t in probes if (t.get('m_BakedTexture') or NONE)['m_PathID']]
    return {'m_ObjectHideFlags': 0, 'm_CorrespondingSourceObject': NONE, 'm_PrefabInstance': NONE, 'm_PrefabAsset': NONE, 'm_Name': 'LightingData',
            'm_Scene': {'raw': '{fileID: 102900000, guid: %s, type: 3}' % guid}, 'm_Lightmaps': settings.get('m_Lightmaps', []), 'm_AOTextures': [], 'm_LightmapsCacheFiles': [], 'm_LightProbes': NONE,
            'm_LightmapsMode': settings.get('m_LightmapsMode', 1), 'm_BakedAmbientProbeInLinear': sky.get('m_AmbientProbe', {}), 'm_LightmappedRendererData': data, 'm_LightmappedRendererDataIDs': ids,
            'm_EnlightenSceneMapping': {'m_Renderers': [], 'm_Systems': [], 'm_Probesets': [], 'm_SystemAtlases': [], 'm_TerrainChunks': []}, 'm_EnlightenSceneMappingRendererIDs': [], 'm_Lights': [],
            'm_LightBakingOutputs': [], 'm_BakedReflectionProbeCubemapCacheFiles': [], 'm_BakedReflectionProbeCubemaps': ([cube] if cube['m_PathID'] else []) + [t for _, t in held],
            'm_BakedReflectionProbes': ([{'targetObject': 0, 'targetPrefab': 0}] if cube['m_PathID'] and held else []) + [{'targetObject': p, 'targetPrefab': 0} for p, _ in held],
            'm_EnlightenData': [], 'm_EnlightenDataVersion': 112}


# The shaders a 2022.3 build adds to the list of always included ones by itself (their numbers in unity_builtin_extra), in
# its order. It adds them again when the project lists them too.
ADDED_BY_BUILDS = (19, 65, 66, 67, 109, 110, 107, 111, 9000, 9001, 9002, 9003, 9004, 9007, 9100, 9102, 9101, 68, 10757, 15309, 15308, 19011, 15304, 15312, 113, 16000, 16001)


def own_shaders(listed, builtin):
    """The always included shaders without the block the build added. builtin(reference): it points into unity_builtin_extra.
    Only the whole block in its order is recognised; anything else stays as shipped."""
    ids = [p['m_PathID'] if builtin(p) else None for p in listed]
    n = len(ADDED_BY_BUILDS)
    at = next((i for i in range(len(ids) - n + 1) if tuple(ids[i:i + n]) == ADDED_BY_BUILDS), None)
    return listed if at is None else listed[:at] + listed[at + n:]


def editor_form(t, tree):
    """Fields the editor keeps in another shape than the player."""
    if t == 'GraphicsSettings':
        tiers = [{'m_BuildTarget': 1, 'm_Tier': i, 'm_Settings': {k: v for k, v in tree[f'm_TierSettings_Tier{i + 1}'].items()}, 'm_Automatic': False} for i in range(3) if f'm_TierSettings_Tier{i + 1}' in tree]
        # variants a build strips by itself are only known to be unused if the editor sees every scene's need: keep them all
        return {**tree, 'm_TierSettings': tiers, 'm_FogStripping': 1, 'm_FogKeepLinear': True, 'm_FogKeepExp': True, 'm_FogKeepExp2': True, 'm_InstancingStripping': 2, 'm_LightmapStripping': 0,
                'm_LightmapKeepPlain': True, 'm_LightmapKeepDirCombined': True, 'm_LightmapKeepDynamicPlain': True, 'm_LightmapKeepDynamicDirCombined': True, 'm_LightmapKeepShadowMask': True, 'm_LightmapKeepSubtractive': True}
    if t == 'QualitySettings':
        return {**tree, 'm_PerPlatformDefaultQuality': [('Standalone', tree['m_CurrentQuality'])]}
    return tree


def vulkan_on_linux(out):
    """Unity gives Linux builds OpenGL, whose depth buffer is not reversed as in the graphics APIs that recovered shaders mostly come
    from. Where the game says nothing about Linux, Vulkan is put before it. True if that was done."""
    p = Path(out) / 'ProjectSettings/ProjectSettings.asset'
    text = p.read_text(encoding='utf-8', errors='surrogateescape') if p.exists() else ''
    row = '  - m_BuildTarget: LinuxStandaloneSupport\n    m_APIs: 1500000011000000\n    m_Automatic: 0\n'       # 21 Vulkan, 17 OpenGL
    if text.startswith('%YAML') and '\n  m_BuildTargetGraphicsAPIs:' not in text:                          # a build keeps no such list
        text += '  m_BuildTargetGraphicsAPIs: []\n'
    new = re.sub(r'^  m_BuildTargetGraphicsAPIs:(?: \[\])?\n((?:  - m_BuildTarget: .*\n(?:    .*\n)*)*)',
                 lambda m: m[0] if 'LinuxStandaloneSupport' in m[1] else '  m_BuildTargetGraphicsAPIs:\n' + m[1] + row, text, count=1, flags=re.M)
    if new == text:
        return False
    p.write_text(new, encoding='utf-8', errors='surrogateescape', newline='\n')
    return True


def lightmap_quality(ggm):
    """Lightmap encoding of the build (0 low, 1 normal, 2 high): shaders are compiled for one, and it shows in their defines."""
    for o in ggm.objects.values():
        if o.type.name == 'GraphicsSettings':
            for d in broken.tree(o, {}).get('m_ShaderDefinesPerShaderCompiler') or ():
                return next((q for q, bit in enumerate((25, 26, 27)) if d['defines_Tier1'][0] >> bit & 1), None)


def darkening(peak, opacity):
    """In 256ths, what the build leaves of every colour of a splash background. peak: the highest colour value anywhere in the
    picture. Measured in builds: a picture that stays in the darker half is kept as it is, a brighter one is darkened until
    its peak is down by the overlay's share of 127.5."""
    return 256 - int(opacity * 32640 / peak) if peak > 128 else 256


def splash_source(image, opacity):
    """(a picture the build makes this kept texture from, its peak) by taking the darkening back; (the texture, None) when no
    picture with a colour in the brighter half gives it."""
    image = image if image.mode in ('RGB', 'RGBA') else image.convert('RGBA')
    kept = max(high for _, high in image.getextrema()[:3])
    peak = next((m for m in range(255, 128, -1) if m * darkening(m, opacity) >> 8 == kept), None)
    if peak is None:
        return image, None
    k = darkening(peak, opacity)
    back = {v * k >> 8: v for v in range(peak, -1, -1)}                # the smallest colour that gives each kept one
    back[kept] = peak                                                   # the peak itself decides how much is taken
    colours = [back.get(n, n) for n in range(256)]
    return image.point(colours * 3 + list(range(256)) * (len(image.getbands()) - 3)), peak


def splash_backgrounds(r, ggm, tree):
    """The PlayerSettings fields that select the splash screen's background pictures, written from what the build keeps: the
    texture Unity made of each, already blurred if the game asked for that, so the project must not blur it again. The
    texture stays whole, with the sprite on the part shown: the darkening depends on every pixel of it."""
    out, pictures = {}, {}
    opacity = tree.get('m_SplashScreenOverlayOpacity', 1)
    for side in ('Landscape', 'Portrait'):
        p = tree.get(f'm_SplashScreenBackground{side}') or NONE
        if not p['m_PathID']:
            continue
        t = r.b.target(ggm, p)
        if not t or t[1] is None or t[2] not in t[1].objects or t[1].objects[t[2]].type.name != 'Texture2D':
            r.notes['not restored'].append(f'splash screen background image ({side.lower()}): its texture is not in the build')
            continue
        image, peak = splash_source(t[1].objects[t[2]].read().image, opacity)
        kept = max(high for _, high in image.getextrema()[:3])
        data = io.BytesIO()
        image.save(data, 'PNG')
        uv, (w, h) = tree[f'm_SplashScreenBackground{side}Uvs'], image.size
        rect = tuple(round(v) for v in (uv['x'] * w, uv['y'] * h, uv['width'] * w, uv['height'] * h))
        pictures.setdefault(data.getvalue(), ((w, h), peak, {}))[2][side] = rect
        k = (t[1].name, t[2])
        made = r.at.get(k)
        if made and made[1] in r.files and [x[:2] for x in r.files[made[1]].objects] == [k] and k not in r.same.values():
            del r.files[made[1]], r.at[k]                              # the project's build makes its own again
        if peak is None and kept > 128 and opacity > 0:
            r.notes['not restored'].append(f'splash screen background image ({side.lower()}): how the build darkened it is not understood, so a rebuild darkens it again')
    # One file for one picture: of two files that look the same Unity's build keeps one, and the other side gets none.
    for data, ((w, h), peak, sides) in pictures.items():
        rel = r.free(f'Assets/Splash/{next(iter(sides))}.png')
        guid = pf.guid_for(rel)
        rects = list(dict.fromkeys(sides.values()))
        meta, sprites = pf.sprite_image(guid, () if rects == [(0, 0, w, h)] else rects)
        r.w.put(rel, data, meta)
        for side, rect in sides.items():
            out[f'splashScreenBackgroundSource{side}'] = {'raw': '{fileID: %d, guid: %s, type: 3}' % (sprites[rects.index(rect)], guid)}
        r.notes['splash screen background written from the texture the build keeps'].append(
            f"{rel}: the original picture's name, compression and import settings are lost, and blur, if it had it, is now part of the picture" +
            ('; the darkening of the overlay is taken back (a picture that never left the darker half was not darkened, and is then brighter here; it builds the same)' if peak else ''))
    if pictures:
        out['blurSplashScreenBackground'] = False
    return out


def write(r):
    b, w, ggm = r.b, r.w, r.b.side.file('globalgamemanagers')
    ref = r.refs(ggm, '')
    more = {'PlayerSettings': {'cloudProjectId': '', 'projectName': '', 'organizationId': '', 'cloudEnabled': False}}        # the studio's own Unity services: a recovered project must not report to them
    if r.code and r.code.defines:
        more['PlayerSettings']['scriptingDefineSymbols'] = [('Standalone', ';'.join(sorted(r.code.defines)))]
    quality = lightmap_quality(ggm)
    if quality is not None:
        more['PlayerSettings']['m_BuildTargetGroupLightmapEncodingQuality'] = [{'m_BuildTarget': 'Standalone', 'm_EncodingQuality': quality}]
    level = 3 if r.code and r.code.framework() else 6        # .NET Framework or .NET Standard 2.1
    tail = {'PlayerSettings': f'  apiCompatibilityLevelPerPlatform:\n    Standalone: {level}\n  apiCompatibilityLevel: {level}\n'}
    for o in ggm.objects.values():
        t = o.type.name
        name = FILES.get(t) or (t if t in PLAIN else None)
        if name:
            try:
                tree, left = cpd.settings_tree(o)
                if t == 'GraphicsSettings' and 'm_AlwaysIncludedShaders' in tree:
                    tree = {**tree, 'm_AlwaysIncludedShaders': own_shaders(tree['m_AlwaysIncludedShaders'], lambda p: (b.target(ggm, p) or ('',))[0] == 'unity_builtin_extra')}
                if t == 'PlayerSettings':
                    more[t].update(splash_backgrounds(r, ggm, tree))
                if left:
                    r.notes['project settings partly read'].append(f'{t}: {left} bytes at the end are newer than the known layout')
                w.put(f'ProjectSettings/{name}.asset', ut.HEADER + ut.document(o.type.value, 1, ut.editor_layout(o.type.value), {**editor_form(t, tree), **more.get(t, {})}, ref) + tail.get(t, ''))
                r.stats['project settings'] += 1
            except Exception as e:  # noqa: BLE001
                r.notes['project settings not written'].append(f'{t}: {type(e).__name__} {str(e)[:160]}')
    rows = ''.join(f'  - enabled: 1\n    path: {ut.text(rel)}\n    guid: {g}\n' for rel, g in r.scene_files.values())
    w.put('ProjectSettings/EditorBuildSettings.asset', f'{ut.HEADER}--- !u!1045 &1\nEditorBuildSettings:\n  m_ObjectHideFlags: 0\n  serializedVersion: 2\n  m_Scenes:\n{rows}  m_configObjects: {{}}\n')
    w.put('ProjectSettings/EditorSettings.asset', f'{ut.HEADER}--- !u!159 &1\nEditorSettings:\n  m_ObjectHideFlags: 0\n  serializedVersion: 12\n  m_SerializationMode: 2\n  m_LineEndingsForNewScripts: 0\n  m_DefaultBehaviorMode: 0\n'
          '  m_SpritePackerMode: 4\n  m_CacheServerMode: 0\n  m_EnableTextureStreamingInEditMode: 1\n  m_EnableTextureStreamingInPlayMode: 1\n')
    w.put('ProjectSettings/VersionControlSettings.asset', f'{ut.HEADER}--- !u!890905787 &1\nVersionControlSettings:\n  m_ObjectHideFlags: 0\n  m_Mode: Visible Meta Files\n  m_CollabEditorSettings:\n    inProgressEnabled: 1\n')
    w.put('ProjectSettings/ProjectVersion.txt', f'm_EditorVersion: {r.version}\n')
    loose(r)


def written_by_packages(project):
    """Streaming files that a package adds to every build itself: with the same file in the project, Unity refuses to build."""
    f = project / 'Packages/manifest.json'
    names = json.loads(f.read_text(encoding='utf-8-sig'))['dependencies'] if f.exists() else ()
    return {'UnityServicesProjectConfiguration.json'} if any(n.startswith('com.unity.services.') for n in names) else set()


def native_files(data, skip):
    """The native plugins of the game that the project gets: not the library of Burst, which every build makes anew and refuses to write twice."""
    plugins = plugin_folder(data)
    left = lambda parts: any(x.split('.')[0] == 'lib_burst_generated' for x in parts) or {x.lower() for x in parts} & set(skip)
    return [f for f in sorted(plugins.rglob('*')) if f.is_file() and not left(f.relative_to(plugins).parts)] if plugins.exists() else []


def plugin_folder(data):
    """Where the build put them. A macOS game has them beside its Resources: <Name>.app/Contents/PlugIns."""
    return data.parents[1] / 'PlugIns' if data.parts[-3:] == ('Contents', 'Resources', 'Data') else data / 'Plugins'


def loose(r):
    """Streaming files, native plugins and the Addressables table."""
    data, w = r.data, r.w
    streaming, own, made = data / 'StreamingAssets', bool(r.catalog), written_by_packages(w.root)
    for f in sorted(streaming.rglob('*')) if streaming.exists() else ():
        rel = f.relative_to(streaming)
        if f.is_file() and not (own and rel.parts[0] == 'aa') and rel.as_posix() not in made:
            to = f'Assets/StreamingAssets/{rel.as_posix()}'
            w.folder(Path(to).parent)
            shutil.copyfile(f, w.root / to)
            Path(f'{w.root / to}.meta').write_text(pf.default(pf.guid_for(to)), encoding='utf-8', newline='\n')
            r.stats['streaming files'] += 1
    plugins, bundles = plugin_folder(data), set()
    for f in native_files(data, r.skip_plugins):
        rel = f.relative_to(plugins)
        to = f'Assets/Plugins/{rel.as_posix()}'
        bundle = next((p for p in reversed(rel.parents) if p.suffix == '.bundle'), None)
        if bundle:                                                  # macOS: a folder that Unity takes for one plugin, with one .meta
            whole = f'Assets/Plugins/{bundle.as_posix()}'
            (w.root / to).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, w.root / to)
            if bundle not in bundles:
                bundles.add(bundle)
                w.folder(Path(whole).parent)
                Path(f'{w.root / whole}.meta').write_text(pf.mac_library(pf.guid_for(whole), True), encoding='utf-8', newline='\n')
                r.stats['native plugins'] += 1
            continue
        w.folder(Path(to).parent)
        shutil.copyfile(f, w.root / to)
        g = pf.guid_for(to)
        if f.suffix == '.dylib':
            Path(f'{w.root / to}.meta').write_text(pf.mac_library(g), encoding='utf-8', newline='\n')
            r.stats['native plugins'] += 1
            continue
        Path(f'{w.root / to}.meta').write_text(pf.native_library(g, 'x86' if rel.parts[0] == 'x86' else 'x86_64') if f.suffix == '.dll' else pf.default(g), encoding='utf-8', newline='\n')
        r.stats['native plugins'] += 1
    if r.catalog:
        rows = {(c.get('project'), c['address'], c['group'], '|'.join(c['labels']), c['guid']) for c in r.catalog if c.get('project')}
        w.put('AddressableAssets.tsv', 'path\taddress\tgroup\tlabels\tguid\n' + ''.join('\t'.join(x) + '\n' for x in sorted(rows)))
        rel = 'Assets/Editor/UnityExtractor/AddressablesSetup.cs'
        w.put(rel, ADDRESSABLES, pf.script(pf.guid_for(rel)))
        r.stats['addressable entries'] += len(rows)
        there = {c['guid'] for c in r.catalog if c.get('project')}                    # a sprite and its texture have an entry each, with one GUID
        lost = [c['internal'] for c in r.catalog if c['guid'] and c['guid'] not in there]
        for x in lost:
            r.notes['addressable without a file'].append(x)
