#!/usr/bin/env python3
"""Write scenes that exist only in the new game version, complete, from the shipped data.

Objects keep their shipped path id as file id. Meshes and materials that live in the scene stay in
the scene. The skybox reflection becomes a native cubemap with the shipped HDR bytes, and the
lighting data file is modelled on one the project already uses. Scenes get the GUID the developers
gave them (the game ships a scene GUID table).
Usage: new_scenes.py <new game> <reftypes> <ExportedProject> <run dir> <out dir>   (after merge_assets.py)
"""
import collections, json, pickle, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from merge_assets import *  # noqa: E402,F403
from binary_asset import BinaryAsset  # noqa: E402

SIDE_FILES = {'Cubemap', 'LightProbes', 'LightingSettings'}
NATIVE_META = 'fileFormatVersion: 2\nguid: {}\nNativeFormatImporter:\n  externalObjects: {{}}\n  mainObjectFileID: {}\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n'
FOLDER_META = 'fileFormatVersion: 2\nguid: {}\nfolderAsset: yes\nDefaultImporter:\n  externalObjects: {{}}\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n'


def guid_for(rel):
    return hashlib.md5(('ghpc-extractor/' + rel).encode()).hexdigest()


class NewScenes:
    def __init__(self, new, project, run, out):
        self.m = m = Merge.__new__(Merge)
        d = pickle.load(open(run / 'merge.pkl', 'rb'))
        m.old, m.new, m.project, m.run, m.out = None, new, project, run, out
        m.links = pickle.load(open(run / 'links.pkl', 'rb'))['links']
        m.index = pickle.load(open(run / 'project-index.pkl', 'rb'))
        m.pairs, m.made, m.fresh = d['pairs'], d['made'], d['fresh']
        m.missing, m.scripts, m.stats = collections.Counter(), {}, collections.Counter()
        self.new, self.project, self.out = new, project, out
        rel = next(r for r in m.index.values() if r.endswith('/PA_alternate_route/LightingData.asset'))
        self.template = BinaryAsset(project / rel)

    def put(self, rel, text, meta):
        p = self.out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding='utf-8', errors='surrogateescape', newline='\n')
        Path(str(p) + '.meta').write_text(meta, newline='\n')

    def scene(self, i, rel, guid):
        t0, m = time.time(), self.m
        sf = self.new.side.file(f'level{i}')
        stem = rel[:-len('.unity')]
        name = Path(stem).name
        light_rel, cube_rel, set_rel = f'{stem}/LightingData.asset', f'Assets/Cubemap/SkyboxReflections/{name}.asset', f'Assets/LightingSettings/{name}.lighting'
        light, cube, sett = guid_for(light_rel), guid_for(cube_rel), guid_for(set_rel)
        side = {}
        for pid, o in sf.objects.items():
            if o.type.name == 'Cubemap':
                side[pid] = (8900000, cube, 2)
            elif o.type.name == 'LightProbes':
                side[pid] = (25800000, light, 2)
            elif o.type.name == 'LightingSettings':
                side[pid] = (850595691, sett, 2)

        def refs(home):
            def f(v, node=None):
                if 'raw' in v:
                    return v['raw']
                t = self.new.target(sf, v)
                if t is None:
                    return '{fileID: 0}'
                if t[1] is None:
                    return '{fileID: %d, guid: %s, type: 0}' % (t[2], BUILTIN[t[0]])
                if t[1] is sf:
                    s = side.get(t[2])
                    if s:
                        return '{fileID: %d}' % s[0] if s[1] == home else '{fileID: %d, guid: %s, type: %d}' % s
                    if t[2] in sf.objects:
                        return '{fileID: %d}' % t[2]
                    m.missing['object not in scene'] += 1
                    return '{fileID: 0}'
                return m.resolve(t[1].name, t[2])
            return f
        docs, probe, sky = [], None, None
        for pid, o in sorted(sf.objects.items()):
            t = o.type.name
            if t in IGNORED or t in SIDE_FILES:
                continue
            tree = inline(self.new, sf, t, self.new.tree(sf, pid))
            if t == 'RenderSettings':
                probe, sky = tree['m_AmbientProbe'], tree['m_GeneratedSkyboxReflection']
            if t == 'LightmapSettings':
                tree = {**tree, 'm_GIWorkflowMode': 1, 'm_LightingDataAsset': {'raw': '{fileID: 112000000, guid: %s, type: 2}' % light}}
            docs.append(ut.document(o.type.value, pid, self.new.node(sf, pid), tree, refs(guid)))
        self.put(rel, ut.HEADER + ''.join(docs), 'fileFormatVersion: 2\nguid: %s\nDefaultImporter:\n  externalObjects: {}\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n' % guid)
        # lighting data, from the project's own example
        ex = self.template.objects[self.template.order[0]]
        tree = {**ex.read_typetree(), 'm_Scene': {'raw': '{fileID: 102900000, guid: %s, type: 3}' % guid}, 'm_BakedAmbientProbeInLinear': probe,
                'm_BakedReflectionProbeCubemaps': [sky] if sky and sky['m_PathID'] else [], 'm_LightProbes': {'m_FileID': 0, 'm_PathID': 0}}
        extra = []
        for pid, s in side.items():
            o = sf.objects[pid]
            t = inline(self.new, sf, o.type.name, self.new.tree(sf, pid))
            doc = ut.document(o.type.value, s[0], self.new.node(sf, pid), t, refs(s[1]))
            if o.type.name == 'LightProbes':
                tree['m_LightProbes'] = {'m_FileID': 0, 'm_PathID': pid}
                extra.append(doc)
            elif o.type.name == 'Cubemap':
                if sky and pid != sky['m_PathID']:
                    m.missing['second cubemap in scene'] += 1
                self.put(cube_rel, ut.HEADER + doc, NATIVE_META.format(cube, 8900000))
            else:
                self.put(set_rel, ut.HEADER + doc, NATIVE_META.format(sett, 850595691))
        self.put(light_rel, ut.HEADER + ut.document(1120, 112000000, ut.script_layout(ex.serialized_type.node), tree, refs(light)) + ''.join(extra), NATIVE_META.format(light, 112000000))
        if not (self.project / stem).exists():
            Path(str(self.out / stem) + '.meta').write_text(FOLDER_META.format(guid_for(stem)), newline='\n')
        sky_script = any(self.new.cls(sf, o) == 'GHPC.World.CelestialSky' for o in sf.objects.values() if o.type.name == 'MonoBehaviour')
        print(f'level{i} {rel}: {len(docs)} objects, reflection {bool(sky and sky["m_PathID"])}, sky script {sky_script}, {time.time() - t0:.0f}s', flush=True)
        self.new.side.unload(f'level{i}')


def main():
    game, reftypes, project, run, out = sys.argv[1], sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5])
    new = Build(game, reftypes, True)
    ggm = new.side.file('globalgamemanagers')
    scenes = next(o for o in ggm.objects.values() if o.type.name == 'BuildSettings').read_typetree()['scenes']
    known = {l.split(':', 1)[1] for l in (run / 'scenes-old.txt').read_text().splitlines()}
    guids = {}
    for o in new.side.file('resources.assets').objects.values():
        if o.type.name == 'TextAsset' and (o.peek_name() or '').startswith('Eflatun_SceneReference_SceneGuidToPathMap'):
            guids = {v: k for k, v in json.loads(o.read_typetree()['m_Script']).items()}
    w = NewScenes(new, project, run, out)
    added = [(i, s) for i, s in enumerate(scenes) if s not in known]
    clash = [s for _, s in added if guids[s] in w.m.index]
    assert not clash, f'GUID already used in the project: {clash}'
    for i, s in added:
        w.scene(i, s, guids[s])
    (run / 'new-scenes.json').write_text(json.dumps([[i, s, guids[s]] for i, s in added], indent=1))
    print('references without a project file:', sum(w.m.missing.values()), dict(w.m.missing.most_common(25)))


if __name__ == '__main__':
    main()
