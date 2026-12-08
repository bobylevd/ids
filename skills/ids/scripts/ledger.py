"""Investigation ledger: the only state of an investigation. Only this script writes <work>/ledger.json.

Records: units (questions with a state), evidence (a real tool call and values that code reads from its saved output),
actors, findings (candidate, then confirmed or rejected by a different agent with evidence and a reason), questions to
the user, report sections (the lead's text for people; each cited finding is confirmed). Every write takes a lock and checks every invariant; a write that breaks one is refused.
Usage: ledger.py <command> <work dir> [options]. Run ledger.py <command> --help.
"""
import argparse
import contextlib
import fcntl
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import report  # noqa: E402

KINDS = ('focus', 'actor', 'pivot', 'impact', 'first-seen', 'still-active', 'cause', 'side')
REQUIRED = ('pivot', 'impact', 'first-seen', 'still-active')
UNIT_STATES = ('planned', 'in_progress', 'covered', 'blocked', 'deferred', 'out_of_scope')
REASONED = ('blocked', 'deferred', 'out_of_scope')
ACTOR_STATES = ('suspected', 'confirmed', 'rejected')
FINDING_KINDS = ('what', 'who', 'impact', 'cause', 'first-seen', 'still-active')
FINDING_STATES = ('candidate', 'confirmed', 'rejected', 'superseded')
REOPENABLE = ('in_progress', 'blocked', 'deferred', 'out_of_scope')
SECTION_CHARS = 2000
INDICATORS = ('ip', 'cidr', 'ua', 'ja4', 'host', 'path', 'player', 'operator', 'email_domain', 'order')


class Refused(Exception):
    pass


def stamp():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def empty(title, alert, pack, env):
    return {'title': title, 'alert': alert, 'pack': pack, 'env': env, 'opened': stamp(), 'units': {}, 'evidence': {}, 'actors': {},
            'findings': {}, 'questions': {}, 'report': {}, 'closed': None}


def calls(work):
    path = work / 'tool-calls.jsonl'
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return {row['call']: row for row in rows}


def output(work, call):
    return json.loads((work / 'calls' / f'{call}.json').read_text())


PATH_PART = re.compile(r'\[([^=\]]+)=([^\]]*)\]|"([^"]+)"|([^.\["]+)')


def pick(envelope, path):
    """Read one value from a tool envelope by a dotted path, for example result.top_ips.0.ip. A key that holds a dot goes
    in double quotes (result.value."r9bet.io".requests). [column=value] takes the one row of a list with that value
    (result.rows.[hour=2026-11-17 19].requests)."""
    value = envelope
    for column, wanted, quoted, plain in PATH_PART.findall(path):
        if column:
            rows = [row for row in value if str(row[column]) == wanted]
            if len(rows) != 1:
                raise KeyError(f'{len(rows)} rows have {column}={wanted}')
            value = rows[0]
        else:
            part = quoted or plain
            value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def new_id(records, prefix):
    return f'{prefix}{len(records) + 1}'


def check(work, led):
    """Every invariant of the ledger. Returns a list of errors; an empty list means valid."""
    errors = []
    known = calls(work)
    for uid, unit in led['units'].items():
        state, owner = unit['status'], unit['owner']
        if unit['kind'] not in KINDS or state not in UNIT_STATES:
            errors.append(f'{uid}: kind or status not allowed')
        if unit['actor'] and unit['actor'] not in led['actors']:
            errors.append(f"{uid}: actor {unit['actor']} does not exist")
        if unit['origin'] not in ('lead', 'user') and unit['origin'] not in led['units']:
            errors.append(f"{uid}: origin {unit['origin']} is not lead, user or a unit")
        if state == 'planned' and (owner or unit['reason']):
            errors.append(f'{uid}: planned has no owner or reason')
        if state == 'in_progress' and not owner:
            errors.append(f'{uid}: in_progress needs an owner')
        if state == 'covered' and not (owner and unit['evidence'] and unit['answer']):
            errors.append(f'{uid}: covered needs an owner, an answer and evidence')
        if state in REASONED and not unit['reason']:
            errors.append(f'{uid}: {state} needs a reason')
        for eid in unit['evidence']:
            if eid not in led['evidence']:
                errors.append(f'{uid}: evidence {eid} does not exist')
    for eid, ev in led['evidence'].items():
        call = known.get(ev['call'])
        if call is None:
            errors.append(f"{eid}: tool call {ev['call']} is not in tool-calls.jsonl")
        elif call['error'] or call['tool'] != ev['tool']:
            errors.append(f"{eid}: tool call {ev['call']} failed or is not {ev['tool']}")
        if ev['unit'] not in led['units']:
            errors.append(f"{eid}: unit {ev['unit']} does not exist")
        if call is not None:
            saved = output(work, ev['call'])
            for name, item in ev['values'].items():
                if pick(saved, item['path']) != item['value']:
                    errors.append(f"{eid}: value {name} differs from the saved output of {ev['call']}")
    for aid, actor in led['actors'].items():
        if actor['status'] not in ACTOR_STATES:
            errors.append(f'{aid}: status not allowed')
        if not any(actor['indicators'].values()):
            errors.append(f'{aid}: an actor needs at least one indicator')
        if actor['status'] == 'confirmed' and not any(
                f['actor'] == aid and f['status'] == 'confirmed' for f in led['findings'].values()):
            errors.append(f'{aid}: confirmed actor needs a confirmed finding')
    for fid, finding in led['findings'].items():
        if finding['kind'] not in FINDING_KINDS or finding['status'] not in FINDING_STATES:
            errors.append(f'{fid}: kind or status not allowed')
        if finding['actor'] and finding['actor'] not in led['actors']:
            errors.append(f"{fid}: actor {finding['actor']} does not exist")
        if not finding['evidence'] or any(e not in led['evidence'] for e in finding['evidence']):
            errors.append(f'{fid}: needs evidence that exists')
        if finding['status'] != 'candidate':
            errors += verdict_errors(fid, finding, led)
    for name, section in led['report'].items():
        if name not in report.SECTIONS:
            errors.append(f'report {name}: section not allowed')
        if len(section['text']) > SECTION_CHARS:
            errors.append(f'report {name}: longer than {SECTION_CHARS} characters; keep the detail in the findings')
        errors += [f'report {name}: {fid} is not a confirmed finding' for fid in sorted(cited(section['text']))
                   if led['findings'].get(fid, {}).get('status') != 'confirmed']
        known = numbers(led['alert']).union(*(finding_numbers(led, led['findings'][fid]) for fid in cited(section['text'])
                                              if fid in led['findings']))
        unknown = numbers(re.sub(r'\b[A-Z]\d+\b', '', section['text'])) - known
        if unknown:
            errors.append(f"report {name}: numbers {', '.join(sorted(unknown, key=int))} are not in the alert or in a finding "
                          f"that the section cites")
    return errors


def numbers(text):
    return {str(int(n)) for n in re.findall(r'\d+', text)}


def finding_numbers(led, finding):
    """Every number a section can take from a finding: its claim and the picked values of its evidence and verdict."""
    evidence = finding['evidence'] + (finding['verify']['evidence'] if finding['verify'] else [])
    picked = [str(item['value']) for e in evidence if e in led['evidence'] for item in led['evidence'][e]['values'].values()]
    return numbers(' '.join([finding['claim'], *picked]))


def cited(text):
    return set(re.findall(r'\bF\d+\b', text))


def verdict_errors(fid, finding, led):
    """A verdict comes from an agent other than the ones that found it, cites evidence, and gives a reason."""
    verify = finding['verify']
    if not verify or not verify['evidence'] or any(e not in led['evidence'] for e in verify['evidence']):
        return [f'{fid}: a verdict needs evidence that exists']
    errors = [] if verify['note'] else [f'{fid}: a verdict needs a reason']
    if verify['by'] in {led['evidence'][e]['by'] for e in finding['evidence']}:
        errors.append(f'{fid}: the verifier must differ from the agents that found it')
    return errors


@contextlib.contextmanager
def edit(work):
    path = work / 'ledger.json'
    with open(work / '.ledger.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        led = json.loads(path.read_text())
        yield led
        errors = check(work, led)
        if errors:
            raise Refused('refused, the ledger stays unchanged:\n' + '\n'.join(errors))
        path.write_text(json.dumps(led, indent=1) + '\n')
        write_pages(work, led)


def gaps(led):
    """Coverage the investigation still owes: units missing per active actor, open work, and report text."""
    out = []
    for aid, actor in led['actors'].items():
        if actor['status'] == 'rejected':
            continue
        have = {u['kind'] for u in led['units'].values() if u['actor'] == aid}
        out += [f'{aid} ({actor["label"]}): no {kind} unit' for kind in REQUIRED if kind not in have]
    out += [f"{fid}: candidate, not verified" for fid, f in led['findings'].items() if f['status'] == 'candidate']
    out += [f"{qid}: question to the user is open" for qid, q in led['questions'].items() if q['answer'] is None]
    out += [f'report: no {name} section' for name in report.SECTIONS if name not in led['report']]
    in_report = set().union(*(cited(s['text']) for s in led['report'].values()))
    out += [f'{fid}: confirmed, not in the report' for fid, f in led['findings'].items()
            if f['status'] == 'confirmed' and fid not in in_report]
    return out


def write_pages(work, led):
    """Both pages follow the ledger: every write regenerates them, so the user can read them during the investigation."""
    (work / 'report.md').write_text(report.render_report(led, gaps(led)))
    (work / 'ledger.md').write_text(report.render_ledger(led, gaps(led), check(work, led)))


def cmd_init(a):
    a.work.mkdir(parents=True, exist_ok=True)
    path = a.work / 'ledger.json'
    if path.exists():
        raise Refused(f'{path} exists; continue it')
    pack = a.pack.resolve()
    if not ((pack / 'sources').is_dir() and (pack / 'tools' / 'facts.py').is_file()):
        raise Refused(f'{pack} has no sources/ or tools/facts.py: give the project pack (<project>/.agents/ids)')
    tools = subprocess.run([sys.executable, str(Path(__file__).with_name('ids.py')), '--help'], capture_output=True, text=True,
                           env={**os.environ, 'IDS_PACK': str(pack), 'IDS_ENV': a.env})
    if tools.returncode:
        raise Refused(f'the tools of {pack} do not load with --env {a.env}: {tools.stderr.strip().splitlines()[-1]}')
    led = empty(a.title, Path(a.alert).read_text(), str(pack), a.env)
    path.write_text(json.dumps(led, indent=1) + '\n')
    write_pages(a.work, led)
    return {'ledger': str(path), 'report': str(a.work / 'report.md')}


def cmd_unit(a):
    with edit(a.work) as led:
        uid = new_id(led['units'], 'U')
        led['units'][uid] = {'question': a.question, 'kind': a.kind, 'actor': a.actor, 'origin': a.origin,
                             'status': 'planned', 'owner': None, 'answer': None, 'evidence': [], 'reason': None,
                             'opened': stamp()}
        led['closed'] = None
    return {'unit': uid}


def cmd_start(a):
    with edit(a.work) as led:
        for uid in a.units:
            unit = led['units'][uid]
            if unit['status'] != 'planned':
                raise Refused(f"{uid} is {unit['status']}, not planned")
            unit.update(status='in_progress', owner=a.owner)
    return {'started': a.units, 'owner': a.owner}


def cmd_evidence(a):
    with edit(a.work) as led:
        call = calls(a.work).get(a.call)
        if call is None:
            raise Refused(f'tool call {a.call} is not in tool-calls.jsonl')
        eid = new_id(led['evidence'], 'E')
        saved = output(a.work, a.call)
        values = {}
        for item in a.pick:
            name, path = item.split('=', 1)
            try:
                values[name] = {'path': path, 'value': pick(saved, path)}
            except (KeyError, IndexError, ValueError, TypeError):
                raise Refused(f'{path} is not in the output of {a.call}')
        led['evidence'][eid] = {'call': a.call, 'tool': call['tool'], 'args': call['args'], 'unit': a.unit,
                                'by': a.by, 'summary': a.summary, 'values': values}
        if eid not in led['units'][a.unit]['evidence']:
            led['units'][a.unit]['evidence'].append(eid)
    return {'evidence': eid}


def cmd_close(a):
    with edit(a.work) as led:
        unit = led['units'][a.unit]
        if unit['status'] != 'in_progress':
            raise Refused(f"{a.unit} is {unit['status']}, not in_progress")
        unit.update(status=a.status, answer=a.answer, reason=a.reason, closed=stamp())
    return {'unit': a.unit, 'status': a.status}


def cmd_reopen(a):
    with edit(a.work) as led:
        unit = led['units'][a.unit]
        if unit['status'] not in REOPENABLE:
            raise Refused(f"{a.unit} is {unit['status']}, not one of {', '.join(REOPENABLE)}")
        unit.update(status='planned', owner=None, reason=None)
        led['closed'] = None
    return {'unit': a.unit, 'status': 'planned'}


def cmd_defer(a):
    with edit(a.work) as led:
        unit = led['units'][a.unit]
        if unit['status'] != 'planned':
            raise Refused(f"{a.unit} is {unit['status']}, not planned")
        unit.update(status=a.status, reason=a.reason)
    return {'unit': a.unit, 'status': a.status}


def indicators(a):
    return {name: getattr(a, name) for name in INDICATORS if getattr(a, name)}


def cmd_actor(a):
    with edit(a.work) as led:
        aid = a.id or new_id(led['actors'], 'A')
        actor = led['actors'].setdefault(aid, {'label': a.label, 'status': 'suspected',
                                                'indicators': {name: [] for name in INDICATORS}})
        actor['label'] = a.label or actor['label']
        actor['status'] = a.status or actor['status']
        for name, values in indicators(a).items():
            actor['indicators'][name] = sorted(set(actor['indicators'][name]) | set(values))
        for item in a.drop:
            name, value = item.split('=', 1)
            if value not in actor['indicators'].get(name, []):
                raise Refused(f'{aid} has no {name} {value}')
            actor['indicators'][name].remove(value)
    return {'actor': aid}


def cmd_finding(a):
    with edit(a.work) as led:
        fid = new_id(led['findings'], 'F')
        led['findings'][fid] = {'actor': a.actor, 'kind': a.kind, 'claim': a.claim, 'when': a.when,
                                'evidence': a.evidence, 'status': 'candidate', 'verify': None, 'created': stamp()}
    return {'finding': fid}


def cmd_verify(a):
    with edit(a.work) as led:
        finding = led['findings'][a.finding]
        if finding['status'] != 'candidate':
            raise Refused(f"{a.finding} is {finding['status']}, not candidate")
        finding.update(status=a.verdict, verify={'by': a.by, 'evidence': a.evidence, 'note': a.note, 'at': stamp()})
    return {'finding': a.finding, 'status': a.verdict}


def cmd_supersede(a):
    with edit(a.work) as led:
        old, new = led['findings'][a.finding], led['findings'][a.by_finding]
        if old['status'] != 'confirmed' or new['status'] != 'confirmed':
            raise Refused(f'{a.finding} and {a.by_finding} must both be confirmed')
        old.update(status='superseded', superseded={'by': a.by_finding, 'note': a.note, 'at': stamp()})
    return {'finding': a.finding, 'status': 'superseded', 'by': a.by_finding}


def cmd_finish(a):
    with edit(a.work) as led:
        waiting = [uid for uid, u in led['units'].items() if u['status'] in ('planned', 'in_progress')]
        missing = [name for name in report.SECTIONS if name not in led['report']]
        if waiting or missing:
            raise Refused(f"open units: {', '.join(waiting) or 'none'}; report sections not written: {', '.join(missing) or 'none'}")
        led['closed'] = stamp()
    return {'closed': led['closed']}


def cmd_ask(a):
    with edit(a.work) as led:
        qid = new_id(led['questions'], 'Q')
        led['questions'][qid] = {'question': a.question, 'unit': a.unit, 'answer': None}
    return {'question': qid}


def cmd_answer(a):
    with edit(a.work) as led:
        led['questions'][a.question]['answer'] = a.answer
    return {'question': a.question}


def cmd_section(a):
    with edit(a.work) as led:
        led['report'][a.name] = {'text': a.text.strip(), 'at': stamp()}
    return {'section': a.name}


def cmd_papercut(a):
    record = {'at': stamp(), 'by': a.by, 'kind': a.kind, 'text': a.text, 'call': a.call}
    with open(a.work / 'papercuts.jsonl', 'a') as handle:
        handle.write(json.dumps(record) + '\n')
    return {'papercut': record}


def cmd_status(a):
    led = json.loads((a.work / 'ledger.json').read_text())
    units = led['units'].items()
    return {'open': {uid: {k: u[k] for k in ('kind', 'actor', 'status', 'owner', 'question')}
                     for uid, u in units if u['status'] in ('planned', 'in_progress')},
            'counts': {s: sum(u['status'] == s for _, u in units) for s in UNIT_STATES},
            'actors': {aid: {'label': x['label'], 'status': x['status']} for aid, x in led['actors'].items()},
            'gaps': gaps(led), 'errors': check(a.work, led)}


def cmd_show(a):
    led = json.loads((a.work / 'ledger.json').read_text())
    tables = ('units', 'evidence', 'actors', 'findings', 'questions')
    return {i: next(led[t][i] for t in tables if i in led[t]) for i in a.ids}


def cmd_report(a):
    led = json.loads((a.work / 'ledger.json').read_text())
    write_pages(a.work, led)
    return {'report': str(a.work / 'report.md'), 'ledger': str(a.work / 'ledger.md')}


def parser():
    root = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = root.add_subparsers(dest='command', required=True)

    def command(name, func, help_text, *args):
        p = sub.add_parser(name, help=help_text, description=help_text)
        p.add_argument('work', type=Path, help='investigation folder (IDS_WORKDIR)')
        for flags, kwargs in args:
            p.add_argument(*flags, **kwargs)
        p.set_defaults(func=func)

    def opt(*flags, **kwargs):
        return flags, kwargs

    many = {'nargs': '+'}
    command('init', cmd_init, 'Start a ledger.', opt('--title', required=True), opt('--alert', required=True, help='file with the alert'),
            opt('--pack', required=True, type=Path, help='project pack <project>/.agents/ids (sources/, tools/); every agent uses it'),
            opt('--env', required=True, help='environment the incident is in, for example prod or dev; every tool call uses it'))
    command('unit', cmd_unit, 'Plan one question.', opt('--question', required=True), opt('--kind', required=True, choices=KINDS),
            opt('--actor'), opt('--origin', default='lead', help='lead, user, or the unit it came from'))
    command('start', cmd_start, 'An agent takes planned units.', opt('units', nargs='+'), opt('--owner', required=True))
    command('evidence', cmd_evidence, 'Attach one tool call as evidence to a unit.', opt('--unit', required=True),
            opt('--call', required=True, help='call id from the tool envelope log'), opt('--by', required=True),
            opt('--summary', required=True),
            opt('--pick', action='append', default=[],
                help='name=path into the tool output: requests=result.requests, n=result.value."r9bet.io".n, '
                     'c=result.rows.[hour=2026-11-17 19].c'))
    command('close', cmd_close, 'Finish an in-progress unit.', opt('unit'), opt('--status', required=True, choices=('covered', 'blocked')),
            opt('--answer'), opt('--reason'))
    command('reopen', cmd_reopen, 'Put a blocked, deferred, out-of-scope or in-progress unit back to planned.', opt('unit'))
    command('defer', cmd_defer, 'Set a planned unit aside with a reason.', opt('unit'),
            opt('--status', required=True, choices=('deferred', 'out_of_scope')), opt('--reason', required=True))
    command('actor', cmd_actor, 'Add an actor, or add and remove indicators of it.', opt('--id'), opt('--label'),
            opt('--status', choices=ACTOR_STATES),
            opt('--drop', action='append', default=[], help='remove one indicator, kind=value, e.g. ip=1.2.3.4'),
            *[opt(f"--{name.replace('_', '-')}", dest=name, **many) for name in INDICATORS])
    command('finding', cmd_finding, 'Add a candidate finding.', opt('--kind', required=True, choices=FINDING_KINDS), opt('--claim', required=True),
            opt('--actor'), opt('--when', help='UTC time the finding is about'), opt('--evidence', required=True, **many))
    command('verify', cmd_verify, 'Verifier verdict on a candidate finding.', opt('finding'),
            opt('--verdict', required=True, choices=('confirmed', 'rejected')), opt('--by', required=True),
            opt('--evidence', required=True, **many), opt('--note', required=True))
    command('supersede', cmd_supersede, 'Replace a confirmed finding that is wrong by a newer confirmed finding.', opt('finding'),
            opt('--by-finding', required=True, help='the confirmed finding that replaces it'), opt('--note', required=True))
    command('finish', cmd_finish, 'Close the investigation: no open units, every report section written.')
    command('ask', cmd_ask, 'Record a question to the user.', opt('--question', required=True), opt('--unit'))
    command('answer', cmd_answer, 'Record the user answer.', opt('question'), opt('--answer', required=True))
    command('section', cmd_section, 'Write one section of report.md, the page for people. It replaces the section.',
            opt('name', choices=tuple(report.SECTIONS)),
            opt('--text', required=True, help='short markdown; cite confirmed findings by id, for example (F3)'))
    command('papercut', cmd_papercut, 'Record a tool problem: a missing tool, a wrong or confusing output, a slow source.',
            opt('--kind', required=True, choices=('missing-tool', 'wrong-output', 'confusing-output', 'slow', 'source-error')),
            opt('--text', required=True), opt('--by', required=True), opt('--call', help='call id, when one tool call shows it'))
    command('status', cmd_status, 'Open units, counts, actors, gaps and invariant errors.')
    command('show', cmd_show, 'Show records by id.', opt('ids', nargs='+'))
    command('report', cmd_report, 'Write report.md and ledger.md again (every ledger write already does).')
    return root


def main():
    args = parser().parse_args()
    try:
        out, code = args.func(args), 0
    except (Refused, KeyError) as exc:
        out, code = {'error': str(exc).strip("'")}, 1
    print(json.dumps(out, indent=1))
    sys.exit(code)


if __name__ == '__main__':
    main()
