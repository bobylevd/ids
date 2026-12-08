"""Code mode: run one Python script that calls the ids tools as functions, and return only what the script returns.

Usage: code_mode.py < script.py   (environment as for ids.py: IDS_PACK, IDS_ENV, IDS_WORKDIR, IDS_NOW)
The script runs in Monty (pydantic-monty): a Python subset with json, re, datetime, collections, statistics and other
standard modules, and no files, network, environment or subprocesses. `import ids` gives one function per tool:
ids.cf_ip(ip=['1.2.3.4'], start='...', end='...') runs cf-ip and returns its full result, with no row cap. Keyword names
are the tool options with _ for -; a list fills a multi-value option; True sets a flag. A failed tool call raises
RuntimeError in the script. The value of the last expression is the answer.

The script is one tool call named `code`: tool-calls.jsonl logs its code and the call ids of the tool calls it made,
and every inner call is logged as usual. Evidence cites the code call and picks from its result; the saved call holds
the whole value, also when the reply shows only a preview.
"""
import contextlib
import io
import json
import sys
import time
from pathlib import Path

import pydantic_monty

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ids  # noqa: E402
from tools.base import Ctx, SourceError, execute  # noqa: E402

MAX_CALLS = 30
MAX_SECONDS = 600
SANDBOX_SECONDS = 60
MAX_MEMORY = 500_000_000
RESULT_BYTES = 20_000
PRINT_CHARS = 5_000
LEAD_ONLY_ARGS = {'athena'}


class Session:
    """The tool functions of one script: argument check, call and time budget, inner call ids."""

    def __init__(self):
        self.found = ids.registry()
        self.parser = ids.parser(self.found)
        self.calls = []
        self.coverage = []
        self.started = time.time()

    def argv(self, name, options):
        argv = [name]
        for key, value in options.items():
            if key in LEAD_ONLY_ARGS:
                raise ValueError(f'{name}: --{key} is for the lead only')
            flag = '--' + key.replace('_', '-')
            if value is None or value is False:
                continue
            if value is True:
                argv.append(flag)
            elif isinstance(value, (list, tuple)):
                argv += [f'{flag}={item}' for item in value]
            else:
                argv.append(f'{flag}={value}')
        return argv

    def run(self, name, options):
        if len(self.calls) >= MAX_CALLS:
            raise RuntimeError(f'at most {MAX_CALLS} tool calls per script')
        if time.time() - self.started > MAX_SECONDS:
            raise RuntimeError(f'the script ran past {MAX_SECONDS} s')
        errors = io.StringIO()
        try:
            with contextlib.redirect_stderr(errors):
                args = self.parser.parse_args(self.argv(name, options))
        except SystemExit:
            raise ValueError(errors.getvalue().strip().splitlines()[-1]) from None
        envelope = json.loads(execute(self.found[name], args, cap=False)[0])
        self.calls.append(envelope['call'])
        self.coverage += envelope.get('coverage', [])
        if 'error' in envelope:
            raise RuntimeError(f"{name} ({envelope['call']}): {envelope['error']}")
        return envelope['result']

    def module(self):
        def bind(name):
            return lambda **options: self.run(name, options)
        return pydantic_monty.ExternalModule({name.replace('-', '_'): bind(name) for name in self.found})


def shown(envelope, saved):
    """The envelope the agent reads: a large value becomes a preview. The saved call holds all of it for evidence picks."""
    text = json.dumps(envelope['result']['value'], default=str)
    if len(text) <= RESULT_BYTES:
        return envelope
    result = {'value_preview': text[:2000], 'value_bytes': len(text), 'value_file': str(saved),
              'note': f'the value is over {RESULT_BYTES} bytes: pick from it by path (result.value...), or return less',
              'calls': envelope['result']['calls']}
    return {**envelope, 'result': result}


def main():
    code = sys.stdin.read()
    session = Session()
    ctx = Ctx('code', {'code': code, 'calls': session.calls})
    printed = []
    started = time.time()
    try:
        with pydantic_monty.Monty() as pool:
            limits = {'max_feed_duration_secs': SANDBOX_SECONDS, 'max_memory': MAX_MEMORY}
            with pool.checkout(limits=limits, external_modules={'ids': session.module()}) as sandbox:
                value = sandbox.feed_run(code, print_callback=lambda stream, text: printed.append(text))
        envelope = {'tool': 'code', 'call': ctx.call_id, 'result': {'value': value, 'calls': session.calls}}
        error = None
    except (pydantic_monty.MontyError, SourceError) as exc:
        error = str(exc)
        envelope = {'tool': 'code', 'call': ctx.call_id, 'error': error, 'calls': session.calls}
    output = ''.join(printed)
    if output:
        envelope['printed'] = output[:PRINT_CHARS]
    if session.coverage:
        envelope['coverage'] = sorted(set(session.coverage))
    saved = ctx.workdir / 'calls' / f'{ctx.call_id}.json'
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_text(json.dumps(envelope, separators=(',', ':'), default=str))
    out = json.dumps(envelope if error else shown(envelope, saved), separators=(',', ':'), default=str)
    ctx.log(time.time() - started, out, error)
    print(out)
    sys.exit(0 if error is None else 1)


if __name__ == '__main__':
    main()
