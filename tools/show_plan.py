"""Print how the lead of a run split its task and how each part was routed.

  PYTHONPATH=src python tools/show_plan.py [run_id]     (default: the latest run)
"""
from __future__ import annotations

import sys
from pathlib import Path

from research_orchestrator.config import default_config_path, load_config
from research_orchestrator.store import Store


def main() -> None:
    config = load_config(default_config_path())
    store = Store(Path(config["state_dir"]) / "orchestrator.sqlite")
    run_id = sys.argv[1] if len(sys.argv) > 1 else store.runs()[0]["run_id"]
    goals = {task["task_id"]: task["goal"] for task in store.tasks(run_id)}
    print(f"run {run_id}")
    for event in store.events(run_id):
        data, kind = event["data"], event["kind"]
        if kind == "delegated":
            print(f"\nround {data['round']} by {event['task_id'].rsplit('.', 1)[-1]}: {data['why']}")
            for part in data["plan"]:
                after = f" after {', '.join(part['depends_on'])}" if part["depends_on"] else ""
                print(f"  {part['id']:<5} {part['type']}/{part['difficulty']}{after} -> {part['channel']} at "
                      f"{part['effort']}, {part['calls']} call(s)")
                print(f"        {goals[part['task_id']][:260]}")
        elif kind in ("delegation_rejected", "direct_answer_refused", "retry", "rework", "task_failed"):
            print(f"\n{kind} at {event['task_id'].rsplit('.', 1)[-1]}: {data.get('reason', '')}")


if __name__ == "__main__":
    main()
