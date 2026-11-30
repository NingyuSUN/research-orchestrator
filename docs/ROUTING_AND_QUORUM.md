# Routing and quorum

[The recommended preset](../configs/recommended.toml) routes authoring by task type and
available channel capabilities. Its main models are Fable 5.2, Astra 6.2 and Carbon 4.
Reviewer routing follows a separate choice. `channels.<name>.review_model` sets a
channel's reviewer model, and `tiers.<name>.review_models` can override it for a tier.
The preset uses Opus 5.5, Flash 3.8 and Astra 6.2 where available. A single reviewer is
selected in configured channel order while preferring a channel other than the author's.
If only the author's channel is usable, the router flags the review as non-independent.

Start `configs/local.toml` with the following include.

```toml
include = ["recommended.toml"]
```

Add the `[evidence]` and `[validator]` settings from the
[example config](../configs/example.toml), enabling both with local commands and a store.
Keys set in the local file override the included preset. Select a tier with `ro run --tier <tier>`, `ro gate --tier <tier>`,
or the task JSON. The named model assignments below refer to this preset.

| Tier | Root plan | Root result review |
|---|---|---|
| `budget` | Dispatch the lead's plan | Stage 4, then two-of-three quorum with Haiku 5.5, Terra 6.1 and Flash 3.8 |
| `standard` (default) | Dispatch the lead's plan | Stage 4, then one cross-channel reviewer selected from Opus 5.5, Flash 3.8 and Astra 6.2 |
| `deep` | Higher-effort lead planning and cross-channel review of the root split | Stage 4, then two-of-three quorum with Opus 5.5, Flash 3.8 and Astra 6.2 |

The preset uses a single reviewer on child results that require review. In an all-channel
panel, a reviewer from the author's channel is marked as non-independent. The result
needs at least two effective acceptances, including one from another channel. Two
acceptances can carry a result with a recorded revision dissent
(`accepted_with_dissent`). The preset treats minor-only findings as notes.
A blocking objection can still send a **plan** back for revision. A reviewer escalation
or a failing final evidence check prevents automatic acceptance. Unavailable reviewers
and operational errors are recorded alongside verdicts.

## P3 evidence

The measurements come from the P3 multi-tier verification benchmark in
[`benchmarks/p3_multitier/`](../benchmarks/p3_multitier/). Its
[technical report](../benchmarks/p3_multitier/REPORT.md) gives every count, paired test,
cost and latency figure, and the data and scripts beside it regenerate the tables and
figures. The study covers 1,301 evaluations across 10 models from three vendors: 931
isolated model calls in the multi-tier extension and 370 from the baseline study.

| Policy choice | P3 finding behind it |
|---|---|
| Run Stage 4 before model review of completed results | Stage 4 is a `$0` notary: 10/24 defects and 0/24 clean items blocked, 1.59 s median, no model spend |
| Review with a lighter, more specific model than the author | Asymmetric reviewer scaling: with Stage 4, `flash38` reached J = +0.958 and `opus55` J = +0.792, against J = +0.708 for the flagship `fable` |
| Accept on a `2/3` majority and record dissent | Majority voting kept 24/24 recall in all four gated panels and cut false blocks in each |
| Do not send a lone objection back for rework | 30–50% of false-blocked clean items became incorrect after revision |

### Stage 4 and reviewer scaling

P3 compared reviewers at fixed high effort on 48 blind items, split evenly between
defective and clean artifacts. Stage 4 alone blocked 10/24 defects and 0/24 clean items
at a median of 1.59 seconds and $0 in model spend. The gate lifted Flash 3.8 and
Haiku 5.5 from 22/24 to 24/24 defect recall. With Stage 4, Flash false-blocked 1/24
clean items (Youden's J = 0.958), Opus 5.5 false-blocked 5/24 (J = 0.792), and
Astra 6.2 false-blocked 10/24 (J = 0.583).

![Recall, false-block rate and Youden's J for ten reviewers alone and with Stage 4](../benchmarks/p3_multitier/figures/fig1_reviewer_scaling.svg)

### Quorum

All measured gated panels recalled 24/24 defects. A two-acceptance quorum reduced false
blocks compared with requiring all three reviewers to accept.

| P3 panel | Unanimous false blocks | Majority false blocks | Majority J |
|---|---:|---:|---:|
| Tier 1 · Fable / Astra / Carbon | 10/24 | 8/24 | 0.667 |
| Tier 2 · Opus / Sol / Neon | 11/24 | 7/24 | 0.708 |
| Tier 3 · Sonnet / Terra / Flash | 14/24 | 7/24 | 0.708 |
| Budget · Haiku / Terra / Flash | 13/24 | 5/24 | 0.792 |

The budget panel alone recalled 22/24 defects under majority voting. Stage 4 caught the
two missed provenance defects. The published panel aggregates support using a majority
quorum for deep review. The configured Opus/Astra/Flash combination has no separate P3
aggregate. The budget panel's reported Claude spend was $0.12 across the set. The other
channels did not report USD.

![Detection and false-block rates for four reviewer panels under unanimous and two-of-three voting](../benchmarks/p3_multitier/figures/fig2_panel_quorum.svg)

### Rework

Rework trials found that 30–50% of **false-blocked clean items** became incorrect after
revision in the evaluated conditions. Under a unanimous rule any single objection sends
the work back, so each false block exposes correct work to that risk. A `2/3` majority
quorum removes lone revision-request (`revise`) false blocks and records the minority view
as dissent while preserving accepted work (at runtime, `engine.py` still escalates if any
reviewer emits `escalate`; the P3 table reports the benchmark's two-of-three voting rule,
where `escalate` counted as one block vote). Rework after a majority block was not measured separately.

These small, deliberately balanced fixtures support routing choices for the tested
setup. For sample counts, pairing, timing and costs, see the
[P3 benchmark report](../benchmarks/p3_multitier/REPORT.md).
