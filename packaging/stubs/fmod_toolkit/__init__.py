"""Stands in for fmod_toolkit, which holds the FMOD library and may not be passed on. UnityPy imports it together with
its texture code, so the import has to work; only decoding a sound needs the real one. A real one installed with pip
comes before this folder."""


def __getattr__(name):
    raise ModuleNotFoundError('fmod_toolkit is not part of this download; see START-HERE.txt')
