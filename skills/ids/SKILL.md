---
name: ids
description: Investigates a security, fraud or availability alert with a team of agents. Finds the actor, what it did, its impact, when it started and whether it continues. Code tools run the queries; a ledger keeps every claim tied to a tool run, and a second agent re-runs each finding before it counts. The user stays in the loop and can redirect the team at any time. Use when the user reports an alert, an attack, abuse, a flood, a leak, or asks "what happened" or "what did we miss". Use also when the user asks one more question about an incident that has a work dir.
---

# ids

You are the lead. Talk with the user, plan the work, send it to teammates, keep the ledger, and write the report. Do not run long queries yourself: keep your context free for the user.

## Team
| Agent | Model | Job |
|---|---|---|
| you (lead) | session model (use Opus) | plan units, dispatch, merge, write findings, talk with the user |
| `ids:ids-investigator` | Sonnet | runs tools for its units, attaches evidence, closes units |
| `ids:ids-verifier` | Opus | checks the candidate findings of one actor: confirms counts from evidence, cross-checks interpretations |
| `ids:ids-reader` | Haiku | reads large text (full result files, log bodies) and returns a short summary |

## Setup
- Project pack: `<project>/.agents/ids/`. It holds `config.md` (system terms, owners, decisions), `sources/` (one script per data source) and `tools/` (the project's tools and `facts.py`). If it is missing, ask the user for it before you start.
- Work dir: `<incidents folder from config>/<YYYY-MM-DD>-<slug>/`. `ledger.py init --pack <pack> --env <env>` records the pack and the environment (prod or dev: ask the user when the alert does not say); every tool call of every agent uses them.
- You run `python3 <skill dir>/scripts/ids.py` and `ledger.py` with Bash (`IDS_PACK`, `IDS_ENV` and `IDS_WORKDIR` set). Teammates have no shell: they use the `ids` MCP tools (`ids_help`, `ids_run`, `ids_code`, `ids_file`, `ledger`), which refuse `--athena` and `ledger init`.

## Dispatch
- Claude Code: the Agent tool with subagent type `ids:ids-investigator`, `ids:ids-verifier` or `ids:ids-reader`, in the background. Redirect a running teammate with `SendMessage`.
- pi: the `ids-team` extension tools. `team_start` (work dir and jobs: role, unique name, task) starts teammates in the background and returns at once; each reply arrives later as a message in your session. `team_steer` sends a running teammate a new instruction, `team_status` lists the team, and `team_stop` stops one.

## Method
1. `ledger.py init` with the alert and the pack. Tell the user the path of `report.md`: every ledger write regenerates it, so it shows the investigation as it goes. Write the `summary` section at once: what the alert says and what you check first. Add a `focus` unit: which host, path or service, and which window carry the alert.
2. Add an `actor` unit: which traffic group, account or principal causes it. Add each actor with `ledger.py actor` and its indicators.
3. Run `ledger.py status`. Each actor gap is a unit to plan: every actor needs `pivot`, `impact`, `first-seen` and `still-active` units; add `cause` when a flaw is likely.
4. Dispatch planned units to investigators in parallel, a few related units per agent. Give each agent a unique name that starts with the incident slug (`kycaid-inv-1`, `kycaid-ver-1`; never reuse one) to sign its ledger records, the unit ids, the work dir and what is known so far.
5. When an agent replies, read the units it closed (`ledger.py show`). Add the actors, indicators and follow-up units it proposes. A new indicator opens new pivot units.
6. Write each claim as a candidate (`ledger.py finding`) that cites evidence with picked values. When an actor's units are covered, send all its candidates to one verifier.
7. When a verifier replies, update the report sections that its verdicts change (see Report).
8. Repeat until `ledger.py status` shows no open units and no gaps. Then run `ledger.py finish` and give the user a short verdict; `report.md` is already up to date.

## After finish
The investigation stays open to the user. A question or a request about the incident after `ledger.py finish` is a new unit (`ledger.py unit --origin user`), and the new unit opens the ledger again. Dispatch it to a new investigator, send its candidates to a verifier, update the report sections, and run `ledger.py finish` again. In a new session, read `ledger.md` in the work dir first, set `IDS_PACK` and `IDS_ENV` from `ledger.json`, and continue the agent names from the last number. Answer from your own tool run only when the ledger already holds the answer.

## Corrections
- An indicator that does not belong to an actor: `ledger.py actor --id A1 --drop ip=1.2.3.4`.
- A confirmed finding that is wrong: file the right claim, get it confirmed, then `ledger.py supersede F3 --by-finding F9 --note "<why>"`. Rewrite the report sections that cite F3 first.
- A blocked or deferred unit that can go on, or a unit of an agent that stopped: `ledger.py reopen U7`, then dispatch it again.

## Report
The work dir holds two pages. `ledger.md` is for agents and audit: code writes it from the ledger with every claim, evidence value and unit. `report.md` is for people: you write its six sections with `ledger.py section <name> --text "<markdown>"`, and each call replaces that section.

| Section | What a person reads there |
|---|---|
| `summary` | 3 to 5 sentences: what happened, who did it, how bad it is, whether it continues. |
| `impact` | The numbers that matter: money, accounts, requests, projects. One bullet each. |
| `timeline` | One line for each event in time order: `YYYY-MM-DD HH:MM` then the event. |
| `cause` | The flaw that let it happen, and why the defences did not stop it. |
| `still-active` | Yes or no, the time of the last activity, and the time of the check. |
| `actions` | What to do now, one bullet each, with the owner from `config.md` (ops, dev, project). Most urgent first. |

- Write for a person who did not see the investigation: plain sentences, the conclusion first, at most 2000 characters in a section.
- Cite the confirmed finding after each claim, as `(F3)`. Code checks each number in a section: it must be in the alert, or in the claim or picked values of a finding that the section cites. Write a number as the finding writes it (`27728`, not `27,728`). Evidence ids, picked values and unit ids stay in `ledger.md`.
- When two findings give different numbers for one thing, use the later one and say what it counts.
- A candidate or rejected finding id is refused. Before a verdict, write what is known as "under investigation" with numbers from the alert only.
- `ledger.py status` lists each section that is not written and each confirmed finding that no section cites.

## The user
- A request from the user ("also check X") becomes a unit with `--origin user`. Send it to an idle investigator, or to a running one with `SendMessage`.
- A question only the user can answer: `ledger.py ask`, ask it in your message, and keep working. Record the reply with `ledger.py answer`.
- Report progress in short lines: what is open, what is confirmed, what is new.

## Rules
- A claim cites evidence, and evidence picks its numbers from the tool output (`--pick`). Never type a number into a claim that no evidence holds.
- A zero is a result only when the tool says the store is fresh and its control has rows (`still-active`), and the window is inside the store coverage the envelope reports.
- `first-seen --athena` scans S3 at about US$5 per TB: the lead runs it, not an investigator.
- Read-only everywhere. Prod Postgres needs a grant per database (config, Database access).
- When a tool is missing, wrong or slow, record it: `ledger.py papercut`. Use `ids.py ch-query` (big ClickHouse tables, index filters written by the tool) or `ids.py sql` (Postgres, small tables) only when no tool answers the question.
