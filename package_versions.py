#!/usr/bin/env python3
"""Build package_versions.json: the newest version of every known Unity package for each Unity version.

Packages that ship inside newer editors (render pipelines since 2021.2) are not listed for those: the editor puts in its own.
Usage: package_versions.py [<folder with saved answers>]     asks packages.unity.com, Unity's public package registry
"""
import json, re, sys, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).parent


def order(v):
    """Sorts version numbers; a preview comes before the version it leads to."""
    number, _, rest = v.partition('-')
    return [int(x) for x in re.findall(r'\d+', number)], not rest, [int(x) for x in re.findall(r'\d+', rest)]


def best(answer):
    """{Unity version: newest package version made for it}, without previews where there is anything else."""
    out = {}
    for v, x in answer['versions'].items():
        u = x.get('unity') or '2017.1'
        if u not in out or ('-' not in v, order(v)) > ('-' not in out[u], order(out[u])):
            out[u] = v
    return dict(sorted(out.items(), key=lambda r: unity(r[0])))


def unity(text):
    return tuple(int(x) for x in re.findall(r'\d+', text)[:2])


def choose(rows, version):
    """The version of a package for a Unity version, or None."""
    fits = [v for u, v in rows.items() if unity(u) <= unity(version)]
    return max(fits, key=lambda v: ('-' not in v, order(v)), default=None)


def main():
    def ask(name):
        try:
            with urllib.request.urlopen(f'https://packages.unity.com/{name}', timeout=30) as r:
                return name, best(json.load(r))
        except (OSError, KeyError, ValueError) as e:
            print(f'{name}: {type(e).__name__} {e}')
            return name, None
    names = [n for n, v in json.loads((HERE / 'package_scripts.json').read_text(encoding='utf-8')).items() if n.startswith('com.unity.') and not v.get('source')]
    with ThreadPoolExecutor(6) as ex:
        table = {n: v for n, v in ex.map(ask, names) if v}
    (HERE / 'package_versions.json').write_text(json.dumps(table, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    print(f'{len(table)} packages')


if __name__ == '__main__':
    main()
