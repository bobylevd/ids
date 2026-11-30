"""Render report.md from the ledger records. Nothing in the report comes from outside the ledger."""


def cell(text):
    return str(text or '').replace('|', '\\|').replace('\n', ' ')


def table(headers, rows):
    lines = ['| ' + ' | '.join(headers) + ' |', '|' + '---|' * len(headers)]
    return '\n'.join(lines + ['| ' + ' | '.join(cell(c) for c in row) + ' |' for row in rows]) if rows else '_None._'


def indicators(actor):
    return '; '.join(f"{k}: {', '.join(v)}" for k, v in actor['indicators'].items() if v)


def cites(led, ids):
    out = []
    for e in ids:
        ev = led['evidence'][e]
        values = ', '.join(f"{n}={i['value']}" for n, i in ev['values'].items())
        out.append(f"{e} ({ev['tool']}{': ' + values if values else ''})")
    return '; '.join(out)


def render(led, gaps, errors):
    findings = led['findings']
    confirmed = {f: x for f, x in findings.items() if x['status'] == 'confirmed'}
    units = led['units'].values()
    progress = (f"{sum(u['status'] in ('planned', 'in_progress') for u in units)} units open, "
                f"{sum(u['status'] == 'covered' for u in units)} covered; {len(confirmed)} findings confirmed, "
                f"{sum(f['status'] == 'candidate' for f in findings.values())} waiting for a verifier")
    parts = [f"# {led['title']}", f"Opened {led['opened']} UTC. Generated from `ledger.json` at every write; every claim "
             f"cites evidence.", f"**Status:** {progress}.",
             '## Alert', '```\n' + led['alert'].strip() + '\n```']
    parts += ['## Actors', table(['Id', 'Label', 'Status', 'Indicators'],
                                 [(a, x['label'], x['status'], indicators(x)) for a, x in led['actors'].items()])]
    timeline = sorted(confirmed.items(), key=lambda kv: kv[1]['when'] or '')
    parts += ['## Confirmed findings', table(['Id', 'When (UTC)', 'Actor', 'Kind', 'Claim', 'Evidence', 'Verified by'],
                                             [(f, x['when'], x['actor'], x['kind'], x['claim'], cites(led, x['evidence']),
                                               x['verify']['by']) for f, x in timeline])]
    open_ = {f: x for f, x in findings.items() if x['status'] == 'candidate'}
    parts += ['## Not verified (candidates)', table(['Id', 'Actor', 'Kind', 'Claim', 'Evidence'],
                                                   [(f, x['actor'], x['kind'], x['claim'], cites(led, x['evidence']))
                                                    for f, x in open_.items()])]
    rejected = {f: x for f, x in findings.items() if x['status'] == 'rejected'}
    parts += ['## Rejected claims', table(['Id', 'Claim', 'Note'], [(f, x['claim'], x['verify']['note']) for f, x in rejected.items()])]
    units = led['units'].items()
    parts += ['## Coverage', table(['Unit', 'Kind', 'Actor', 'Status', 'Question', 'Answer or reason'],
                                   [(u, x['kind'], x['actor'], x['status'], x['question'], x['answer'] or x['reason'])
                                    for u, x in units])]
    parts += ['## Gaps', '\n'.join(f'- {g}' for g in gaps) or '_None._']
    questions = led['questions'].items()
    parts += ['## Questions to the user', table(['Id', 'Question', 'Answer'], [(q, x['question'], x['answer']) for q, x in questions])]
    if errors:
        parts += ['## Ledger errors', '\n'.join(f'- {e}' for e in errors)]
    return '\n\n'.join(parts) + '\n'
