"""Give new bundled assets the developers' GUIDs from the shipped catalog and add them to PortAddressables.tsv.

AssetReference fields hold catalog GUIDs, so an asset with any other GUID can never be loaded through them.
Only files written by the last install can mention the generated GUIDs, so only those are searched.
Usage: catalog_ids.py <new catalog.json> <ExportedProject> <installed.json> [--apply]"""
import json, os, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from catalog import decode  # noqa: E402


def main():
    project, apply = Path(sys.argv[2]), '--apply' in sys.argv
    done = json.load(open(sys.argv[3])); files = done['new'] + done['replaced']
    table = project / 'PortAddressables.tsv'; lines = table.read_text().rstrip('\n').split('\n')
    have = {l.split('\t')[4] for l in lines[1:]}
    ids, rows = {}, []
    for r in decode(sys.argv[1]):
        if r['guid'] in have:
            continue
        rel = re.sub('^Assets/', '', r['internal'])
        hits = [f for f in done['new'] if f.endswith('/' + rel)]
        if len(hits) != 1:
            print('no single file for', r['internal'], hits); return 1
        old = re.search(r'^guid: ([0-9a-f]{32})', (project / (hits[0] + '.meta')).read_text(), re.M).group(1)
        ids[old.encode()] = r['guid'].encode()
        rows.append('\t'.join((hits[0], r['address'], r['group'], '|'.join(r['labels']), r['guid'], old)))
        print(hits[0], old, '->', r['guid'])
    used = {re.search(rb'^guid: ([0-9a-f]{32})', (project / f).read_bytes()[:200], re.M).group(1) for f in files if f.endswith('.meta')}
    assert not used & {v for k, v in ids.items() if k != v}, 'catalog GUID already taken'
    pat = re.compile(b'|'.join(ids)) if ids else None
    order = sorted((os.stat(project / f).st_ino, f) for f in files if not f.endswith(('.dll', '.ogg', '.hlsl', '.png')))
    count = changed = 0
    for _, f in order if pat else ():
        b = (project / f).read_bytes(); new, n = pat.subn(lambda m: ids[m.group(0)], b)
        if n:
            changed += 1; count += n
            if apply:
                tmp = project / (f + '.part'); tmp.write_bytes(new); os.replace(tmp, project / f)
    if apply and rows:
        table.write_text('\n'.join(lines + rows) + '\n')
    print(f'{count} mentions in {changed} files', '(applied)' if apply else '(dry run)', '| table rows', len(lines) - 1 + (len(rows) if apply else 0))


if __name__ == '__main__':
    sys.exit(main())
