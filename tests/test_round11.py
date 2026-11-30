"""Quote admission, replay, validator contracts, and audit records."""
from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from research_orchestrator import cli
from research_orchestrator.adapters import Result
from research_orchestrator.components import Evidence, Memory, Validator, claims_to_validator_record, quote_sha256
from research_orchestrator.config import ConfigError, load_config
from research_orchestrator.engine import EngineError
from research_orchestrator.prompts import plan_review_prompt, review_prompt
from research_orchestrator.protocol import CITATION_RE, LIBRARY_CITATION_RE, normalize_spec
from test_engine import Case, done, review


PROJECTS = Path(__file__).resolve().parents[2]
MEMORY_ENGINE = Path(os.environ.get("RO_MEMORY_ENGINE") or "network_update.py")
EVIDPORT = Path(os.environ.get("RO_EVIDPORT_BIN") or PROJECTS / "evidport/.venv/bin/evidence-db")
VALIDATOR = Path(os.environ.get("RO_VALIDATOR_BIN") or PROJECTS / "bioai-evidence-validator/.venv/bin/bioevidence")
CIT = "evidence:cv_" + "a" * 64 + "#b1"
CLAIM = {"text": "The fixture says this.", "citation": CIT, "quote": "exact quote"}


class EvidenceContracts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ev = Evidence({"enabled": True, "store": str(self.root), "command": ["evidence-db"]})

    def test_citation_grammar_and_normalization(self):
        base = CIT.split("#")[0] + "#"
        for block in ("b0", "b1", "b40", "b000001"):
            self.assertIsNotNone(CITATION_RE.match(base + block))
            self.assertIsNotNone(LIBRARY_CITATION_RE.match(base + block))
        for block in ("1", "a" * 200, "B_3:-.z", "section:paragraph.1-part_2"):
            self.assertIsNone(CITATION_RE.match(base + block))
            self.assertIsNotNone(LIBRARY_CITATION_RE.match(base + block))
        for block in ("", "-1", ".p", "a" * 201, "é", "b1\n", "a/b"):
            self.assertIsNone(CITATION_RE.match(base + block))
            self.assertIsNone(LIBRARY_CITATION_RE.match(base + block))
        self.assertEqual(quote_sha256(" α\t\n β "), hashlib.sha256("α β".encode()).hexdigest())
        self.assertEqual(quote_sha256(None), hashlib.sha256(b"").hexdigest())

    def test_cache_watermark_and_unconditional_refresh(self):
        directory = self.root / "records/reviews"
        directory.mkdir(parents=True)
        reply = {"admitted": True, "quote_matches": True, "admission_route": "human_review",
                 "review_status": "approve", "review_id": "original"}
        with patch("research_orchestrator.components._run", side_effect=lambda *a: (0, json.dumps(reply), "")) as run:
            original = self.ev.check(CIT, "quote")
            self.assertEqual((original["status"], original["review_status"], original["admission_route"]),
                             ("admitted", "approve", "human_review"))
            self.ev.check(CIT, "quote")
            self.assertEqual(run.call_count, 1)
            reply.update(admitted=False, review_status="revoke", review_id="new", admission_route=None)
            (directory / "rv_new.json").touch()
            changed = self.ev.check(CIT, "quote")
            self.assertEqual((changed["status"], changed["review_id"], changed["reason"]),
                             ("rejected", "new", "quote review status is revoke"))
            reply.update(review_status=None, reason="reject")
            fresh = self.ev.check(CIT, "quote", refresh=True)
            self.assertEqual(fresh["reason"], "quote review status is reject")
            self.assertEqual(self.ev.check(CIT, "quote"), fresh)
            self.assertEqual(run.call_count, 3)

    def test_pending_and_suggested_quotes(self):
        with patch("research_orchestrator.components._run") as run:
            run.return_value = 2, json.dumps({"admitted": False, "quote_matches": True,
                                             "machine_verification": {"blocking": ["ocr"]}}), ""
            pending = self.ev.check(CIT, "unreviewed")
            self.assertEqual((pending["status"], pending["blocking"]), ("review_required", ["ocr"]))
            run.return_value = 2, json.dumps({"admitted": False, "suggested_quotes": [
                {"quote": "right", "differences": ["changed"]}, "also possible"]}), ""
            wrong = self.ev.check(CIT, "wrong")
            self.assertEqual((wrong["status"], wrong["suggested_quotes"]), ("rejected", ["right", "also possible"]))
            for invalid in (self.ev.check("malformed", "q"), self.ev.check(CIT, "")):
                self.assertTrue({"quote_sha256", "admission_route", "review_id", "review_status"} <= invalid.keys())

    def test_advisory_command_scope_related_notes_and_hazards(self):
        notes = [{"citation": CIT, "note": "direct"}, {"citation": "another", "related_citations": [CIT]},
                 {"document_id": "doc"}, {"citation": "elsewhere", "document_id": "doc"},
                 {"document_id": "different"}]
        self.ev.settings["memory_db"] = str(self.root / "ledger")
        with patch("research_orchestrator.components._run") as run:
            self.assertEqual(self.ev.advisory_notes(citation=CIT), [])
            run.assert_not_called()
        Path(self.ev.settings["memory_db"]).mkdir()

        def command(argv, timeout):
            base = ["evidence-db", "--db", str(self.root)]
            self.assertEqual(argv[:3], base)
            action, *args = argv[3:]
            if action == "memory":
                self.assertEqual(args[:2], ["--memory-db", self.ev.settings["memory_db"]])
                if args[2] == "list":
                    body = {"items": notes}
                else:
                    self.assertEqual(args[2:], ["import-validator", "fixture.json", "--dry-run"])
                    body = {"dry_run": True}
            elif action == "search":
                body = [{"citation": CIT, "source": {"document_id": "doc"}, "quote_hazards": ["table context"]}]
            elif action == "show":
                body = {"source": {"document_id": "doc"}}
            else:
                self.assertEqual(action, "check")
                body = {"admitted": False, "quote_matches": True, "review_status": "pending"}
            return 0, json.dumps(body), ""

        with patch("research_orchestrator.components._run", side_effect=command):
            pack = self.ev.search(["fixture", "fixture again"])
            self.assertEqual(pack["passages"][0]["quote_hazards"], ["table context"])
            check = self.ev.check(CIT, "quote")
            self.assertEqual(check["status"], "review_required")
            self.assertEqual(pack["advisory_notes"], check["advisory_notes"])
            self.assertEqual(check["advisory_notes"], [
                {**{k: v for k, v in n.items() if k != "actor"},
                 "citable": False, "authority": "advisory_note_only", "scientifically_verified": False}
                for n in notes[:3]])
            notes.clear()
            self.assertNotIn("advisory_notes", self.ev.check(CIT, "quote"))
            self.assertEqual(self.ev.import_validator_memory("fixture.json", dry_run=True), {"dry_run": True})

    def test_validator_exit_and_report_agreement(self):
        validator = Validator({"command": ["bioevidence"], "profile": "literature-claim"}, {})
        cases = [(0, None, "operational_error"), (0, "broken", "operational_error"),
                 (0, "[]", "operational_error"), (0, "{}", "operational_error"),
                 (0, "unknown", "operational_error"), (0, "review_required", "operational_error"),
                 (0, "rejected", "operational_error"), (None, "admitted", "operational_error"),
                 (3, "rejected", "operational_error"), (1, "review_required", "rejected"),
                 (1, None, "rejected"), (1, "broken", "rejected"), (1, "{}", "rejected"),
                 (2, "admitted", "review_required"), (2, "rejected", "rejected"), (0, "admitted", "admitted")]
        rec_key = hashlib.sha256(os.path.abspath("example.json").encode("utf-8")).hexdigest()[:8]
        target_report = self.root / f"example.{rec_key}.validation.json"
        for code, content, expected in cases:
            target_report.write_text('{"overall_status":"admitted"}')
            def command(argv, timeout):
                if content is not None:
                    raw = content if content in ("broken", "[]", "{}") else json.dumps({
                        "overall_status": content, "findings": [{"rule_id": "BEV008", "code": "other", "message": "m"}]})
                    Path(argv[argv.index("--output") + 1]).write_text(raw)
                return code, "", "validator exited 1 without report" if code == 1 and content is None else ""
            with self.subTest(code=code, content=content), patch("research_orchestrator.components._run", command):
                verdict = validator.validate("example.json", str(self.root))
                self.assertEqual(verdict["status"], expected)
                if content is None:
                    self.assertIsNone(verdict["report"])
                    self.assertFalse(target_report.exists())
                else:
                    self.assertEqual(verdict["report"], str(target_report))
                if content in (None, "broken", "[]", "{}"):
                    self.assertIn(verdict["findings"][0]["code"],
                                  ("VALIDATOR_REPORT_MISSING", "VALIDATOR_REPORT_INVALID"))
                elif expected != "operational_error":
                    self.assertEqual(verdict["findings"], [{"code": "BEV008", "message": "m"}])
        # Non-list, non-dict, or code/message-deficient findings must be rejected as VALIDATOR_REPORT_INVALID.
        malformed_findings_cases = [
            (0, {"overall_status": "admitted", "findings": "invalid"}, "operational_error", "VALIDATOR_REPORT_INVALID"),
            (0, {"overall_status": "admitted", "findings": None}, "operational_error", "VALIDATOR_REPORT_INVALID"),
            (0, {"overall_status": "admitted", "findings": {}}, "operational_error", "VALIDATOR_REPORT_INVALID"),
            (0, {"overall_status": "admitted", "findings": ["not-a-dict"]}, "operational_error", "VALIDATOR_REPORT_INVALID"),
            (0, {"overall_status": "admitted", "findings": [{}]}, "operational_error", "VALIDATOR_REPORT_INVALID"),
            (0, {"overall_status": "admitted", "findings": [{"code": "   ", "message": "m"}]}, "operational_error", "VALIDATOR_REPORT_INVALID"),
            (0, {"overall_status": "admitted", "findings": [{"code": "BEV008"}]}, "operational_error", "VALIDATOR_REPORT_INVALID"),
            (0, {"overall_status": "admitted", "findings": [{"code": "BEV008", "message": 123}]}, "operational_error", "VALIDATOR_REPORT_INVALID"),
            (0, {"overall_status": "admitted", "findings": [{"rule_id": 123, "code": "BEV008", "message": "m"}]}, "operational_error", "VALIDATOR_REPORT_INVALID"),
            (1, {"overall_status": "rejected", "findings": "invalid"}, "rejected", "VALIDATOR_REPORT_INVALID"),
            (1, {"overall_status": "rejected", "findings": [{}]}, "rejected", "VALIDATOR_REPORT_INVALID"),
            (1, {"overall_status": "admitted", "findings": "invalid"}, "rejected", "VALIDATOR_REPORT_INVALID"),
            (2, {"overall_status": "rejected", "findings": "invalid"}, "rejected", "VALIDATOR_REPORT_INVALID"),
            (0, {"overall_status": "admitted"}, "admitted", None),
        ]
        for code, payload, expected, expected_code in malformed_findings_cases:
            target_report.write_text('{"overall_status":"admitted"}')
            def raw_command(argv, timeout):
                Path(argv[argv.index("--output") + 1]).write_text(json.dumps(payload))
                return code, "", ""
            with self.subTest(code=code, payload=payload), patch("research_orchestrator.components._run", raw_command):
                verdict = validator.validate("example.json", str(self.root))
                self.assertEqual(verdict["status"], expected)
                if expected_code is None:
                    self.assertEqual(verdict["findings"], [])
                else:
                    self.assertEqual(verdict["findings"][0]["code"], expected_code)

        # Distinct record paths sharing the same stem (`a/record.json` vs `b/record.json`) must not overwrite reports.
        rec_a = self.root / "a" / "record.json"
        rec_b = self.root / "b" / "record.json"
        rec_a.parent.mkdir(parents=True, exist_ok=True)
        rec_b.parent.mkdir(parents=True, exist_ok=True)
        rec_a.write_text("{}", encoding="utf-8")
        rec_b.write_text("{}", encoding="utf-8")
        shared_out = self.root / "shared_validator_out"

        def multi_command(argv, timeout):
            rec_arg = argv[argv.index("validate") + 1]
            out_arg = Path(argv[argv.index("--output") + 1])
            if rec_arg == str(rec_a):
                out_arg.write_text(json.dumps({"overall_status": "admitted", "findings": []}), encoding="utf-8")
                return 0, "", ""
            out_arg.write_text(json.dumps({
                "overall_status": "rejected",
                "findings": [{"rule_id": "BEV017", "message": "conflict in b"}],
            }), encoding="utf-8")
            return 1, "", ""

        with patch("research_orchestrator.components._run", multi_command):
            res_a = validator.validate(str(rec_a), str(shared_out))
            res_b = validator.validate(str(rec_b), str(shared_out))
        self.assertNotEqual(res_a["report"], res_b["report"])
        self.assertTrue(Path(res_a["report"]).is_file())
        self.assertTrue(Path(res_b["report"]).is_file())
        self.assertEqual(json.loads(Path(res_a["report"]).read_text(encoding="utf-8"))["overall_status"], "admitted")
        self.assertEqual(json.loads(Path(res_b["report"]).read_text(encoding="utf-8"))["overall_status"], "rejected")

    def test_cache_bypassed_when_store_watermark_is_none(self):
        # No records/reviews directory -> _store_watermark() is None -> never reuse stale cache
        self.assertIsNone(self.ev._store_watermark())
        ok = (0, json.dumps({"admitted": True, "quote_matches": True, "review_status": "approve",
                             "admission_route": "human_review", "review_id": "r1"}), "")
        revoked = (2, json.dumps({"admitted": False, "quote_matches": True, "review_status": "revoke",
                                  "review_id": "r2"}), "")
        with patch("research_orchestrator.components._run", side_effect=[ok, revoked]) as run:
            first = self.ev.check(CIT, "quote")  # refresh=False
            second = self.ev.check(CIT, "quote")  # refresh=False, still re-queries because watermark is None
            self.assertEqual((first["status"], second["status"], run.call_count), ("admitted", "rejected", 2))

    def test_inspection_and_deterministic_validator_record(self):
        folder = self.root / "records/ingestions"
        folder.mkdir(parents=True)
        for name, source_id, stamp, doi in (("z", "src", "2026-06-01T00:00:00Z", "later"),
                                            ("b", "src", "2026-03-01T00:00:00Z", "second"),
                                            ("a", "src", "2026-03-01T00:00:00Z", "first"),
                                            ("x", "other", "2026-01-01T00:00:00Z", "unrelated")):
            (folder / f"ig_{name}.json").write_text(json.dumps({"source_id": source_id, "timestamp": stamp,
                "metadata": {"literature": {"doi": doi, "pmid": "123", "title": "Source title"}}}))
        reply = {"source": {"source_id": "src", "sha256": "1" * 64, "document_id": "doc", "role": "paper"},
                 "conversion_id": CIT.split("#")[0][9:]}
        claims = [{**CLAIM, "scope": ["s", "s"]}, {**CLAIM, "citation": CIT + "2", "scope": ["s"],
                                                  "extraction_method": "manual_curation"}]
        with patch("research_orchestrator.components._run", return_value=(0, json.dumps(reply), "")):
            record = claims_to_validator_record(claims, evidence=self.ev, summary="Summary")
            again = claims_to_validator_record([dict(reversed(list(c.items()))) for c in claims], evidence=self.ev,
                                               summary="Summary")
            other_summary = claims_to_validator_record(claims, evidence=self.ev, summary="Different summary")
            other_profile = claims_to_validator_record(claims, evidence=self.ev, profile="clinical-variant",
                                                       summary="Summary")
        self.assertEqual(record, again)
        self.assertNotEqual(record["record_id"], other_summary["record_id"])
        self.assertNotEqual(record["record_id"], other_profile["record_id"])
        self.assertNotEqual(other_summary["record_id"], other_profile["record_id"])
        source, = record["source_artifacts"]
        self.assertEqual((source["uri"], source["title"], source["retrieved_at"], source["version"]),
                         ("doi:first", "Source title", "2026-03-01T00:00:00Z", reply["conversion_id"]))
        self.assertEqual(source["sha256"], source["observed_sha256"])
        items = record["evidence_items"]
        self.assertEqual([i["source_artifact_id"] for i in items], [source["id"]] * 2)
        self.assertEqual([i["extraction_method"] for i in items], ["deterministic_parser", "manual_curation"])
        self.assertEqual(record["statement"]["scope"], ["s"])
        self.assertEqual(record["statement"]["evidence_lines"][0]["evidence_item_ids"], [i["id"] for i in items])
        fallback = claims_to_validator_record([{}, {**CLAIM, "citation": "other", "source_uri": "urn:test:1",
                                                    "source_title": "T", "extraction_method": "unknown"}],
                                              record_id="test:1", grounded=True)
        source, = fallback["source_artifacts"]
        self.assertEqual((source["sha256"], source["uri"], source["title"], source["version"], source["retrieved_at"]),
                         ("0" * 64, "urn:test:1", "T", "unverified-v1", "2026-01-01T00:00:00Z"))
        self.assertEqual(fallback["evidence_items"][0]["extraction_method"], "llm_extraction")
        self.assertEqual(claims_to_validator_record([CLAIM])["evidence_items"][0]["extraction_method"], "llm_extraction")
        with self.assertRaises(ValueError):
            claims_to_validator_record([{}, {"citation": " "}])
        with self.assertRaises(ConfigError):
            load_config(None, {"validator": {"auto_from_claims": "true"}})

    def test_source_identifier_precedence_and_unresolved_sources(self):
        source = {"source_id": "source", "sha256": "bad hash", "document_id": "document"}
        for literature, uri in (({"pmid": "123", "pmcid": "PMC1"}, "pmid:123"),
                                ({"pmcid": "PMC1"}, "pmcid:PMC1"), ({}, "urn:evidport:source")):
            reply = {"source": source, "literature": literature, "retrieved_at": "not a date"}
            with self.subTest(uri=uri), patch.object(self.ev, "inspect_citation", return_value=reply):
                record = claims_to_validator_record([CLAIM], evidence=self.ev, grounded=False)
                artifact, = record["source_artifacts"]
                self.assertEqual((artifact["uri"], artifact["title"], artifact["observed_sha256"]),
                                 (uri, "document", "0" * 64))
                self.assertEqual((artifact["version"], artifact["retrieved_at"]),
                                 (CIT.split("#")[0][9:], "2026-01-01T00:00:00Z"))
                self.assertEqual(record["evidence_items"][0]["extraction_method"], "llm_extraction")


class EngineContracts(Case):
    def test_reports_bind_id_and_normalized_quote_at_worst_status(self):
        engine, _, _ = self.build(lambda r: done())
        run_id = engine.create_run({"goal": "two quotes", "workdir": self.tmp.name})
        task = self.store.tasks(run_id)[0]
        claims = [{**CLAIM, "quote": "one\tline"}, {**CLAIM, "quote": "two"},
                  {**CLAIM, "id": "c3", "quote": "three"}, {**CLAIM, "quote": "unseen"},
                  {**CLAIM, "claim_id": "unseen-id", "quote": "two"}, {**CLAIM, "claim_id": "c4", "quote": "three"}]
        task["result"] = done(claims=claims)
        for quote, status, route, rid, extra in (
                ("one line", "review_required", None, None, {}),
                ("one line", "admitted", "human_review", "stale", {}),
                ("two", "admitted", "human_review", "old", {}),
                ("two", "admitted", "human_review", "latest", {}),
                ("three", "rejected", None, "r3", {"claim_id": "c3"}),
                ("three", "admitted", "human_review", "r4", {"claim_id": "c4"})):
            self.store.add_check(run_id, task["task_id"], "evidport_check", status, {
                "round": 0, "citation": CIT, "quote": quote, "admission_route": route, "review_id": rid, **extra})
        self.store.add_check(run_id, task["task_id"], "validator", "rejected",
                             {"round": 0, "quote": "two", "citation": CIT})
        output = engine._reports([task])[0]["claims"]
        self.assertEqual([c["evidence_check"] for c in output],
                         ["review_required", "admitted", "rejected", "not checked", "not checked", "admitted"])
        self.assertEqual([c["quote_sha256"] for c in output], [quote_sha256(c["quote"]) for c in claims])
        self.assertEqual([c["review_id"] for c in output], [None, "latest", "r3", None, None, "r4"])
        self.assertEqual([c["admission_route"] for c in output], [None, "human_review", None, None, None, "human_review"])

    def test_gate_and_final_acceptance_refresh_even_without_a_local_watermark(self):
        engine, _, _ = self.build(lambda r: done(claims=[CLAIM]), reviewer=lambda r: review())
        engine.evidence = Evidence({"enabled": True, "command": ["evidence-db"], "store": self.tmp.name})
        ok = (0, json.dumps({"admitted": True, "review_status": "approve", "review_id": "r1"}), "")
        revoked = (2, json.dumps({"admitted": False, "quote_matches": True, "review_status": "revoke",
                                  "review_id": "r2"}), "")
        with patch("research_orchestrator.components._run", side_effect=[ok, revoked]) as run:
            summary = self.start(engine)
            self.assertEqual((summary["status"], summary["acceptance"], run.call_count), ("failed", "rejected", 2))
            checks = self.store.checks(self.tasks()["root"]["task_id"])
            self.assertEqual(checks[-1]["detail"]["review_id"], "r2")
            self.assertTrue(checks[-1]["detail"]["refreshed"])
        with patch("research_orchestrator.components._run", side_effect=[ok, revoked]):
            engine.evidence.check(CIT, CLAIM["quote"], refresh=True)
            gate = engine.run_gate(goal="check", result=done(claims=[CLAIM]), out_dir=self.tmp.name)
        self.assertEqual((gate["overall"], gate["panel"]), ("rejected", None))

        # Mid-panel revocation: quote is admitted before run_panel, revoked while panel executes -> gate rejects
        state = {"revoked": False}

        def mid_panel_evidport(argv, timeout):
            if state["revoked"]:
                return revoked
            return ok

        def panel_revokes_mid_flight(req):
            state["revoked"] = True
            return review("accept")

        engine2, _, _ = self.build(lambda r: done(claims=[CLAIM]), reviewer=panel_revokes_mid_flight)
        engine2.evidence = Evidence({"enabled": True, "command": ["evidence-db"], "store": self.tmp.name})
        with patch("research_orchestrator.components._run", side_effect=mid_panel_evidport):
            post_gate = engine2.run_gate(goal="check mid-panel revoke", result=done(claims=[CLAIM]),
                                         out_dir=Path(self.tmp.name) / "mid_panel_gate")
        self.assertEqual(post_gate["panel"]["verdict"], "accept")
        self.assertEqual((post_gate["evidence_status"], post_gate["overall"]), ("rejected", "rejected"))
        self.assertTrue(any(f.get("source") == "evidport" for f in post_gate["blocking_findings"]))

    def test_collision_safe_auto_claims_record_preserves_explicit_record(self):
        engine, _, _ = self.build(lambda r: done(claims=[CLAIM]))
        engine.config["validator"]["enabled"] = True
        engine.config["validator"]["auto_from_claims"] = True
        val_dir = Path(self.tmp.name) / "val_collision"
        val_dir.mkdir(parents=True, exist_ok=True)
        explicit = val_dir / "auto_claims.record.json"
        sentinel = '{"explicit_user_record": true}\n'
        explicit.write_text(sentinel, encoding="utf-8")
        seen_paths: list[str] = []

        def fake_validate(record_path: str, out_dir: str):
            seen_paths.append(record_path)
            return {"record": record_path, "status": "admitted", "findings": []}

        with patch.object(engine.validator, "validate", side_effect=fake_validate):
            first = engine.check_artifact(claims=[CLAIM], records=[str(explicit)], out_dir=val_dir)
            second = engine.check_artifact(claims=[CLAIM], out_dir=val_dir)
        self.assertEqual(explicit.read_text(encoding="utf-8"), sentinel)
        self.assertEqual(len(seen_paths), 3)
        self.assertEqual(seen_paths[0], str(explicit))
        self.assertNotEqual(seen_paths[1], str(explicit))
        self.assertNotEqual(seen_paths[1], seen_paths[2])
        self.assertTrue(Path(seen_paths[1]).name.startswith("auto_claims_"))
        self.assertTrue(Path(seen_paths[2]).name.startswith("auto_claims_"))
        self.assertEqual(len([c for c in first["checks"] if c["kind"] == "validator"]), 2)
        self.assertEqual(second["checks"][-1]["auto_generated"], True)

    def test_human_override_rechecks_revoked_quote_before_promotion(self):
        engine, _, _ = self.build(lambda r: done(claims=[CLAIM]), limits={"max_rework": 0},
                                  reviewer=lambda r: review("revise", "fix figure"))
        engine.evidence = Evidence({"enabled": True, "command": ["evidence-db"], "store": self.tmp.name})
        with patch("research_orchestrator.components._run", return_value=(0, '{"admitted": true}', "")):
            self.assertEqual(self.start(engine)["acceptance"], "rejected")
        with patch("research_orchestrator.components._run",
                   return_value=(2, '{"admitted":false,"quote_matches":true,"reason":"reject"}', "")) as run:
            with self.assertRaisesRegex(EngineError, "deterministic evidence"):
                engine.resume(self.run_id, accept_rejected=True)
            run.assert_called_once()
        self.assertEqual(self.tasks()["root"]["status"], "failed")
        self.assertTrue(self.store.checks(self.tasks()["root"]["task_id"])[-1]["detail"]["refreshed"])
        self.assertEqual(self.store.review_findings(run_id=self.run_id)[0]["adjudication"], "upheld")

    def test_legacy_check_signature_and_claim_id(self):
        class LegacyEvidence:
            enabled = True
            def check(self, citation, quote):
                return {"status": "admitted", "review_id": "r1", "admission_route": "human_review"}
        engine, _, _ = self.build(lambda r: done(), evidence=LegacyEvidence())
        detail, = engine.check_artifact(claims=[{**CLAIM, "id": 9}], refresh=True)["checks"]
        self.assertEqual((detail["claim_id"], detail["citation"], detail["quote"], detail["quote_sha256"]),
                         ("9", CIT, CLAIM["quote"], quote_sha256(CLAIM["quote"])))

    def test_blind_prompts(self):
        task = {"task_id": "t1", "depth": 0, "spec": normalize_spec({"goal": "review artifact"})}
        for prompt, fields in ((review_prompt, {"result": done(), "checks": []}),
                               (plan_review_prompt, {"plan": {}, "parts": []})):
            blind = prompt(task, max_depth=0, **fields)
            self.assertEqual(blind, prompt(task, max_depth=0, executor="executor-private-name", **fields))
            self.assertNotIn("produced by channel", blind)

    def test_existing_card_validation_and_preservation(self):
        engine, _, _ = self.build(lambda r: done())
        self.start(engine, review="never")
        path = Path(self.tmp.name) / "card.json"
        card = {"schema_version": 1, "project": "demo", "round_id": "r", "summary": "manual"}
        with patch.object(engine.memory, "ingest_round", return_value={"ok": True}) as ingest:
            for invalid in ("{", "[]", json.dumps({**card, "project": "other"}),
                            json.dumps({**card, "schema_version": 2}), json.dumps({**card, "round_id": "other"})):
                path.write_text(invalid)
                with self.assertRaises(EngineError):
                    engine.record_run(self.run_id, project="demo", round_id="r", card_path=path)
                self.assertEqual(path.read_text(), invalid)
            ingest.assert_not_called()
            raw = json.dumps(card, indent=4).replace("\n", "\r\n").encode("utf-8-sig")
            path.write_bytes(raw)
            receipt = engine.record_run(self.run_id, project="demo", round_id="r", card_path=path, require_enabled=True)
            self.assertTrue(receipt["reused_existing_card"])
            ingest.assert_called_once_with("demo", path, require_enabled=True)
            self.assertEqual(path.read_bytes(), raw)

    @unittest.skipUnless(MEMORY_ENGINE.is_file(), "set RO_MEMORY_ENGINE to a compatible memory CLI")
    def test_real_pkn_replay_and_quote_level_refs(self):
        engine, _, _ = self.build(lambda r: done())
        with patch("research_orchestrator.store.now", return_value="2025-02-01T03:04:05+00:00"):
            self.start(engine, review="never")
        run = self.store.run(self.run_id)
        task = self.tasks()["root"]
        for quote, status in (("subsequently revoked", "admitted"), ("exact quote", "admitted"),
                              ("exact   quote", "admitted"), ("subsequently revoked", "rejected")):
            self.store.add_check(self.run_id, task["task_id"], "evidport_check", status,
                                 {"round": task["exec_attempts"], "citation": CIT, "quote": quote})
        root = Path(self.tmp.name)
        state = root / "pkn"
        state.mkdir()
        (state / "projects.json").write_text(json.dumps({"schema_version": 1, "projects": [
            {"id": "demo", "cwd_roots": [str(root)], "configured_root": str(root)}]}))
        engine.memory = Memory({"enabled": True, "state_dir": str(state), "command": [sys.executable, "-B", str(MEMORY_ENGINE.resolve())]})
        engine.config["evidence"]["store"] = str(root)
        first = engine.record_run(self.run_id, project="demo", require_enabled=True)
        self.assertTrue(first["ok"], first)
        self.assertFalse(first["reused_existing_card"])
        path = Path(first["card_path"])
        raw = path.read_bytes()
        card = json.loads(raw)
        self.assertEqual(card["date"], run["updated_at"])
        refs = [ref for ref in card["results"][0]["evidence"] if ref["kind"] == "evidport"]
        self.assertEqual([(r["paragraph"], r["quote_sha256"]) for r in refs], [(CIT.split("#")[1], quote_sha256("exact quote"))])
        time.sleep(1.15)
        second = engine.record_run(self.run_id, project="demo", require_enabled=True)
        self.assertTrue(second["ok"], second)
        self.assertTrue(second["reused_existing_card"])
        self.assertEqual(second["card_path"], first["card_path"])
        self.assertEqual(hashlib.sha256(raw).digest(), hashlib.sha256(path.read_bytes()).digest())
        self.assertEqual(raw, path.read_bytes())

    def test_physical_cost_duration_and_findings_on_warm_fallback(self):
        def worker(req):
            if req.resume_session_id:
                return Result(False, kind="exit", duration_s=1.25, cost_usd=0.0625)
            return Result(True, data=done(), duration_s=2.5, cost_usd=0.125,
                          actual={"model": "served", "session_id": "warm"})
        first_review = review("revise", "missing caption")
        first_review["findings"].append({"severity": "minor", "issue": "style"})
        responses = iter([first_review, review()])
        engine, _, _ = self.build(worker, reviewer=lambda r: next(responses))
        summary = self.start(engine)
        self.assertEqual((summary["calls_used"], summary["physical_calls_used"], summary["warm_fallbacks"]), (4, 5, 1))
        self.assertEqual(self.tasks()["root"]["calls_used"], 4)
        self.assertEqual(len(summary["call_outcomes"]), 4)
        second = next(row for row in summary["call_outcomes"] if row["warm_fallback"])
        self.assertEqual((second["physical_calls"], second["warm_attempted"], second["duration_s"], second["cost_usd"]),
                         (2, 1, 3.75, 0.1875))
        self.assertEqual((second["verdict"], second["round"], second["model_served"]), ("complete", 2, "served"))
        attempt = self.store.attempt(second["attempt_id"])
        self.assertEqual((second["started_at"], second["ended_at"]), (attempt["started_at"], attempt["ended_at"]))
        self.assertEqual(attempt["actual"]["physical_calls"], 2)
        self.assertEqual(summary["cost_usd_reported"], 0.3125)
        self.assertEqual([r["verdict"] for r in self.store.call_outcomes(task_id=second["task_id"])],
                         ["complete", "revise", "complete", "accept"])
        self.assertEqual([(f["severity"], f["adjudication"]) for f in summary["review_findings"]],
                         [("blocking", "upheld"), ("minor", "open")])
        self.assertIn("Physical calls: 5", (Path(summary["run_dir"]) / "REPORT.md").read_text())
        self.assertEqual(self.store.review_findings(run_id="other"), [])

    def test_failure_and_cancellation_have_outcomes(self):
        for kind in ("timeout", "cancelled"):
            engine, _, _ = self.build(lambda r: Result(False, kind=kind), limits={"max_attempts": 1})
            summary = self.start(engine, review="never")
            row, = summary["call_outcomes"]
            self.assertEqual((row["status"], row["physical_calls"], row["warm_attempted"]), (kind, 1, 0))
            self.assertIsNone(row["cost_usd"])

    def test_auto_validator_config_task_and_disabled_validator(self):
        engine, _, _ = self.build(lambda r: done(claims=[CLAIM]), limits={"max_rework": 0})
        self.assertFalse(engine.config["validator"]["auto_from_claims"])
        self.assertFalse(any(c["kind"] == "validator" for c in engine.check_artifact(claims=[CLAIM])["checks"]))
        summary = self.start(engine, validator={"auto_from_claims": True}, review="never")
        self.assertEqual(summary["acceptance"], "review_required")
        check, = [c for c in self.store.checks(self.tasks()["root"]["task_id"]) if c["kind"] == "validator"]
        self.assertEqual((check["status"], check["detail"]["record"], check["detail"]["auto_generated"]),
                         ("operational_error", "auto_claims.record.json", True))
        engine.config["validator"]["auto_from_claims"] = True
        engine.config["validator"]["enabled"] = True

        def reject(path, directory):
            self.assertTrue(Path(path).is_file())
            return {"record": path, "status": "rejected", "findings": [{"code": "BEV017"}]}
        with patch.object(engine.validator, "validate", side_effect=reject):
            result = engine.check_artifact(claims=[CLAIM], out_dir=self.tmp.name)
            self.assertEqual((result["evidence_status"], result["findings"][0]["source"]), ("rejected", "validator"))
            self.assertTrue(result["checks"][-1]["auto_generated"])
            for claims, flag in (([], True), ([CLAIM], False)):
                result = engine.check_artifact(claims=claims, auto_validator_record=flag, out_dir=self.tmp.name)
                self.assertFalse(any(c["kind"] == "validator" for c in result["checks"]))

    def test_panel_and_gate_rework_rounds_enable_dissent_quorum(self):
        from contextlib import redirect_stderr
        from research_orchestrator.adapters import MockAdapter
        from research_orchestrator.engine import Engine
        from research_orchestrator.store import Store
        from test_engine import FakeEvidence

        root = Path(self.tmp.name)
        cfg = load_config(None, {
            "state_dir": str(root / "panel_state"),
            "routing": {"review": {"channels": ["claude", "gemini", "codex"], "effort": "high",
                                   "panel": "all", "quorum": 2, "dissent_quorum_after_rework": 1}}})
        store = Store(Path(cfg["state_dir"]) / "db.sqlite")
        self.addCleanup(store.close)
        objection = review("revise", "residual edge case")
        adapters = {
            "claude": MockAdapter("claude", {}, lambda req: review()),
            "gemini": MockAdapter("gemini", {}, lambda req: review()),
            "codex": MockAdapter("codex", {}, lambda req: objection),
        }
        engine = Engine(cfg, store, adapters, evidence=FakeEvidence({"exact quote": "admitted", "bad": "rejected"}))
        deliverable = {"summary": "s", "result": "deliverable", "claims": [CLAIM], "unresolved": []}

        # Round 0: blocking revise from codex blocks acceptance in both run_panel and run_gate.
        p0 = engine.run_panel(goal="verify", result=deliverable, executor="codex", workdir=str(root))
        self.assertEqual((p0["verdict"], p0["rework_rounds"], p0["dissenting_reviews"]), ("revise", 0, []))
        g0 = engine.run_gate(goal="verify", result=deliverable, executor="codex", workdir=str(root))
        self.assertEqual((g0["overall"], g0["rework_rounds"], g0["panel"]["verdict"]), ("revise", 0, "revise"))

        # Round 1: 2 independent accepts (claude + gemini) + 1 blocking dissent (codex) -> accept_with_dissent.
        p1 = engine.run_panel(goal="verify", result=deliverable, executor="codex", workdir=str(root), rework_rounds=1)
        self.assertEqual((p1["verdict"], p1["rework_rounds"]), ("accept_with_dissent", 1))
        self.assertEqual([r["channel"] for r in p1["dissenting_reviews"]], ["codex"])
        g1 = engine.run_gate(goal="verify", result=deliverable, executor="codex", workdir=str(root), rework_rounds=1)
        self.assertEqual((g1["overall"], g1["rework_rounds"], g1["panel"]["verdict"]),
                         ("accepted_with_dissent", 1, "accept_with_dissent"))

        # Deterministic Stage-4 rejection is NEVER overridden by panel dissent quorum.
        bad_deliverable = {"summary": "s", "result": "deliverable",
                           "claims": [{**CLAIM, "quote": "bad"}], "unresolved": []}
        g_rej = engine.run_gate(goal="verify", result=bad_deliverable, executor="codex", workdir=str(root),
                                panel_on_rejected=True, rework_rounds=1)
        self.assertEqual((g_rej["overall"], g_rej["panel"]["verdict"]), ("rejected", "accept_with_dissent"))

        for bad_rounds in (-1, True):
            with self.assertRaises(EngineError):
                engine.run_panel(goal="verify", result=deliverable, workdir=str(root), rework_rounds=bad_rounds)
            with self.assertRaises(EngineError):
                engine.run_gate(goal="verify", result=deliverable, workdir=str(root), rework_rounds=bad_rounds)

        # Verify CLI --rework-rounds plumbing on both `ro panel` and `ro gate`.
        artifact = root / "artifact.md"
        artifact.write_text("deliverable\n", encoding="utf-8")
        cfg_file = root / "cli_panel.toml"
        cfg_file.write_text(
            f'state_dir = "{(root / "cli_state").as_posix()}"\n'
            '[routing.review]\nchannels = ["claude", "gemini", "codex"]\npanel = "all"\nquorum = 2\n'
            'dissent_quorum_after_rework = 1\n'
            '[channels.claude]\nadapter = "mock"\n[channels.gemini]\nadapter = "mock"\n'
            '[channels.codex]\nadapter = "mock"\n',
            encoding="utf-8",
        )
        with patch("research_orchestrator.cli.build_adapters", return_value=adapters):
            for subcmd, expected_r0, expected_r1, field in (
                ("panel", "revise", "accept_with_dissent", "verdict"),
                ("gate", "revise", "accepted_with_dissent", "overall"),
            ):
                base = ["--config", str(cfg_file), subcmd, "--goal", "verify", "--artifact", str(artifact),
                        "--executor", "codex", "--workdir", str(root)]
                out0, out1 = io.StringIO(), io.StringIO()
                with redirect_stdout(out0):
                    rc0 = cli.main(base)
                with redirect_stdout(out1):
                    rc1 = cli.main([*base, "--rework-rounds", "1"])
                self.assertEqual((rc0, json.loads(out0.getvalue())[field]), (1, expected_r0))
                self.assertEqual((rc1, json.loads(out1.getvalue())[field]), (0, expected_r1))
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                rc_neg = cli.main(["--config", str(cfg_file), "gate", "--goal", "verify",
                                   "--artifact", str(artifact), "--rework-rounds", "-1", "--workdir", str(root)])
            self.assertEqual(rc_neg, 2)


@unittest.skipUnless(EVIDPORT.is_file(), "requires the EvidPort CLI")
class RealEvidencePipeline(unittest.TestCase):
    """Use a synthetic original and isolated stores for the actual component CLIs."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {"PYTHONDONTWRITEBYTECODE": "1", "XDG_CACHE_HOME": str(self.root / "cache"),
                                     "MPLCONFIGDIR": str(self.root / "mpl")})
        env.start()
        self.addCleanup(env.stop)
        # Create the synthetic PDF and its local acquisition receipt. No network acquisition is used.
        fixture = """
import json, sys
from pathlib import Path
import pymupdf
from evidence_database.acquisition import AcquisitionQueue
from evidence_database.store import Store

root = Path(sys.argv[1])
title = "Synthetic evidence library validation of simulated measurements"
doi = "10.9999/synthetic.fixture"
quote = "The synthetic fixture has four markers."
pdf = root / "example.pdf"
with pymupdf.open() as doc:
    doc.new_page().insert_textbox((30, 30, 550, 800), title + '\\nhttps://doi.org/' + doi + '\\n' + quote)
    doc.save(pdf)
store = Store(root / "library")
queue = AcquisitionQueue(root / "queue", store)
paper = queue.register([{"doi": doi, "title": title, "pmid": "99999999", "provider": "synthetic",
                         "record_id": "fixture", "provenance": {"matched_records": [{"provider": "europe_pmc",
                         "record": {"source": "MED", "id": "99999999", "doi": doi, "title": title,
                                    "pubTypeList": {"pubType": ["research-article"]}}}]}}],
                      provenance={"purpose": "synthetic test"})["papers"][0]
attached = queue.attach(paper["paper_id"], pdf)
assert attached["identity_status"] == "verified", attached
converted = store.add_conversion(attached["source_id"], parser="fixture", parser_version="1",
                                 blocks=[{"id": "b1", "kind": "paragraph", "text": quote,
                                          "locator": {"page": 1}, "issues": []}], status="completed")
print(json.dumps({"citation": converted["citations"][0], "quote": quote}))
"""
        proc = subprocess.run([str(EVIDPORT.with_name("python")), "-B", "-c", fixture, str(self.root)],
                              cwd=self.root, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.claim = {**json.loads(proc.stdout), "text": "Synthetic finding"}
        self.settings = {"enabled": True, "command": [str(EVIDPORT)], "store": str(self.root / "library"),
                         "memory_db": str(self.root / "ledger")}
        self.evidence = Evidence(self.settings)

    def evidence_cli(self, *args):
        proc = subprocess.run([str(EVIDPORT), "--db", self.settings["store"], *args], cwd=self.root,
                              capture_output=True, text=True, timeout=60)
        self.assertIn(proc.returncode, (0, 2), proc.stderr)
        reply = json.loads(proc.stdout)
        self.assertNotIn("error", reply)
        return reply

    def approve(self):
        packet = self.evidence_cli("packet", "--citation", self.claim["citation"], "--out", str(self.root / "packet"))
        return self.evidence_cli("review", "--citation", self.claim["citation"], "--quote", self.claim["quote"],
                                 "--decision", "approve", "--reviewer", "synthetic-test", "--reviewer-kind", "human",
                                 "--viewed-original", "--packet-id", packet["packet_id"], "--note", "test fixture")

    def test_real_ledger_import_search_check_and_revocation(self):
        citation, quote = self.claim["citation"], self.claim["quote"]
        self.approve()
        before = self.evidence_cli("check", "--citation", citation, "--quote", quote)
        self.assertTrue(before["admitted"])
        report = self.root / "synthetic-report.json"
        report.write_text(json.dumps({"evidence_library": {"checks": [{"citation": citation}]},
            "semantic_review": {"checks": {"numbers_denominators": {"verdict": "uncertain", "reason": "test"}}}}))
        dry = self.evidence.import_validator_memory(report, dry_run=True)
        self.assertEqual(dry.get("candidates_found"), 1, dry)
        self.assertFalse(Path(self.settings["memory_db"]).exists())
        added = self.evidence.import_validator_memory(report)
        self.assertEqual(added.get("added_count"), 1, added)
        self.assertEqual(self.evidence_cli("check", "--citation", citation, "--quote", quote), before)
        check = self.evidence.check(citation, quote)
        self.assertEqual((check["status"], check["review_id"]), ("admitted", before["review_id"]))
        pack = self.evidence.search(["markers"])
        self.assertEqual(check["advisory_notes"], pack["advisory_notes"])
        note, = pack["advisory_notes"]
        self.assertEqual((note["citation"], note["authority"], note["citable"]), (citation, "advisory_note_only", False))
        self.evidence_cli("review", "--citation", citation, "--quote", quote, "--decision", "revoke",
                          "--reviewer", "synthetic-test", "--reviewer-kind", "human", "--note", "synthetic revocation")
        self.assertEqual(self.evidence.check(citation, quote)["status"], "rejected")

    @unittest.skipUnless(VALIDATOR.is_file(), "requires the BioAI Evidence Validator CLI")
    def test_auto_record_with_real_validator_and_cli_gates(self):
        self.approve()
        claims = self.root / "claims.json"
        claims.write_text(json.dumps([self.claim]))
        cfg = self.root / "ro.toml"
        cfg.write_text(f'state_dir = "{self.root.as_posix()}/state"\n'
                       f'[validator]\nenabled = true\ncommand = ["{VALIDATOR.as_posix()}"]\n'
                       f'[evidence]\ncommand = ["{EVIDPORT.as_posix()}"]\n'
                       '[channels.codex]\nadapter = "mock"\n[channels.claude]\nadapter = "mock"\n')
        for command in ("check-evidence", "gate"):
            out = self.root / command
            argv = ["--config", str(cfg), command, "--claims", str(claims), "--out-dir", str(out),
                    "--auto-validator-record", "--evidence-store", self.settings["store"],
                    "--evidence-memory-db", self.settings["memory_db"]]
            if command == "gate":
                argv += ["--goal", "review fixture", "--workdir", str(self.root)]
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cli.main(argv)
            payload = json.loads(buf.getvalue())
            self.assertEqual(code, 0, payload)
            checks = payload["checks"] if command == "check-evidence" else payload["evidence_checks"]
            verdict, = [c for c in checks if c["kind"] == "validator"]
            self.assertEqual((verdict["status"], verdict["auto_generated"]), ("admitted", True))
            report = json.loads(Path(verdict["report"]).read_text())
            self.assertTrue(report["schema_valid"])
            generated = json.loads(Path(verdict["record"]).read_text())
            self.assertEqual(generated["source_artifacts"][0]["uri"], "doi:10.9999/synthetic.fixture")
            self.assertEqual(generated["evidence_items"][0]["extraction_method"], "deterministic_parser")
        record = self.root / "unverified.json"
        record.write_text(json.dumps(claims_to_validator_record([self.claim])))
        verdict = Validator({"command": [str(VALIDATOR)], "profile": "literature-claim"}, {}).validate(
            str(record), str(self.root))
        self.assertEqual(verdict["status"], "review_required", verdict)
        self.assertIn("BEV008", [f["code"] for f in verdict["findings"]])

    @unittest.skipUnless(VALIDATOR.is_file(), "requires the BioAI Evidence Validator CLI")
    def test_grounder_checks_the_source_quote_and_retraction_of_generated_records(self):
        validator = Validator({"command": [str(VALIDATOR)], "profile": "literature-claim"}, self.settings)
        path = self.root / "fixture.record.json"

        def codes(record):
            path.write_text(json.dumps(record))
            result = validator.validate(str(path), str(self.root))
            self.assertIn(result["status"], ("review_required", "rejected"), result)
            return {f["code"] for f in result["findings"]}

        self.assertIn("BEV015", codes(claims_to_validator_record([self.claim], evidence=self.evidence)))
        self.assertIn("BEV017", codes(claims_to_validator_record([self.claim], grounded=True)))
        inspected = self.evidence.inspect_citation(self.claim["citation"])
        metadata = self.root / "retraction.json"
        metadata.write_text(json.dumps({"literature": {**inspected["literature"], "retracted": True}}))
        self.evidence_cli("ingest", str(self.root / "example.pdf"), "--id", inspected["source"]["document_id"],
                          "--role", inspected["source"]["role"], "--metadata", str(metadata))
        self.assertIn("BEV019", codes(claims_to_validator_record([self.claim], evidence=self.evidence)))
