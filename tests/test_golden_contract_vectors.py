"""Cross-repository golden contract tests for EvidPort, BioAI Evidence Validator, and Research Orchestrator."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from research_orchestrator.components import Evidence
from research_orchestrator.config import load_config
from research_orchestrator.engine import Engine
from research_orchestrator.protocol import CITATION_RE, LIBRARY_CITATION_RE
from research_orchestrator.store import Store

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "golden_contract_vectors_v1.json"
FIXTURE_SHA256 = "c177b91e7037f7e6562671a7a400da91f6bcd61a262cc23d90831252e0721d2a"
VECTORS = json.loads(FIXTURE.read_bytes()) if FIXTURE.is_file() else {}
PROJECTS = Path(__file__).resolve().parents[2]
EVIDPORT_BIN = Path(os.environ.get("RO_EVIDPORT_BIN") or PROJECTS / "evidport/.venv/bin/evidport")
EVIDENCE_DB_BIN = PROJECTS / "evidport" / ".venv" / "bin" / "evidence-db"
VALIDATOR_BIN = Path(os.environ.get("RO_VALIDATOR_BIN") or PROJECTS / "bioai-evidence-validator/.venv/bin/bioevidence")


class GoldenContractVectors(unittest.TestCase):
    def test_fixture_sha256_matches_cross_repo_pin(self) -> None:
        self.assertTrue(FIXTURE.is_file(), f"missing {FIXTURE}")
        self.assertEqual(hashlib.sha256(FIXTURE.read_bytes()).hexdigest(), FIXTURE_SHA256)
        self.assertEqual(VECTORS["schema_version"], 1)
        self.assertEqual(VECTORS["contract_id"], "evidport-bioevidence-ro-golden-contract-v1")

    def test_citation_vectors_match_ro_and_library_contracts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ev = Evidence({"enabled": True, "store": tmp, "command": ["evidport"]})
            with patch("research_orchestrator.components._run") as mocked_run:
                for vec in VECTORS["citation_vectors"]:
                    citation = vec["citation"]
                    with self.subTest(id=vec["id"]):
                        ro_ok = CITATION_RE.match(citation) is not None
                        lib_ok = LIBRARY_CITATION_RE.match(citation) is not None
                        self.assertIs(ro_ok, vec["valid"])
                        self.assertIs(ro_ok, vec["ro_citation_re_valid"])
                        self.assertIs(lib_ok, vec["library_citation_valid"])
                        if not vec["ro_citation_re_valid"]:
                            verdict = ev.check(citation, VECTORS["fixture_document"]["blocks"][0]["sentence_1"])
                            self.assertEqual(verdict["status"], vec["expected_ro_status_when_invalid"])
                            mocked_run.assert_not_called()

    def test_quote_admission_vectors_ro_mapping_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for vec in VECTORS["quote_admission_vectors"]:
                with self.subTest(id=vec["id"]):
                    ev = Evidence({
                        "enabled": True,
                        "store": tmp,
                        "command": ["evidport"],
                        "accept_independent_reading": vec["accept_independent_reading"],
                    })
                    expected_ev = vec["expected_evidport"]
                    fake_reply = {
                        "citation": "evidence:cv_" + "a" * 64 + "#" + vec["block_id"],
                        "quote": vec["quote"],
                        "quote_matches": expected_ev["quote_matches"],
                        "admitted": expected_ev["admitted"],
                        "admission_route": expected_ev["admission_route"],
                        "reason": expected_ev["reason"],
                        "review_status": expected_ev["review_status"],
                        "scientifically_verified": expected_ev["scientifically_verified"],
                        "suggested_quotes": [
                            {"quote": q, "differences": ["diff"]}
                            for q in expected_ev.get("expected_suggested_quotes", ["suggested"] if expected_ev["suggested_quotes_nonempty"] else [])
                        ],
                    }
                    code = 0 if expected_ev["admitted"] else 2
                    with patch("research_orchestrator.components._run", return_value=(code, json.dumps(fake_reply), "")):
                        got = ev.check(fake_reply["citation"], vec["quote"], refresh=True)
                    expected_ro = vec["expected_ro"]
                    self.assertEqual(got["status"], expected_ro["status"])
                    self.assertEqual(got["admission_route"], expected_ro["admission_route"])
                    if "suggested_quotes_nonempty" in expected_ro:
                        self.assertIs(bool(got.get("suggested_quotes")), expected_ro["suggested_quotes_nonempty"])


@unittest.skipUnless(
    (EVIDPORT_BIN.is_file() or EVIDENCE_DB_BIN.is_file()) and VALIDATOR_BIN.is_file(),
    "requires local EvidPort and BioAI Evidence Validator CLIs",
)
class GoldenContractLiveIntegration(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {
            "PYTHONDONTWRITEBYTECODE": "1",
            "XDG_CACHE_HOME": str(self.root / "cache"),
            "MPLCONFIGDIR": str(self.root / "mpl"),
        })
        env.start()
        self.addCleanup(env.stop)
        self.ev_bin = EVIDPORT_BIN if EVIDPORT_BIN.is_file() else EVIDENCE_DB_BIN
        self.ev_python = self.ev_bin.with_name("python")

    def _run_ev_python(self, script: str, *args: str) -> dict:
        proc = subprocess.run(
            [str(self.ev_python), "-B", "-c", script, str(FIXTURE), *args],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=90,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        return json.loads(proc.stdout)

    def test_live_quote_admission_and_memory_pitfall_vectors(self) -> None:
        builder = """
import json, sys
from pathlib import Path
import pymupdf
from evidence_database.acquisition import AcquisitionQueue
from evidence_database.packets import create_packet
from evidence_database.store import Store

vectors = json.loads(Path(sys.argv[1]).read_bytes())
doc_spec = vectors["fixture_document"]
vec_id = sys.argv[2]
out_root = Path(sys.argv[3])
vec = next(v for v in vectors["quote_admission_vectors"] if v["id"] == vec_id)

pdf = out_root / "synthetic.pdf"
with pymupdf.open() as pdf_doc:
    page = pdf_doc.new_page()
    page.insert_textbox((30, 15, 550, 78), doc_spec["title"] + "\\nhttps://doi.org/" + doc_spec["doi"], fontsize=11)
    for block in doc_spec["blocks"]:
        page.insert_textbox(block["locator"]["bbox"], block["text"], fontsize=11)
    pdf_doc.save(pdf)

store = Store(out_root / "store")
queue = AcquisitionQueue(out_root / "queue", store)
meta = {k: doc_spec[k] for k in ("document_id", "title", "doi", "pmid", "role")}
meta["provenance"] = {"matched_records": [{"provider": "europe_pmc", "record": doc_spec["europe_pmc_record"]}]}
paper, = queue.register([meta], provenance={"purpose": "golden contract vector"})["papers"]
attached = queue.attach(paper["paper_id"], pdf)
assert attached["identity_status"] == "verified", attached
source = store.source(attached["source_id"])

blocks = []
for orig in doc_spec["blocks"]:
    b = {k: orig[k] for k in ("id", "kind", "text", "locator")}
    b.update(superscripts=[], symbol_font_spans=[])
    if vec["has_matching_ocr"]:
        b["independent_reading"] = {"text": b["text"], "engine": "synthetic", "engine_version": "1"}
    blocks.append(b)
conv = store.add_conversion(source["source_id"], parser="synthetic", parser_version="1", blocks=blocks)
citations = {c.split("#")[1]: c for c in conv["citations"]}
citation = citations[vec["block_id"]]
for idx, ev in enumerate(vec["review_events"]):
    pkt_id = None
    if ev["with_packet"]:
        pkt_id = create_packet(store, citation, out_root / f"pkt_{idx}")["packet_id"]
    store.review(
        citation,
        vec["quote"],
        decision=ev["decision"],
        reviewer=ev["reviewer"],
        reviewer_kind=ev["reviewer_kind"],
        note=ev["note"],
        viewed_original=ev["viewed_original"],
        packet_id=pkt_id,
    )
print(json.dumps({"store": str(store.root), "citations": citations, "citation": citation}))
"""
        for vec in VECTORS["quote_admission_vectors"]:
            with self.subTest(id=vec["id"]):
                case_dir = self.root / vec["id"]
                case_dir.mkdir(parents=True, exist_ok=True)
                built = self._run_ev_python(builder, vec["id"], str(case_dir))
                cfg = load_config(None, {
                    "state_dir": str(case_dir / "ro_state"),
                    "evidence": {
                        "enabled": True,
                        "command": [str(self.ev_bin)],
                        "store": built["store"],
                        "accept_independent_reading": vec["accept_independent_reading"],
                    },
                    "validator": {
                        "enabled": True,
                        "command": [str(VALIDATOR_BIN)],
                        "profile": "literature-claim",
                        "auto_from_claims": True,
                    },
                })
                ro_store = Store(case_dir / "ro_state" / "db.sqlite")
                try:
                    engine = Engine(cfg, ro_store, {})
                    checked = engine.check_artifact(
                        claims=[{"text": "Contract claim", "citation": built["citation"], "quote": vec["quote"]}],
                        out_dir=case_dir / "val_out",
                        refresh=True,
                    )
                finally:
                    ro_store.close()
                ev_check = next(c for c in checked["checks"] if c["kind"] == "evidport_check")
                val_check = next(c for c in checked["checks"] if c["kind"] == "validator")
                expected_ro = vec["expected_ro"]
                expected_val = vec["expected_validator"]
                self.assertEqual(ev_check["status"], expected_ro["status"])
                self.assertEqual(ev_check["admission_route"], expected_ro["admission_route"])
                if "suggested_quotes_nonempty" in expected_ro:
                    self.assertIs(bool(ev_check.get("suggested_quotes")), expected_ro["suggested_quotes_nonempty"])
                self.assertEqual(val_check["status"], expected_val["overall_status"])
                self.assertEqual([f["code"] for f in val_check["findings"]], expected_val["rule_ids"])

        # Also verify MemoryLedger import vectors & public_note_invariants through Evidence
        mem_spec = VECTORS["memory_ledger_and_pitfall_vectors"]
        invariants = mem_spec["public_note_invariants"]
        doc_spec = VECTORS["fixture_document"]
        blocks_by_id = {b["id"]: b for b in doc_spec["blocks"]}
        base_case = self.root / "route_human_review"
        base_store = base_case / "store"
        conv_files = sorted((base_store / "records" / "conversions").glob("cv_*.json"))
        conv_id = conv_files[0].stem
        citations = {b["id"]: f"evidence:{conv_id}#{b['id']}" for b in doc_spec["blocks"]}

        for idx, vec in enumerate(mem_spec["import_vectors"]):
            with self.subTest(memory_vector=vec["id"]):
                mem_dir = self.root / f"mem_{idx}"
                ev = Evidence({
                    "enabled": True,
                    "command": [str(self.ev_bin)],
                    "store": str(base_store),
                    "memory_db": str(mem_dir),
                })
                anchor_cit = citations[vec["anchor_block"]]
                before = ev.check(anchor_cit, vec["anchor_quote"], refresh=True)
                anchors = [{"source": doc_spec["document_id"], "block_id": vec["anchor_block"], "quote": vec["anchor_quote"]}]
                for sib in vec["sibling_blocks"]:
                    anchors.append({"source": doc_spec["document_id"], "block_id": sib, "quote": blocks_by_id[sib]["text"]})
                report_file = self.root / f"val_sem_{idx}.json"
                report_file.write_text(json.dumps({
                    "findings": [{"rule_id": vec["validator_rule"]}],
                    "semantic_review": {
                        "checks": {
                            vec["facet_name"]: {
                                "verdict": vec["verdict"],
                                "reason": vec["reason"],
                                "claim_fact": vec["claim_fact"],
                                "source_fact": vec["source_fact"],
                                "evidence": anchors,
                            }
                        },
                        "reviewed_quotes": [{**a, "citation": citations[a["block_id"]]} for a in anchors],
                    },
                }), encoding="utf-8")
                imported = ev.import_validator_memory(report_file)
                self.assertEqual(imported.get("added_count"), 1, imported)
                after = ev.check(anchor_cit, vec["anchor_quote"], refresh=True)
                self.assertEqual(after["status"], before["status"])
                notes = after.get("advisory_notes") or []
                self.assertEqual(len(notes), 1)
                note = notes[0]
                self.assertEqual(note["code"], vec["expected_memory_code"])
                self.assertIs(note["citable"], invariants["citable"])
                self.assertEqual(note["authority"], invariants["authority"])
                self.assertIs(note["scientifically_verified"], invariants["scientifically_verified"])
                self.assertIs("actor" not in note, invariants["omits_local_actor"])


if __name__ == "__main__":
    unittest.main()
