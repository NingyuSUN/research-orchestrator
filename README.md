<p align="center">
  <img src="docs/assets/hero-banner.svg" width="100%" alt="research-orchestrator, a multi-model orchestrator: a $0 notary plus a light reviewer hit J = +0.958. It enforces hard call budgets in code, checks evidence deterministically and decides via a 2/3 quorum. Pipeline: 1 Split, 2 Execute, 3 Stage-4 Notary, 4 Asymmetric Quorum. P3 benchmark: $0 Stage-4 notary with 0 of 24 false blocks; J = +0.958 for Flash 3.8 behind Stage 4; 62% fewer false blocks under a 2/3 quorum on the budget panel; 185 automated tests.">
</p>

<p align="center">
  <a href="https://github.com/NingyuSUN/research-orchestrator/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/NingyuSUN/research-orchestrator/ci.yml?branch=main&amp;style=flat-square&amp;label=CI&amp;labelColor=03522D" alt="CI"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.10%2B-197A56?style=flat-square&amp;labelColor=212427" alt="Python 3.10 or newer"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/dependencies-none-03522D?style=flat-square&amp;labelColor=212427" alt="No third-party dependencies"></a>
  <a href="docs/USAGE.md#tests"><img src="https://img.shields.io/badge/tests-189%20passing-197A56?style=flat-square&amp;labelColor=212427" alt="189 tests passing"></a>
  <a href="benchmarks/p3_multitier/REPORT.md"><img src="https://img.shields.io/badge/P3%20benchmark-1%2C301%20evaluations-03522D?style=flat-square&amp;labelColor=212427" alt="P3 benchmark: 1,301 evaluations"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-197A56?style=flat-square&amp;labelColor=212427" alt="MIT License"></a>
</p>

<p align="center">
  <a href="#empirical-proof-the-p3-benchmark"><b>P3 Study (1,301 Evals)</b></a> ·
  <a href="#30-second-quickstart"><b>Quickstart</b></a> ·
  <a href="#how-it-works-architecture--quorum"><b>Architecture &amp; Quorum</b></a> ·
  <a href="docs/ROUTING_AND_QUORUM.md"><b>Routing Rules</b></a> ·
  <a href="docs/LIMITATIONS.md"><b>Limitations</b></a>
</p>

**Research Orchestrator** is a zero-dependency command-line orchestrator for multi-stage research tasks: a lead splits the work, each subtask is routed by model class and effort level, and results return level by level. Nothing is accepted until it clears deterministic evidence checks and independent review—a policy validated across **1,301 controlled evaluations** across 10 models from three vendors (`J = +0.958` behind a `$0` Stage-4 notary).

## Empirical Proof: the P3 Benchmark

[`benchmarks/p3_multitier/`](benchmarks/p3_multitier/) contains the aggregate measurements, figure scripts, and [full report](benchmarks/p3_multitier/REPORT.md) across **1,301 evaluations** (10 models, 3 vendors, fixed high effort; 48 blind review items: 24 defective, 24 clean):

| Empirical law | Measured result |
|---|---|
| **1. Stage 4 is a `$0` notary** | Deterministic [EvidPort](https://github.com/NingyuSUN/evidport) + [BioAI Evidence Validator](https://github.com/NingyuSUN/bioai-evidence-validator) checks blocked **10/24** defects and **0/24** clean items (`1.59 s` median, `$0.00` model spend). |
| **2. Review scales asymmetrically** | Behind Stage 4, light reviewer **Gemini 3.8 Flash** hit **24/24** recall with **1/24** false blocks (**`J = +0.958`**) vs **`J = +0.708`** for flagship Fable 5.2 (`7/24` false blocks). |
| **3. A `2/3` quorum beats unanimity** | All four gated panels preserved **24/24** recall under majority voting while cutting false blocks (`10 -> 8`, `11 -> 7`, `14 -> 7`, and **`13 -> 5` of 24**, `-62%`). |
| **4. Rework can break clean work** | Sending false-blocked clean items back corrupted **30–50%** of them; lone objections are therefore recorded as dissent rather than forced into rework. |

Measured on balanced controlled fixtures; see [docs/LIMITATIONS.md](docs/LIMITATIONS.md) for scope and external-validity boundaries.

<details>
<summary><b>Inspect Figure 1: Paired reviewer recall, false-block rate &amp; Youden's J across 10 models</b></summary>

![Recall, false-block rate and Youden's J for ten reviewers alone and with Stage 4](benchmarks/p3_multitier/figures/fig1_reviewer_scaling.svg)
</details>

## 30-Second Quickstart

```sh
git clone https://github.com/NingyuSUN/research-orchestrator.git
cd research-orchestrator                    # Python 3.10+ stdlib only — zero third-party packages

./ro capabilities                           # inspect usable CLI channels & local evidence tools
./ro route literature                       # preview author + independent reviewer routing (JSON)
./ro run --task examples/smoke_task.json    # run a bounded task and write state/runs/<run_id>/
./ro gate --artifact draft.md --claims claims.json --goal "Summarise the cohort" --tier deep
```

`./ro route literature` prints the deterministic author + cross-channel review plan with zero model spend, and every `ro run` writes `state/runs/<run_id>/{REPORT.md,summary.json}` plus exact prompts and raw outputs:

```json
{"task_type": "literature", "tier": "standard",
 "task": {"channel": "gemini", "effort": "medium", "candidates": ["gemini", "claude", "codex"]},
 "review": {"channel": "claude", "effort": "high", "independent": true}}
```

Copy [`configs/example.toml`](configs/example.toml) to `configs/local.toml` with `include = ["recommended.toml"]` for the P3-measured preset (`ro.cmd` on Windows; `./ro run --task examples/split_task.json --tier deep --plan-only` previews splits; `./ro status <run_id>` inspects `resume`/`cancel`/`list`/`record`).

<details>
<summary><b>Run the 189-test suite &amp; public hygiene check</b></summary>

```sh
python -m pip install pytest -r benchmarks/p3_multitier/requirements.txt
python -m pytest tests benchmarks/p3_multitier/tests -q    # -> 189 passed, 5 skipped on a clean checkout
python tools/check_public_hygiene.py                        # -> Public hygiene passed
```
</details>

## How It Works: Architecture & Quorum

<p align="center">
  <img src="docs/assets/task-tree-quorum.svg" width="100%" alt="Task tree and routing. A coordinator splits a task and dispatches it to parallel authors under code-enforced budgets. The combined result goes to the deterministic Stage-4 notary, then to an isolated, read-only verifier panel where two of three decide; targeted rework returns to the authors. Routing table: flagship models author (Claude Fable 5.2, GPT-6.2 Astra, Gemini 4 Carbon); reviewers are picked for specificity (Gemini 3.8 Flash J = +0.958, Claude Opus 5.5 J = +0.792, GPT-6.2 Astra J = +0.583).">
</p>

| Stage / Guard | Code Contract | What Is Enforced |
|---|---|---|
| **Code-Enforced Budgets** | `engine.py`, `config.py`, `routing.py` | Root is depth `0`; a task at `max_depth` cannot delegate, a round spawns at most `max_children` subtasks, and `max_calls` counts every model call in the tree, reviews included. `'medium'` is the lowest effort ever sent. |
| **Coordinator & Parallel Authors** | `engine.py`, `prompts.py`, `adapters/` | Root routes as `manage` (executes directly or emits typed splits); independent subtasks run in parallel, dependent subtasks wait, and failed subtasks surface explicitly to their parent. |
| **Stage-4 Deterministic Notary** | `components.py` (`ro check-evidence`) | Verifies pinned [EvidPort](https://github.com/NingyuSUN/evidport) passages/quotes, [BioAI Evidence Validator](https://github.com/NingyuSUN/bioai-evidence-validator) records + `--reference-standard` back-loop precedent (`BEV025`/`BEV019`), and advisory memory notes; rejections halt `ro gate` before model review. |
| **Read-Only `2/3` Verifier Quorum** | `engine.py`, `protocol.py` | Reviews are strictly read-only (`1` cross-channel reviewer on `standard`; `2/3` quorum on `budget`/`deep`); lone objections log as dissent while reviewer escalations always block auto-acceptance. |
| **SQLite Crash Recovery** | `store.py`, `engine.py` (`ro resume`) | State persists in SQLite: on resume, finished tasks are reused, an interrupted read-only call is run again, and an interrupted write-capable call is held for a manual check. |

**3-Tool Self-Improving Closed Loop:**
1. **[EvidPort](https://github.com/NingyuSUN/evidport) (Provenance):** Pins primary source bytes and immutable block citations (`evidence:cv_<sha256>#b<n>`), admitting only verbatim quotes from non-revoked extractions.
2. **[BioAI Evidence Validator](https://github.com/NingyuSUN/bioai-evidence-validator) (Deterministic Gate + Gold-Standard Back-Loop):** Audits typed records against pinned bytes and sealed `human_gold` / `source_verified` releases (`validator.reference_standard` -> `--reference-standard=<path>`), routing repeat hallucinations, opposing-polarity claims (`BEV025`), and retracted/revoked sources (`BEV019`) to human review without ever weakening byte-level verification.
3. **Research Orchestrator (Bounded Multi-Model Cross-Validation):** Enforces call/depth budgets in code, halts `ro gate` on Stage-4 rejections at `$0` reviewer spend, runs asymmetric `2/3` verifier quorums, and records rounds (`ro record`).

## Documentation & Scope

| Resource | Entry Point |
|---|---|
| 6-Stage Loop & Routing Rules | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [docs/ROUTING_AND_QUORUM.md](docs/ROUTING_AND_QUORUM.md) |
| Full P3 1,301-Evaluation Study | [benchmarks/p3_multitier/REPORT.md](benchmarks/p3_multitier/REPORT.md) · [benchmarks/p3_multitier/README.md](benchmarks/p3_multitier/README.md) |
| CLI Reference, Limits & Milestones | [docs/USAGE.md](docs/USAGE.md) · [PROJECT_INDEX.md](PROJECT_INDEX.md) · [docs/LIMITATIONS.md](docs/LIMITATIONS.md) |

Research Orchestrator is open-source research orchestration tooling under the [MIT License](LICENSE).
