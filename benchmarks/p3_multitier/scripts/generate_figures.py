"""Render the P3 aggregate figures without network access."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/p3_multitier_summary.json"
GREEN = "#00766f"
BLUE = "#365c94"
ORANGE = "#b14b23"
GRAY = "#617088"
INK = "#18283d"

REVIEWER_NAMES = {
    "fable": "Fable 5.2", "astra": "Astra 6.2", "carbon": "Carbon 4",
    "opus55": "Opus 5.5", "sol62": "Sol 6.2", "neon4": "Neon 4",
    "sonnet55": "Sonnet 5.5", "terra61": "Terra 6.1", "flash38": "Flash 3.8", "haiku55": "Haiku 5.5",
}
PANEL_LABELS = {"tier1": "Tier 1", "tier2": "Tier 2", "tier3": "Tier 3", "budget": "Budget"}
AUTHOR_PASSES = ("pass1_raw", "pass2a_stage4_repair_only", "pass2b_stage4_plus_self_review_repair")
METRICS = (("recall", "Defect recall"), ("false_block_rate", "Clean false-block rate"), ("youdens_j", "Youden’s J"))


def heading(fig, title, subtitle):
    fig.text(0.055, 0.96, title, size=17, weight="bold", va="top")
    fig.text(0.055, 0.89, subtitle, size=10, color=GRAY, va="top")


def reviewer_ladder(plt, data):
    from matplotlib.lines import Line2D
    from matplotlib.ticker import PercentFormatter

    rows = data["table1_reviewer_ladder"]
    fig, axes = plt.subplots(1, 3, sharey=True, figsize=(11, 5.2))
    heading(fig, "Reviewer scaling and the Stage-4 lift",
            "48 blind items per reviewer · 24 defective and 24 clean · fixed high effort")
    fig.subplots_adjust(left=0.15, right=0.98, bottom=0.18, top=0.79, wspace=0.22)
    for i, (ax, (key, label)) in enumerate(zip(axes, METRICS)):
        for y, row in enumerate(rows.values()):
            raw, gated = (row[mode][key] for mode in ("standalone", "stage4_plus_model"))
            ax.plot([raw, gated], [y + 0.11, y - 0.11], color="#b5c3cd", lw=1.4)
            ax.scatter(raw, y + 0.11, s=29, color=BLUE, marker="o", zorder=3)
            ax.scatter(gated, y - 0.11, s=32, color=GREEN, marker="D", zorder=3)
        for y in (2.5, 5.5, 8.5):
            ax.axhline(y, color="#dbe2e9", lw=0.9)
        ax.set_title(label, loc="left")
        ax.set(xlim=((0.88, 1.025), (0, 0.55), (0.45, 1.02))[i])
        ax.grid(axis="x")
        if key != "youdens_j":
            ax.xaxis.set_major_formatter(PercentFormatter(1, decimals=0))
        if key == "recall":
            ax.set_xticks((0.90, 0.92, 0.94, 0.96, 0.98, 1.0))
    axes[0].set_yticks(range(len(rows)), [REVIEWER_NAMES[key] for key in rows])
    axes[0].set_ylim(len(rows) - 0.35, -0.65)
    fig.legend(handles=[
        Line2D([], [], color=BLUE, marker="o", linestyle="", label="Reviewer alone"),
        Line2D([], [], color=GREEN, marker="D", linestyle="", label="Stage-4 + reviewer"),
    ], loc="lower center", ncols=2, bbox_to_anchor=(0.5, 0.025))
    return fig


def panel_comparison(plt, data):
    from matplotlib.ticker import PercentFormatter

    rows = data["table2_tier_panels"]
    fig, axes = plt.subplots(1, 3, sharey=True, figsize=(11, 4.7))
    heading(fig, "A majority quorum cuts false blocks",
            "Unanimous acceptance blocks on any objection. A majority blocks on two or more.")
    fig.subplots_adjust(left=0.095, right=0.97, bottom=0.25, top=0.77, wspace=0.22)
    modes = (
        ("panel_unanimous", ORANGE, "o", "Unanimous · panel alone"),
        ("panel_quorum_2of3", GREEN, "o", "2 of 3 · panel alone"),
        ("stage4_plus_panel_unanimous", ORANGE, "D", "Unanimous · with Stage-4"),
        ("stage4_plus_panel_quorum_2of3", GREEN, "D", "2 of 3 · with Stage-4"),
    )
    for i, (ax, (key, title)) in enumerate(zip(axes, METRICS)):
        for j, (mode, color, marker, label) in enumerate(modes):
            ys = [y + (j - 1.5) * 0.15 for y in range(len(rows))]
            ax.scatter([row["modes"][mode][key] for row in rows.values()], ys,
                       color=color, marker=marker, s=37, label=label, zorder=3)
        ax.set_title(title, loc="left")
        ax.set(xlim=((0.90, 1.02), (0.15, 0.63), (0.36, 0.84))[i])
        ax.grid(axis="x")
        if key != "youdens_j":
            ax.xaxis.set_major_formatter(PercentFormatter(1, decimals=0))
        if key == "recall":
            ax.set_xticks((0.90, 0.92, 0.94, 0.96, 0.98, 1.0))
    axes[0].set_yticks(range(len(rows)), [PANEL_LABELS[key] for key in rows])
    axes[0].set_ylim(len(rows) - 0.5, -0.5)
    fig.legend(*axes[0].get_legend_handles_labels(), loc="lower center", ncols=2,
               bbox_to_anchor=(0.5, 0.035))
    return fig


def repair_comparison(plt, data):
    from matplotlib.ticker import PercentFormatter

    authors = data["table3_author_and_repair_ladder"]
    rework = data["paired_n48_rework_across_tiers"]
    fig, (left, right) = plt.subplots(1, 2, figsize=(12, 5.5))
    heading(fig, "Deterministic repair and the risk of reworking clean submissions",
            "Authoring scores use 24 prompts per model. Paired rework rates use eligible items only.")
    fig.subplots_adjust(left=0.075, right=0.97, bottom=0.28, top=0.77, wspace=0.36)
    for j, (key, color, label) in enumerate(zip(AUTHOR_PASSES, (GRAY, GREEN, BLUE),
                                                  ("Raw", "Stage-4 repair", "Stage-4 + self-review"))):
        values = [row[key]["correct"] for row in authors.values()]
        left.bar([i + (j - 1) * 0.24 for i in range(len(authors))], values, width=0.21, color=color, label=label)
    left.set_title("A  ·  Authoring and repair", loc="left")
    left.set_ylabel("Correct artifacts / 24")
    left.set_yticks(range(6))
    left.set_xticks(range(len(authors)), [REVIEWER_NAMES[key] for key in authors],
                   rotation=35, ha="right", rotation_mode="anchor")
    left.grid(axis="y")
    left.legend(loc="upper left", bbox_to_anchor=(0, -0.32), ncols=2, fontsize=8)

    runs = [f"{REVIEWER_NAMES[k.split('__')[0]]} · {k.split('__')[1].replace('tier1', 'Tier 1')}" for k in rework]
    for j, (rate, numerator, denominator, color, label) in enumerate((
        ("defective_repair_rate", "defective_resolved_n", "defective_blocked_n", GREEN, "Defect repaired"),
        ("clean_right_to_wrong_rate", "clean_regressed_right_to_wrong_n", "clean_false_blocked_n",
         ORANGE, "Clean item regressed"),
    )):
        values = [row[rate] for row in rework.values()]
        bars = right.barh([i + (j - 0.5) * 0.29 for i in range(len(rework))], values, height=0.26,
                          color=color, label=label)
        right.bar_label(bars, labels=[f"{row[numerator]}/{row[denominator]}" for row in rework.values()],
                        padding=3, fontsize=8)
    right.set_title("B  ·  Paired rework outcomes", loc="left")
    right.set_yticks(range(len(rework)), runs)
    right.invert_yaxis()
    right.set_xlim(0, 0.74)
    right.xaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    right.grid(axis="x")
    right.legend(loc="upper left", bbox_to_anchor=(0, -0.10), fontsize=8)
    return fig


def frontier(points):
    """Return nondominated (resource, quality, label, color, marker) tuples."""
    return sorted(p for p in points if not any(
        q[0] <= p[0] and q[1] >= p[1] and (q[0] < p[0] or q[1] > p[1]) for q in points
    ))


def resource_points(data):
    gate = data["stage4_only"]
    j = gate["youdens_j"]
    latency = [(gate["telemetry"]["median_s"], j, "Stage-4", GRAY, "s")]
    cost = [(gate["telemetry"]["total_usd_observed"], j, "Stage-4", GRAY, "s")]
    for model, row in data["table1_reviewer_ladder"].items():
        j = row["stage4_plus_model"]["youdens_j"]
        style = (j, REVIEWER_NAMES[model], BLUE, "o")
        latency.append((row["gated_critical_path"]["median_s"], *style))
        usd = row["telemetry"]["total_usd_observed"]
        if usd is not None:
            cost.append((usd, *style))
    for panel, row in data["table2_tier_panels"].items():
        for suffix, color, marker, label in (
            ("unanimous", ORANGE, "^", "unanimous"), ("quorum_2of3", GREEN, "D", "2 of 3"),
        ):
            j = row["modes"][f"stage4_plus_panel_{suffix}"]["youdens_j"]
            latency.append((row["critical_path_stage4_plus_panel"]["median_s"], j,
                            f"{PANEL_LABELS[panel]} {label}", color, marker))
    return latency, cost


def resource_frontiers(plt, data):
    from matplotlib.lines import Line2D

    fig, axes = plt.subplots(1, 2, sharey=True, figsize=(11, 5))
    heading(fig, "Cost and latency frontiers for gated review",
            "Each projection maximizes Youden’s J while minimizing the resource on its horizontal axis.")
    fig.subplots_adjust(left=0.085, right=0.97, bottom=0.24, top=0.77, wspace=0.16)
    for ax, points in zip(axes, resource_points(data)):
        best = frontier(points)
        ax.plot([p[0] for p in best], [p[1] for p in best], color=INK, lw=1.2, zorder=1)
        for x, j, label, color, marker in points:
            ax.scatter(x, j, color=color, marker=marker, s=45, zorder=3)
            if (x, j, label, color, marker) in best:
                shift = (5, 7) if label != "Flash 3.8" else (7, -11)
                ax.annotate(label, (x, j), xytext=shift, textcoords="offset points", fontsize=8)
        ax.grid()
        ax.set_ylim(0.34, 1.02)
    axes[0].set(xscale="log", xlim=(1.15, 480), xlabel="Median critical path (seconds, log scale)",
                ylabel="Youden’s J")
    axes[0].set_title("A  ·  All gated configurations", loc="left")
    axes[1].set_xscale("symlog", linthresh=0.1)
    axes[1].set(xlim=(-0.05, 18), xticks=[0, 0.1, 1, 10], xticklabels=["0", "0.1", "1", "10"],
                xlabel="Reported USD across 48 items (symlog)")
    axes[1].set_title("B  ·  Complete USD telemetry", loc="left")
    fig.legend(handles=[
        Line2D([], [], color=color, marker=marker, linestyle="", label=label)
        for color, marker, label in (
            (GRAY, "s", "Stage-4 alone"), (BLUE, "o", "Single reviewer"),
            (ORANGE, "^", "Unanimous panel"), (GREEN, "D", "Majority panel")
        )
    ], loc="lower center", ncols=4, bbox_to_anchor=(0.5, 0.025))
    return fig


FIGURES = {
    "fig1_reviewer_scaling": reviewer_ladder,
    "fig2_panel_quorum": panel_comparison,
    "fig3_authoring_and_rework": repair_comparison,
    "fig4_pareto_frontiers": resource_frontiers,
}


def render(data, output_dir):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    # `svg.hashsalt` keeps the benchmark's original release name: it seeds every SVG element id,
    # so changing it would rewrite all four checked-in SVG files.
    plt.rcParams.update({
        "font.family": "DejaVu Sans", "font.size": 10, "text.color": INK,
        "axes.labelcolor": INK, "axes.spines.top": False, "axes.spines.right": False,
        "axes.edgecolor": "#b5c3cd", "xtick.color": INK, "ytick.color": INK,
        "axes.axisbelow": True, "grid.color": "#e0e6ec", "grid.linewidth": 0.8,
        "legend.frameon": False, "figure.facecolor": "white", "svg.hashsalt": "p3-verification-bench",
    })
    digest = hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, draw in FIGURES.items():
        fig = draw(plt, data)
        fig.savefig(output_dir / f"{name}.svg", metadata={"Date": None, "Description": f"P3 aggregate SHA-256 {digest}"})
        fig.savefig(output_dir / f"{name}.png", dpi=300,
                    metadata={"Description": f"P3 aggregate SHA-256 {digest}"})
        plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "figures")
    args = parser.parse_args()
    data = json.loads(DATA.read_text(encoding="utf-8"))
    # Keep the font cache writable even on read-only CI or sandboxed homes.
    with tempfile.TemporaryDirectory(prefix="p3-mpl-") as cache:
        os.environ.setdefault("MPLCONFIGDIR", cache)
        render(data, args.output_dir)
    print(f"Generated {len(FIGURES)} figures (SVG + PNG).")


if __name__ == "__main__":
    main()
