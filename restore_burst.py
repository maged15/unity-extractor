#!/usr/bin/env python3
"""Undo Unity's compile-time code generation in decompiled game sources, so Unity can generate it again.

The shipped Assembly-CSharp went through Unity's IL post-processors: Burst rewrote each [BurstCompile]
method to call a generated `<Method>_<hash>$BurstDirectCall` wrapper (keeping the original body as
`<Method>$BurstManaged`), and the Jobs system added `__JobReflectionRegistrationOutput__*` and
`$BurstDirectCallInitializer` types plus assembly attributes. Compiling the decompiled source as-is would
duplicate all of that. This restores each Burst method's original body.
Usage: restore_burst.py <decompiled project dir>
"""
import pathlib, re, sys


def block_end(text, open_brace):
    depth = 0
    for i in range(open_brace, len(text)):
        if text[i] == '{':
            depth += 1
        elif text[i] == '}':
            depth -= 1
            if depth == 0:
                return i + 1
    raise ValueError('unbalanced braces')


def remove_member(text, pattern):
    """Remove the member whose declaration matches `pattern` (attributes, signature and body)."""
    m = re.search(pattern, text, re.M)
    if not m:
        return text, False
    start = m.start()
    # attributes directly above belong to the member
    lines_before = text[:start].split('\n')
    while len(lines_before) > 1 and lines_before[-2].strip().startswith('['):
        lines_before.pop(-2)
    start = len('\n'.join(lines_before[:-1])) + 1 if len(lines_before) > 1 else 0
    brace = text.find('{', m.end() - 1)
    semicolon = text.find(';', m.start())
    end = block_end(text, brace) if brace != -1 and (semicolon == -1 or brace < semicolon) else semicolon + 1
    while end < len(text) and text[end] in ' \t':
        end += 1
    if end < len(text) and text[end] == '\n':
        end += 1
    return text[:start] + text[end:], True


def restore(root):
    root = pathlib.Path(root)
    changed = []
    for path in root.rglob('*.cs'):
        text = path.read_text(encoding='utf-8-sig')
        if '_0024BurstManaged' not in text:
            continue
        for method in sorted(set(re.findall(r'(\w+)_0024BurstManaged\(', text))):
            managed = re.search(rf'internal (?:unsafe )?static [\w<>\[\], *]+ {method}_0024BurstManaged\([^)]*\)\s*\{{', text)
            body_start = managed.end() - 1
            body = text[body_start:block_end(text, body_start)]
            text, _ = remove_member(text, rf'^\s*internal (?:unsafe )?static [\w<>\[\], *]+ {method}_0024BurstManaged\(')
            text, _ = remove_member(text, rf'^\s*internal (?:unsafe )?static class {method}_[0-9A-F]+_0024BurstDirectCall\b')
            text, _ = remove_member(text, rf'^\s*internal (?:unsafe )?delegate [\w<>\[\], *]+ {method}_[0-9A-F]+_0024PostfixBurstDelegate\(')
            original = re.search(rf'(\s(?:private|public|internal|protected)[\w ]* static [\w<>\[\], *]+ {method}\([^)]*\))\s*\{{', text)
            start = original.end() - 1
            text = text[:start] + body + text[block_end(text, start):]
            # the Burst body was declared unsafe (pointers): the method it returns to needs the modifier too
            if 'unsafe' in managed.group(0) and 'unsafe' not in original.group(1):
                head = original.group(1).replace(' static ', ' unsafe static ', 1)
                text = text[:original.start(1)] + head + text[original.end(1):]
            changed.append(f'{path.relative_to(root)}: {method}')
        path.write_text(text, encoding='utf-8')
    return changed


if __name__ == '__main__':
    print('\n'.join(restore(sys.argv[1])))
