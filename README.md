<p align="center">
  <img src="docs/assets/hero-banner.svg" width="100%"
       alt="research-orchestrator, a multi-model orchestrator: a $0 notary plus a light reviewer hit J = +0.958. It enforces hard call budgets in code, checks evidence deterministically and decides via a 2/3 quorum. Pipeline: 1 Split, 2 Execute, 3 Stage-4 Notary, 4 Asymmetric Quorum. P3 benchmark: $0 Stage-4 notary with 0 of 24 false blocks; J = +0.958 for Flash 3.8 behind Stage 4; 62% fewer false blocks under a 2/3 quorum on the budget panel; 185 automated tests.">
</p>

<p align="center">
  <a href="https://github.com/NingyuSUN/research-orchestrator/actions/workflows/ci.yml"><img
     src="https://github.com/NingyuSUN/research-orchestrator/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="pyproject.toml"><img
     src="https://img.shields.io/badge/python-3.10%2B-197A56?style=flat-square" alt="Python 3.10 or newer"></a>
  <a href="pyproject.toml"><img
     src="https://img.shields.io/badge/dependencies-none-03522D?style=flat-square" alt="No third-party dependencies"></a>
  <a href="docs/USAGE.md#tests"><img
     src="https://img.shields.io/badge/tests-185%20passing-197A56?style=flat-square" alt="185 tests passing"></a>
  <a href="benchmarks/p3_multitier/REPORT.md"><img
     src="https://img.shields.io/badge/P3%20benchmark-1%2C301%20evaluations-03522D?style=flat-square" alt="P3 benchmark: 1,301 evaluations"></a>
  <a href="LICENSE"><img
     src="https://img.shields.io/badge/license-MIT-197A56?style=flat-square" alt="MIT License"></a>
</p>

**Research Orchestrator** is a small command-line orchestrator for long research tasks: a lead
splits the work, each part is routed to a model and an effort level, and results come back level
by level. Nothing is reported as accepted until it has passed deterministic evidence checks and
independent review, and that review policy is backed by a 1,301-evaluation benchmark kept in
this repository.

## Why It Matters

- **Limits live in code, not in a prompt.** The root is depth 0, a task at `max_depth` cannot
  delegate, a round has at most `max_children` subtasks, and `max_calls` covers every model call
  in the tree, reviews included. `medium` is the lowest effort ever sent.
- **A `$0` notary runs before any model reviews.** Deterministic EvidPort and BioAI Evidence
  Validator checks blocked 10/24 defects and 0/24 clean items at a 1.59 s median, with no model spend.
- **Strong models write; lighter, more specific models review.** Behind the notary a light
  reviewer reached J = +0.958 against +0.708 for the flagship, and a `2/3` quorum records a lone
  objection as dissent instead of sending correct work back.

## Architecture and Quorum

<p align="center">
  <img src="docs/assets/task-tree-quorum.svg" width="100%"
       alt="Task tree and routing. A coordinator splits a task and dispatches it to parallel authors under code-enforced budgets. The combined result goes to the deterministic Stage-4 notary, then to an isolated, read-only verifier panel where two of three decide; targeted rework returns to the authors. Routing table: flagship models author (Claude Fable 5.2, GPT-6.2 Astra, Gemini 4 Carbon); reviewers are picked for specificity (Gemini 3.8 Flash J = +0.958, Claude Opus 5.5 J = +0.792, GPT-6.2 Astra J = +0.583).">
</p>

- **Coordinator.** A root task is routed as `manage`. The lead does the task or returns a split;
  each part carries a type, a difficulty and a model class, and the program picks the model.
- **Authors.** Independent parts run in parallel and dependent parts wait. A failed part reaches
  its parent marked as failed.
- **Stage-4 notary.** `ro check-evidence` verifies pinned citations, exact quotations and
  validator records. A rejected verdict stops `ro gate` before model review.
- **Verifier panel.** Review calls are always read-only. `standard` uses one cross-channel
  reviewer; `budget` and `deep` use a two-of-three quorum. A reviewer escalation always blocks
  automatic acceptance.
- **Recovery.** State is in SQLite. After a stop, finished tasks are reused, an interrupted
  read-only call is run again, and an interrupted write-capable call is held for a manual check.

The orchestrator connects three components that stay independent: a project memory network,
[EvidPort](https://github.com/NingyuSUN/evidport) for pinned passages and quotation checks, and
[BioAI Evidence Validator](https://github.com/NingyuSUN/bioai-evidence-validator) for record validation.

## Empirical Proof: the P3 Benchmark

[`benchmarks/p3_multitier/`](benchmarks/p3_multitier/) holds the aggregate data, four figures,
the scripts that regenerate them and the full report. The study covers 1,301 evaluations across
10 models from three vendors at a fixed high effort setting. Blind review used 48 items,
24 defective and 24 clean.

![Recall, false-block rate and Youden's J for ten reviewers alone and with Stage 4](benchmarks/p3_multitier/figures/fig1_reviewer_scaling.svg)

| Empirical law | Measured result |
|---|---|
| **1. Stage 4 is a `$0` notary** | Deterministic checks alone blocked 10/24 defects and 0/24 clean items at a 1.59 s median and $0.00 in model spend. |
| **2. Review scales asymmetrically** | Behind Stage 4, the light reviewer Gemini 3.8 Flash reached 24/24 recall with 1/24 false blocks, J = +0.958. The flagship Fable 5.2 reached J = +0.708. |
| **3. A `2/3` quorum beats unanimity** | All four gated panels kept 24/24 recall under majority voting, and false blocks fell in each: 10 → 8, 11 → 7, 14 → 7 and 13 → 5 of 24. |
| **4. Rework can break correct work** | Of the clean items that were false-blocked and sent back, 30–50% became incorrect. A lone objection is therefore recorded as dissent, not sent back. |

These are small, deliberately balanced fixtures. The [limitations page](docs/LIMITATIONS.md)
states what each headline number does and does not show.

## 30-Second Quickstart

```sh
git clone https://github.com/NingyuSUN/research-orchestrator.git
cd research-orchestrator                    # Python 3.10+, no third-party packages

./ro capabilities                           # which channels and components are usable now
./ro route literature                       # how a task type would be routed, without running it
./ro run --task examples/smoke_task.json    # run one root task to the end
./ro run --task examples/split_task.json --tier deep --plan-only    # review the split before it runs
./ro gate --artifact draft.md --claims claims.json --goal "Summarise the cohort" --tier deep
./ro status <run_id>                        # also: resume, cancel, list, record
```

`ro gate` runs the Stage-4 checks and the review panel in one shot on any deliverable. On
Windows use `ro.cmd`. Settings come from `configs/local.toml` (copy
[`configs/example.toml`](configs/example.toml)); start it with `include = ["recommended.toml"]`
for the measured preset. Each run writes `state/runs/<run_id>/REPORT.md`, `summary.json` and,
for every call, the prompt, the exact command line and the raw output.

## Documentation

| Guide | Covers |
|---|---|
| [Architecture](docs/ARCHITECTURE.md) | The six-stage closed loop and the deterministic notary |
| [Routing & Quorum](docs/ROUTING_AND_QUORUM.md) | Tiers, reviewer routing, the `2/3` quorum and the P3 finding behind each choice |
| [Full P3 1,301-Eval Report](benchmarks/p3_multitier/REPORT.md) | Every count, paired test, cost and latency figure, with [reproduction steps](benchmarks/p3_multitier/README.md) |
| [Usage Reference](docs/USAGE.md) | Task handoff, enforced limits, the task file, channels and default routing |
| [Limitations](docs/LIMITATIONS.md) | What the benchmark and the program do not establish |
| [Project Index](PROJECT_INDEX.md) | Development and verification milestones |

## Tests

```sh
python -m pip install pytest -r benchmarks/p3_multitier/requirements.txt
python -m pytest tests benchmarks/p3_multitier/tests -q    # 185 passed, 5 skipped on a clean checkout
python tools/check_public_hygiene.py
```

The orchestrator suite needs only `pytest`; the benchmark suite also needs the plotting
packages. The five skipped tests exercise local EvidPort, Validator and memory installations.
