# ids

A skill that finds the cause of a security or availability alert. A lead agent plans the investigation in a ledger, investigators run code tools, and a verifier confirms each finding.

## Layout

| Path | What it holds |
|---|---|
| `skills/ids/SKILL.md`, `agents/` | The skill (the lead's method) and the team: `ids-investigator` (Sonnet), `ids-verifier` (Opus), `ids-reader` (Haiku). |
| `skills/ids/scripts/ids.py`, `tools/base.py` | The tool runner and the shared base: SQL on a source, coverage notes, bounded output, and a log of every call in `<work>/tool-calls.jsonl`. `tools/network.py` holds `ip-owner`. |
| `skills/ids/scripts/ledger.py`, `report.py` | The ledger: the only state of an investigation (`<work>/ledger.json`). Units, evidence that cites real tool calls, actors, findings verified by a second agent, gaps, and the lead's report sections. Every write regenerates `report.md` (for people: summary, impact, timeline, cause, still active, actions) and `ledger.md` (for agents and audit: every claim with its evidence). |
| `skills/ids/scripts/mcp_server.py` | MCP server for the teammates, which have no shell: `ids_help`, `ids_run`, `ids_code`, `ids_file`, `ledger`. |
| `skills/ids/scripts/code_mode.py` | Code mode: one Python script calls the tools as functions in a Monty sandbox and returns only its value. Needs `pip install pydantic-monty` in the `python3` that runs the MCP server. |
| `skills/ids/scripts/papercuts.py` | Collects the papercuts (tool problems) that agents log, across runs, into one database. Fix the groups that recur. |
| `skills/ids/pi/ids-team.ts` | pi extension: background teammates (`team_start`, `team_steer`, `team_status`, `team_stop`). |

## Project pack

Each project keeps its own pack at `<project>/.agents/ids/`:

| Path | What it holds |
|---|---|
| `config.md` | System terms, owners, decisions, the incidents folder. |
| `sources/<source>.sh` | One script per data source. A ClickHouse script takes one SQL argument and prints JSON rows; `pg.sh` takes a database, SQL and a time limit. |
| `tools/*.py` | The project's tools. Each module has a `TOOLS` list. They join the `tools` package, so they import `tools.base`. |
| `tools/facts.py` | Data facts the base uses: `now()`, `coverage(source, start, table)` and `TIME_COLUMN`. |

Set `IDS_PACK` to the pack when you run `ids.py`. `ledger.py init --pack` records it, so every agent uses the same pack.
