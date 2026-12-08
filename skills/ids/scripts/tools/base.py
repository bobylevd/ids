"""Shared base of the tools: SQL on a source, coverage notes, bounded output, call log.

No query time cap: each tool builds its SQL to use the table indexes, so answers are fast. facts is the pack's module.
"""
import ipaddress
import json
import os
import re
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from tools import facts

STAMP = '%Y-%m-%d %H:%M:%S'


class SourceError(Exception):
    pass


@dataclass
class Tool:
    name: str
    help: str
    run: object
    args: list = field(default_factory=list)


def arg(*flags, **kwargs):
    """One option of a tool. A multi-value option can repeat, so --flag=value works for a value that starts with -."""
    if kwargs.get('nargs') == '+':
        kwargs['action'] = 'extend'
    return flags, kwargs


def lit(value):
    return "'" + str(value).replace('\\', '\\\\').replace("'", "\\'") + "'"


def lits(values):
    return '(' + ', '.join(lit(v) for v in values) + ')'


def window(column, args):
    return f'{column} >= {lit(args.start)} AND {column} < {lit(args.end)}'


def fingerprint(args):
    return f'userAgent = {lit(args.ua)} AND startsWith(ja4, {lit(args.ja4)})'


UNITS = {'s': 'SECOND', 'm': 'MINUTE', 'h': 'HOUR', 'd': 'DAY'}


def interval(text):
    match = re.fullmatch(r'(\d+)([smhd])', text)
    if not match:
        raise SourceError(f'--interval {text}: use a number and one of s, m, h, d, for example 1m')
    return f'INTERVAL {match.group(1)} {UNITS[match.group(2)]}'


EXPAND_MAX = 1024


def ip_filter(column, values):
    """Match exact IPs (IPv4 or IPv6 in any form) and CIDR ranges, for example 2a09:bac5::/32 or 10.0.0.0/8.

    Exact IPs become one IN list, which bloom filters on IP columns can use. IPv4 ranges of up to EXPAND_MAX addresses
    (/22 or smaller) are written out as exact IPs for the same reason; larger and IPv6 ranges scan the window.
    A value that is not an IP (empty, a host name) matches nothing.
    """
    exact, ranges = set(), []
    for value in values:
        if '/' in value:
            network = ipaddress.ip_network(value, strict=False)
            if network.version == 4 and network.num_addresses <= EXPAND_MAX:
                exact |= {str(address) for address in network}
            else:
                ranges.append(value)
        else:
            exact |= set(address_forms(value))
    safe = f"if(isIPv4String({column}) OR isIPv6String({column}), {column}, '::')"
    parts = ([f'{column} IN {lits(sorted(exact))}'] if exact else []) + [f'isIPAddressInRange({safe}, {lit(v)})' for v in ranges]
    return '(' + ' OR '.join(parts) + ')'


def address_forms(value):
    """Spellings of one IP as stores keep them: IPv4 one form; IPv6 compressed, exploded, and eight groups without
    leading zeros (Java: 2001:db8:de:0:0:0:6f82:7ed8)."""
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError as exc:
        raise SourceError(f'not an IP address: {value}') from exc
    if address.version == 4:
        return [str(address)]
    groups = ':'.join(f'{int(group, 16):x}' for group in address.exploded.split(':'))
    return sorted({address.compressed, address.exploded, groups})


def parse(stamp):
    return datetime.strptime(stamp[:19], STAMP)


def fmt(moment):
    return moment.strftime(STAMP)


def mask(text):
    text = re.sub(r'[\w.+-]+@([\w-]+\.[\w.-]+)', r'***@\1', text)
    return re.sub(r'(?<![\d-])(?!\d{4}-\d\d-\d\d)\+?\d[\d\s-]{8,}\d', '<phone>', text)


class Ctx:
    """One tool call: runs queries, keeps the call record, writes the full result."""

    def __init__(self, tool, args, cap=True):
        self.tool = tool
        self.cap = cap
        self.args = args
        self.sources = Path(os.environ['IDS_PACK']) / 'sources'
        self.workdir = Path(os.environ['IDS_WORKDIR'])
        self.call_id = f"{facts.now():%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
        self.queries = 0
        self.coverage = []

    def sql(self, source, query, limit_s=None):
        """Run one SELECT. Tools pass no limit (their SQL uses the indexes); the raw sql tool passes one."""
        self.queries += 1
        settings = ' SETTINGS output_format_json_validate_utf8 = 1' + (f', max_execution_time = {limit_s}' if limit_s else '')
        run = subprocess.run([str(self.sources / f'{source}.sh'), query + settings + ' FORMAT JSONEachRow'],
                             capture_output=True, text=True)
        if run.returncode:
            error = run.stderr.strip()[:500]
            raise SourceError(f'{source}: {error}')
        return [json.loads(line) for line in run.stdout.splitlines()]

    def pg(self, database, query, limit_s=0):
        """One read-only SELECT on a Postgres database (client-service, payment-gate, user-service, wallet-service).
        limit_s 0 means no statement limit; the raw sql tool passes one."""
        self.queries += 1
        run = subprocess.run([str(self.sources / 'pg.sh'), database, query, str(limit_s)], capture_output=True, text=True)
        if run.returncode:
            error = run.stderr.strip()[:500]
            raise SourceError(f'pg {database}: {error}')
        return [json.loads(line) for line in run.stdout.splitlines()]

    def windowed(self, source, table, build, start, end, limit_s=None):
        """Run build(start, end) once. Add the coverage notes of the table, and a note when the table has no rows at all
        in the window (then an empty answer means missing data, not no activity)."""
        self.coverage += facts.coverage(source, start, table)
        rows = self.sql(source, build(start, end), limit_s)
        if not rows:
            column = facts.TIME_COLUMN[table]
            held = self.sql(source, f'SELECT 1 AS held FROM {table} WHERE {column} >= {lit(start)} AND {column} < {lit(end)} LIMIT 1')
            if not held:
                self.coverage.append(f'{source} {table} has no rows at all in {start} - {end}: '
                                     'an empty answer here means missing data, not no activity')
        return rows

    def bound(self, name, rows, limit):
        """Keep the first `limit` rows in the answer and write all rows to a file. A call from code mode keeps all rows."""
        if not self.cap or len(rows) <= limit:
            return {name: rows}
        path = self.workdir / 'results' / f'{self.call_id}-{name}.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(json.dumps(r) + '\n' for r in rows))
        return {name: rows[:limit], f'{name}_total': len(rows), f'{name}_file': str(path)}

    def log(self, seconds, out, error):
        record = {'at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'call': self.call_id, 'tool': self.tool,
                  'args': self.args, 'seconds': round(seconds, 2), 'queries': self.queries,
                  'out_bytes': len(out), 'error': error}
        with (self.workdir / 'tool-calls.jsonl').open('a') as handle:
            handle.write(json.dumps(record) + '\n')


def execute(tool, args, cap=True):
    ctx = Ctx(tool.name, {k: v for k, v in vars(args).items() if k != 'tool'}, cap)
    started = time.time()
    try:
        result = tool.run(ctx, args)
        envelope = {'tool': tool.name, 'call': ctx.call_id, 'result': result}
        if ctx.coverage:
            envelope['coverage'] = sorted(set(ctx.coverage))
        error = None
    except SourceError as exc:
        envelope = {'tool': tool.name, 'call': ctx.call_id, 'error': str(exc)}
        error = str(exc)
    out = json.dumps(envelope, separators=(',', ':'), default=str)
    saved = ctx.workdir / 'calls' / f'{ctx.call_id}.json'
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_text(out)
    ctx.log(time.time() - started, out, error)
    return out, error is None
