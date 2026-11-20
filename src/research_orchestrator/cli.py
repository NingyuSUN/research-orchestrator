"""Command line: ro capabilities | route | run | status | list | resume | cancel."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .adapters import build_adapters
from .config import ConfigError, default_config_path, load_config
from .engine import Engine, EngineError
from .report import summarize, tree
from .routing import Router, RoutingError
from .store import Store


def _config(args: argparse.Namespace) -> dict[str, Any]:
    limits = {key: value for key, value in (("max_calls", getattr(args, "max_calls", None)),
                                           ("max_depth", getattr(args, "max_depth", None)),
                                           ("deadline_s", getattr(args, "deadline", None))) if value is not None}
    return load_config(args.config or default_config_path(), {"limits": limits} if limits else None)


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
    print(json.dumps({"channels": rows, "components": components, "limits": config["limits"],
                      "default_tier": config["default_tier"], "tiers": config["tiers"],
                      "effort": config["effort"], "state_dir": config["state_dir"]}, indent=1))
    return 0


def cmd_route(args: argparse.Namespace) -> int:
    config = _config(args)
    router = Router(config, {name: a.availability() for name, a in build_adapters(config).items()})
    work = router.route_task(args.task_type)
    print(json.dumps({"work": work, "review": router.route_review(work["channel"])}, indent=1))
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
    engine = Engine(config, store, build_adapters(config))
    run_id = engine.create_run(spec)
    print(f"run {run_id} started", file=sys.stderr)
    summary = engine.run(run_id, plan_only=args.plan_only)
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
        raise EngineError(f"unknown run {run_id}")
    return Engine(run["config"], store, build_adapters(run["config"])), store


def cmd_status(args: argparse.Namespace) -> int:
    store = _store(_config(args))
    if store.run(args.run_id) is None:
        raise EngineError(f"unknown run {args.run_id}")
    _print_summary(summarize(store, args.run_id), args.json)
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    for run in _store(_config(args)).runs():
        print(f"{run['run_id']}  {run['status']:<18} {run['created_at']}")
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    engine, _ = _stored_engine(args, args.run_id)
    summary = engine.resume(args.run_id, retry_blocked=args.retry_blocked, retry_failed=args.retry_failed,
                            approve_plan=args.approve_plan)
    _print_summary(summary, args.json)
    return 0 if summary["status"] == "completed" else 1


def cmd_cancel(args: argparse.Namespace) -> int:
    engine, _ = _stored_engine(args, args.run_id)
    engine.cancel(args.run_id)
    print(f"cancel requested for {args.run_id}; a running engine stops its calls within about a second")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ro", description="Bounded multi-model task orchestration")
    parser.add_argument("--config", help="TOML file (default: RO_CONFIG, else configs/local.toml)")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("capabilities", help="Which channels and components can be used right now"
                        ).set_defaults(func=cmd_capabilities)
    route = commands.add_parser("route", help="Show how a task type would be routed, without running it")
    route.add_argument("task_type")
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
        sub.set_defaults(func=func)
    commands.add_parser("list", help="List runs").set_defaults(func=cmd_list)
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
