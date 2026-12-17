# research-orchestrator project index

Public milestone record for this repository. Day-to-day working notes are kept outside the public tree.

## Current state

- **Version:** 1.0.0 (tag `v1.0.0`), MIT licence, Python 3.10+ standard library, no runtime dependencies.
- **What it is:** a command-line orchestrator in which a lead task either does the work or splits it; each call is
  routed to a channel, model and effort level by rule; depth, subtask and call budgets are enforced by the program;
  and a result is reported as accepted only after the deterministic evidence stage and an independent review.
- **Tests:** on a clean checkout 189 tests pass (180 orchestrator tests and 9 benchmark-integrity tests) and
  5 integration tests are skipped; they run only with local EvidPort, Validator and memory installations.
- **Measured evidence:** the P3 multi-tier verification benchmark in
  [`benchmarks/p3_multitier/`](benchmarks/p3_multitier/REPORT.md). What it does and does not show is in
  [`docs/LIMITATIONS.md`](docs/LIMITATIONS.md).

## Milestones

| Date | Milestone |
|---|---|
| 2026-11-19 to 2026-11-20 | First working version: bounded task tree, rule-based routing by task type, difficulty and model class, call budgets, blind cross-vendor review, recovery from SQLite state. Version 1.0.0 fixed on 2026-11-20. |
| 2026-11-24 | Composable Stage 4 to 6 commands (`ro check-evidence`, `ro panel`, `ro gate`, `ro record`), the Antigravity (`agy`) adapter, warm rework continuation and the post-rework dissent quorum. |
| 2026-11-27 to 2026-11-30 | P3 multi-tier verification benchmark: 1,301 evaluations of 10 models from 3 vendors on 48 blind review items. The review rule was changed to run the deterministic Stage 4 first, followed by one cross-channel reviewer or a two-of-three quorum, by tier. |
| 2026-11-30 | First public release under MIT, with the benchmark tables, figures and report. |
| 2026-12-03 | Hardening of subprocess argument framing, configuration and JSON validation, and `show_plan` on an empty store. |
| 2026-12-14 | `validator.reference_standard` setting and `--reference-standard` flag: a frozen, human-adjudicated reference release is passed to the validator, and a missing path fails closed. |

## Where to look

| Topic | File |
|---|---|
| Commands, configuration and tests | [`docs/USAGE.md`](docs/USAGE.md) |
| Stages and data flow | [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) |
| Routing and review rules, with the measurements behind them | [`docs/ROUTING_AND_QUORUM.md`](docs/ROUTING_AND_QUORUM.md) |
| Limits of the evidence | [`docs/LIMITATIONS.md`](docs/LIMITATIONS.md) |
| Model-selection sources and findings | [`reference/model-selection/`](reference/model-selection/) |
| Round records with evidence fingerprints | [`knowledge_network/rounds/`](knowledge_network/rounds/) |

## Not yet established

- End-to-end orchestration runs have not been measured against a single-model baseline.
- The benchmark uses small, balanced, constructed fixtures; its statistics are exploratory.
- The reference-standard feedback loop is wired and tested, but its effect has not been measured.
