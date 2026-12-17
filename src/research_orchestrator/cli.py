"""Command line: ro capabilities | route | run | status | list | resume | cancel | check-evidence | panel | gate | record."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from .adapters import build_adapters
from .components import Memory
from .config import ConfigError, default_config_path, load_config
from .engine import Engine, EngineError
from .report import summarize, tree
from .routing import Router, RoutingError
from .store import Store


def _config(args: argparse.Namespace) -> dict[str, Any]:
    limits = {key: value for key, value in (("max_calls", getattr(args, "max_calls", None)),
                                           ("max_depth", getattr(args, "max_depth", None)),
                                           ("deadline_s", getattr(args, "deadline", None))) if value is not None}
    overrides: dict[str, Any] = {"limits": limits} if limits else {}
    if getattr(args, "evidence_store", None):
        overrides.setdefault("evidence", {})["enabled"] = True
        overrides["evidence"]["store"] = str(args.evidence_store)
    if getattr(args, "accept_independent_reading", False):
        overrides.setdefault("evidence", {})["accept_independent_reading"] = True
    if getattr(args, "evidence_memory_db", None):
        overrides.setdefault("evidence", {})["memory_db"] = str(args.evidence_memory_db)
    if getattr(args, "auto_validator_record", False):
        overrides.setdefault("validator", {})["auto_from_claims"] = True
    if getattr(args, "reference_standards", None):
        overrides.setdefault("validator", {})["reference_standard"] = [str(p) for p in args.reference_standards]
    if getattr(args, "memory_state", None):
        overrides.setdefault("memory", {})["enabled"] = True
        overrides["memory"]["state_dir"] = str(args.memory_state)
    return load_config(args.config or default_config_path(), overrides or None)


def _store(config: dict[str, Any]) -> Store:
    return Store(Path(config["state_dir"]) / "orchestrator.sqlite")


def _print_summary(summary: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(summary, ensure_ascii=False, indent=1))
        return
    print(tree(summary))
    print(f"report: {Path(summary['run_dir']) / 'REPORT.md'}")


def cmd_capabilities(args: argparse.Namespace) -> int:
    config = _config(args)
    rows = []
    for name, adapter in build_adapters(config).items():
        reason = adapter.availability()
        rows.append({"channel": name, "adapter": config["channels"][name]["adapter"],
                     "usable": not reason, "reason": reason, "version": adapter.version() if not reason else "",
                     "effort_levels": sorted(config["channels"][name].get("effort_map", {}))})
    components = {name: {"enabled": bool(config[name]["enabled"]), "command": config[name]["command"]}
                  for name in ("memory", "evidence", "validator")}
    components["evidence"]["store"] = config["evidence"]["store"]
    components["validator"]["reference_standard"] = config["validator"]["reference_standard"]
    print(json.dumps({"channels": rows, "components": components, "limits": config["limits"],
                      "default_tier": config["default_tier"], "tiers": config["tiers"],
                      "effort": config["effort"], "state_dir": config["state_dir"]}, indent=1))
    return 0


def cmd_route(args: argparse.Namespace) -> int:
    config = _config(args)
    tier = getattr(args, "tier", None)
    tiers = config.get("tiers") or {}
    if tier is not None and tier not in tiers:
        raise RoutingError(f"unknown tier {tier!r}; configured tiers: {sorted(tiers)}")
    router = Router(config, {name: a.availability() for name, a in build_adapters(config).items()})
    work = router.route_task(args.task_type)
    panel_routes, _ = router.review_panel(work["channel"], tier=tier)
    print(json.dumps({"work": work, "review": router.route_review(work["channel"], tier=tier),
                      "review_panel": panel_routes}, indent=1))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    config = _config(args)
    if args.task:
        spec = json.loads(Path(args.task).read_text(encoding="utf-8-sig"))
    elif args.goal:
        spec = {"goal": args.goal}
    else:
        raise EngineError("give --task FILE or --goal TEXT")
    for key in ("task_type", "workdir", "review", "delegate", "difficulty", "model_class", "tier"):
        if getattr(args, key):
            spec[key] = getattr(args, key)
    store = _store(config)
    try:
        engine = Engine(config, store, build_adapters(config))
        run_id = engine.create_run(spec)
        print(f"run {run_id} started", file=sys.stderr)
        summary = engine.run(run_id, plan_only=args.plan_only)
    finally:
        store.close()
    _print_summary(summary, args.json)
    if summary["status"] == "planned":
        print(f"the split is laid out and nothing below the lead has run; continue with: ro resume {run_id}",
              file=sys.stderr)
    return 0 if summary["status"] in ("completed", "planned") else 1


def _stored_engine(args: argparse.Namespace, run_id: str) -> tuple[Engine, Store]:
    """Resume and cancel use the limits and routing the run was created with."""
    store = _store(_config(args))
    run = store.run(run_id)
    if run is None:
        store.close()
        raise EngineError(f"unknown run {run_id}")
    return Engine(run["config"], store, build_adapters(run["config"])), store


def cmd_status(args: argparse.Namespace) -> int:
    store = _store(_config(args))
    try:
        if store.run(args.run_id) is None:
            raise EngineError(f"unknown run {args.run_id}")
        _print_summary(summarize(store, args.run_id), args.json)
        return 0
    finally:
        store.close()


def cmd_list(args: argparse.Namespace) -> int:
    store = _store(_config(args))
    try:
        for run in store.runs():
            print(f"{run['run_id']}  {run['status']:<18} {run['created_at']}")
        return 0
    finally:
        store.close()


def cmd_resume(args: argparse.Namespace) -> int:
    engine, store = _stored_engine(args, args.run_id)
    try:
        summary = engine.resume(args.run_id, retry_blocked=args.retry_blocked, retry_failed=args.retry_failed,
                                approve_plan=args.approve_plan, accept_rejected=args.accept_rejected)
    finally:
        store.close()
    _print_summary(summary, args.json)
    return 0 if summary["status"] == "completed" else 1


def cmd_cancel(args: argparse.Namespace) -> int:
    engine, store = _stored_engine(args, args.run_id)
    try:
        engine.cancel(args.run_id)
    finally:
        store.close()
    print(f"cancel requested for {args.run_id}; a running engine stops its calls within about a second")
    return 0


def _read_claims_file(path: str | Path) -> list[dict[str, Any]]:
    body = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if isinstance(body, list):
        return body
    if isinstance(body, dict) and isinstance(body.get("claims"), list):
        return body["claims"]
    raise EngineError(f"{path} must hold a JSON array of claims or an object with a 'claims' list")


def _git_diff(workdir: str, rev: str) -> str:
    argv = ["git", "-C", workdir, "diff", *([] if rev == "WORKTREE" else [rev])]
    done = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode != 0 and rev == "HEAD":
        done = subprocess.run(["git", "-C", workdir, "diff"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
    if done.returncode != 0:
        raise EngineError(f"git diff failed in {workdir}: {(done.stderr or done.stdout).strip()[:300]}")
    return done.stdout


def _load_gate_inputs(args: argparse.Namespace) -> tuple[str, list[str], list[str], str, dict[str, Any]]:
    spec: dict[str, Any] = {}
    if getattr(args, "task", None):
        spec = json.loads(Path(args.task).read_text(encoding="utf-8-sig"))
    goal = getattr(args, "goal", None) or spec.get("goal") or ""
    acceptance = list(getattr(args, "acceptance", None) or spec.get("acceptance") or [])
    inputs = list(getattr(args, "inputs", None) or spec.get("inputs") or [])
    workdir = str(getattr(args, "workdir", None) or spec.get("workdir") or os.getcwd())
    result: dict[str, Any] = {"summary": getattr(args, "summary", None) or "", "result": "",
                              "claims": [], "unresolved": []}
    if getattr(args, "artifact", None):
        raw = Path(args.artifact).read_text(encoding="utf-8-sig")
        parsed = None
        if str(args.artifact).lower().endswith(".json"):
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = None
        if isinstance(parsed, dict) and ("result" in parsed or "claims" in parsed):
            if isinstance(parsed.get("result"), dict):
                parsed = parsed["result"]
            result["summary"] = result["summary"] or str(parsed.get("summary") or Path(args.artifact).name)
            result["result"] = str(parsed.get("result") or "")
            if isinstance(parsed.get("claims"), list):
                result["claims"] = parsed["claims"]
            if isinstance(parsed.get("unresolved"), list):
                result["unresolved"] = parsed["unresolved"]
        elif isinstance(parsed, list):
            result["claims"] = parsed
            result["summary"] = result["summary"] or Path(args.artifact).name
        else:
            result["summary"] = result["summary"] or f"Artifact {Path(args.artifact).name}"
            result["result"] = raw
    if getattr(args, "diff", None) is not None:
        diff_text = _git_diff(workdir, args.diff)
        result["summary"] = result["summary"] or f"Git diff ({args.diff})"
        result["result"] = (result["result"] + "\n\n" if result["result"] else "") + diff_text
    if getattr(args, "claims", None):
        result["claims"] = _read_claims_file(args.claims)
    return goal, acceptance, inputs, workdir, result


def cmd_check_evidence(args: argparse.Namespace) -> int:
    config = _config(args)
    _, _, _, workdir, result = _load_gate_inputs(args)
    store = _store(config)
    try:
        engine = Engine(config, store, build_adapters(config))
        checked = engine.check_artifact(claims=result["claims"], records=args.records or [],
                                        require_evidence=args.require_evidence, out_dir=args.out_dir,
                                        auto_validator_record=args.auto_validator_record, summary=result["summary"],
                                        workdir=workdir)
    finally:
        store.close()
    payload = {"evidence_status": checked["evidence_status"], "checks": checked["checks"],
               "findings": checked["findings"]}
    print(json.dumps(payload, ensure_ascii=False, indent=1))
    return 0 if checked["evidence_status"] in ("none", "admitted") else 1


def cmd_panel(args: argparse.Namespace) -> int:
    config = _config(args)
    goal, acceptance, inputs, workdir, result = _load_gate_inputs(args)
    if not goal.strip():
        raise EngineError("panel requires --goal TEXT or --task FILE")
    if not (result["result"].strip() or result["claims"]):
        raise EngineError("panel requires --artifact FILE, --diff [REV], or --claims FILE")
    store = _store(config)
    try:
        engine = Engine(config, store, build_adapters(config))
        payload = engine.run_panel(goal=goal, result=result, acceptance=acceptance, inputs=inputs,
                                   executor=args.executor, workdir=workdir, out_dir=args.out_dir,
                                   panel_mode=args.panel, tier=args.tier,
                                   rework_rounds=args.rework_rounds)
    finally:
        store.close()
    print(json.dumps(payload, ensure_ascii=False, indent=1))
    return 0 if payload["verdict"] in ("accept", "accept_with_dissent") else 1


def cmd_gate(args: argparse.Namespace) -> int:
    config = _config(args)
    goal, acceptance, inputs, workdir, result = _load_gate_inputs(args)
    if not goal.strip():
        raise EngineError("gate requires --goal TEXT or --task FILE")
    if not (result["result"].strip() or result["claims"] or args.records):
        raise EngineError("gate requires --artifact FILE, --diff [REV], --claims FILE, or --record FILE")
    store = _store(config)
    try:
        engine = Engine(config, store, build_adapters(config))
        payload = engine.run_gate(goal=goal, result=result, acceptance=acceptance, inputs=inputs,
                                  records=args.records or [], require_evidence=args.require_evidence,
                                  auto_validator_record=args.auto_validator_record,
                                  executor=args.executor, workdir=workdir, out_dir=args.out_dir,
                                  panel_mode=args.panel, tier=args.tier,
                                  panel_on_rejected=args.panel_on_rejected,
                                  rework_rounds=args.rework_rounds)
    finally:
        store.close()
    print(json.dumps(payload, ensure_ascii=False, indent=1))
    return 0 if payload["overall"] in ("accepted", "accepted_with_dissent") else 1


def cmd_record(args: argparse.Namespace) -> int:
    config = _config(args)
    if args.run_id:
        store = _store(config)
        try:
            run = store.run(args.run_id)
            if run is None:
                raise EngineError(f"unknown run {args.run_id}")
            merged_cfg = {**run["config"], "memory": config["memory"], "evidence": config["evidence"]}
            engine = Engine(merged_cfg, store, build_adapters(merged_cfg))
            payload = engine.record_run(args.run_id, project=args.project, round_id=args.round_id,
                                        card_path=args.out, require_enabled=False)
        finally:
            store.close()
    elif args.file:
        card_path = Path(args.file)
        data = json.loads(card_path.read_text(encoding="utf-8-sig"))
        project = args.project or (data.get("project") if isinstance(data, dict) else None)
        if not project:
            raise EngineError("record requires --project ID (or a 'project' field inside --file)")
        payload = Memory(config["memory"]).ingest_round(project, card_path, require_enabled=False)
    else:
        raise EngineError("record requires --file CARD_JSON or --run-id RUN_ID")
    print(json.dumps(payload, ensure_ascii=False, indent=1))
    return 0 if payload.get("ok") else 1


def _add_evidence_args(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("--artifact", help="Deliverable file (WORK_SCHEMA JSON, claims JSON, Markdown, or text)")
    sub.add_argument("--claims", help="JSON file of claims ([{\"text\", \"citation\", \"quote\"}, ...])")
    sub.add_argument("--record", action="append", dest="records", default=[],
                     help="BioAI Evidence Validator record JSON (repeatable)")
    sub.add_argument("--require-evidence", action="store_true", dest="require_evidence",
                     help="Reject when no claim carries an EvidPort citation")
    sub.add_argument("--evidence-store", dest="evidence_store",
                     help="Override EvidPort store directory for this invocation")
    sub.add_argument("--evidence-memory-db", dest="evidence_memory_db",
                     help="Read advisory notes from this EvidPort memory ledger")
    sub.add_argument("--auto-validator-record", action="store_true", default=None, dest="auto_validator_record",
                     help="Generate and validate a literature record from cited claims")
    sub.add_argument("--reference-standard", action="append", dest="reference_standards",
                     help="Frozen reference standard directory/file for Validator back-loop checks (repeatable)")
    sub.add_argument("--accept-independent-reading", action="store_true", dest="accept_independent_reading",
                     help="Also admit quotations settled by independent OCR reading")
    sub.add_argument("--out-dir", dest="out_dir", help="Directory where check/gate artifacts are written")
    sub.add_argument("--json", action="store_true", help="Print structured JSON (default)")


def _add_panel_args(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("--goal", help="Goal the artifact or diff is judged against")
    sub.add_argument("--task", help="Task spec JSON supplying goal, acceptance, inputs, and workdir")
    sub.add_argument("--acceptance", action="append", default=[], help="Acceptance criterion (repeatable)")
    sub.add_argument("--input", action="append", dest="inputs", default=[], help="Input path note (repeatable)")
    sub.add_argument("--diff", nargs="?", const="HEAD", default=None,
                     help="Include `git diff [REV]` from --workdir in the material under review")
    sub.add_argument("--summary", help="Short summary of the deliverable under review")
    sub.add_argument("--executor", default="external",
                     help="Channel that produced the work (e.g. gemini, claude, codex, external)")
    sub.add_argument("--panel", choices=["all", "single"], help="Override panel mode ('all' or 'single')")
    sub.add_argument("--tier", help="Tier whose review policy to apply (e.g. standard or deep)")
    sub.add_argument("--rework-rounds", type=int, default=0, dest="rework_rounds",
                     help="Completed rework rounds (enables dissent_quorum_after_rework)")
    sub.add_argument("--workdir", help="Working directory reviewers inspect (default: cwd)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ro", description="Bounded multi-model task orchestration")
    parser.add_argument("--config", help="TOML file (default: RO_CONFIG, else configs/local.toml)")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("capabilities", help="Which channels and components can be used right now"
                        ).set_defaults(func=cmd_capabilities)
    route = commands.add_parser("route", help="Show how a task type would be routed, without running it")
    route.add_argument("task_type")
    route.add_argument("--tier", help="Tier whose review policy to preview (default: default_tier)")
    route.set_defaults(func=cmd_route)

    run = commands.add_parser("run", help="Run one root task to the end")
    run.add_argument("--task", help="JSON task spec")
    run.add_argument("--goal", help="Goal text, for a task with default settings")
    run.add_argument("--task-type", dest="task_type")
    run.add_argument("--workdir")
    run.add_argument("--review", choices=["auto", "always", "never"])
    run.add_argument("--delegate", choices=["auto", "never", "require"],
                     help="auto: the lead decides; require: a long task that must be split; never: one worker")
    run.add_argument("--difficulty", choices=["speed", "basic", "hard"],
                     help="sets the effort: speed starts at the lowest allowed level, basic (default) "
                          "at the task type's usual level, hard one step "
                          "above the task type's usual level")
    run.add_argument("--model-class", dest="model_class", choices=["main", "light"],
                     help="sets the model: light uses each channel's second-tier model, for plain "
                          "work whose result can be checked directly")
    run.add_argument("--tier", help="How much scrutiny the run gets, e.g. standard (default) or deep: "
                                    "in deep the lead works at its highest effort and its split is "
                                    "cross-validated before any subtask runs. See `ro capabilities`.")
    run.add_argument("--plan-only", action="store_true", dest="plan_only",
                     help="Stop after the lead has split the task; inspect it, then `ro resume`")
    run.add_argument("--max-calls", type=int, dest="max_calls")
    run.add_argument("--max-depth", type=int, dest="max_depth")
    run.add_argument("--deadline", type=int, help="Wall-clock limit for the run, in seconds")
    run.add_argument("--json", action="store_true")
    run.set_defaults(func=cmd_run)

    for name, func, text in (("status", cmd_status, "Show a run's task tree"),
                             ("resume", cmd_resume, "Continue a run that stopped"),
                             ("cancel", cmd_cancel, "Ask a run to stop")):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("run_id")
        if name != "cancel":
            sub.add_argument("--json", action="store_true")
        if name == "resume":
            sub.add_argument("--retry-blocked", action="store_true",
                             help="Also retry tasks held for a manual check; use after you have checked them")
            sub.add_argument("--approve-plan", action="store_true", dest="approve_plan",
                             help="Run a split that its reviewers did not pass, as proposed; use after you "
                                  "have read the plan and their findings")
            sub.add_argument("--retry-failed", action="store_true",
                             help="Also retry failed tasks, keeping finished subtasks; use after you have "
                                  "looked at why they failed")
            sub.add_argument("--accept-rejected", action="store_true", dest="accept_rejected",
                             help="Accept reviewer-rejected tasks as accepted_with_dissent (never overrides "
                                  "a rejected EvidPort check)")
        sub.set_defaults(func=func)
    commands.add_parser("list", help="List runs").set_defaults(func=cmd_list)

    check_ev = commands.add_parser("check-evidence",
                                   help="Run Stage-4 deterministic checks (EvidPort + Validator) once")
    _add_evidence_args(check_ev)
    check_ev.set_defaults(func=cmd_check_evidence)

    panel = commands.add_parser("panel",
                                help="Run Stage-5 blind cross-model review once without an auto-rework loop")
    panel.add_argument("--artifact", help="Deliverable file (WORK_SCHEMA JSON, Markdown, code, or text)")
    panel.add_argument("--claims", help="Optional JSON file of claims")
    panel.add_argument("--out-dir", dest="out_dir", help="Directory for raw review artifacts")
    panel.add_argument("--json", action="store_true", help="Print structured JSON (default)")
    _add_panel_args(panel)
    panel.set_defaults(func=cmd_panel)

    gate = commands.add_parser("gate",
                               help="Run Stage-4 evidence checks + Stage-5 blind review panel in one shot")
    _add_evidence_args(gate)
    _add_panel_args(gate)
    gate.add_argument("--panel-on-rejected", action="store_true", dest="panel_on_rejected",
                      help="Still run the LLM review panel even when Stage-4 evidence check rejected")
    gate.set_defaults(func=cmd_gate)

    rec = commands.add_parser("record",
                              help="Validate (`lint-round`) and ingest (`ingest-round`) a Stage-6 round card")
    rec.add_argument("--project", help="Project id in the configured memory engine")
    rec.add_argument("--file", help="Existing ROUND_RECORD v1 JSON card to lint and ingest")
    rec.add_argument("--run-id", dest="run_id", help="Generate and ingest a ROUND_RECORD card from a completed run")
    rec.add_argument("--round-id", dest="round_id", help="Explicit round_id when recording --run-id")
    rec.add_argument("--out", help="Explicit output path for the generated card when recording --run-id")
    rec.add_argument("--memory-state", dest="memory_state",
                     help="Override the memory engine state directory")
    rec.add_argument("--json", action="store_true", help="Print structured JSON (default)")
    rec.set_defaults(func=cmd_record)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (EngineError, ConfigError, RoutingError, ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
