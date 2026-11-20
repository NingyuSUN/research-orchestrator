# research-orchestrator

A small command-line orchestrator for long research tasks. A lead task can hand parts of its
work to subtasks, each call is routed to a model and an effort level, results come back level
by level, and every result is checked before it is reported as accepted.

It connects three components that already exist and stay independent:

| Component | Question it answers | How it is used here |
|---|---|---|
| Project memory network | What was decided before, and where can it be checked? | Query results go into a task's context, marked as history, not instructions |
| [EvidPort](https://github.com/NingyuSUN/evidport) | Which paper, extraction version, page and passage? | Passages are offered to workers; every cited quotation is checked |
| [BioAI Evidence Validator](https://github.com/NingyuSUN/bioai-evidence-validator) | Does a full record pass the selected rules? | Record files named by a task are validated and the report is bound to the task |

Status: version 1.0.0 (tag `v1.0.0`, 2026-11-20), private, local only. The design is frozen at
this point; tuning on real tasks is deferred and listed in the project index. See [PROJECT_INDEX.md](PROJECT_INDEX.md) for what has
been verified and what has not.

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
   level, `hard` one step higher, and each revision adds a step. Model class picks the model:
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
  Effort rises one step when a task is sent back for revision.
- **Failure is visible.** A failed or unaccepted subtask reaches its parent marked as such.
  A reply that breaks the reply format is retried and then fails.
- **Execution and acceptance are separate.** A task can finish (`succeeded`) and still be
  `not_reviewed`, `review_required` or `rejected`. `accepted` needs the reviewers' acceptance
  and every cited quotation admitted by EvidPort.
- **Cross-validation.** With `routing.review.panel = "all"` (the setting in
  `configs/recommended.toml`) every channel reviews the same result on its own, in parallel, and
  none sees another's verdict. One request for revision sends the work back with all findings;
  one escalation hands it to a person. Otherwise it is accepted when `quorum` reviewers accept
  (`recommended.toml` sets 2 of 3; 0 means all), so one reviewer that fails, times out or is not
  usable does not block a result the other two accept, while an objection always does. The
  channel that produced the work reviews it too and is marked as not independent; at least one
  acceptance must come from another channel. Agreement among
  models is a check, not proof. The built-in default, `panel = "single"`, uses one reviewer from a
  different channel. Cost that no channel reported is
  shown as unavailable, never as zero.
- **Recovery.** State is in SQLite. After a stop, finished tasks are reused. An interrupted
  read-only call is run again; an interrupted write-capable call is held for a manual check.

## Run it

Python 3.11 or newer, no third-party packages. From this checkout:

```sh
./ro capabilities                         # which channels and components are usable now
./ro route literature                     # how a task type would be routed
./ro run --task examples/smoke_task.json  # run one root task
./ro status <run_id>
./ro resume <run_id>
./ro cancel <run_id>
```

On Windows `ro.cmd` does the same. Settings come from `configs/local.toml` when it exists
(copy `configs/example.toml`), or from `--config FILE`.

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
  "memory": {"project": "canine", "queries": ["panel budget"], "index_path": null},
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
| `gemini` | `agy -p --output-format json --json-schema` (Antigravity CLI) | default mode with `--sandbox`, so shell commands run inside the terminal sandbox (no network; writes only in the working directory and temp folders); a read-only task is read-only only by instruction, and `run_commands = false` brings back plan mode with no commands; the prompt is passed from a file; the model that ran is not reported |

Why not `--mode plan` or `--mode accept-edits`: in both, every shell command needs approval, and
headless `agy` can only deny it (checked with agy 1.5.13). `permissions.allow` rules in
`~/.gemini/antigravity-cli/settings.json` apply inside and outside the sandbox, so a broad rule such
as `command(powershell.exe)` lets Gemini run that command unsandboxed without asking.

Routing is a rule table in the configuration: task type to an ordered list of channels and a
starting effort. The table below is the built-in default. `configs/recommended.toml` replaces it
with accuracy-first choices (Claude Fable 5.2 to lead, write code and review; Gemini 4 Carbon for
literature; GPT-6.2 Astra for analysis; everything starting at high effort). The evidence for each
choice is in [reference/model-selection/RECOMMENDATION.md](reference/model-selection/RECOMMENDATION.md).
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

## Limits

- Model routing is rule-based. Nothing here shows that a multi-model run is better or cheaper
  than a single model; that comparison has not been run.
- Whether a task is "long" is the lead model's judgement, or yours through `--delegate require`.
  The program does not measure task size. Type and difficulty labels on subtasks are also the
  lead's judgement; the program only checks that the type has a rule.
- Routing does not learn from past results.
- Difficulty and model class are the lead's judgement. The program checks that the labels are
  valid, not that they are right; a hard part mislabelled as light work goes to the weaker model,
  and only a failure or the lead's own check would catch it.
- Model choices rest on public benchmarks and vendor documents read on 2026-11-20, not on
  measurements of this project's own tasks.
- Only the `claude` channel reports which model actually answered. A different model than the one
  asked for (vendors re-route some biology requests) is flagged in the report and logged as a
  `model_fallback` event; `codex` and `gemini` calls can only record the model that was requested.
- Claims are checked for an exact, admitted quotation. That settles transcription, not whether
  the quotation supports the claim or the claim is true.
- Building a Validator record from a free-text claim is not automated; a task names record
  files that already exist.
- Tests use scripted adapters. They show the control logic, not model quality.
- Write access is passed through to the CLIs but has not been exercised in a real run.

## Tests

```sh
PYTHONPATH=src python -m unittest discover -s tests
PYTHONPATH=src python tools/component_smoke.py   # read-only check against the real components
```
