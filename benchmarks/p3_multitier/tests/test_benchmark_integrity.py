"""Check the source projection, derived statistics, and publication artifacts."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import re
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

import pytest
from PIL import Image

# Resolve the benchmark scripts from this file, so the suite runs unchanged from the repository
# root, from the benchmark directory, or from any other working directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from generate_figures import AUTHOR_PASSES, DATA, FIGURES, frontier, resource_points
from render_report import REPORT, render_report

BENCHMARK_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = BENCHMARK_ROOT.parents[1]
DATASET = json.loads(DATA.read_text(encoding="utf-8"))
SOURCE_PROJECTION_SHA256 = "52e69fac796f59c4bb1c23b08a7282b02840037271dcb33f8ec70f513187580c"
REVIEWERS = DATASET["table1_reviewer_ladder"]
PANELS = DATASET["table2_tier_panels"]
AUTHORS = DATASET["table3_author_and_repair_ladder"]
REWORK = DATASET["paired_n48_rework_across_tiers"]


def public_release_rules():
    """Load the repository's release rules; private identifiers are matched there by digest."""
    spec = importlib.util.spec_from_file_location(
        "check_public_hygiene", REPOSITORY_ROOT / "tools/check_public_hygiene.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.RULES


def test_every_aggregate_value_matches_the_verified_source_projection():
    # Captured after a byte-for-byte comparison with the source minus the seal field.
    # This also pins measurements that need the original per-item telemetry to recalculate.
    encoded = json.dumps(DATASET, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    assert hashlib.sha256(encoded).hexdigest() == SOURCE_PROJECTION_SHA256
    text = encoded.decode()
    assert not re.search(r"/(?:home|Users|tmp)/|[A-Za-z]:[/\\]", text, re.IGNORECASE)
    rules = public_release_rules()
    assert rules
    for label, pattern in rules.items():
        assert not pattern.search(text), label


def check_detection(row, stratum=False):
    expected = 6 if stratum else 24
    for label in ("defective", "clean"):
        cell = row[label]
        assert cell["planned"] == cell["observed"] == expected
        assert cell["missing"] == []
        assert 0 <= cell["blocked"] <= expected

    recall = row["defective"]["blocked"] / expected
    false_blocks = row["clean"]["blocked"] / expected
    assert row["complete"]
    assert row["recall"] == pytest.approx(recall)
    assert row["false_block_rate"] == pytest.approx(false_blocks)
    assert row["youdens_j"] == pytest.approx(recall - false_blocks)
    assert row["balanced_accuracy"] == pytest.approx((1 + recall - false_blocks) / 2)

    if not stratum:
        assert row["observed_slice"] is None
        assert set(row["by_stratum"]) == set("LBSA")
        for child in row["by_stratum"].values():
            check_detection(child, stratum=True)
        for label in ("defective", "clean"):
            assert row[label]["blocked"] == sum(child[label]["blocked"] for child in row["by_stratum"].values())


def check_paired_tests(group, first, second):
    for subset, test in group.items():
        b, c = test["first_only_correct"], test["second_only_correct"]
        n = b + c
        expected = 48 if subset == "all" else 24
        assert test["observed"] == test["planned"] == expected
        assert b >= 0 and c >= 0 and n <= expected
        assert test["p_two_sided"] == min(1, 2 * sum(math.comb(n, k) for k in range(min(b, c) + 1)) / 2**n)
        tp_delta = first["defective"]["blocked"] - second["defective"]["blocked"]
        tn_delta = second["clean"]["blocked"] - first["clean"]["blocked"]
        assert b - c == {"all": tp_delta + tn_delta, "defective": tp_delta, "clean": tn_delta}[subset]


def check_telemetry(row):
    observed, known = row["observed_calls"], row["calls_with_usd"]
    assert 0 <= known <= observed
    quantiles = [row[f"{key}_s"] for key in ("median", "p90", "max")]
    if observed:
        assert 0 <= quantiles[0] <= quantiles[1] <= quantiles[2]
        assert 0 <= row["mean_s"] <= quantiles[2]
    else:
        assert quantiles == [None] * 3 and row["mean_s"] is None
    if observed and known == observed:
        assert row["total_usd_observed"] >= 0
        assert row["mean_usd_per_call"] == pytest.approx(row["total_usd_observed"] / known)
    else:
        assert row["total_usd_observed"] is row["mean_usd_per_call"] is None


def check_critical_path(row):
    assert row["n_complete_items"] == 48
    assert 0 <= row["median_s"] <= row["p90_s"]
    assert row["mean_s"] >= 0


def test_stage4_baseline_and_review_ladder():
    gate = DATASET["stage4_only"]
    check_detection(gate)
    check_telemetry(gate["telemetry"])
    assert gate["telemetry"]["observed_calls"] == 48
    assert gate["telemetry"]["total_usd_observed"] == 0
    assert len(REVIEWERS) == 10 and DATASET["all_10_model_reviews_complete"]
    fable = REVIEWERS["fable"]
    for key, row in REVIEWERS.items():
        assert row["model_key"] == key
        raw, gated = row["standalone"], row["stage4_plus_model"]
        check_detection(raw)
        check_detection(gated)
        lift = row["stage4_marginal_lift"]
        assert lift["extra_true_positives"] == gated["defective"]["blocked"] - raw["defective"]["blocked"]
        assert lift["delta_recall"] == pytest.approx(gated["recall"] - raw["recall"])
        assert lift["delta_youdens_j"] == pytest.approx(gated["youdens_j"] - raw["youdens_j"])
        check_telemetry(row["telemetry"])
        assert row["telemetry"]["observed_calls"] == 48
        check_critical_path(row["gated_critical_path"])
        assert row["gated_critical_path"]["median_s"] >= row["telemetry"]["median_s"]
        check_paired_tests(row["mcnemar_gated_vs_tier1_arm4"], gated, fable["stage4_plus_model"])
        check_paired_tests(row["mcnemar_standalone_vs_fable"], raw, fable["standalone"])
        check_paired_tests(row["mcnemar_gated_vs_standalone_self"], gated, raw)
        for stratum, gate_counts in gate["by_stratum"].items():
            for label in ("defective", "clean"):
                a = raw["by_stratum"][stratum][label]["blocked"]
                b = gate_counts[label]["blocked"]
                g = gated["by_stratum"][stratum][label]["blocked"]
                assert max(a, b) <= g <= min(6, a + b)


def test_panel_modes_and_quorum():
    assert set(PANELS) == {"tier1", "tier2", "tier3", "budget"}
    for row in PANELS.values():
        members = [REVIEWERS[key] for key in row["members"]]
        assert len({m["vendor"] for m in members}) == 3
        assert row["reported_usd_lower_bound"] == pytest.approx(sum(
            m["telemetry"]["total_usd_observed"] or 0 for m in members
        ))
        check_critical_path(row["critical_path_panel_only"])
        check_critical_path(row["critical_path_stage4_plus_panel"])
        modes = row["modes"]
        for mode in modes.values():
            check_detection(mode)
            check_paired_tests(mode["mcnemar_vs_tier1_arm4"], mode, REVIEWERS["fable"]["stage4_plus_model"])
        majority = modes["stage4_plus_panel_quorum_2of3"]
        unanimous = modes["stage4_plus_panel_unanimous"]
        check_paired_tests(row["quorum_vs_unanimous_gated_mcnemar"], majority, unanimous)
        for stratum in "LBSA":
            for label in ("defective", "clean"):
                raw_majority = modes["panel_quorum_2of3"]["by_stratum"][stratum][label]["blocked"]
                raw_unanimous = modes["panel_unanimous"]["by_stratum"][stratum][label]["blocked"]
                assert raw_majority <= raw_unanimous
                assert raw_majority <= majority["by_stratum"][stratum][label]["blocked"]
                assert raw_unanimous <= unanimous["by_stratum"][stratum][label]["blocked"]
                assert majority["by_stratum"][stratum][label]["blocked"] <= unanimous["by_stratum"][stratum][label]["blocked"]


def kappa(n, a, b, joint):
    expected = a * b + (n - a) * (n - b)
    agree = n - a - b + 2 * joint
    return (n * agree - expected) / (n ** 2 - expected)


def test_pairwise_agreement():
    groups = [row["within_tier_pairwise_agreement"] for row in PANELS.values()]
    groups.extend(DATASET["within_vendor_cross_tier_agreement"].values())
    for group in groups:
        for pair, row in group.items():
            n, a, b, common = (row[k] for k in ("observed", "first_errors", "second_errors", "shared_errors"))
            assert row["planned"] == n == 48
            left, right = (REVIEWERS[m]["standalone"] for m in pair.split("_vs_"))
            assert a == 24 - left["defective"]["blocked"] + left["clean"]["blocked"]
            assert b == 24 - right["defective"]["blocked"] + right["clean"]["blocked"]
            assert max(0, a + b - n) <= common <= min(a, b)
            assert row["error_phi"] == pytest.approx((n * common - a * b) / math.sqrt(a * b * (n - a) * (n - b)))
            assert row["error_kappa"] == pytest.approx(kappa(n, a, b, common))
            first, second = (v["defective"]["blocked"] + v["clean"]["blocked"] for v in (left, right))
            common_blocks = (first + second - (a + b - 2 * common)) / 2
            assert row["verdict_kappa"] == pytest.approx(kappa(n, first, second, common_blocks))


def test_authoring_counts_repairs_and_telemetry():
    assert len(AUTHORS) == 8 and DATASET["all_8_model_authors_complete"]
    for key, row in AUTHORS.items():
        assert row["model_key"] == key
        assert (row["vendor"], row["model_id"], row["tier"]) == tuple(
            REVIEWERS[key][field] for field in ("vendor", "model_id", "tier")
        )
        for name in AUTHOR_PASSES:
            step = row[name]
            assert step["complete"] and step["planned"] == step["observed"] == 24
            assert step["correct"] == step["observed_correct"] == sum(
                v["correct"] for v in step["by_stratum"].values()
            )
            assert step["accuracy"] == step["observed_accuracy"] == pytest.approx(step["correct"] / 24)
            assert set(step["by_stratum"]) == set("LBSA")
            for s in step["by_stratum"].values():
                assert s["observed"] == s["planned"] == 6
                assert 0 <= s["correct"] == s["observed_correct"] <= 6

        raw, gate, full = (row[key]["correct"] for key in AUTHOR_PASSES)
        assert row["delta_correct_pass2a_vs_pass1"] == gate - raw
        assert row["delta_correct_pass2b_vs_pass1"] == full - raw
        assert row["delta_correct_pass2b_vs_pass2a"] == full - gate

        s4 = row["stage4_on_pass1_diagnostics"]
        sr = row["self_review_and_full_loop_diagnostics"]
        assert s4["n"] == sr["n"] == 24
        assert s4["true_blocks_on_defective_drafts"] + s4["false_blocks_on_correct_drafts"] == s4["blocked_total"]
        assert s4["defective_repaired_by_stage4_only"] - s4["correct_regressed_by_stage4_only"] == gate - raw
        assert sr["defective_repaired_by_full_loop"] - sr["correct_regressed_by_full_loop"] == full - raw
        assert sr["n_pass1_defective"] == 24 - raw and sr["n_pass1_correct"] == raw
        assert sr["self_review_recall"] == pytest.approx(sr["self_review_true_blocks"] / (24 - raw))
        assert sr["self_review_fbr"] == (pytest.approx(sr["self_review_false_blocks"] / raw) if raw else None)

        tel = row["telemetry"]
        for name in ("generation", "rework_stage4", "self_review", "rework_full"):
            check_telemetry(tel[name])
        assert tel["generation"]["observed_calls"] == tel["self_review"]["observed_calls"] == 24
        assert tel["rework_stage4"]["observed_calls"] == s4["blocked_total"]
        for cost, calls in (
            ("pass1", ("generation",)),
            ("pass2a", ("generation", "rework_stage4")),
            ("pass2b", ("generation", "self_review", "rework_full")),
        ):
            subtotals = [tel[c]["total_usd_observed"] for c in calls if tel[c]["observed_calls"]]
            expected = None if None in subtotals else pytest.approx(sum(subtotals))
            assert tel[cost + "_total_usd"] == expected


def test_paired_rework_denominators_and_transitions():
    for case, row in REWORK.items():
        author, feedback = case.split("__")
        arm = REVIEWERS[author]["stage4_plus_model"] if feedback == "self" else (
            PANELS[feedback]["modes"]["stage4_plus_panel_unanimous"]
        )
        n_def = row["defective_blocked_n"]
        n_clean = row["clean_false_blocked_n"]
        fixed = row["defective_resolved_n"]
        regressed = row["clean_regressed_right_to_wrong_n"]
        assert n_def == arm["defective"]["blocked"]
        assert n_clean == arm["clean"]["blocked"]
        assert row["complete"] and not row["missing"]
        assert row["eligible"] == row["observed"] == n_def + n_clean
        assert row["clean_preserved_n"] + regressed == n_clean
        assert row["defective_repair_rate"] == pytest.approx(fixed / n_def)
        assert row["clean_right_to_wrong_rate"] == pytest.approx(regressed / n_clean)
        assert row["remaining_defective_of_48"] == 24 - fixed + regressed
        assert 0 <= row["defective_withheld_n"] <= n_def - fixed
        for stratum, s in row["by_stratum"].items():
            assert 0 <= s["defective_resolved"] <= s["defective_blocked"] == arm["by_stratum"][stratum]["defective"]["blocked"]
            assert 0 <= s["clean_regressed_right_to_wrong"] <= s["clean_false_blocked"] == arm["by_stratum"][stratum]["clean"]["blocked"]
        assert fixed == sum(s["defective_resolved"] for s in row["by_stratum"].values())
        assert regressed == sum(s["clean_regressed_right_to_wrong"] for s in row["by_stratum"].values())


def test_frontiers_preserve_quality_and_leave_missing_costs_out():
    latency, cost = resource_points(DATASET)
    assert len(latency) == 1 + len(REVIEWERS) + 2 * len(PANELS)
    assert len(cost) == 1 + sum(row["telemetry"]["total_usd_observed"] is not None for row in REVIEWERS.values())
    assert [p[2] for p in frontier(latency)] == ["Stage-4", "Haiku 5.5", "Flash 3.8"]
    assert [p[2] for p in frontier(cost)] == ["Stage-4", "Haiku 5.5"]


def test_report_claims_tables_and_figure_links_are_current():
    source = REPORT.read_text(encoding="utf-8")
    assert render_report(source, DATASET) == source
    assert set(re.findall(r"\]\(figures/([^)]*)\.svg\)", source)) == set(FIGURES)
    gate = DATASET["stage4_only"]
    blind_items = gate["defective"]["observed"] + gate["clean"]["observed"]
    assert f"{blind_items} prebuilt items" in source
    assert f'{next(iter(AUTHORS.values()))["pass1_raw"]["observed"]} prompts each' in source
    assert "out of six possible items" in source
    assert all(s["defective"]["observed"] == s["clean"]["observed"] == 6 for s in gate["by_stratum"].values())


def test_figure_cli_generates_svg_and_print_png(tmp_path):
    root = BENCHMARK_ROOT
    result = subprocess.run(
        [sys.executable, str(root / "scripts/generate_figures.py"), "--output-dir", str(tmp_path)],
        cwd=tmp_path, capture_output=True, text=True, check=True, timeout=60,
    )
    assert result.stdout.strip() == "Generated 4 figures (SVG + PNG)."
    assert {file.name for file in tmp_path.iterdir()} == {
        f"{name}.{ext}" for name in FIGURES for ext in ("svg", "png")
    }
    expected_description = f"P3 aggregate SHA-256 {SOURCE_PROJECTION_SHA256}"
    for folder in (tmp_path, root / "figures"):
        for name in FIGURES:
            svg = ElementTree.parse(folder / f"{name}.svg")
            assert svg.getroot().tag == "{http://www.w3.org/2000/svg}svg"
            assert svg.findtext(".//{http://purl.org/dc/elements/1.1/}description") == expected_description
            assert len(svg.findall(".//{http://www.w3.org/2000/svg}path")) > 20
            with Image.open(folder / f"{name}.png") as png:
                assert png.format == "PNG" and png.width >= 3000 and png.height >= 1200
                assert png.info["dpi"] == pytest.approx((300, 300), abs=0.01)
                assert png.info["Description"] == expected_description
                png.verify()
