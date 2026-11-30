"""Read-only views of a run: a summary dict, a text tree and a Markdown report."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from .store import Store


def summarize(store: Store, run_id: str) -> dict[str, Any]:
    run = store.run(run_id)
    tasks = store.tasks(run_id)
    attempts = store.attempts(run_id=run_id)
    root = store.task(run["root_task_id"])
    costs = [a["cost_usd"] for a in attempts]
    known = [c for c in costs if c is not None]
    return {
        "run_id": run_id, "status": run["status"], "acceptance": root["acceptance"],
        "tier": root["spec"].get("tier", ""),
        "note": root["status_reason"], "run_dir": run["run_dir"],
        "calls_used": len(attempts), "max_calls": root["budget_calls"],
        "physical_calls_used": sum((a["actual"] or {}).get("physical_calls", 1) for a in attempts),
        "warm_fallbacks": sum(bool((a["actual"] or {}).get("warm_fallback")) for a in attempts),
        "call_outcomes": store.call_outcomes(run_id=run_id), "review_findings": store.review_findings(run_id=run_id),
        # Cost is only what the channels reported; missing values are counted, never treated as zero.
        "cost_usd_reported": round(sum(known), 4) if known else None,
        "calls_without_cost": len(costs) - len(known),
        "result": root["result"],
        # every review of the root task, all rounds, so a result can be read next to what was said about it
        "reviews": [{"kind": c["kind"], "verdict": c["status"], "round": c["detail"].get("round"),
                     "channel": c["detail"].get("channel"), "independent": c["detail"].get("independent"),
                     "summary": c["detail"].get("summary") or c["detail"].get("reason") or "",
                     "findings": c["detail"].get("findings") or []}
                    for c in store.checks(root["task_id"]) if c["kind"] in ("review", "plan_review")],
        "tasks": [{
            "task_id": t["task_id"], "parent_id": t["parent_id"], "depth": t["depth"], "task_type": t["task_type"],
            "label": t["spec"].get("label", ""), "difficulty": t["spec"].get("difficulty", "basic"),
            "model_class": t["spec"].get("model_class", "main"),
            "depends_on": [d.rsplit(".", 1)[-1] for d in t["spec"].get("depends_on", [])],
            "goal": t["goal"], "status": t["status"], "acceptance": t["acceptance"], "note": t["status_reason"],
            "calls_used": t["calls_used"], "budget_calls": t["budget_calls"],
            "checks": [{"kind": c["kind"], "status": c["status"]} for c in store.checks(t["task_id"])],
        } for t in tasks],
        "attempts": [{
            "attempt_id": a["attempt_id"], "role": a["role"], "channel": a["channel"],
            "model_requested": a["model_requested"], "effort_requested": a["effort_requested"],
            "actual": a["actual"], "status": a["status"], "seconds": a["duration_s"],
            "cost_usd": a["cost_usd"], "usage": a["usage"], "error": a["error"],
            "reason": (a["route"] or {}).get("reason"), "independent": (a["route"] or {}).get("independent"),
        } for a in attempts],
    }


def tree(summary: dict[str, Any]) -> str:
    lines = [f"run {summary['run_id']}" + (f" [{summary['tier']} tier]" if summary.get("tier") else "")
             + f": {summary['status']}, acceptance {summary['acceptance']}, "
             f"{summary['calls_used']}/{summary['max_calls']} calls"]
    attempts: dict[str, list[dict[str, Any]]] = {}
    for attempt in summary["attempts"]:
        attempts.setdefault(attempt["attempt_id"].rsplit(".", 1)[0], []).append(attempt)
    for task in summary["tasks"]:
        pad = "  " * (task["depth"] + 1)
        goal = task["goal"] if len(task["goal"]) <= 70 else task["goal"][:67] + "..."
        name = task["task_id"].rsplit(".", 1)[-1] + (f" ({task['label']})" if task.get("label") else "")
        kind = task["task_type"] + (f"/{task['difficulty']}" if task.get("difficulty") in ("hard", "speed") else "") \
            + ("/light" if task.get("model_class") == "light" else "")
        after = f" after {', '.join(task['depends_on'])}" if task.get("depends_on") else ""
        lines.append(f"{pad}{name} [{kind}]{after} {task['status']}"
                     f" / {task['acceptance']}  ({task['calls_used']} of {task['budget_calls']} calls)  {goal}")
        if task["note"]:
            lines.append(f"{pad}    note: {task['note']}")
        for attempt in attempts.get(task["task_id"], []):
            seconds = f"{attempt['seconds']:.0f}s" if attempt["seconds"] is not None else "-"
            lines.append(f"{pad}    {attempt['role']}: {attempt['channel']} / {attempt['model_requested']} / "
                         f"{attempt['effort_requested']} -> {attempt['status']} ({seconds})"
                         + ("" if attempt["independent"] is not False else "  [same channel as the work]")
                         + (f"  [answered by {attempt['actual'].get('model')}, not the model asked for]"
                            if (attempt["actual"] or {}).get("model_mismatch") else ""))
        if task["checks"]:
            counts: dict[str, int] = {}
            for check in task["checks"]:
                key = f"{check['kind']}={check['status']}"
                counts[key] = counts.get(key, 0) + 1
            lines.append(f"{pad}    checks: " + ", ".join(f"{k} x{v}" for k, v in counts.items()))
    return "\n".join(lines)


def write_report(store: Store, run_id: str, summary: dict[str, Any]) -> Path:
    run_dir = Path(summary["run_dir"])
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    result = summary["result"] or {}
    cost = "not reported by any channel" if summary["cost_usd_reported"] is None else (
        f"{summary['cost_usd_reported']} USD reported; {summary['calls_without_cost']} call(s) reported none")
    if summary["acceptance"] == "accepted":
        root_heading = "## Root result"
    elif summary["acceptance"] == "accepted_with_dissent":
        root_heading = f"## Root result (ACCEPTED WITH DISSENT: {summary['note'] or 'quorum met'})"
    else:
        root_heading = f"## Root result (NOT ACCEPTED: {summary['acceptance']})"
    parts = [f"# Run {run_id}", "",
             f"- Execution status: **{summary['status']}**",
             f"- Acceptance of the root result: **{summary['acceptance']}**"
             + (f" ({summary['note']})" if summary["note"] else ""),
             f"- Model calls: {summary['calls_used']} of {summary['max_calls']} allowed",
             *([f"- Physical calls: {summary['physical_calls_used']} ({summary['warm_fallbacks']} warm fallbacks)"]
               if summary["physical_calls_used"] != summary["calls_used"] else []),
             f"- Cost: {cost}", "",
             "Execution finishing and a result being accepted are recorded separately. "
             "`accepted` means the review gate passed and every cited quotation was admitted "
             "by EvidPort (`accepted_with_dissent` means the post-rework quorum accepted while a "
             "dissenting reviewer's findings were recorded); neither is scientific validation.", "",
             "## Task tree", "", "```text", tree(summary), "```", "",
             root_heading, "",
             result.get("result") or "(no result)", ""]
    if result.get("claims"):
        parts += ["## Claims", ""] + [f"- {c['text']}  \n  `{c['citation']}`  \n  > {c['quote']}"
                                      for c in result["claims"]] + [""]
    if result.get("unresolved"):
        parts += ["## Unresolved", ""] + [f"- {item}" for item in result["unresolved"]] + [""]
    if summary.get("reviews"):
        parts += ["## Reviews", "", "Each reviewer judged on its own, without seeing the others. With more "
                  "than one round, the result above is the last version; earlier rounds judged earlier "
                  "versions.", ""]
        for item in summary["reviews"]:
            what = "plan" if item["kind"] == "plan_review" else "result"
            who = f"{item['channel']}" + ("" if item["independent"] is not False else " (also did the work)")
            parts.append(f"- **Round {item['round']}, {what}, {who}: {item['verdict']}.** {item['summary']}")
            parts += [f"    - ({f.get('severity')}) {f.get('issue')}" for f in item["findings"]]
        parts.append("")
    for heading, rows, field in (("Call outcomes", summary["call_outcomes"], "status"),
                                 ("Reviewer findings", summary["review_findings"], "adjudication")):
        if rows:
            counts = Counter(row[field] for row in rows)
            parts += [f"## {heading}", "", ", ".join(f"{count} {key}" for key, count in sorted(counts.items())), ""]
    path = run_dir / "REPORT.md"
    path.write_text("\n".join(parts), encoding="utf-8")
    return path
