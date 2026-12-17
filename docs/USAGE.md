# Usage reference

Operational detail for Research Orchestrator: how a task is handed out, what the program
enforces, the task file, the channels and the default routing table. The
[README](../README.md) gives the overview, and [limitations](LIMITATIONS.md) lists what the
program and its benchmark do not establish.

## Components

The orchestrator connects three components that already exist and stay independent.

| Component | Question it answers | How it is used here |
|---|---|---|
| Project memory network | What was decided before, and where can it be checked? | Query results go into a task's context, marked as history, not instructions |
| [EvidPort](https://github.com/NingyuSUN/evidport) | Which paper, extraction version, page and passage? | Passages are offered to workers; every cited quotation is checked |
| [BioAI Evidence Validator](https://github.com/NingyuSUN/bioai-evidence-validator) | Does a full record pass the selected rules and frozen precedent? | Record files (explicit or built from cited claims) are validated—optionally layered with `--reference-standard=<path>`—and the report is bound to the task |

### Closing the 3-tool self-improving loop

Together, the components form an auditable closed loop across runs:

1. **EvidPort (`[evidence]`)** pins primary PDFs/XMLs into immutable block citations (`evidence:cv_<sha256>#b<n>`) and checks exact verbatim quotations and extraction review status.
2. **BioAI Evidence Validator (`[validator]`)** deterministically verifies typed evidence records against pinned source bytes, domain grounders, and optional frozen reference releases (`reference_standard`). When `reference_standard` is configured (or `--reference-standard` is passed to `ro check-evidence` / `ro gate`), the adapter forwards `--reference-standard=<path>` for each release so human-adjudicated `human_gold` rejections, opposing-polarity contradictions (`BEV025`), and revoked/retracted sources (`BEV019`) automatically flag repeat errors on future runs—while admitted precedent never bypasses or weakens base quote or byte verification.
3. **Research Orchestrator (`ro check-evidence`, `ro gate`, `ro run`, `ro record`)** enforces call and depth budgets in code, blocks deterministic rejections before spending reviewer tokens, runs cross-vendor read-only review quorums on surviving artifacts, and records completed rounds into project memory.

Configure a single frozen release directory/file or layer shared and project-specific releases in `configs/local.toml`:

```toml
[validator]
enabled = true
command = ["bioevidence"]
profile = "literature-claim"
auto_from_claims = true
reference_standard = ["/path/to/shared_frozen_release", "gold/reference_standard.json"]
```

Relative `reference_standard` paths resolve against the declaring TOML file's directory (or checkout root for `configs/local.toml`), falling back to the task or gate `--workdir`. If any configured path does not exist on disk, Stage 4 fails closed with `evidence_status = "operational_error"` (`REFERENCE_STANDARD_MISSING`) rather than silently validating without the reference standard.

## How a task is handed out

The design follows what [RAO](https://tuva.ai/rao) shows for subagent orchestration: one question
becomes a few steps of different kinds that run side by side, each step works from the same
project memory, and reusable playbooks carry the house rules for each kind of work. RAO's page
gives no detail on models, effort or limits; those parts are this project's own.

1. **The lead decides.** A root task without a type is routed as `manage`. The lead either does
   the task or returns a split. Its playbook tells it to split when the task has two or more
   separable parts of different kinds, and to do the task itself otherwise. `--delegate require`
   marks a long task that must be split (a direct answer is sent back once); `--delegate never`
   forces one worker.
2. **Each part is labelled.** A subtask carries a type (`literature`, `analysis`, `code`,
   `figure`, `writing`, `general`), a difficulty (`speed`, `basic` or `hard`), a model class
   (`main` or `light`) and the ids of the steps it depends on. A type with no routing rule is a
   protocol error.
3. **The program routes it.** Three things are decided separately. Type picks the channel.
   Difficulty picks the effort: `speed` starts at the lowest allowed level, `basic` at the rule's
   level, and `hard` one step higher (revisions stay at that effort unless `effort.escalate_on_rework = true`).
   Model class picks the model:
   `main` is the channel's strongest; `light` is its second-tier model, meant for plain work
   whose result can be checked directly. Light work runs at whatever effort its difficulty calls
   for, is not reviewed on its own (the lead checks it when combining), cannot split further, and
   is redone by the main model if its first attempt fails or is sent back. The lead sets the
   labels; it does not name a model.
4. **Independent parts run in parallel; dependent parts wait.** A step starts when the steps it
   depends on have succeeded and receives their results. If one of them failed, the step is not
   run and is reported as failed. Circular or unknown dependencies are refused.
5. **Results come back up.** The lead combines them and may open one follow-up round for a named
   gap. Then an independent reviewer judges the combined result.
6. **In the deep tier the split itself is reviewed.** Runs come in tiers. `standard`, the
   default, hands the parts out as the lead proposed them. `deep` (`ro run --tier deep`, or
   `"tier": "deep"` in the task file) is for long tasks where the architecture decides everything:
   the lead works at its highest effort and its plan goes to the reviewers before any subtask is
   created. They judge coverage, how the work is cut, the order, the type and
   difficulty labels, and whether each part can be done from its goal alone. An objection sends
   the plan back to the lead once, with the findings. After that, or on an escalation, the run
   stops with nothing spent below the lead: `ro resume <run_id> --approve-plan` runs the plan as
   proposed, `--retry-blocked` has the lead plan again.
7. **You can look before it runs.** `ro run --plan-only` stops after the split has passed review.
   `python tools/show_plan.py` prints each part with its channel, effort and call budget;
   `ro resume <run_id>` carries on.

Playbooks live in `skills/<task_type>.md` and are sent with every task of that type. Edit them to
change how a kind of work is done; edit `routing.rules` to change who does it.

## What the program enforces

These are limits in code, not requests in a prompt.

- **Depth and width.** The root is depth 0. A task at `max_depth` cannot delegate, a task
  delegates in at most `max_delegation_rounds` rounds (default 2), and each round has at most
  `max_children` subtasks.
- **Call budget.** `max_calls` covers every model call in the tree, reviews included. A parent
  keeps back what it needs for its own synthesis and review and shares the rest among its
  children; subtasks never each receive the full budget.
- **Effort.** `medium` is the lowest level sent. A configuration that names `low` is refused.
  Revisions stay at the task's difficulty effort by default (`effort.escalate_on_rework = false`);
  set `effort.escalate_on_rework = true` to raise effort one step when a task is sent back for revision.
- **Failure is visible.** A failed or unaccepted subtask reaches its parent marked as such.
  A reply that breaks the reply format is retried and then fails.
- **Execution and acceptance are separate.** A task can finish (`succeeded`) and still be
  `not_reviewed`, `review_required` or `rejected`. `accepted` needs the reviewers' acceptance
  and every cited quotation admitted by EvidPort.
- **Cross-validation.** The recommended configuration checks provenance before model review
  and routes work and review separately. Standard uses one cross-channel reviewer. Budget and
  deep use a two-of-three root result quorum with different reviewer models. A majority can
  accept with recorded dissent. Escalation and deterministic rejection block acceptance.
  See [routing and quorum](ROUTING_AND_QUORUM.md) for setup and measured results.
- **Recovery.** State is in SQLite. After a stop, finished tasks are reused. An interrupted
  read-only call is run again; an interrupted write-capable call is held for a manual check.

## Commands

Python 3.10 or newer, no third-party packages. From a checkout:

```sh
./ro capabilities                         # which channels and components are usable now
./ro route literature                     # how a task type would be routed
./ro run --task examples/smoke_task.json  # run one root task
./ro status <run_id>
./ro resume <run_id>
./ro cancel <run_id>
./ro list

./ro check-evidence --claims claims.json                              # Stage 4 once
./ro panel --artifact draft.md --goal "What the draft must deliver"   # Stage 5 once, no rework loop
./ro gate --artifact draft.md --claims claims.json --goal "What the draft must deliver"
./ro record --run-id <run_id> --project <project>                     # write and ingest a round record
```

On Windows `ro.cmd` does the same. Settings come from `configs/local.toml` when it exists
(copy [`configs/example.toml`](../configs/example.toml)), or from `--config FILE`. `ro gate`
runs Stage 4 and then the Stage-5 panel in one shot; `panel` and `gate` need a goal
(`--goal TEXT` or `--task FILE`) and something to judge (`--artifact`, `--diff` or `--claims`).
Every subcommand documents its options under `--help`.

## Task file

A task is a JSON file:

```json
{
  "goal": "What the lead task must deliver",
  "task_type": "manage",
  "acceptance": ["Criteria the reviewer judges against"],
  "inputs": ["paths or notes the worker should use"],
  "workdir": "C:/path/outside/cloud/drives",
  "access": "read-only",
  "review": "auto",
  "delegate": "auto",
  "difficulty": "basic",
  "model_class": "main",
  "tier": "standard",
  "memory": {"project": "example-project", "queries": ["panel budget"], "index_path": null},
  "evidence": {"queries": ["sample size"], "required": true},
  "validator": {"records": ["path/to/record.json"]}
}
```

Each run writes `state/runs/<run_id>/REPORT.md`, `summary.json`, and for every call the prompt,
the exact command line and the raw output.

## Channels

| Channel | Adapter | Notes |
|---|---|---|
| `codex` | `codex exec --json --output-schema` | read-only sandbox unless the task allows writing |
| `claude` | `claude -p --output-format json --json-schema` | only `Read, Grep, Glob` unless the task allows writing |
| `gemini` | `agy -p --output-format json --json-schema` (Antigravity CLI) | `read-only` tasks and reviews run in `--mode plan --sandbox` by default (`read_only_commands = false`, so `agy` enforces read-only access with no shell commands); setting `read_only_commands = true` (with `run_commands = true`) opts read-only calls into the default mode with `--sandbox` (read-only only by instruction); `workspace-write` tasks use the default mode with `--sandbox` when `run_commands = true` (no network; writes only in the working directory and temp folders), or `--mode accept-edits --sandbox` when `run_commands = false`; the prompt is passed from a file; the model that ran is not reported |

Headless `agy` cannot ask for interactive permission, so in `--mode plan` and `--mode accept-edits`
any shell command attempt is denied. `permissions.allow` rules in
`~/.gemini/antigravity-cli/settings.json` apply inside and outside the sandbox, so a broad rule such
as `command(powershell.exe)` lets Gemini run that command unsandboxed without asking.

## Default routing

Routing is a rule table in the configuration: task type to an ordered list of channels and a
starting effort. The table below is the built-in default.
[`configs/recommended.toml`](../configs/recommended.toml) replaces it with accuracy-first choices
(Claude Fable 5.2 to lead; GPT-6.2 Astra to write code and run analysis; Gemini 4 Carbon for
literature; Claude Opus 5.5, Gemini 3.8 Flash and GPT-6.2 Astra for asymmetric review; everything
starting at high effort). The evidence for each choice is in
[reference/model-selection/RECOMMENDATION.md](../reference/model-selection/RECOMMENDATION.md).
A settings file can build on another with `include = ["recommended.toml"]`.

| Task type | Channels, in order | Starting effort | Where the rule comes from |
|---|---|---|---|
| `manage` | codex, claude | high | working split from the plan of 2026-11-18 |
| `literature` | gemini, claude, codex | medium | same |
| `code` | claude, codex | medium | same |
| `analysis` | codex, claude | high | default, not measured |
| `figure` | codex, claude | medium | default, not measured |
| `writing` | claude, codex | medium | default, not measured |
| `general` | codex, claude | medium | fallback |
| review | claude, gemini, codex | high | a different channel from the work when possible |

The first usable channel is taken and the candidates, skips, rule source and reason are
stored with the attempt. The reviewer is a different channel whenever one is usable; if not,
the attempt is flagged as reviewed by the same channel.

## Tests

```sh
python -m pytest tests -q
PYTHONPATH=src python -m unittest discover -s tests
ruff check src tests benchmarks/p3_multitier/scripts benchmarks/p3_multitier/tests
python tools/check_public_hygiene.py
```

The orchestrator tests need only `pytest`. The benchmark tests regenerate figures, so they
also need the plotting packages:

```sh
python -m pip install -r benchmarks/p3_multitier/requirements.txt
python -m pytest benchmarks/p3_multitier/tests -q
```

On a clean checkout the two suites collect 194 tests: 189 pass and 5 are skipped. CI runs both
suites. The five skipped tests exercise external components through local installations. To
enable them, set `RO_EVIDPORT_BIN` to the EvidPort CLI, `RO_VALIDATOR_BIN` to the Validator CLI,
and `RO_MEMORY_ENGINE` to the compatible memory script. The integration tests use temporary state.
