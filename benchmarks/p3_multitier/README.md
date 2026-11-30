# P3 multi-tier verification benchmark

An aggregate benchmark of deterministic evidence checks, model reviewer scaling,
panel quorum, and rework for AI-assisted research. It extends a paired blind-review
study across model tiers and compares gates alongside their observed cost and latency.
It is part of [Research Orchestrator](../../README.md) and supplies the measurements
behind its [routing and quorum policy](../../docs/ROUTING_AND_QUORUM.md).

**Takeaway.** Deterministic provenance checks recovered missed defects at zero model
review cost. A two-of-three panel quorum reduced false blocks on the same blind
items. Some clean artifacts became incorrect after being sent back for repair.

![Detection and false-block rates across unanimous and majority panel configurations](figures/fig2_panel_quorum.svg)

The [technical report](REPORT.md) includes four figures, exact counts and paired
tests, the full methodology, and study limitations. The
[aggregate dataset](data/p3_multitier_summary.json) preserves the reported statistics,
including unavailable telemetry as JSON `null`.

## Key findings

The study covers 1,301 evaluations across 10 models from three vendors at a fixed high
effort setting: 931 isolated model calls in the multi-tier extension and 370 from the
baseline study it builds on. Blind review used 48 items, 24 defective and 24 clean.

| Finding | Measured result |
|---|---|
| **Stage 4 is a `$0` notary** | The deterministic gate alone blocked 10/24 defects and 0/24 clean items at a 1.59 s median and $0.00 in model spend. |
| **Review scales asymmetrically** | Behind Stage 4, the light reviewer `flash38` reached 24/24 recall with 1/24 false blocks (Youden's J = +0.958). The flagship `fable` reviewer reached J = +0.708 with 7/24 false blocks. Stage 4 supplied the two provenance defects that `flash38` and `haiku55` missed alone (22/24 → 24/24). |
| **A `2/3` majority quorum beats unanimity** | All four gated panels kept 24/24 recall under majority voting, and false blocks fell in each: 10 → 8, 11 → 7, 14 → 7 and 13 → 5 of 24. The budget panel reached J = +0.792. |
| **Rework can break correct work** | Of the clean items that were false-blocked and sent back for revision, 30–50% became incorrect. A `2/3` quorum removes the lone-objection false blocks that start this regression. Rework after a majority block was not measured separately. |

## Layout

| Path | Contents |
|---|---|
| `data/p3_multitier_summary.json` | Aggregate counts, rates, paired tests, agreement statistics and telemetry |
| `figures/` | Four figures, each as SVG and 300-dpi PNG |
| `scripts/generate_figures.py` | Draws the figures from the aggregate data |
| `scripts/render_report.py` | Rewrites the data-derived sections of `REPORT.md` |
| `tests/test_benchmark_integrity.py` | Checks the data fingerprint, derived statistics, report and figures |
| `requirements.txt` | Plotting packages used by the scripts and tests |

## Reproduce the report

Use Python 3.12 or newer. The orchestrator itself needs no third-party packages. The
benchmark needs the plotting packages in `requirements.txt` and `pytest`. From the
repository root:

```sh
python -m pip install pytest -r benchmarks/p3_multitier/requirements.txt
python benchmarks/p3_multitier/scripts/generate_figures.py
python benchmarks/p3_multitier/scripts/render_report.py
python -m pytest benchmarks/p3_multitier/tests -q
```

The same steps run from this directory:

```sh
python scripts/generate_figures.py
python -m scripts.render_report
python -m pytest -q
```

Every path is resolved from the script or test file, so the working directory does not
matter. The figure script writes SVG and 300-dpi PNG to `figures/`. The report renderer
updates the data-derived sections of `REPORT.md`. Tests check the source projection
fingerprint, recalculate metrics where denominators or paired counts are present,
compare the rendered report with the checked-in report, and generate both figure formats
in a temporary directory. These steps use the released aggregate data and require no
model calls.

## Provenance

The source is the P3 multi-tier study dated 2026-11-30. The original
`p3_multitier_results.json` has SHA-256
`925aaff33e0370d6743d91972bfa08182898ba1708ad6b3b9bda60e520ca2659`.
The release export removes the original archive's seal field and preserves every
aggregate metric. Item-level artifacts, prompts and provider logs stay outside this
repository. The [recommended preset](../../configs/recommended.toml) applies the
resulting review policy.
