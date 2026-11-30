"""Update the data-derived sections of REPORT.md."""
from __future__ import annotations

import json
from pathlib import Path

if __package__:
    # Loaded as a module: `python -m scripts.render_report` from the benchmark directory, or
    # `python -m benchmarks.p3_multitier.scripts.render_report` from the repository root.
    from .generate_figures import AUTHOR_PASSES, DATA, frontier, resource_points
else:
    # Run as a file from any directory, or imported with this directory on `sys.path`.
    from generate_figures import AUTHOR_PASSES, DATA, frontier, resource_points

REPORT = Path(__file__).resolve().parents[1] / "REPORT.md"
SECTIONS = ("summary", "reviewers", "strata", "panels", "agreement", "authors", "rework", "frontiers")
MODES = {
    "panel_unanimous": "Panel · unanimous",
    "panel_quorum_2of3": "Panel · majority",
    "stage4_plus_panel_unanimous": "Stage-4 · unanimous",
    "stage4_plus_panel_quorum_2of3": "Stage-4 · majority",
}


def table(headers, rows):
    align = ["---"] + ["---:"] * (len(headers) - 1)
    return "\n".join("| " + " | ".join(map(str, row)) + " |" for row in [headers, align, *rows])


def ratio(a, b):
    return f"{a}/{b}"


def blocked(row, label):
    return ratio(row[label]["blocked"], row[label]["observed"])


def percentage(value):
    return "—" if value is None else f"{value:.1%}"


def usd(value):
    return "—" if value is None else f"${value:.2f}"


def exact_p(row):
    return str(row["all"]["p_two_sided"])


def detection(row):
    return f'{blocked(row, "defective")} ({row["recall"]:.1%})', (
        f'{blocked(row, "clean")} ({row["false_block_rate"]:.1%})'
    ), f'{row["youdens_j"]:.3f}', f'{row["balanced_accuracy"]:.1%}'


def stratum_counts(row):
    return " · ".join(
        f'{key} {value["defective"]["blocked"]}/{value["clean"]["blocked"]}'
        for key, value in row["by_stratum"].items()
    )


def summary(data):
    gate = data["stage4_only"]
    reviewers = data["table1_reviewer_ladder"]
    flash = reviewers["flash38"]["stage4_plus_model"]
    budget = data["table2_tier_panels"]["budget"]["modes"]
    budget_majority = budget["stage4_plus_panel_quorum_2of3"]
    budget_unanimous = budget["stage4_plus_panel_unanimous"]
    regressions = [x["clean_right_to_wrong_rate"] for x in data["paired_n48_rework_across_tiers"].values()]
    return (
        f'On the blind set, the deterministic evidence gate caught {blocked(gate, "defective")} defects '
        f'and false-blocked {blocked(gate, "clean")} clean items at '
        f'{gate["telemetry"]["median_s"]:.2f} s median and {usd(gate["telemetry"]["total_usd_observed"])} '
        'in model spend. Adding Flash 3.8 raised detection to '
        f'{blocked(flash, "defective")} with {blocked(flash, "clean")} false blocks '
        f'(Youden’s J = {flash["youdens_j"]:.3f}). The gated budget panel retained '
        f'{blocked(budget_majority, "defective")} recall while majority voting reduced false blocks '
        f'from {blocked(budget_unanimous, "clean")} to {blocked(budget_majority, "clean")}. '
        f'Across the paired rework conditions, {min(regressions):.0%}–{max(regressions):.0%} '
        'of false-blocked clean items became incorrect after revision.'
    )


def reviewers(data):
    gate = data["stage4_only"]
    rows = [("Stage-4 alone", "—", "—", "—", "—", *detection(gate),
             "—", "—", "—", f'{gate["telemetry"]["median_s"]:.2f}', usd(gate["telemetry"]["total_usd_observed"]), "—")]
    for row in data["table1_reviewer_ladder"].values():
        lift = row["stage4_marginal_lift"]
        rows.append((row["model_id"], row["tier"], *detection(row["standalone"])[:3],
                     *detection(row["stage4_plus_model"]), f'{lift["extra_true_positives"]:+d}',
                     f'{lift["delta_recall"] * 100:+.1f} pp', f'{lift["delta_youdens_j"]:+.3f}',
                     f'{row["gated_critical_path"]["median_s"]:.2f}',
                     usd(row["telemetry"]["total_usd_observed"]), exact_p(row["mcnemar_gated_vs_tier1_arm4"])))
    return table(("Model", "Tier", "Raw TP", "Raw FP", "Raw J", "Gated TP", "Gated FP", "Gated J",
                  "Gated BA", "ΔTP", "Δ recall", "Δ J", "Median s", "USD", "Exact p"), rows)


def strata(data):
    rows = [("Stage-4 alone", "Gate", stratum_counts(data["stage4_only"]))]
    for key, row in data["table1_reviewer_ladder"].items():
        rows.extend((key, label, stratum_counts(row[mode])) for mode, label in (
            ("standalone", "Raw"), ("stage4_plus_model", "Gated"),
        ))
    return table(("Reviewer", "Mode", "L / B / S / A · TP/FP"), rows)


def panels(data):
    rows = []
    paired = []
    for panel, row in data["table2_tier_panels"].items():
        for key, mode in row["modes"].items():
            latency = row["critical_path_stage4_plus_panel" if key.startswith("stage4") else "critical_path_panel_only"]
            rows.append((panel, " + ".join(row["members"]), MODES[key], *detection(mode), stratum_counts(mode),
                         f'{latency["median_s"]:.2f}', usd(row["reported_usd_lower_bound"]) + "+",
                         exact_p(mode["mcnemar_vs_tier1_arm4"])))
        test = row["quorum_vs_unanimous_gated_mcnemar"]["all"]
        paired.append((panel, test["first_only_correct"], test["second_only_correct"], str(test["p_two_sided"])))
    return table(("Panel", "Members", "Mode", "TP", "FP", "J", "BA", "Per stratum · TP/FP",
                  "Median s", "USD floor", "Exact p"), rows) + "\n\n" + table(
        ("Panel · gated", "Only majority correct", "Only unanimous correct", "Exact paired p"), paired
    )


def agreement(data):
    groups = [(f"Cross-vendor · {name}", row["within_tier_pairwise_agreement"])
              for name, row in data["table2_tier_panels"].items()]
    groups.extend((f"Within-vendor · {name}", pairs)
                  for name, pairs in data["within_vendor_cross_tier_agreement"].items())
    rows = [
        (group, pair.replace("_vs_", " / "), f'{row["error_phi"]:.3f}', f'{row["error_kappa"]:.3f}',
         f'{row["verdict_kappa"]:.3f}', row["first_errors"], row["second_errors"], row["shared_errors"])
        for group, pairs in groups for pair, row in pairs.items()
    ]
    return table(("Scope", "Pair", "Error φ", "Error κ", "Verdict κ", "Errors A", "Errors B", "Shared errors"), rows)


def authors(data):
    rows = []
    for row in data["table3_author_and_repair_ladder"].values():
        passes = [row[key] for key in AUTHOR_PASSES]
        counts = [f'{ratio(p["correct"], p["observed"])} ({p["accuracy"]:.1%})' for p in passes]
        diag = row["self_review_and_full_loop_diagnostics"]
        tel = row["telemetry"]
        counts_by_stratum = " · ".join(
            key + " " + "→".join(str(p["by_stratum"][key]["correct"]) for p in passes)
            for key in passes[0]["by_stratum"]
        )
        rows.append((row["model_id"], row["tier"], *counts, f'{row["delta_correct_pass2a_vs_pass1"]:+d}',
                     f'{row["delta_correct_pass2b_vs_pass2a"]:+d}',
                     f'{percentage(diag["self_review_recall"])} / {percentage(diag["self_review_fbr"])}',
                     counts_by_stratum, f'{tel["generation"]["median_s"]:.2f}',
                     " / ".join(usd(tel[f"{stage}_total_usd"]) for stage in ("pass1", "pass2a", "pass2b"))))
    return table(("Author", "Tier", "Raw", "Gate repair", "Gate + self-review", "Δ gate", "Δ self",
                  "Self-review recall / FP", "Per stratum · correct", "Gen. median s", "Cumulative USD"), rows)


def rework(data):
    rows = []
    for condition, row in data["paired_n48_rework_across_tiers"].items():
        fixed = ratio(row["defective_resolved_n"], row["defective_blocked_n"])
        regressed = ratio(row["clean_regressed_right_to_wrong_n"], row["clean_false_blocked_n"])
        strata = " · ".join(
            f'{key} {ratio(v["defective_resolved"], v["defective_blocked"])} fix, '
            f'{ratio(v["clean_regressed_right_to_wrong"], v["clean_false_blocked"])} reg.'
            for key, v in row["by_stratum"].items()
        )
        rows.append((condition.replace("__", " / "), ratio(row["observed"], row["eligible"]),
                     f'{fixed} ({row["defective_repair_rate"]:.1%})',
                     f'{regressed} ({row["clean_right_to_wrong_rate"]:.1%})',
                     row["defective_withheld_n"], f'{row["remaining_defective_of_48"]}/48', strata))
    return table(("Author / feedback", "Observed / eligible", "Defects fixed / blocked", "Clean regressions / false blocks",
                  "Defects withheld", "Remaining incorrect", "Per stratum"), rows)


def frontiers(data):
    latency, cost = resource_points(data)
    rows = [("Latency", label, f"{value:.2f} s", f"{j:.3f}") for value, j, label, _, _ in frontier(latency)]
    rows.extend(("Cost", label, usd(value), f"{j:.3f}") for value, j, label, _, _ in frontier(cost))
    return table(("Projection", "Configuration", "Resource", "J"), rows)


def render_report(source, data):
    for name, make_section in zip(SECTIONS, (summary, reviewers, strata, panels, agreement, authors, rework, frontiers)):
        start = f"<!-- BEGIN {name} -->\n"
        end = f"<!-- END {name} -->"
        before, rest = source.split(start)
        _, after = rest.split(end)
        source = before + start + make_section(data) + "\n" + end + after
    return source


if __name__ == "__main__":
    data = json.loads(DATA.read_text(encoding="utf-8"))
    REPORT.write_text(render_report(REPORT.read_text(encoding="utf-8"), data), encoding="utf-8")
