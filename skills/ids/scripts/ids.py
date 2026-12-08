"""Investigation tools. Each tool runs fixed SQL on one source and prints one JSON envelope.

Usage: ids.py <tool> [options]. Run ids.py <tool> --help for its options. A value that starts with - goes as --option=value.
Environment: IDS_PACK (project pack: sources/<source>.sh and tools/*.py), IDS_ENV (environment of the incident,
for example prod or dev; tools and sources filter on it), IDS_WORKDIR (investigation folder:
tool-calls.jsonl and full results go there), IDS_NOW (optional fixed clock for replays).
"""
import argparse
import importlib
import pkgutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import tools  # noqa: E402
from tools.base import execute  # noqa: E402


def registry():
    found = {}
    for module in pkgutil.iter_modules(tools.__path__):
        for tool in getattr(importlib.import_module(f'tools.{module.name}'), 'TOOLS', []):
            found[tool.name] = tool
    return dict(sorted(found.items()))


def parser(found):
    root = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = root.add_subparsers(dest='tool', required=True)
    for tool in found.values():
        p = sub.add_parser(tool.name, help=tool.help, description=tool.help)
        for flags, kwargs in tool.args:
            p.add_argument(*flags, **kwargs)
    return root


def main():
    found = registry()
    args = parser(found).parse_args()
    out, ok = execute(found[args.tool], args)
    print(out)
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
