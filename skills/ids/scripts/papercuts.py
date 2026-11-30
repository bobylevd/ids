"""Papercut database: tool problems that agents log during investigations, collected across runs.

Agents write <work>/papercuts.jsonl (ledger.py papercut). This script collects them into one database file, groups the
open ones by tool so problems that recur come first, and records fixes. Fix by count across runs, not after one run.
Usage: papercuts.py collect --db <file> <work dir>...   papercuts.py list --db <file>   papercuts.py close --db <file> <id> ...
"""
import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

STATES = ('open', 'fixed', 'wontfix')


def load(db):
    return [json.loads(line) for line in db.read_text().splitlines()] if db.exists() else []


def save(db, records):
    db.write_text(''.join(json.dumps(r) + '\n' for r in records))


def tools_named(text, names):
    found = [n for n in names if re.search(rf'(?<![\w-]){re.escape(n)}(?![\w-])', text)]
    return found or ['other']


def cmd_collect(a):
    import ids
    names = sorted(ids.registry(), key=len, reverse=True)
    records = load(a.db)
    seen = {(r['work'], r['at'], r['text']) for r in records}
    added = 0
    for work in a.work:
        path = Path(work).resolve() / 'papercuts.jsonl'
        if not path.exists():
            continue
        for line in path.read_text().splitlines():
            cut = json.loads(line)
            if (str(path.parent), cut['at'], cut['text']) in seen:
                continue
            records.append({'id': f'P{len(records) + 1}', 'work': str(path.parent), 'at': cut['at'], 'by': cut['by'],
                            'kind': cut['kind'], 'text': cut['text'], 'call': cut.get('call'),
                            'tools': tools_named(cut['text'], names), 'status': 'open', 'note': None})
            seen.add((str(path.parent), cut['at'], cut['text']))
            added += 1
    save(a.db, records)
    return {'added': added, 'total': len(records)}


def cmd_list(a):
    groups = defaultdict(list)
    for r in load(a.db):
        if r['status'] == a.status:
            for tool in r['tools']:
                groups[tool].append(r)
    ranked = sorted(groups.items(), key=lambda kv: (-len({r['work'] for r in kv[1]}), -len(kv[1]), kv[0]))
    return [{'tool': tool, 'runs': len({r['work'] for r in rows}), 'papercuts': len(rows),
             'kinds': sorted({r['kind'] for r in rows}), 'items': [f"{r['id']} {r['kind']}: {r['text'][:200]}" for r in rows]}
            for tool, rows in ranked]


def cmd_close(a):
    records = load(a.db)
    hits = [r for r in records if r['id'] in a.ids]
    if len(hits) != len(a.ids):
        raise SystemExit(f"unknown ids: {sorted(set(a.ids) - {r['id'] for r in hits})}")
    for r in hits:
        r.update(status=a.status, note=a.note)
    save(a.db, records)
    return {'closed': a.ids, 'status': a.status}


def main():
    root = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = root.add_subparsers(dest='command', required=True)
    p = sub.add_parser('collect', help='Add the papercuts of investigation folders to the database.')
    p.add_argument('work', nargs='+')
    p.set_defaults(func=cmd_collect)
    p = sub.add_parser('list', help='Papercuts grouped by tool, most runs first.')
    p.add_argument('--status', default='open', choices=STATES)
    p.set_defaults(func=cmd_list)
    p = sub.add_parser('close', help='Mark papercuts fixed or wontfix.')
    p.add_argument('ids', nargs='+')
    p.add_argument('--status', required=True, choices=STATES[1:])
    p.add_argument('--note', required=True, help='what changed, or why not')
    p.set_defaults(func=cmd_close)
    for parser in sub.choices.values():
        parser.add_argument('--db', type=Path, required=True, help='database file (JSON lines)')
    args = root.parse_args()
    print(json.dumps(args.func(args), indent=1))


if __name__ == '__main__':
    main()
