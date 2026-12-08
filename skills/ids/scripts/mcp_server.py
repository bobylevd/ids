"""MCP server (stdio) for the ids team. Investigators and verifiers have no shell: these tools are all they can run.

Tools: ids_help, ids_run (one ids tool), ids_code (one Python script that calls ids tools, code_mode.py), ids_file (read a
file in the work dir), ledger (one ledger command). Every call names a work dir that holds a ledger;
ids_help and ids_run use the project pack and environment the lead recorded in that ledger at init. Lead-only actions are refused here:
`--athena`, `ledger init` and `ledger section`.
"""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
IDS, CODE, LEDGER = HERE / 'ids.py', HERE / 'code_mode.py', HERE / 'ledger.py'
TIMEOUT = 3600
FILE_LINES = 500
LEAD_ONLY_ARGS = {'--athena'}
LEAD_ONLY_COMMANDS = {'init', 'section'}
STRINGS = {'type': 'array', 'items': {'type': 'string'}}
TOOLS = [
    {'name': 'ids_help', 'description': 'List the ids tools, or the arguments of one tool.',
     'inputSchema': {'type': 'object', 'required': ['work'],
                     'properties': {'work': {'type': 'string'}, 'tool': {'type': 'string'}}}},
    {'name': 'ids_run', 'description': 'Run one ids tool. Returns its JSON envelope with the call id to cite as evidence.',
     'inputSchema': {'type': 'object', 'required': ['work', 'tool', 'args'],
                     'properties': {'work': {'type': 'string', 'description': 'investigation folder (holds ledger.json)'},
                                    'tool': {'type': 'string'}, 'args': STRINGS}}},
    {'name': 'ids_code', 'description': (
        'Run one Python script that calls ids tools as functions and returns only its last expression: use it for '
        'loops (days, IPs, players), joins between tools and filters on large results. `import ids`, then for example '
        "ids.cf_ip(ip=['1.2.3.4'], start='2026-11-20 00:00:00', end='2026-11-21 00:00:00'): keyword names are the "
        'tool options with _ for -, a list fills a multi-value option, True sets a flag. Each function returns the '
        'full result (no row cap); a failed call raises RuntimeError. Python subset (Monty): json, re, datetime, '
        'collections, itertools, statistics, math; no files, network or other imports. At most 30 tool calls and '
        '600 s per script. Return a dict keyed by a value (hour, IP, id), not a list, so evidence picks by key; '
        'picks split on dots, so write IP keys with _ (1_2_3_4). '
        'The envelope holds the call id to cite as evidence (tool code) and the ids of the inner calls.'),
     'inputSchema': {'type': 'object', 'required': ['work', 'code'],
                     'properties': {'work': {'type': 'string', 'description': 'investigation folder (holds ledger.json)'},
                                    'code': {'type': 'string', 'description': 'the Python script'}}}},
    {'name': 'ids_file', 'description': 'Read lines of a file inside the work dir, for example a capped result listed in a '
                                        'tool envelope as *_file (results/...jsonl). Returns at most 500 lines per call.',
     'inputSchema': {'type': 'object', 'required': ['work', 'path'],
                     'properties': {'work': {'type': 'string'}, 'path': {'type': 'string'},
                                    'offset': {'type': 'integer', 'description': 'first line, 0-based'},
                                    'limit': {'type': 'integer', 'description': 'lines, at most 500'}}}},
    {'name': 'ledger', 'description': 'Run one ledger command (start, evidence, close, actor, finding, verify, status, '
                                      'show, papercut, ...) on the investigation folder.',
     'inputSchema': {'type': 'object', 'required': ['work', 'command', 'args'],
                     'properties': {'work': {'type': 'string'}, 'command': {'type': 'string'}, 'args': STRINGS}}},
]


class Denied(Exception):
    pass


def work_dir(text):
    work = Path(text).resolve()
    if not (work / 'ledger.json').is_file():
        raise Denied(f'{work} is not an investigation folder: it has no ledger.json')
    return work


def strings(values):
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise Denied('args must be a list of strings')
    return values


def run(cmd, env=None, script=''):
    out = subprocess.run([sys.executable, *cmd], input=script, capture_output=True, text=True, timeout=TIMEOUT,
                         env={**os.environ, **(env or {})})
    return (out.stdout or out.stderr).strip(), out.returncode != 0


def pack_env(work):
    led = json.loads((work / 'ledger.json').read_text())
    return {'IDS_PACK': led['pack'], 'IDS_ENV': led['env']}


def call(name, params):
    if name == 'ids_help':
        env = pack_env(work_dir(params['work']))
        return run([str(IDS), params['tool'], '--help'] if params.get('tool') else [str(IDS), '--help'], env)
    if name == 'ids_run':
        args = strings(params['args'])
        if LEAD_ONLY_ARGS & set(args):
            raise Denied(f"{', '.join(sorted(LEAD_ONLY_ARGS & set(args)))}: only the lead runs this")
        work = work_dir(params['work'])
        return run([str(IDS), params['tool'], *args], {**pack_env(work), 'IDS_WORKDIR': str(work)})
    if name == 'ids_code':
        work = work_dir(params['work'])
        return run([str(CODE)], {**pack_env(work), 'IDS_WORKDIR': str(work)}, params['code'])
    if name == 'ids_file':
        work = work_dir(params['work'])
        path = (work / params['path']).resolve()
        if work not in path.parents or not path.is_file():
            raise Denied(f"{params['path']} is not a file inside {work}")
        offset, limit = int(params.get('offset', 0)), min(int(params.get('limit', 200)), FILE_LINES)
        lines = path.read_text(errors='replace').splitlines()
        part = lines[offset:offset + limit]
        return json.dumps({'path': str(path), 'lines_total': len(lines), 'offset': offset, 'lines': part}), False
    if name == 'ledger':
        if params['command'] in LEAD_ONLY_COMMANDS:
            raise Denied(f"ledger {params['command']}: only the lead runs this")
        work = work_dir(params['work'])
        return run([str(LEDGER), params['command'], str(work), *strings(params['args'])])
    raise Denied(f'unknown tool {name}')


def respond(request):
    method, rid = request.get('method'), request.get('id')
    if method == 'initialize':
        result = {'protocolVersion': request['params'].get('protocolVersion', '2025-06-18'),
                  'capabilities': {'tools': {}}, 'serverInfo': {'name': 'ids', 'version': '4.0.0'}}
    elif method == 'tools/list':
        result = {'tools': TOOLS}
    elif method == 'tools/call':
        try:
            text, failed = call(request['params']['name'], request['params'].get('arguments', {}))
        except (Denied, KeyError, subprocess.TimeoutExpired) as exc:
            text, failed = f'refused: {exc}', True
        result = {'content': [{'type': 'text', 'text': text}], 'isError': failed}
    elif method == 'ping':
        result = {}
    elif rid is None:
        return None
    else:
        return {'jsonrpc': '2.0', 'id': rid, 'error': {'code': -32601, 'message': f'unknown method {method}'}}
    return {'jsonrpc': '2.0', 'id': rid, 'result': result}


WRITE = threading.Lock()


def answer(request):
    reply = respond(request)
    if reply is not None:
        with WRITE:
            sys.stdout.write(json.dumps(reply) + '\n')
            sys.stdout.flush()


def main():
    """Each request runs in its own thread: agents share this server, and one slow query must not block the others."""
    for line in sys.stdin:
        if line.strip():
            threading.Thread(target=answer, args=(json.loads(line),), daemon=True).start()


if __name__ == '__main__':
    main()
