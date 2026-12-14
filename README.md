# Case Study: LLM, ASP, and RRL for physician rostering.

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25149713.svg)](https://doi.org/10.5281/zenodo.25149713)

Companion material for the paper *LLM-Assisted Physician Rostering with a Declarative Rule Language and Answer Set Programming* (submitted to CPAIOR 2027).

The repository documents two planning sessions in EunomIA, the system described in the paper, on two consecutive months of a real oncology unit, with pseudonymized and perturbed data. In the first session a planner enters October 2026 from an empty unit, data and rules, in conversation with the LLM. In the second the planner prepares November 2026 starting from what October left, adds new requests, handles a conflict and compares two rosters.



## The case

Pseudonymized and perturbed data of a real multi-site oncology unit: physicians have Greek names, the sites are called Delphi (main site), Thebes and Ithaca, and the pathologies are Greek letters (`omega` stands for mixed pathologies). The structure of the unit and its rules are the real ones; the data are perturbed, so they do not describe the real unit exactly.

| | |
|---|---|
| Physicians | 30: 21 staff, 5 fixed-term, 4 residents |
| Sites | Delphi, Thebes, Ithaca |
| Activities | generated from a weekly model of 25 activities: 287 in October, 275 in November |
| Rules | 53 for the unit (every month), plus those of the month: 51 in October, 54 in November |
| Priority levels | service, personal_strong, fairness, personal; in November also stability (closeness to the approved roster), after service |



## Content

The material of each session is in a folder `session-n/`, with `n` a progressive number. Each folder holds:

| Path | Content |
|---|---|
| `input/` | The files the planner loaded. For November, absences.md reproduces the list typed in the conversation; the study leaves of 23 November were added later in the session (five requested, four approved after the diagnosis). |
| `conversation.json` | The conversation as exported by EunomIA (pending minor revision for readability of files): every message, the assistant's reasoning, every tool call with its input and output, timings and token usage. |
| `output/` | The rosters, as exported to Excel. |



The folder `workspace/` holds the state of the unit as EunomIA saved it at the end of the second session:

| Path | Content |
|---|---|
| `unit.json`, `planner.rrl`, `objective.rrl` | The rules of the unit, which hold every month: their status, their text in RRL and the priority level of each preference. |
| `periods/<month>/data/` | The data of the month: physicians, activities, absences (`unavailability.csv`), pre-assignments (`fixed.csv`). |
| `periods/<month>/input/` | The activity model, exceptions and pre-assignments of the month, as modified during the session. |
| `periods/<month>/base/month_rules.rrl` | The rules of the previous month, offered again as proposals. |
| `periods/<month>/planner.rrl`, `state.json`, `objective.rrl` | The rules written in the month, the status of every rule of the month with the planner's approvals, and the priority level of each preference. |
| `periods/<month>/roster.json`, `rosters/` | The roster shown at the end of the session and every roster version saved during it. |
| `log.jsonl` | Every tool call on the server, with its input and result, including the planner's direct actions in the interface (pending minor revision for readability of files). |



The folder `system/` holds what the LLM received in the sessions besides the conversation, from EunomIA v0.3.0a2 (commit 610bc1c); both conversations record the same system prompt and the same tools:

| Path | Content |
|---|---|
| `system-prompt.md` | The system prompt of every call, as EunomIA assembled it for these sessions (phase `regime`, English): the instructions of the rrl-mcp server followed by the web prompt v3. Taken from the conversations, which record it with its hash. |
| `tools.json` | The tools offered to the LLM, with their descriptions and input schemas, as listed by the rrl-mcp server and filtered by the web app; taken from the conversations. |
| `prompts/` | The sources of the web prompt: `v3.md`, with the `{phase}` placeholder filled by `regime.md` (or `bootstrap.md`, unused here: the planner entered dimensions and compatibilities in the table editor before the first message) and `{language}` by the language of the session. |
| `rrl/` | The language: `rrl-guide.md` and `prelude.rrl`, which the `language_reference` tool returned (its full output as the LLM read it, with the unit's macros and sets, is in `conversation.json`), and the reference specification `rrl-0.3.md`, translated into English for this repository, with examples from this case study. |

## Reproducing the numbers

The scripts in `scripts/` recompute, from `conversation.json` and the exported rosters, the numbers reported in the paper. They need [uv](https://docs.astral.sh/uv/), which installs Python 3.14 and the dependencies on the first run:

```sh
uv sync
```

The scripts run as follows:

```sh
uv run scripts/usage.py            # planner messages, LLM calls and tokens, per session
uv run scripts/usage.py --macros   # the same data as LaTeX macros
uv run scripts/counts.py           # physicians, activities, absences, rules and approved roster, per month
uv run scripts/counts.py --latex   # the same data as the LaTeX table of input data in the paper
uv run scripts/counts.py --macros  # the same data as values by key (unit.physicians, october.activities, ...)
uv run scripts/counts.py --batches # the table of the rules entered in October, by batch
uv run scripts/tools.py            # tool calls per session and tool: errors, repeats, times
uv run scripts/rules.py            # the life of the rules per month: proposed, revised, approved
uv run scripts/quotes.py           # the assistant's decisions checked against the planner's words
uv run scripts/asp.py              # size and time of the ASP programs (from the session log)
uv run scripts/asp.py --programs   # the four programs (feasibility, diagnosis, optimization, checking): atoms and time
uv run scripts/differential.py     # the checking program against the reference evaluator (from measures/)
```

Each takes `--macros` for its values by key (`\setvalue{key}{value}`); `rules.py --rules` lists every rule, `quotes.py --list`
the decisions whose quote is not found, `asp.py --latex` gives the table of the ASP programs.

`./create-for-paper.sh` writes all the tables in `generated-latex/`, and the values of every
script (`keys-*.tex`) merged in `values.tex`: one `\setvalue{october.opt-time.1}{227}` per
value, which the paper prints with `\val{october.opt-time.1}`, or `\valword{...}` for an
integer in words, from `values.sty`. A key is the context (`unit`, `october`, `november`,
`session-1`, `session-2`, `total`; `asp` before it for the ASP programs), the name and,
for a sequence, the index.

Both sessions were run on 14 December 2026, and every value comes from their records: the
conversations, the workspace and its log. The size and time of the ASP programs are the solver
statistics EunomIA wrote in `workspace/log.jsonl` during the sessions (the feasibility and
checking programs of the last feasible check, the last optimization and the diagnosis of each
month; one run each, as it happened in the session).

One measure only is taken apart, after the sessions: the differential test (`diff`), which
compares the checking program with EunomIA's reference evaluator on random rosters and on
perturbations of the approved ones, for both months. It needs EunomIA's code, which is not
part of this repository; it was run with `scripts/study_differential.py --random 10
--perturbed 10` (seed 0) at commit 610bc1c, on the same machine, and its result is kept in
`measures/differential-610bc1c.json` with the commit, the clingo version and the machine, so
`scripts/differential.py` reproduces its numbers without EunomIA:

```sh
uv run scripts/study_differential.py <this-folder> --random 10 --perturbed 10   # in EunomIA, at 610bc1c
```

To produce all the `.tex` files (macros and tables) necessary for the paper, please run:

```sh
./create-for-paper.sh              
```

The figure of the late change is two screenshots of EunomIA, set side by side: the
comparison card, `figures/fig-late-change.png` (the costs of the roster approved first in
November, 20261214-171059, and of the one after the late absences, 20261214-171623, with the
verdict and the counts of the change), and the doctors' grid of 23 November with the
differences highlighted, `figures/fig-late-change-doctors.png` (each changed cell split in
two: the first roster on the left, the new one on the right), as the planner saw them just
before the final approval. Only the layout is made compact before the shot: the card's texts
under its table, without the legend, the link to the assistant and the switch; in the grid
only the doctors with a changed day and only those two days, wider and taller. The cells,
colours and texts are the app's own. `scripts/screenshot_late_change.py` makes both again; it
needs a checkout of EunomIA at 610bc1c and Playwright, and starts the app on a temporary copy
of the workspace, without any language model:

```sh
uv run --with playwright python scripts/screenshot_late_change.py <eunomia-checkout>
```

## EunomIA setup

The sessions:

| | |
|---|---|
| Machine | Apple M3 laptop, 16 GB, macOS 27.2.1 |
| Runtime | Docker 4.44.3 (local); image from the Docker registry |
| EunomIA | v0.3.0a2 (commit 610bc1c), system prompt v3 |
| Solver | clingo 5.8.2 |
| LLM | Claude Opus 5.5 (`claude-opus-5-5`) |

The times of the sessions (feasibility checks, optimizations, diagnoses) and the size of the
ASP programs are those in `workspace/log.jsonl`, taken on that machine; every call to the LLM
and every entry of the log records the version of EunomIA, clingo and Python it ran with.


## Generative AI disclosure

Generative AI appears in this repository in two roles.

**As part of the system under study.** EunomIA uses an LLM, to converse with the planner, write rules in RRL and explain results. The conversations are published as exported by EunomIA (pending minor revision for readability of files).

**As a writing and coding aid.** Claude Opus 5.5 and Open AI's GPT-6 were used to help with writing and code debugging. The authors reviewed all of this material, ran the scripts and checked their output against the conversations, and take full responsibility for the content.


## Licence

MIT, see `LICENSE`.
