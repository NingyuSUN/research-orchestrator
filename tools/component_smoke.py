"""Read-only smoke check of the three component adapters against the real components.

Run from the checkout:  ro-style launcher is not needed, e.g.
  PYTHONPATH=src python tools/component_smoke.py
Nothing is written to the memory network, the evidence store or the Validator checkout.
"""
from __future__ import annotations

import tempfile

from research_orchestrator.components import Evidence, Memory, Validator
from research_orchestrator.config import default_config_path, load_config, repo_root


def main() -> None:
    config = load_config(default_config_path())
    print("example config parses:", bool(load_config(repo_root() / "configs" / "example.toml")))

    evidence = Evidence(config["evidence"])
    pack = evidence.search(["sample size"])
    print(f"evidence search: {len(pack['passages'])} passages, errors {pack['errors']}")
    passage = next((p for p in pack["passages"] if len(p["text"]) > 60), None)
    if passage:
        print(f"  passage {passage['citation'][:28]}... {passage['document_id']} page {passage['page']} "
              f"review {passage['review_status']}")
        real = passage["text"].split(". ")[0][:120]
        cases = (("real quote", passage["citation"], real),
                 ("fabricated quote", passage["citation"], "We enrolled 12,345 patients across 99 sites."),
                 ("malformed citation", "PMID123 page 4", real),
                 ("unknown citation", "evidence:cv_" + "0" * 64 + "#b000001", real))
        for label, citation, quote in cases:
            verdict = evidence.check(citation, quote)
            print(f"  check {label:20s} -> {verdict['status']:18s} {str(verdict.get('reason'))[:90]}")
        lenient = Evidence({**config["evidence"], "accept_independent_reading": True})
        verdict = lenient.check(passage["citation"], real)
        print(f"  check real quote, independent reading accepted -> {verdict['status']} "
              f"route={verdict.get('admission_route')} {str(verdict.get('reason'))[:80]}")

    memory = Memory(config["memory"])
    projects = config["memory"].get("projects") or []
    if projects:
        query = memory.context({"memory": {"project": projects[0], "queries": ["panel"]}})["queries"][0]
        first = query["results"][0] if query["results"] else {}
        print(f"memory query ({projects[0]}): {len(query['results'])} results, error {query.get('error')}, "
              f"first {first.get('type')} / {first.get('source_status')}")
    print("memory, unregistered project:",
          memory.context({"memory": {"project": "not-registered", "queries": ["x"]}})["errors"])

    example = input_record()
    if example:
        with tempfile.TemporaryDirectory() as folder:
            for label, settings in (("with evidence library", config["evidence"]), ("no library", {"enabled": False})):
                verdict = Validator(config["validator"], settings).validate(example, folder)
                print(f"validator, synthetic example, {label}: {verdict['status']} (exit {verdict['exit_code']}) "
                      f"findings {verdict['findings'][:2]} {verdict['stderr'][:160]}")


def input_record() -> str | None:
    """The Validator's own synthetic example record, found next to its executable."""
    from pathlib import Path
    config = load_config(default_config_path())
    exe = Path(config["validator"]["command"][0])
    record = exe.parents[2] / "examples" / "literature_claim" / "curated_association.json"
    return str(record) if record.is_file() else None


if __name__ == "__main__":
    main()
