# Original releases of libraries

If you have the original release of an open-source library that a game uses, name it, and the project gets the real source
with its own GUIDs instead of the DLL:

    python unity_extractor.py recover "<game folder>" "<new project folder>" --originals Library.unitypackage,Other.zip

A release replaces a DLL only when it matches in everything that can be checked: types, fields, signatures and constants,
the strings its methods use, the library's fields they write, the calls they make, and members that a build could not have
removed. What an Il2Cpp build leaves undecided, mostly single numbers and virtual calls, is listed by name in the report: a
match is strong evidence, not proof. Of two versions that both nearly match, the closer one is used. This needs an installed
Unity editor, whichever version. In the small released game all 12 third-party assemblies matched their releases. Eight
releases that were a little older or newer were tried as well: each time, the assemblies that differ were refused.
