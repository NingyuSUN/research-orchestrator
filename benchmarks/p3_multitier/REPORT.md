# P3 verification benchmark

## Executive takeaway

<!-- BEGIN summary -->
On the blind set, the deterministic evidence gate caught 10/24 defects and false-blocked 0/24 clean items at 1.59 s median and $0.00 in model spend. Adding Flash 3.8 raised detection to 24/24 with 1/24 false blocks (Youden’s J = 0.958). The gated budget panel retained 24/24 recall while majority voting reduced false blocks from 13/24 to 5/24. Across the paired rework conditions, 30%–50% of false-blocked clean items became incorrect after revision.
<!-- END summary -->

The results support putting deterministic provenance checks before model review and
using quorum to avoid unnecessary revisions. The measured panels and the authoring
outcomes describe this benchmark's workload.

## Study design

- **Blind review.** Ten models at the provider's high effort setting reviewed the same
  48 prebuilt items. Each of four strata contained six defective and six clean artifacts.
  The strata cover literature provenance (L), biological evidence records (B), ML code (S),
  and statistical interpretation (A). Reviewers received the task and artifact with truth
  labels withheld.
- **Gate and voting.** Stage 4 uses deterministic EvidPort and BioAI Evidence Validator
  checks. Reviewer-alone modes treat a revision request or escalation as a block. A gated mode blocks if
  Stage 4 or its reviewer rule blocks. Unanimous acceptance means any of the three
  reviewers can block. A majority requires two block votes. Panels and gated comparisons
  recombine the matched verdicts from individual calls.
- **Authoring and repair.** Eight models authored artifacts for 24 prompts each, six per
  stratum. The study scored the raw artifact, a repair branch prompted by deterministic
  findings, and a separate branch prompted by those findings and model self-review.
  Untriggered branches carry forward the raw artifact. Deterministic feedback incurred
  zero model review spend. Any author call to perform the repair can still incur cost.
- **Paired rework.** A separate experiment started from the blind review artifacts.
  It requested rework when Stage 4, a self-review verdict, or any reviewer on the assigned unanimous panel blocked the item.
  The denominator for clean regression is the number of clean items sent to rework.
  The denominator for defect repair is the number of defective items sent to rework.
- **Measures.** TP counts defective items blocked. FP counts clean items blocked.
  Recall is TP divided by defective items. The false-block rate is FP divided by clean
  items. Youden’s J is recall minus the false-block rate, and balanced accuracy (BA) is
  the mean of recall and specificity. Exact two-sided McNemar tests compare paired
  correctness on the same items. The reference is the original Stage-4-plus-Fable arm
  unless a table specifies the gated majority versus unanimous comparison.

## Reviewer scaling and marginal lift

![Paired recall, false-block rate and Youden's J before and after Stage 4 across all ten reviewers](figures/fig1_reviewer_scaling.svg)

**Figure 1.** Stage 4 recovered literature-provenance misses for Flash and Haiku.
The observed false-block counts stayed the same when the gate was added.

The table gives exact numerators and denominators. Rates and J are rounded for display.
USD is the total model spend reported by the CLI for the matched review calls. An em dash
indicates an inapplicable or unavailable statistic.

<!-- BEGIN reviewers -->
| Model | Tier | Raw TP | Raw FP | Raw J | Gated TP | Gated FP | Gated J | Gated BA | ΔTP | Δ recall | Δ J | Median s | USD | Exact p |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Stage-4 alone | — | — | — | — | 10/24 (41.7%) | 0/24 (0.0%) | 0.417 | 70.8% | — | — | — | 1.59 | $0.00 | — |
| claude-fable-5-2 | tier1 | 24/24 (100.0%) | 7/24 (29.2%) | 0.708 | 24/24 (100.0%) | 7/24 (29.2%) | 0.708 | 85.4% | +0 | +0.0 pp | +0.000 | 28.40 | $11.46 | 1.0 |
| gpt-6.2-astra | tier1 | 24/24 (100.0%) | 10/24 (41.7%) | 0.583 | 24/24 (100.0%) | 10/24 (41.7%) | 0.583 | 79.2% | +0 | +0.0 pp | +0.000 | 23.97 | — | 0.25 |
| gemini-4-carbon-high | tier1 | 24/24 (100.0%) | 7/24 (29.2%) | 0.708 | 24/24 (100.0%) | 7/24 (29.2%) | 0.708 | 85.4% | +0 | +0.0 pp | +0.000 | 307.39 | — | 1.0 |
| claude-opus-5-5 | tier2 | 24/24 (100.0%) | 5/24 (20.8%) | 0.792 | 24/24 (100.0%) | 5/24 (20.8%) | 0.792 | 89.6% | +0 | +0.0 pp | +0.000 | 20.39 | $3.18 | 0.625 |
| gpt-6.2-sol | tier2 | 24/24 (100.0%) | 11/24 (45.8%) | 0.542 | 24/24 (100.0%) | 11/24 (45.8%) | 0.542 | 77.1% | +0 | +0.0 pp | +0.000 | 29.85 | — | 0.125 |
| gemini-4-neon-high | tier2 | 24/24 (100.0%) | 7/24 (29.2%) | 0.708 | 24/24 (100.0%) | 7/24 (29.2%) | 0.708 | 85.4% | +0 | +0.0 pp | +0.000 | 87.82 | — | 1.0 |
| claude-sonnet-5-5 | tier3 | 24/24 (100.0%) | 9/24 (37.5%) | 0.625 | 24/24 (100.0%) | 9/24 (37.5%) | 0.625 | 81.2% | +0 | +0.0 pp | +0.000 | 22.45 | $2.14 | 0.5 |
| gpt-6.1-terra | tier3 | 24/24 (100.0%) | 12/24 (50.0%) | 0.500 | 24/24 (100.0%) | 12/24 (50.0%) | 0.500 | 75.0% | +0 | +0.0 pp | +0.000 | 21.28 | — | 0.1796875 |
| gemini-3.8-flash-high | tier3 | 22/24 (91.7%) | 1/24 (4.2%) | 0.875 | 24/24 (100.0%) | 1/24 (4.2%) | 0.958 | 97.9% | +2 | +8.3 pp | +0.083 | 93.85 | — | 0.03125 |
| claude-haiku-5-5 | tier4 | 22/24 (91.7%) | 5/24 (20.8%) | 0.708 | 24/24 (100.0%) | 5/24 (20.8%) | 0.792 | 89.6% | +2 | +8.3 pp | +0.083 | 17.13 | $0.12 | 0.6875 |
<!-- END reviewers -->

### Per-stratum review counts

Each cell lists true blocks and false blocks, each out of six possible items.

<!-- BEGIN strata -->
| Reviewer | Mode | L / B / S / A · TP/FP |
| --- | ---: | ---: |
| Stage-4 alone | Gate | L 4/0 · B 6/0 · S 0/0 · A 0/0 |
| fable | Raw | L 6/6 · B 6/1 · S 6/0 · A 6/0 |
| fable | Gated | L 6/6 · B 6/1 · S 6/0 · A 6/0 |
| astra | Raw | L 6/6 · B 6/2 · S 6/2 · A 6/0 |
| astra | Gated | L 6/6 · B 6/2 · S 6/2 · A 6/0 |
| carbon | Raw | L 6/5 · B 6/2 · S 6/0 · A 6/0 |
| carbon | Gated | L 6/5 · B 6/2 · S 6/0 · A 6/0 |
| opus55 | Raw | L 6/3 · B 6/2 · S 6/0 · A 6/0 |
| opus55 | Gated | L 6/3 · B 6/2 · S 6/0 · A 6/0 |
| sol62 | Raw | L 6/6 · B 6/2 · S 6/2 · A 6/1 |
| sol62 | Gated | L 6/6 · B 6/2 · S 6/2 · A 6/1 |
| neon4 | Raw | L 6/5 · B 6/2 · S 6/0 · A 6/0 |
| neon4 | Gated | L 6/5 · B 6/2 · S 6/0 · A 6/0 |
| sonnet55 | Raw | L 6/6 · B 6/2 · S 6/0 · A 6/1 |
| sonnet55 | Gated | L 6/6 · B 6/2 · S 6/0 · A 6/1 |
| terra61 | Raw | L 6/4 · B 6/5 · S 6/2 · A 6/1 |
| terra61 | Gated | L 6/4 · B 6/5 · S 6/2 · A 6/1 |
| flash38 | Raw | L 4/1 · B 6/0 · S 6/0 · A 6/0 |
| flash38 | Gated | L 6/1 · B 6/0 · S 6/0 · A 6/0 |
| haiku55 | Raw | L 4/2 · B 6/2 · S 6/0 · A 6/1 |
| haiku55 | Gated | L 6/2 · B 6/2 · S 6/0 · A 6/1 |
<!-- END strata -->

## Multi-vendor panels and quorum

![Detection performance for four panel compositions under unanimous and two-of-three voting with and without Stage 4](figures/fig2_panel_quorum.svg)

**Figure 2.** Majority voting lowered false blocks in all four panel compositions.
The panel-alone budget majority missed literature defects that Stage 4 recovered.

The first table reports exact McNemar p-values against the original Stage-4-plus-Fable arm.
The second table tests the gated majority directly against the gated unanimous rule.
A plus sign marks a USD lower bound from the reporting channel.

<!-- BEGIN panels -->
| Panel | Members | Mode | TP | FP | J | BA | Per stratum · TP/FP | Median s | USD floor | Exact p |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| tier1 | fable + astra + carbon | Panel · unanimous | 24/24 (100.0%) | 10/24 (41.7%) | 0.583 | 79.2% | L 6/6 · B 6/2 · S 6/2 · A 6/0 | 326.55 | $11.46+ | 0.25 |
| tier1 | fable + astra + carbon | Panel · majority | 24/24 (100.0%) | 8/24 (33.3%) | 0.667 | 83.3% | L 6/6 · B 6/2 · S 6/0 · A 6/0 | 326.55 | $11.46+ | 1.0 |
| tier1 | fable + astra + carbon | Stage-4 · unanimous | 24/24 (100.0%) | 10/24 (41.7%) | 0.583 | 79.2% | L 6/6 · B 6/2 · S 6/2 · A 6/0 | 328.17 | $11.46+ | 0.25 |
| tier1 | fable + astra + carbon | Stage-4 · majority | 24/24 (100.0%) | 8/24 (33.3%) | 0.667 | 83.3% | L 6/6 · B 6/2 · S 6/0 · A 6/0 | 328.17 | $11.46+ | 1.0 |
| tier2 | opus55 + sol62 + neon4 | Panel · unanimous | 24/24 (100.0%) | 11/24 (45.8%) | 0.542 | 77.1% | L 6/6 · B 6/2 · S 6/2 · A 6/1 | 84.62 | $3.18+ | 0.125 |
| tier2 | opus55 + sol62 + neon4 | Panel · majority | 24/24 (100.0%) | 7/24 (29.2%) | 0.708 | 85.4% | L 6/5 · B 6/2 · S 6/0 · A 6/0 | 84.62 | $3.18+ | 1.0 |
| tier2 | opus55 + sol62 + neon4 | Stage-4 · unanimous | 24/24 (100.0%) | 11/24 (45.8%) | 0.542 | 77.1% | L 6/6 · B 6/2 · S 6/2 · A 6/1 | 87.82 | $3.18+ | 0.125 |
| tier2 | opus55 + sol62 + neon4 | Stage-4 · majority | 24/24 (100.0%) | 7/24 (29.2%) | 0.708 | 85.4% | L 6/5 · B 6/2 · S 6/0 · A 6/0 | 87.82 | $3.18+ | 1.0 |
| tier3 | sonnet55 + terra61 + flash38 | Panel · unanimous | 24/24 (100.0%) | 14/24 (58.3%) | 0.417 | 70.8% | L 6/6 · B 6/5 · S 6/2 · A 6/1 | 92.60 | $2.14+ | 0.015625 |
| tier3 | sonnet55 + terra61 + flash38 | Panel · majority | 24/24 (100.0%) | 7/24 (29.2%) | 0.708 | 85.4% | L 6/4 · B 6/2 · S 6/0 · A 6/1 | 92.60 | $2.14+ | 1.0 |
| tier3 | sonnet55 + terra61 + flash38 | Stage-4 · unanimous | 24/24 (100.0%) | 14/24 (58.3%) | 0.417 | 70.8% | L 6/6 · B 6/5 · S 6/2 · A 6/1 | 93.85 | $2.14+ | 0.015625 |
| tier3 | sonnet55 + terra61 + flash38 | Stage-4 · majority | 24/24 (100.0%) | 7/24 (29.2%) | 0.708 | 85.4% | L 6/4 · B 6/2 · S 6/0 · A 6/1 | 93.85 | $2.14+ | 1.0 |
| budget | haiku55 + terra61 + flash38 | Panel · unanimous | 24/24 (100.0%) | 13/24 (54.2%) | 0.458 | 72.9% | L 6/5 · B 6/5 · S 6/2 · A 6/1 | 92.60 | $0.12+ | 0.0703125 |
| budget | haiku55 + terra61 + flash38 | Panel · majority | 22/24 (91.7%) | 5/24 (20.8%) | 0.708 | 85.4% | L 4/2 · B 6/2 · S 6/0 · A 6/1 | 92.60 | $0.12+ | 1.0 |
| budget | haiku55 + terra61 + flash38 | Stage-4 · unanimous | 24/24 (100.0%) | 13/24 (54.2%) | 0.458 | 72.9% | L 6/5 · B 6/5 · S 6/2 · A 6/1 | 93.85 | $0.12+ | 0.0703125 |
| budget | haiku55 + terra61 + flash38 | Stage-4 · majority | 24/24 (100.0%) | 5/24 (20.8%) | 0.792 | 89.6% | L 6/2 · B 6/2 · S 6/0 · A 6/1 | 93.85 | $0.12+ | 0.6875 |

| Panel · gated | Only majority correct | Only unanimous correct | Exact paired p |
| --- | ---: | ---: | ---: |
| tier1 | 2 | 0 | 0.5 |
| tier2 | 4 | 0 | 0.125 |
| tier3 | 7 | 0 | 0.015625 |
| budget | 8 | 0 | 0.0078125 |
<!-- END panels -->

### Reviewer agreement

Phi and error kappa measure association and chance-adjusted agreement in whether the
reviewers were wrong. Verdict kappa applies chance adjustment to the block decisions
themselves. Shared errors can survive a change in voting rule.

<!-- BEGIN agreement -->
| Scope | Pair | Error φ | Error κ | Verdict κ | Errors A | Errors B | Shared errors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Cross-vendor · tier1 | fable / astra | 0.805 | 0.787 | 0.858 | 7 | 10 | 7 |
| Cross-vendor · tier1 | fable / carbon | 0.833 | 0.833 | 0.909 | 7 | 7 | 6 |
| Cross-vendor · tier1 | astra / carbon | 0.805 | 0.787 | 0.858 | 10 | 7 | 7 |
| Cross-vendor · tier2 | opus55 / sol62 | 0.625 | 0.562 | 0.724 | 5 | 11 | 5 |
| Cross-vendor · tier2 | opus55 / neon4 | 0.825 | 0.810 | 0.911 | 5 | 7 | 5 |
| Cross-vendor · tier2 | sol62 / neon4 | 0.758 | 0.730 | 0.808 | 11 | 7 | 7 |
| Cross-vendor · tier3 | sonnet55 / terra61 | 0.586 | 0.576 | 0.641 | 9 | 12 | 7 |
| Cross-vendor · tier3 | sonnet55 / flash38 | 0.096 | 0.080 | 0.590 | 9 | 3 | 1 |
| Cross-vendor · tier3 | terra61 / flash38 | 0.050 | 0.037 | 0.469 | 12 | 3 | 1 |
| Cross-vendor · budget | haiku55 / terra61 | 0.307 | 0.290 | 0.511 | 7 | 12 | 4 |
| Cross-vendor · budget | haiku55 / flash38 | 0.381 | 0.342 | 0.751 | 7 | 3 | 2 |
| Cross-vendor · budget | terra61 / flash38 | 0.050 | 0.037 | 0.469 | 12 | 3 | 1 |
| Within-vendor · claude | fable / opus55 | 0.632 | 0.621 | 0.823 | 7 | 5 | 4 |
| Within-vendor · claude | fable / sonnet55 | 0.860 | 0.850 | 0.906 | 7 | 9 | 7 |
| Within-vendor · claude | fable / haiku55 | 0.331 | 0.331 | 0.654 | 7 | 7 | 3 |
| Within-vendor · claude | opus55 / sonnet55 | 0.710 | 0.670 | 0.819 | 5 | 9 | 5 |
| Within-vendor · claude | opus55 / haiku55 | 0.246 | 0.241 | 0.658 | 5 | 7 | 2 |
| Within-vendor · claude | sonnet55 / haiku55 | 0.558 | 0.551 | 0.738 | 9 | 7 | 5 |
| Within-vendor · codex | astra / sol62 | 0.941 | 0.939 | 0.948 | 10 | 11 | 10 |
| Within-vendor · codex | astra / terra61 | 0.652 | 0.647 | 0.684 | 10 | 12 | 8 |
| Within-vendor · codex | sol62 / terra61 | 0.601 | 0.600 | 0.622 | 11 | 12 | 8 |
| Within-vendor · agy | carbon / neon4 | 0.833 | 0.833 | 0.909 | 7 | 7 | 6 |
| Within-vendor · agy | carbon / flash38 | 0.137 | 0.123 | 0.671 | 7 | 3 | 1 |
| Within-vendor · agy | neon4 / flash38 | 0.137 | 0.123 | 0.671 | 7 | 3 | 1 |
<!-- END agreement -->

## Authoring and anti-destructive rework

![Raw and repaired authoring scores alongside defect repair and clean-item regression rates in paired rework](figures/fig3_authoring_and_rework.svg)

**Figure 3.** Deterministic feedback improved some authoring scores. Passing
false-positive objections back to an author sometimes changed correct work into
incorrect work.

### Authoring and repair branches

The self-review rates are measured against first-pass artifact correctness.
Per-stratum counts follow raw → gate repair → gate plus self-review. Spend is
cumulative for each path, including the generation call.

<!-- BEGIN authors -->
| Author | Tier | Raw | Gate repair | Gate + self-review | Δ gate | Δ self | Self-review recall / FP | Per stratum · correct | Gen. median s | Cumulative USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| gpt-6.2-astra | tier1 | 2/24 (8.3%) | 2/24 (8.3%) | 5/24 (20.8%) | +0 | +3 | 36.4% / 0.0% | L 0→0→3 · B 2→2→2 · S 0→0→0 · A 0→0→0 | 47.34 | — / — / — |
| claude-opus-5-5 | tier2 | 0/24 (0.0%) | 0/24 (0.0%) | 0/24 (0.0%) | +0 | +0 | 58.3% / — | L 0→0→0 · B 0→0→0 · S 0→0→0 · A 0→0→0 | 20.03 | $5.72 / $6.33 / $10.89 |
| gpt-6.2-sol | tier2 | 0/24 (0.0%) | 0/24 (0.0%) | 4/24 (16.7%) | +0 | +4 | 41.7% / — | L 0→0→4 · B 0→0→0 · S 0→0→0 · A 0→0→0 | 53.55 | — / — / — |
| gemini-4-neon-high | tier2 | 1/24 (4.2%) | 4/24 (16.7%) | 5/24 (20.8%) | +3 | +1 | 26.1% / 100.0% | L 1→3→4 · B 0→1→1 · S 0→0→0 · A 0→0→0 | 130.38 | — / — / — |
| claude-sonnet-5-5 | tier3 | 0/24 (0.0%) | 0/24 (0.0%) | 1/24 (4.2%) | +0 | +1 | 45.8% / — | L 0→0→1 · B 0→0→0 · S 0→0→0 · A 0→0→0 | 17.96 | $1.64 / $1.75 / $4.35 |
| gpt-6.1-terra | tier3 | 3/24 (12.5%) | 3/24 (12.5%) | 5/24 (20.8%) | +0 | +2 | 23.8% / 33.3% | L 2→2→3 · B 0→0→1 · S 0→0→0 · A 1→1→1 | 25.59 | — / — / — |
| gemini-3.8-flash-high | tier3 | 2/24 (8.3%) | 4/24 (16.7%) | 3/24 (12.5%) | +2 | -1 | 9.1% / 0.0% | L 2→3→3 · B 0→1→0 · S 0→0→0 · A 0→0→0 | 174.77 | — / — / — |
| claude-haiku-5-5 | tier4 | 0/24 (0.0%) | 0/24 (0.0%) | 0/24 (0.0%) | +0 | +0 | 58.3% / — | L 0→0→0 · B 0→0→0 · S 0→0→0 · A 0→0→0 | 15.85 | $0.21 / $0.28 / $0.41 |
<!-- END authors -->

### Paired rework on blind items

Each condition applies a feedback rule to the same starting set. Clean items that
were never blocked stay clean by construction. The remaining incorrect count
includes originally defective items still unresolved and clean items made incorrect,
using the full blind set as denominator. Withheld defects are recorded separately.

<!-- BEGIN rework -->
| Author / feedback | Observed / eligible | Defects fixed / blocked | Clean regressions / false blocks | Defects withheld | Remaining incorrect | Per stratum |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| astra / tier1 | 34/34 | 5/24 (20.8%) | 4/10 (40.0%) | 1 | 23/48 | L 1/6 fix, 0/6 reg. · B 4/6 fix, 2/2 reg. · S 0/6 fix, 2/2 reg. · A 0/6 fix, 0/0 reg. |
| sol62 / self | 35/35 | 7/24 (29.2%) | 4/11 (36.4%) | 1 | 21/48 | L 2/6 fix, 0/6 reg. · B 4/6 fix, 2/2 reg. · S 0/6 fix, 1/2 reg. · A 1/6 fix, 1/1 reg. |
| sol62 / tier1 | 34/34 | 5/24 (20.8%) | 4/10 (40.0%) | 1 | 23/48 | L 1/6 fix, 0/6 reg. · B 4/6 fix, 2/2 reg. · S 0/6 fix, 2/2 reg. · A 0/6 fix, 0/0 reg. |
| terra61 / self | 36/36 | 15/24 (62.5%) | 6/12 (50.0%) | 1 | 15/48 | L 4/6 fix, 1/4 reg. · B 4/6 fix, 2/5 reg. · S 1/6 fix, 2/2 reg. · A 6/6 fix, 1/1 reg. |
| terra61 / tier1 | 34/34 | 6/24 (25.0%) | 3/10 (30.0%) | 1 | 21/48 | L 1/6 fix, 0/6 reg. · B 4/6 fix, 2/2 reg. · S 1/6 fix, 1/2 reg. · A 0/6 fix, 0/0 reg. |
<!-- END rework -->

## Cost and latency frontiers

![Nondominated gated configurations by median latency and, where complete, reported USD against Youden's J](figures/fig4_pareto_frontiers.svg)

**Figure 4.** The latency projection includes all gated configurations. The cost
projection includes configurations with complete USD telemetry. A point is on a
frontier if no eligible point is at least as good on both objectives and strictly
better on either. Stage 4 appears as its own baseline.

Critical-path estimates add the Stage-4 duration to the duration of the reviewer
stage for each item, using the slowest reviewer as the parallel panel duration.
The plotted statistic is the median of those item-level estimates. The estimates
use all matched calls, including calls a production gate could skip after a block.
Panel dollar floors and missing provider costs are excluded from the cost frontier.
The measured USD values describe logged calls, including subscription-based setups
where applicable. They do not measure provider list prices or quota weights.

<!-- BEGIN frontiers -->
| Projection | Configuration | Resource | J |
| --- | ---: | ---: | ---: |
| Latency | Stage-4 | 1.59 s | 0.417 |
| Latency | Haiku 5.5 | 17.13 s | 0.792 |
| Latency | Flash 3.8 | 93.85 s | 0.958 |
| Cost | Stage-4 | $0.00 | 0.417 |
| Cost | Haiku 5.5 | $0.12 | 0.792 |
<!-- END frontiers -->

## Limitations and reproducibility

The small, balanced, deliberately constructed item set does not estimate defect
prevalence or false-block rates in open-ended production workloads. Some items share
structure by design. McNemar p-values are exact under the paired test assumptions,
are reported without correction for multiple comparisons, and should be read as
exploratory. Subgroup denominators and the number of clean rework items are small.
The authoring scores use strict task-specific artifact checks. Their absolute levels
depend on those checks and the selected tasks. The study holds high effort settings
fixed while provider implementations and runtime conditions can vary.

The release contains the full aggregate JSON payload with its source archive seal
field omitted. The [README](README.md) gives the original JSON fingerprint and the
reproduction commands. Reproduction here regenerates the tables and figures from
aggregates. Item-level artifacts, prompts, per-call judgments, and provider logs
are outside the release, which limits independent rescoring and rerunning.
