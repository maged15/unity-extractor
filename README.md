# unity-extractor

Python tools that bring a recovered Unity project up to a newer build of the same game, without
re-exporting everything and losing the repairs already made to it.

They compare three things: the old shipped build, the new shipped build, and the project made from the
old one. Only the values the developers changed are edited. New assets are written as native Unity
files that keep the exact shipped bytes.

**Status:** work in progress. Built and tested on one game: Unity 2022.3, Mono, Built-in Render
Pipeline, Windows x64, Addressables. Other games will probably need changes. The results have been
checked against the shipped data, but playing the updated game is still to be tested.

## Tools

| Script | What it does |
|---|---|
| `version_delta.py` | Lists every serialized difference between two builds |
| `link_assets.py` | Finds the project file behind every shipped shared asset |
| `patch_scenes.py` | Works out the edits that turn an old scene into the new one |
| `merge_assets.py` | Stages changed and new shared assets, joins duplicates, supports path overrides |
| `new_scenes.py` | Writes scenes that exist only in the new build |
| `animation_clips.py`, `editor_forms.py` | Turn compiled clips and animator controllers back into editable ones |
| `avatar_masks.py` | Restores lost animator layer masks |
| `audio_clips.py` | Puts FMOD Vorbis audio back into `.ogg` without re-encoding |
| `static_meshes.py` | Separates static-batched meshes (**not yet tested on real data**) |
| `stage_shaders.py` | Stages rebuilt shaders (**needs shader tools that are not in this repository**) |
| `catalog.py`, `catalog_ids.py` | Decode the shipped Addressables catalog and give new bundled assets the developers' own GUIDs |
| `install_staged.py` | Checks every link, then installs with backups and reads everything back |
| `prove.py`, `prove_assets.py`, `compare_player_data.py` | Regenerate or compare data to test the results |

The other files are shared code. Each script explains its arguments at the top of the file.

## Known gaps

- Humanoid muscle curves, blend trees, synced or masked layers and sub-state machines are reported, not converted.
- Il2Cpp games are not supported.
- Prefab outlining and package export are not built yet.

## Setup

    pip install -r requirements.txt

`static_meshes.py` also needs numpy.

Always write to a staging folder first, and back up the project before using `install_staged.py --apply`.
Use these tools only on games you own, and don't share the extracted content. No game files are included here.
