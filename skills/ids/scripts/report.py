"""Render the two pages of an investigation from the ledger: report.md for people, ledger.md for agents and audit."""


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


SECTIONS = {'summary': 'Summary', 'impact': 'Impact', 'timeline': 'Timeline (UTC)', 'cause': 'Cause',
            'still-active': 'Still active', 'actions': 'Actions'}


def progress(led):
    findings, units = led['findings'], led['units'].values()
    return (f"{sum(u['status'] in ('planned', 'in_progress') for u in units)} units open, "
            f"{sum(u['status'] == 'covered' for u in units)} covered; "
            f"{sum(f['status'] == 'confirmed' for f in findings.values())} findings confirmed, "
            f"{sum(f['status'] == 'candidate' for f in findings.values())} waiting for a verifier")


def render_report(led, gaps):
    """The page for people: the lead's sections, each claim cites a confirmed finding of ledger.md."""
    closed = f"Closed {led['closed']} UTC. " if led['closed'] else ''
    parts = [f"# {led['title']}", f"Opened {led['opened']} UTC. {closed}**Status:** {progress(led)}. "
             f"Evidence for each finding id: `ledger.md`."]
    for name, heading in SECTIONS.items():
        parts += [f'## {heading}', led['report'][name]['text'] if name in led['report'] else '_Not written yet._']
    parts += ['## Actors', table(['Id', 'Actor', 'Status'], [(a, x['label'], x['status']) for a, x in led['actors'].items()])]
    parts += ['## Open questions', '\n'.join(f"- {q}: {x['question']}" for q, x in led['questions'].items()
                                             if x['answer'] is None) or '_None._']
    parts += ['## Gaps', '\n'.join(f'- {g}' for g in gaps) or '_None._']
    return '\n\n'.join(parts) + '\n'


def render_ledger(led, gaps, errors):
    findings = led['findings']
    confirmed = {f: x for f, x in findings.items() if x['status'] == 'confirmed'}
    parts = [f"# {led['title']}: ledger", f"Opened {led['opened']} UTC. Generated from `ledger.json` at every write; every claim "
             f"cites evidence.", f"**Status:** {progress(led)}.",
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
    superseded = {f: x for f, x in findings.items() if x['status'] == 'superseded'}
    parts += ['## Superseded claims', table(['Id', 'Claim', 'Replaced by', 'Note'],
                                            [(f, x['claim'], x['superseded']['by'], x['superseded']['note'])
                                             for f, x in superseded.items()])]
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
