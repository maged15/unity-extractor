#!/bin/bash
# Makes every picture in docs/images from real output, off-screen: nothing opens on the desktop.
#
#   GAME=<the small test game> UNITY=<Unity editor program> WORK=<empty scratch folder> bash docs/tools/make.sh
#
# Only use a game made for testing: its names and files show in the pictures. Needs the tool's own requirements and
# helpers (see README, "Setup"; D3DASM as for the tool), Pillow, fontTools, Inkscape, gamescope, ImageMagick, the fonts Lato
# and DejaVu, and a Unity editor of the version the game was made with. PY is the Python with the requirements, TKPY one with tkinter.
set -eu
: "${GAME:?the built test game}" "${UNITY:?the Unity editor program}" "${WORK:?a scratch folder}"
PY=${PY:-python3}; TKPY=${TKPY:-$PY}
repo=$(cd "$(dirname "$0")/../.." && pwd)
images=$repo/docs/images
mkdir -p "$images" "$WORK"
WORK=$(cd "$WORK" && pwd); GAME=$(cd "$GAME" && pwd)
offscreen() { env -u DISPLAY -u WAYLAND_DISPLAY gamescope --backend headless -W "$1" -H "$2" -w "$1" -h "$2" -- "${@:3}" </dev/null; }

# 1. A real recovery; its log and folders are what the pictures show.
rm -rf "$WORK/project" "$WORK/render"
"$PY" "$repo/unity_extractor.py" recover "$GAME" "$WORK/project" --jobs 2 </dev/null >"$WORK/recover.log" 2>&1

# 2. One recovered scene, rendered by Unity from a copy of the project.
cp -r "$WORK/project" "$WORK/render"
mkdir -p "$WORK/render/Assets/Editor"
cp "$repo/docs/tools/RenderScene.cs" "$WORK/render/Assets/Editor/"
rm -f "$WORK/scene.png"
SCENE=Assets/Scenes/Main.unity PICTURE="$WORK/scene.png" offscreen 1280 720 \
    timeout -s KILL 450 "$UNITY" -batchmode -quit -projectPath "$WORK/render" -executeMethod RenderScene.Run -logFile "$WORK/render.log" || true
test -s "$WORK/scene.png"        # gamescope's own exit status says nothing about what ran inside it

# 3. The window, during a second recovery.
rm -f "$images"/app-*.png
UNITY_EXTRACTOR_PYTHON=$(command -v "$PY") offscreen 1140 750 timeout -s KILL 200 "$TKPY" "$repo/docs/tools/app_shots.py" "$repo" "$WORK/app" "$GAME" "$images" || true
for theme in light dark; do test -s "$images/app-$theme.png" -a -s "$images/app-done-$theme.png"; done

# 4. The logo and the banner, the GIF and the social preview.
"$PY" "$repo/docs/tools/brand.py" "$repo"
"$PY" "$repo/docs/tools/make_pictures.py" "$GAME" "$WORK/recover.log" "$WORK/project" "$WORK/scene.png" "$images"
ls -l "$images"
