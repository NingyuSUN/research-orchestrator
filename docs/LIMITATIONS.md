# Limitations

What Research Orchestrator and its P3 benchmark do not establish. The [README](../README.md)
keeps the headline results; the caveats that qualify them are collected here. Exact counts,
paired tests, costs and latency are in the
[P3 benchmark report](../benchmarks/p3_multitier/REPORT.md).

## Reading the headline numbers

| Headline | What it is | What it is not |
|---|---|---|
| `$0`, 0/24 false blocks | Stage 4 alone on the 48 blind items: 10/24 defects and 0/24 clean items blocked, 1.59 s median, no model spend | A full review. Stage 4 caught 4/6 literature-provenance and 6/6 evidence-record defects, and none of the 12 ML-code and statistics defects |
| J = +0.958 | Gemini 3.8 Flash behind Stage 4: 24/24 recall, 1/24 false blocks | A ranking of models. It is one reviewer on one item set, and its exact paired p against the Stage-4-plus-Fable arm is 0.031, uncorrected |
| −62% false blocks | The budget panel under a `2/3` quorum: 13/24 → 5/24 at 24/24 recall | The typical reduction. The other gated panels went 10 → 8, 11 → 7 and 14 → 7 of 24 |
| 1,301 evaluations | Evaluation receipts across the multi-tier extension (931 isolated model calls) and the baseline study it builds on (370) | The number of rows in this release. The aggregate tables record 1,157 matched model calls (480 blind reviews; 504 authoring, self-review and repair calls; 173 paired rework calls) and 48 Stage-4 checks |
| 185 tests | Tests that pass on a clean checkout: 176 orchestrator tests and 9 benchmark integrity tests | A measure of model quality. Five further integration tests run only with local EvidPort, Validator and memory installations |

## The P3 benchmark

- **Small, balanced, constructed fixtures.** Blind review used 48 prebuilt items, 24 defective
  and 24 clean, in four strata of six and six. Authoring used 24 prompts per model. The set does
  not estimate defect prevalence or false-block rates in open-ended production workloads, and
  some items share structure by design.
- **Exploratory statistics.** McNemar p-values are exact under the paired-test assumptions and
  are reported without correction for multiple comparisons. Subgroup denominators are small.
- **Rework rests on few items.** The 30–50% clean-item regression comes from 10 to 12
  false-blocked clean items per condition (3/10 to 6/12). Rework after a majority block was not
  measured separately.
- **Task-specific scoring.** Authoring scores use strict artifact checks written for these
  tasks. Their absolute levels depend on those checks and on the tasks selected.
- **One effort setting.** Every model ran at the provider's high effort setting. Provider
  implementations and runtime conditions can vary between runs.
- **Partial cost telemetry.** Only the `claude` channel reported USD. Panel dollar figures are
  lower bounds, and missing provider costs are left out of the cost frontier. Logged USD describes
  the calls made, including subscription setups; it is not a list price or a quota weight.
  Latency estimates include calls a production gate could skip after a block.
- **Aggregates only.** The release holds the aggregate statistics and the scripts that redraw
  the tables and figures from them. Item-level artifacts, prompts, per-call judgments and
  provider logs are outside the release, which limits independent rescoring and rerunning.

## The review policy

- **The deep-tier panel has no aggregate of its own.** The measured panels support a majority
  quorum for deep review. The configured Opus 5.5, Astra 6.2 and Flash 3.8 combination was not
  measured as a panel.
- **The standard tier is not a quorum.** It uses Stage 4 and one cross-channel reviewer. The
  two-of-three quorum applies to the `budget` and `deep` tiers.
- **Benchmark votes and runtime escalation differ.** P3 counted an escalation as one block vote
  under its two-of-three rule. At runtime, any reviewer escalation prevents automatic acceptance.
- **Tested artifacts only.** The reviewer preset draws on P3 for the artifact kinds it covered.
  Authoring defaults draw on model-selection references and channel capabilities.
- **End-to-end runs are unmeasured.** P3 measures artifact review and repair on fixed fixtures.
  Quality and cost for open-ended orchestrated runs remain unmeasured.

## The orchestrator

- **Routing is rule-based and does not learn.** Past results do not change the rule table.
- **Labels are the lead's judgement.** Whether a task is "long", and the type, difficulty and
  model class of each part, are decided by the lead model, or by you through
  `--delegate require`. The program checks that the labels are valid, not that they are right.
  A hard part mislabelled as light work goes to the weaker model, and only a failure or the
  lead's own check would catch it.
- **Model identity is reported by one channel.** Only the `claude` channel reports which model
  actually answered. A different model than the one asked for (vendors re-route some biology
  requests) is flagged in the report and logged as a `model_fallback` event. `codex` and `gemini`
  calls can only record the model that was requested.
- **Quotation checks settle transcription.** A claim is checked for an exact, admitted
  quotation. That does not show that the quotation supports the claim, or that the claim is true.
- **Structured claims only.** Claim-to-record conversion takes structured cited claims. Tasks
  can also name existing Validator records.
- **Tests cover control logic.** The suite uses scripted adapters and optional local
  integration fixtures. Model quality is measured separately, in P3.

## Channels and sandboxing

- **Gemini read-only access is by instruction.** In the default mode a read-only task on the
  `gemini` channel is read-only only because the prompt says so. `run_commands = false` brings
  back plan mode with no shell commands.
- **Broad permission rules escape the sandbox.** `permissions.allow` rules in the Antigravity
  settings apply inside and outside the sandbox, so a broad command rule runs unsandboxed
  without asking.
- **Interrupted writes need a person.** An interrupted write-capable call is held for a manual
  check and is never rerun automatically.

See the [usage reference](USAGE.md) for the channel table and the limits the program enforces,
and [routing and quorum](ROUTING_AND_QUORUM.md) for the measurements behind the review policy.
