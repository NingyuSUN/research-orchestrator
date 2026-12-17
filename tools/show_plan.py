"""Print how the lead of a run split its task and how each part was routed.

  PYTHONPATH=src python tools/show_plan.py [run_id]     (default: the latest run)
"""
from __future__ import annotations

import sys
from pathlib import Path

from research_orchestrator.config import default_config_path, load_config
from research_orchestrator.store import Store


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    config = load_config(default_config_path())
    store = Store(Path(config["state_dir"]) / "orchestrator.sqlite")
    try:
        if args:
            run_id = args[0]
            if store.run(run_id) is None:
                print(f"unknown run {run_id}", file=sys.stderr)
                return 1
        else:
            runs = store.runs()
            if not runs:
                print("no runs recorded", file=sys.stderr)
                return 1
            run_id = runs[0]["run_id"]
        goals = {task["task_id"]: task["goal"] for task in store.tasks(run_id)}
        print(f"run {run_id}")
        for task in store.tasks(run_id):          # a plan held for a person, with what the reviewers said
            if task["substate"] == "plan_held":
                print(f"\nPLAN HELD at {task['task_id'].rsplit('.', 1)[-1]}: {task['status_reason']}")
                for part in (task["result"] or {}).get("subtasks", []):
                    after = f" after {', '.join(part['depends_on'])}" if part["depends_on"] else ""
                    print(f"  {part['id']:<5} {part['task_type']}/{part['difficulty']}{after}: {part['goal'][:240]}")
                for check in store.checks(task["task_id"]):
                    if check["kind"] == "plan_review" and check["detail"].get("round") == task["exec_attempts"]:
                        detail = check["detail"]
                        print(f"  [{detail.get('channel')}] {check['status']}: "
                              f"{detail.get('summary') or detail.get('reason') or ''}")
                        for finding in detail.get("findings") or []:
                            print(f"      - ({finding['severity']}) {finding['issue']}")
        for event in store.events(run_id):
            data, kind = event["data"], event["kind"]
            if kind == "delegated":
                print(f"\nround {data['round']} by {event['task_id'].rsplit('.', 1)[-1]}: {data['why']}")
                for part in data["plan"]:
                    after = f" after {', '.join(part['depends_on'])}" if part["depends_on"] else ""
                    print(f"  {part['id']:<5} {part['type']}/{part['difficulty']}"
                          f"{'/light' if part.get('model_class') == 'light' else ''}{after} -> {part['channel']} "
                          f"({part.get('model') or 'model not recorded'}) at {part['effort']}, {part['calls']} call(s)")
                    print(f"        {goals[part['task_id']][:260]}")
            elif kind == "plan_review_concluded":
                print(f"\nplan review at {event['task_id'].rsplit('.', 1)[-1]}: {data.get('verdicts')}"
                      + (f", not usable: {data['unusable']}" if data.get("unusable") else ""))
            elif kind in ("delegation_rejected", "direct_answer_refused", "retry", "rework", "task_failed",
                          "plan_proposed", "plan_rework", "plan_held", "plan_accepted", "plan_approved_by_person"):
                print(f"\n{kind} at {event['task_id'].rsplit('.', 1)[-1]}: "
                      f"{data.get('reason') or data.get('note') or ''}")
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
