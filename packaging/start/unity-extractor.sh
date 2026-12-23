#!/bin/sh
# Starts unity-extractor with the Python beside it: without arguments the window, with arguments the command line.
here=$(dirname -- "$(readlink -f -- "$0")")
unset PYTHONHOME PYTHONPATH
export PYTHONNOUSERSITE=1 PYTHONUTF8=1
exec "$here/python/bin/python3" "$here/app/unity_extractor.py" "$@"
