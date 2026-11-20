"""The orchestrator: a bounded task tree with routing, budgets, verification and recovery.

All state decisions happen on the calling thread. Model calls run in a small thread pool
and only hand back a Result. Limits (depth, children, calls, attempts) are enforced here,
in code, and not left to the prompt.
"""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import threading
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from .adapters import Adapter, Request, Result
from .components import Evidence, Memory, Validator
from .config import on_cloud_drive, repo_root
from .protocol import REVIEW_SCHEMA, TERMINAL, check_schema, normalize_spec, work_schema
from .prompts import plan_review_prompt, review_prompt, work_prompt
from .routing import Router, RoutingError
from .store import Store, now

_SEVERITY = {"none": -1, "admitted": 0, "review_required": 1, "operational_error": 2, "rejected": 3}
# What is under review -> (check kind, attempt role, substate prefix)
_PHASES = {"result": ("review", "reviewer", "review"), "plan": ("plan_review", "plan_reviewer", "plan_review")}
_REVIEW_KINDS = ("review", "plan_review")
_REVIEW_ROLES = ("reviewer", "plan_reviewer")


class EngineError(RuntimeError):
    pass


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    if os.name == "nt":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
    except OSError:
        return False
    return True


class Engine:
    def __init__(self, config: dict[str, Any], store: Store, adapters: dict[str, Adapter],
                 memory: Memory | None = None, evidence: Evidence | None = None,
                 validator: Validator | None = None):
        self.config = config
        self.limits = config["limits"]
        self.store = store
        self.adapters = adapters
        self.memory = memory or Memory(config["memory"])
        self.evidence = evidence or Evidence(config["evidence"])
        self.validator = validator or Validator(config["validator"], config["evidence"])
        self.available = {name: adapter.availability() for name, adapter in adapters.items()}
        self.router = Router(config, self.available)
        self.work_schema = work_schema(list(self.router.task_types()))
        try:        # calls one review takes: 1, or one per reviewer when cross-validating
            self.review_cost = len(self.router.review_panel("")[0])
        except RoutingError:
            self.review_cost = 1
        self._procs: dict[str, subprocess.Popen] = {}
        self._procs_lock = threading.Lock()

    # ------------------------------------------------------------------ create
    def create_run(self, spec: dict[str, Any]) -> str:
        if not spec.get("task_type"):
            spec = {**spec, "task_type": "manage"}    # the root is the lead unless told otherwise
        spec = normalize_spec(spec)
        spec["tier"] = spec["tier"] or self.config["default_tier"]
        if spec["tier"] not in self.config["tiers"]:
            raise EngineError(f"unknown tier {spec['tier']!r}; configured tiers: {sorted(self.config['tiers'])}")
        spec["workdir"] = str(Path(spec["workdir"] or os.getcwd()).resolve())
        if on_cloud_drive(spec["workdir"]):
            raise EngineError("the working directory may not be on the Google Drive volume (D:)")
        if not Path(spec["workdir"]).is_dir():
            raise EngineError(f"working directory {spec['workdir']} does not exist")
        run_id = "r" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + secrets.token_hex(2)
        run_dir = Path(self.config["state_dir"]) / "runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        deadline = None
        if self.limits.get("deadline_s"):
            deadline = (datetime.now(timezone.utc) + timedelta(seconds=int(self.limits["deadline_s"]))).isoformat()
        self.store.insert_run(run_id, self.config, deadline, str(run_dir), os.getpid())
        root = self.store.insert_task(run_id, None, 0, spec, int(self.limits["max_calls"]))
        self.store.update_run(run_id, root_task_id=root, status="running")
        self.store.event(run_id, "run_created", root, limits=self.limits, channels=self.available)
        (run_dir / "task.json").write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
        return run_id

    # --------------------------------------------------------------------- run
    def run(self, run_id: str, plan_only: bool = False) -> dict[str, Any]:
        """Run to the end. With `plan_only`, stop once the lead has laid out its subtasks so a
        person can look at the split and the routing before anything else is spent."""
        run = self.store.run(run_id)
        if run is None:
            raise EngineError(f"unknown run {run_id}")
        root_id, planned = run["root_task_id"], False
        self.store.update_run(run_id, status="running", engine_pid=os.getpid())
        inflight: dict[Future, tuple[str, str, str]] = {}
        stop = ""
        with ThreadPoolExecutor(max_workers=int(self.limits["max_parallel"])) as pool:
            while True:
                stop = stop or self._stop_reason(run_id)
                if stop:
                    self._kill_all()
                    busy = {task_id for task_id, _, _ in inflight.values()}
                    for task in self.store.tasks(run_id):
                        if task["status"] not in TERMINAL and task["task_id"] not in busy:
                            self._set_cancelled(task, stop)
                else:
                    self._advance(run_id)
                    while len(inflight) < int(self.limits["max_parallel"]):
                        ready = self._startable(run_id)
                        if not ready:
                            break
                        # Each pass either begins a call or settles the task, so the list shrinks.
                        job = self._start(ready[0])
                        if job:
                            attempt_id, role, call = job
                            inflight[pool.submit(call)] = (ready[0]["task_id"], attempt_id, role)
                        else:
                            self._advance(run_id)
                if not inflight:
                    if stop or not self._startable(run_id):
                        break
                    continue
                done, _ = wait(list(inflight), timeout=1.0, return_when=FIRST_COMPLETED)
                for future in done:
                    task_id, attempt_id, role = inflight.pop(future)
                    self._finish(task_id, attempt_id, role, future.result(), stop)
                if plan_only and not inflight and self.store.task(root_id)["status"] == "waiting_children":
                    planned = True
                    break
        return self._close(run_id, stop, planned)

    def cancel(self, run_id: str) -> None:
        self.store.update_run(run_id, cancel_requested=1)
        self.store.event(run_id, "cancel_requested")

    def resume(self, run_id: str, retry_blocked: bool = False, retry_failed: bool = False,
               approve_plan: bool = False) -> dict[str, Any]:
        run = self.store.run(run_id)
        if run is None:
            raise EngineError(f"unknown run {run_id}")
        if run["cancel_requested"] or run["status"] == "cancelled":
            raise EngineError("a cancelled run is not resumed; start a new run")
        if run["status"] == "running" and run["engine_pid"] != os.getpid() and pid_alive(run["engine_pid"]):
            raise EngineError(f"run {run_id} is still active in process {run['engine_pid']}")
        for attempt in self.store.attempts(run_id=run_id, status="running"):
            if pid_alive(attempt["pid"]):
                raise EngineError(f"attempt {attempt['attempt_id']} still has a live process "
                                  f"({attempt['pid']}); wait for it or stop it first")
            self.store.update_attempt(attempt["attempt_id"], status="unknown", ended_at=now(),
                                      error="the orchestrator stopped before this call returned")
            task = self.store.task(attempt["task_id"])
            if task["status"] in TERMINAL:
                continue
            if attempt["role"] in _REVIEW_ROLES:
                # A review call is always read-only, whatever access the task itself has.
                prefix = "plan_review" if attempt["role"] == "plan_reviewer" else "review"
                self.store.update_task(task["task_id"], status="awaiting_validation", substate=f"{prefix}_ready")
            elif task["spec"]["access"] != "read-only":
                # The interrupted call could have changed files. Do not rerun blindly.
                self.store.update_task(task["task_id"], status="blocked", status_reason=(
                    "needs_check: a write-capable call was interrupted; inspect the workspace, "
                    "then resume with --retry-blocked"))
                self.store.event(run_id, "needs_check", task["task_id"], attempt["attempt_id"])
            else:
                self.store.update_task(task["task_id"], status="ready",
                                       exec_attempts=max(0, task["exec_attempts"] - 1))
            self.store.event(run_id, "attempt_lost", task["task_id"], attempt["attempt_id"])
        # A stop between "call returned" and "task updated" leaves a task marked busy with no call
        # behind it. Put it back in line under the same rule.
        for task in self.store.tasks(run_id):
            if self.store.attempts(task_id=task["task_id"], status="running"):
                continue
            if task["status"] == "running":
                if task["spec"]["access"] != "read-only":
                    self.store.update_task(task["task_id"], status="blocked", status_reason=(
                        "needs_check: stopped while a write-capable task was being recorded; inspect "
                        "the workspace, then resume with --retry-blocked"))
                else:
                    self.store.update_task(task["task_id"], status="ready",
                                           exec_attempts=max(0, task["exec_attempts"] - 1))
            elif task["status"] == "awaiting_validation" and task["substate"].endswith("review_running"):
                self.store.update_task(task["task_id"], substate=task["substate"].replace("_running", "_ready"))
        if approve_plan:
            # A person has read a plan the reviewers did not pass and decided to run it as proposed.
            for task in self.store.tasks(run_id):
                if task["status"] == "blocked" and task["substate"] == "plan_held":
                    specs, budgets, why = self._split(task, task["result"], plan_paid=True)
                    if why:
                        raise EngineError(f"the held plan of {task['task_id']} cannot be run: {why}")
                    self.store.event(run_id, "plan_approved_by_person", task["task_id"])
                    self._materialize(task, task["result"], specs, budgets)
        if retry_blocked:
            for task in self.store.tasks(run_id):
                if task["status"] == "blocked":
                    substate, attempts = task["substate"], max(0, task["exec_attempts"] - 1)
                    if substate == "plan_held":       # the lead plans again, with the reviewers' findings
                        substate = "synthesize" if self.store.children(task["task_id"]) else ""
                        # Its last call finished normally. Keep the count, so the new plan is a new
                        # round and the verdicts on the old plan are not taken for verdicts on it.
                        attempts = task["exec_attempts"]
                    self.store.update_task(task["task_id"], status="ready", status_reason="", substate=substate,
                                           exec_attempts=attempts)
                    self.store.event(run_id, "blocked_retry_approved", task["task_id"])
        if retry_failed:
            self._requeue_failed(run_id)
        self.store.event(run_id, "resumed")
        return self.run(run_id)

    def _requeue_failed(self, run_id: str) -> None:
        """Give failed tasks another go after a person has looked at them. Finished subtasks are
        kept; a lead whose subtasks are all done goes straight back to combining them."""
        requeued: set[str] = set()
        for task in reversed(self.store.tasks(run_id)):          # deepest first
            if task["status"] != "failed":
                continue
            parent = self.store.task(task["parent_id"]) if task["parent_id"] else None
            if parent and parent["status"] == "succeeded":
                continue                                          # its parent already reported the failure
            children = self.store.children(task["task_id"])
            if task["status_reason"].startswith("not run:"):
                fields = {"status": "pending"}
            elif any(c["task_id"] in requeued or c["status"] not in TERMINAL for c in children):
                fields = {"status": "waiting_children"}
            else:
                fields = {"status": "ready", "substate": "synthesize" if children else ""}
            self.store.update_task(task["task_id"], exec_attempts=0, acceptance="none", status_reason="",
                                   **fields)
            self.store.event(run_id, "failed_retry_approved", task["task_id"], **fields)
            requeued.add(task["task_id"])

    # --------------------------------------------------------- loop internals
    def _stop_reason(self, run_id: str) -> str:
        run = self.store.run(run_id)
        if run["cancel_requested"]:
            return "cancelled"
        if run["deadline"] and datetime.now(timezone.utc) >= datetime.fromisoformat(run["deadline"]):
            return "deadline exceeded"
        return ""

    def _startable(self, run_id: str) -> list[dict[str, Any]]:
        return [task for task in self.store.tasks(run_id)
                if task["status"] == "ready"
                or (task["status"] == "awaiting_validation" and task["substate"].endswith("review_ready"))]

    def _advance(self, run_id: str) -> None:
        """State changes that need no model call; repeated until nothing moves."""
        changed = True
        while changed:
            changed = False
            for task in self.store.tasks(run_id):
                if task["status"] == "waiting_children":
                    children = self.store.children(task["task_id"])
                    if children and all(child["status"] in TERMINAL for child in children):
                        self.store.update_task(task["task_id"], status="ready", substate="synthesize")
                        self.store.event(run_id, "children_done", task["task_id"],
                                         children={c["task_id"]: [c["status"], c["acceptance"]] for c in children})
                        changed = True
                elif task["status"] == "awaiting_validation" and task["substate"] == "verify":
                    self._verify(task)
                    changed = True
                elif task["status"] == "pending":
                    needs = [self.store.task(dep) for dep in task["spec"]["depends_on"]]
                    if all(dep["status"] in TERMINAL for dep in needs):
                        broken = [dep["spec"]["label"] or dep["task_id"] for dep in needs
                                  if dep["status"] != "succeeded"]
                        if broken:
                            self._fail(task, f"not run: it depends on {', '.join(broken)}, which did not succeed")
                        else:
                            self.store.update_task(task["task_id"], status="ready")
                        changed = True

    def _needs_review(self, task: dict[str, Any]) -> bool:
        policy = task["spec"]["review"]
        if policy != "auto":
            return policy == "always"
        if task["depth"] > 0 and task["spec"].get("model_class") == "light":
            return False        # light subtasks are checked by the lead when it combines the results
        return task["depth"] == 0 or task["task_type"] in self.config["review"]["task_types"]

    def _plan_cost(self, task: dict[str, Any]) -> int:
        """Calls a review of this task's split takes: 0 when splits are not reviewed here."""
        mode = self._tier(task["spec"]).get("plan", self.config["routing"]["review"].get("plan", "none"))
        return self.review_cost if mode == "all" or (mode == "root" and task["depth"] == 0) else 0

    def _tier(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Settings of the tier a task runs in (runs created before tiers existed use the default)."""
        tiers = self.config.get("tiers") or {}
        return tiers.get(spec.get("tier") or self.config.get("default_tier", ""), {})

    def _tier_effort(self, spec: dict[str, Any]) -> str | None:
        return (self._tier(spec).get("effort") or {}).get(spec["task_type"])

    def _delegation(self, task: dict[str, Any], pending_call: int, plan_paid: bool = False) -> tuple[bool, str]:
        """May this task hand out subtasks? `pending_call` is 1 while its own call is not yet counted;
        `plan_paid` is true once the review of its split has been spent."""
        if task["spec"]["delegate"] == "never":
            return False, "this task is marked not to be split"
        if task["spec"].get("model_class") == "light":
            return False, "light work is not split"
        if task["delegation_rounds"] >= int(self.limits["max_delegation_rounds"]):
            return False, "this task has used its delegation rounds"
        if task["depth"] >= int(self.limits["max_depth"]):
            return False, f"depth limit {self.limits['max_depth']} reached"
        reserve = 1 + (self.review_cost if self._needs_review(task) else 0)   # its own synthesis and review
        reserve += 0 if plan_paid else self._plan_cost(task)                   # and the review of the split
        if self.store.available(task["task_id"]) - pending_call - reserve < 1:
            return False, "not enough call budget left"
        return True, ""

    def _subtask_budget(self, task: dict[str, Any], pending_call: int) -> tuple[int, list[str], int]:
        """Calls this task could hand to subtasks, the task types that are reviewed, and how many
        calls one review takes."""
        reserve = 1 + (self.review_cost if self._needs_review(task) else 0) + self._plan_cost(task)
        spare = self.store.available(task["task_id"]) - pending_call - reserve
        return max(spare, 0), list(self.config["review"]["task_types"]), self.review_cost

    def _task_dir(self, task: dict[str, Any]) -> Path:
        run_dir = Path(self.store.run(task["run_id"])["run_dir"])
        path = run_dir / "tasks" / task["task_id"].rsplit(".", 1)[-1]
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _context(self, task: dict[str, Any]) -> tuple[Any, Any]:
        """Memory and evidence packs for a task, fetched once and kept with the task."""
        folder = self._task_dir(task)
        packs: list[Any] = []
        for name, build in (("memory", lambda: self.memory.context(task["spec"])),
                            ("evidence", lambda: self._evidence_pack(task))):
            file = folder / f"{name}_pack.json"
            if file.is_file():
                packs.append(json.loads(file.read_text(encoding="utf-8")))
                continue
            pack = build()
            file.write_text(json.dumps(pack, ensure_ascii=False, indent=1), encoding="utf-8")
            if pack:
                self.store.event(task["run_id"], f"{name}_pack", task["task_id"], file=str(file),
                                 errors=pack.get("errors") or [])
            packs.append(pack)
        return packs[0], packs[1]

    def _evidence_pack(self, task: dict[str, Any]) -> Any:
        queries = task["spec"]["evidence"]["queries"]
        if not queries:
            return None
        if not self.evidence.enabled:
            return {"passages": [], "errors": ["evidence queries were requested but no EvidPort store is "
                                               "configured; do not cite anything"]}
        return self.evidence.search(queries)

    def _start(self, task: dict[str, Any]) -> tuple[str, str, Callable[[], Result]] | None:
        """Begin one model call for a task, or settle the task if it cannot be started."""
        if task["status"] == "awaiting_validation":
            return self._start_review(task)
        role = "synthesizer" if task["substate"] == "synthesize" else "worker"
        if self.store.available(task["task_id"]) < 1:
            self._fail(task, "call budget exhausted")
            return None
        try:
            # Light work gets the second-tier model once. If that attempt failed or was sent back,
            # the main model takes over instead of the lighter one trying again. Effort is set by
            # difficulty alone, whichever model runs.
            spec = task["spec"]
            marked_light = spec.get("model_class") == "light"
            route = self.router.route_task(task["task_type"], escalation=task["rework_rounds"],
                                           hard=spec["difficulty"] == "hard", speed=spec["difficulty"] == "speed",
                                           effort=self._tier_effort(spec),
                                           light=marked_light and task["exec_attempts"] == 0)
            if marked_light and not route["light"]:
                route["reason"] += "; light work moved to the main model after an earlier attempt"
                self.store.event(task["run_id"], "light_escalated", task["task_id"], model=route["model"])
        except RoutingError as error:
            self._fail(task, f"routing failed: {error}")
            return None
        memory, evidence = self._context(task)
        children = self._reports(self.store.children(task["task_id"])) if role == "synthesizer" else None
        needs = self._reports([self.store.task(dep) for dep in task["spec"]["depends_on"]])
        prompt = work_prompt(task, max_depth=int(self.limits["max_depth"]),
                             delegation=self._delegation(task, pending_call=1),
                             max_children=int(self.limits["max_children"]),
                             task_types=self.router.task_types(), memory=memory, evidence=evidence,
                             playbook=self._playbook(task["task_type"]), dependencies=needs,
                             children=children, budget=self._subtask_budget(task, pending_call=1),
                             previous=self._previous_output(task))
        job = self._launch(task, role, route, prompt, self.work_schema, task["spec"]["access"])
        self.store.update_task(task["task_id"], status="running", exec_attempts=task["exec_attempts"] + 1)
        return job

    @staticmethod
    def _previous_output(task: dict[str, Any]) -> dict[str, Any] | None:
        """What this task last produced, when it is being done again because of findings. A stored
        result together with findings means a result or a plan was sent back; a call that merely
        failed leaves no result, and an accepted plan is cleared once its subtasks exist."""
        result = task["result"]
        return result if isinstance(result, dict) and task["feedback"] else None   # findings are cleared once answered

    def _launch(self, task: dict[str, Any], role: str, route: dict[str, Any], prompt: str,
                schema: dict[str, Any], access: str) -> tuple[str, str, Callable[[], Result]]:
        out_dir = self._task_dir(task) / f"a{len(self.store.attempts(task_id=task['task_id'])) + 1}_{role}"
        attempt_id = self.store.insert_attempt(task, role, route, str(out_dir))
        self.store.event(task["run_id"], "attempt_started", task["task_id"], attempt_id, role=role, route=route)
        request = Request(prompt=prompt, schema=schema, model=route["model"], effort=route["effort"],
                          effort_param=route["effort_param"], access=access,
                          workdir=task["spec"]["workdir"], out_dir=str(out_dir),
                          timeout_s=int(self.limits["call_timeout_s"]),
                          on_process=lambda process: self._register(attempt_id, process))
        adapter = self.adapters[route["channel"]]

        def call() -> Result:
            try:
                return adapter.run(request)
            except Exception as error:  # an adapter bug must not take the whole run down
                return Result(ok=False, error=f"adapter raised {error!r}", kind="exit")
        return attempt_id, role, call

    # ----------------------------------------------------------------- review
    @staticmethod
    def _phase(task: dict[str, Any]) -> str:
        return "plan" if task["substate"].startswith("plan_review") else "result"

    def _review_state(self, task: dict[str, Any]) -> tuple[list[dict[str, Any]], set[str],
                                                           list[dict[str, Any]], dict[str, str]]:
        """For what is now under review (a result or a plan): reviewers still to start, channels
        with a review in flight, the whole panel, and configured reviewers that cannot be used."""
        kind, role, _ = _PHASES[self._phase(task)]
        round_no = task["exec_attempts"]
        routes, missing = self.router.review_panel(self._executor_channel(task))
        running = {a["channel"] for a in self.store.attempts(task_id=task["task_id"], status="running")
                   if a["role"] == role and (a["route"] or {}).get("round") == round_no}
        answered = {c["detail"].get("channel") for c in self.store.checks(task["task_id"])
                    if c["kind"] == kind and c["detail"].get("round") == round_no}
        todo = [route for route in routes if route["channel"] not in running | answered]
        return todo, running, routes, missing

    def _start_review(self, task: dict[str, Any]) -> tuple[str, str, Callable[[], Result]] | None:
        """Begin the next review. With a panel, each reviewer gets the same material and none of
        them sees another's verdict."""
        phase = self._phase(task)
        kind, role, prefix = _PHASES[phase]
        try:
            todo, _, _, _ = self._review_state(task)
        except RoutingError as error:
            self._no_review(task, f"no reviewer channel: {error}")
            return None
        if len(todo) <= 1:
            self.store.update_task(task["task_id"], substate=f"{prefix}_running")
        if not todo:
            self._conclude_review(task)
            return None
        route = {**todo[0], "round": task["exec_attempts"]}
        if self.store.available(task["task_id"]) < 1:
            self.store.add_check(task["run_id"], task["task_id"], kind, "operational_error", {
                "channel": route["channel"], "independent": route["independent"], "round": route["round"],
                "reason": "no call budget left for this review"})
            self._conclude_review(task)
            return None
        max_depth, executor = int(self.limits["max_depth"]), self._executor_channel(task)
        if phase == "plan":
            prompt = plan_review_prompt(task, max_depth=max_depth, plan=task["result"],
                                        parts=self._plan_parts(task, task["result"]), executor=executor)
        else:
            prompt = review_prompt(task, max_depth=max_depth, result=task["result"] or {},
                                   checks=[c for c in self._round_checks(task) if c["kind"] not in _REVIEW_KINDS],
                                   executor=executor)
        return self._launch(task, role, route, prompt, REVIEW_SCHEMA, "read-only")

    def _no_review(self, task: dict[str, Any], why: str) -> None:
        """No reviewer could be reached at all."""
        if self._phase(task) == "plan":
            self._hold_plan(task, why, [])
        else:
            self._finalize(task, "unavailable", why)

    def _register(self, attempt_id: str, process: subprocess.Popen) -> None:
        with self._procs_lock:
            self._procs[attempt_id] = process
        self.store.update_attempt(attempt_id, pid=process.pid)

    def _kill_all(self) -> None:
        with self._procs_lock:
            for process in self._procs.values():
                if process.poll() is None:
                    process.kill()

    def _executor_channel(self, task: dict[str, Any]) -> str:
        done = [a for a in self.store.attempts(task_id=task["task_id"])
                if a["role"] not in _REVIEW_ROLES and a["status"] == "succeeded"]
        return done[-1]["channel"] if done else ""

    # ----------------------------------------------------------------- finish
    def _finish(self, task_id: str, attempt_id: str, role: str, result: Result, stop: str) -> None:
        with self._procs_lock:
            self._procs.pop(attempt_id, None)
        task = self.store.task(task_id)
        record = dict(ended_at=now(), duration_s=round(result.duration_s, 2), usage=result.usage,
                      cost_usd=result.cost_usd, actual=result.actual, error=result.error)
        if stop:
            self.store.update_attempt(attempt_id, status="cancelled", **record)
            self._set_cancelled(task, stop)
            return
        schema = REVIEW_SCHEMA if role in _REVIEW_ROLES else self.work_schema
        problems = [] if not result.ok else check_schema(result.data, schema)
        if not result.ok:
            status = result.kind if result.kind in ("timeout", "missing", "parse") else "failed"
        else:
            status = "invalid_output" if problems else "succeeded"
        if problems:
            record["error"] = "; ".join(problems[:6])
        self.store.update_attempt(attempt_id, status=status, **record)
        self.store.event(task["run_id"], "attempt_finished", task_id, attempt_id, status=status,
                         error=record["error"], seconds=record["duration_s"])
        if (result.actual or {}).get("model_mismatch"):
            self.store.event(task["run_id"], "model_fallback", task_id, attempt_id,
                             answered_by=result.actual.get("model"),
                             other_models=result.actual.get("other_models"))
        if role not in _REVIEW_ROLES and status == "succeeded" and task["feedback"]:
            # This call was shown the findings and answered them. Later calls should not be told to
            # fix them again; anything still wrong comes back as new findings from the next review.
            self.store.update_task(task_id, feedback=[])
        if role in _REVIEW_ROLES:
            self._finish_review(task, attempt_id, role, status, result, record["error"])
        elif status != "succeeded":
            feedback = ([{"issue": "Your reply did not match the required JSON: " + record["error"]}]
                        if status in ("invalid_output", "parse") else [])
            self._retry_or_fail(task, f"{status}: {record['error']}", feedback)
        elif result.data["action"] == "delegate":
            self._delegate(task, result.data)
        elif self._must_split(task):
            self.store.event(task["run_id"], "direct_answer_refused", task_id, attempt_id)
            self._retry_or_fail(task, "the task is marked to be split and was answered directly", [
                {"issue": "This task is marked to be split. Return action \"delegate\" with subtasks."}])
        else:
            data = result.data
            if task["spec"]["delegate"] == "require" and not task["delegation_rounds"]:
                data = {**data, "unresolved": data["unresolved"] + [
                    "The task was marked to be split, but it was answered without subtasks."]}
            self.store.update_task(task_id, result=data, status="awaiting_validation", substate="verify")

    def _must_split(self, task: dict[str, Any]) -> bool:
        """A direct answer to a task marked delegate=require is sent back once, if splitting is possible."""
        refused = any(e["kind"] == "direct_answer_refused" and e["task_id"] == task["task_id"]
                      for e in self.store.events(task["run_id"]))
        return (task["spec"]["delegate"] == "require" and not task["delegation_rounds"] and not refused
                and self._delegation(task, pending_call=0)[0])

    def _playbook(self, task_type: str) -> str:
        folder = Path(self.config.get("skills_dir") or "skills")
        if not folder.is_absolute():
            folder = repo_root() / folder
        file = folder / f"{task_type}.md"
        try:
            return file.read_text(encoding="utf-8")[:4000] if file.is_file() else ""
        except OSError:
            return ""

    def _retry_or_fail(self, task: dict[str, Any], reason: str, feedback: list[dict[str, Any]]) -> None:
        task = self.store.task(task["task_id"])
        # Combining the results of a delegation round is a further execution of the same task, and
        # so is a revision; neither should use up the retries meant for failed calls.
        allowed = int(self.limits["max_attempts"]) + task["rework_rounds"] + task["delegation_rounds"]
        # Nor should a reply the program refused on a rule (a split it cannot grant, a direct
        # answer to a must-split task). Two such refusals are tolerated; the call budget still binds.
        events = [e["kind"] for e in self.store.events(task["run_id"]) if e["task_id"] == task["task_id"]]
        refusals = sum(kind in ("delegation_rejected", "direct_answer_refused") for kind in events)
        allowed += min(refusals, 2) + events.count("plan_rework")    # planning again is not a failed call
        if task["exec_attempts"] < allowed and self.store.available(task["task_id"]) >= 1:
            self.store.update_task(task["task_id"], status="ready", feedback=task["feedback"] + feedback)
            self.store.event(task["run_id"], "retry", task["task_id"], reason=reason)
        else:
            self._fail(task, reason)

    def _fail(self, task: dict[str, Any], reason: str, acceptance: str = "none") -> None:
        self.store.update_task(task["task_id"], status="failed", substate="", status_reason=reason,
                               acceptance=acceptance)
        self.store.event(task["run_id"], "task_failed", task["task_id"], reason=reason)
        result = task["result"]
        if isinstance(result, dict) and result.get("action") == "complete":
            # The work exists even though it did not pass; keep it with what was said about it.
            (self._task_dir(task) / "result.json").write_text(
                json.dumps({"task_id": task["task_id"], "acceptance": acceptance, "status": "failed",
                            "note": reason, "result": result, "checks": self._round_checks(task)},
                           ensure_ascii=False, indent=1), encoding="utf-8")

    def _set_cancelled(self, task: dict[str, Any], reason: str) -> None:
        self.store.update_task(task["task_id"], status="cancelled", substate="", status_reason=reason)
        self.store.event(task["run_id"], "task_cancelled", task["task_id"], reason=reason)

    def _plan_problem(self, task: dict[str, Any], subtasks: list[dict[str, Any]]) -> str:
        """Why a proposed split cannot be used, or "" when its ids and dependencies are sound."""
        if not subtasks:
            return "no subtasks were given"
        if len(subtasks) > int(self.limits["max_children"]):
            return f"more than {self.limits['max_children']} subtasks"
        labels = [sub["id"].strip() for sub in subtasks]
        earlier = {c["spec"]["label"] for c in self.store.children(task["task_id"])}
        if any(not label for label in labels) or len(set(labels)) != len(labels) or earlier & set(labels):
            return "every subtask needs its own id, not used by an earlier subtask"
        known = set(labels) | earlier
        waiting = {}
        for sub, label in zip(subtasks, labels):
            needs = [dep.strip() for dep in sub["depends_on"]]
            if label in needs or any(dep not in known for dep in needs):
                return f"subtask {label} depends on an id that is not a subtask of this task"
            waiting[label] = {dep for dep in needs if dep in labels}
        while waiting:                      # a step is placed once everything it waits for is placed
            free = [label for label, needs in waiting.items() if not needs]
            if not free:
                return "the subtasks depend on each other in a circle"
            for label in free:
                del waiting[label]
            for needs in waiting.values():
                needs.difference_update(free)
        return ""

    def _split(self, task: dict[str, Any], data: dict[str, Any],
               plan_paid: bool) -> tuple[list[dict[str, Any]], list[int], str]:
        """Subtask specs and call budgets for a proposed split, or the reason it cannot be used."""
        subtasks = data["subtasks"]
        allowed, why = self._delegation(task, pending_call=0, plan_paid=plan_paid)
        if allowed:
            why = self._plan_problem(task, subtasks)
        if why:
            return [], [], why
        parent = task["spec"]
        specs = [normalize_spec({
            "goal": sub["goal"], "task_type": sub["task_type"], "acceptance": sub["acceptance"],
            "difficulty": sub["difficulty"], "model_class": sub["model_class"],
            "label": sub["id"].strip(), "tier": parent.get("tier", ""),
            "access": parent["access"], "workdir": parent["workdir"], "review": "auto",
            "memory": {"project": parent["memory"]["project"], "queries": sub["memory_queries"],
                       "index_path": parent["memory"]["index_path"]},   # one shared project memory
            "evidence": {"queries": sub["evidence_queries"]}}) for sub in subtasks]
        reserve = 1 + (self.review_cost if self._needs_review(task) else 0)
        reserve += 0 if plan_paid else self._plan_cost(task)
        pool = self.store.available(task["task_id"]) - reserve
        base, extra = divmod(pool, len(specs))
        budgets = [base + (1 if i < extra else 0) for i in range(len(specs))]
        child = {"depth": task["depth"] + 1}
        need = [1 + (self.review_cost if self._needs_review(
            {**child, "spec": s, "task_type": s["task_type"]}) else 0) for s in specs]
        if any(have < want for have, want in zip(budgets, need)):
            return [], [], (f"call budget too small for {len(specs)} subtasks "
                            f"({pool} calls to share, {sum(need)} needed)")
        return specs, budgets, ""

    def _delegate(self, task: dict[str, Any], data: dict[str, Any]) -> None:
        """A lead proposed a split. The program checks it; where plans are reviewed, the reviewers
        see it next, and subtasks are created only after they pass it."""
        specs, budgets, why = self._split(task, data, plan_paid=False)
        if why:
            self.store.event(task["run_id"], "delegation_rejected", task["task_id"], reason=why,
                             requested=len(data["subtasks"]))
            self._retry_or_fail(task, f"delegation rejected: {why}", [
                {"issue": f"Your delegation was rejected: {why}. Complete the task yourself and list what "
                          f"you cannot do under unresolved."}])
            return
        if self._plan_cost(task):
            self.store.update_task(task["task_id"], result=data, status="awaiting_validation",
                                   substate="plan_review_ready", status_reason=data["summary"])
            self.store.event(task["run_id"], "plan_proposed", task["task_id"], parts=len(specs))
            return
        self._materialize(task, data, specs, budgets)

    def _plan_parts(self, task: dict[str, Any], data: dict[str, Any]) -> list[dict[str, Any]]:
        """The proposed parts as a reviewer sees them, with the routing each would get."""
        specs, budgets, _ = self._split(task, data, plan_paid=True)
        budgets = budgets or [None] * len(data["subtasks"])
        parts = []
        for sub, budget in zip(data["subtasks"], budgets):
            route = self._preview_route({"task_type": sub["task_type"], "difficulty": sub["difficulty"],
                                         "model_class": sub["model_class"],
                                         "tier": task["spec"].get("tier", "")})
            parts.append({"id": sub["id"], "goal": sub["goal"], "task_type": sub["task_type"],
                          "difficulty": sub["difficulty"], "model_class": sub["model_class"],
                          "depends_on": sub["depends_on"],
                          "acceptance": sub["acceptance"], "evidence_queries": sub["evidence_queries"],
                          "memory_queries": sub["memory_queries"], "would_run_on": route.get("channel"),
                          "model": route.get("model"), "effort": route.get("effort"),
                          "reviewed_on_its_own": self._needs_review(
                              {"depth": task["depth"] + 1, "task_type": sub["task_type"],
                               "spec": {"review": "auto", "model_class": sub["model_class"]}}),
                          "calls": budget})
        return parts

    def _materialize(self, task: dict[str, Any], data: dict[str, Any], specs: list[dict[str, Any]],
                     budgets: list[int]) -> None:
        """Create the subtasks of a split that may run."""
        subtasks = data["subtasks"]
        ids = {c["spec"]["label"]: c["task_id"] for c in self.store.children(task["task_id"])}
        todo = list(zip(subtasks, specs, budgets))
        plan = []
        while todo:                         # insert a step only after the steps it waits for
            for item in todo:
                sub, spec, budget = item
                needs = [dep.strip() for dep in sub["depends_on"]]
                if all(dep in ids for dep in needs):
                    spec["depends_on"] = [ids[dep] for dep in needs]
                    ids[spec["label"]] = self.store.insert_task(
                        task["run_id"], task["task_id"], task["depth"] + 1, spec, budget,
                        status="pending" if needs else "ready")
                    route = self._preview_route(spec)
                    plan.append({"id": spec["label"], "task_id": ids[spec["label"]], "type": spec["task_type"],
                                 "difficulty": spec["difficulty"], "model_class": spec["model_class"],
                                 "depends_on": needs, "calls": budget, **route})
                    todo.remove(item)
                    break
        # The plan now lives in the subtasks; clearing it keeps it from being taken for a result.
        self.store.update_task(task["task_id"], status="waiting_children", substate="", result=None,
                               delegation_rounds=task["delegation_rounds"] + 1, status_reason=data["summary"])
        self.store.event(task["run_id"], "delegated", task["task_id"], round=task["delegation_rounds"] + 1,
                         why=data["summary"], plan=plan)

    def _preview_route(self, spec: dict[str, Any]) -> dict[str, Any]:
        try:
            route = self.router.route_task(spec["task_type"], hard=spec["difficulty"] == "hard",
                                           speed=spec["difficulty"] == "speed", effort=self._tier_effort(spec),
                                           light=spec.get("model_class") == "light")
            return {"channel": route["channel"], "model": route["model"], "effort": route["effort"]}
        except RoutingError as error:
            return {"channel": None, "model": None, "effort": None, "routing_error": str(error)}

    # ----------------------------------------------------------- verification
    def _round_checks(self, task: dict[str, Any]) -> list[dict[str, Any]]:
        return [{"kind": c["kind"], "status": c["status"], **{k: v for k, v in c["detail"].items() if k != "round"}}
                for c in self.store.checks(task["task_id"]) if c["detail"].get("round") == task["exec_attempts"]]

    def _evidence_status(self, task: dict[str, Any]) -> str:
        statuses = [c["status"] for c in self._round_checks(task) if c["kind"] not in _REVIEW_KINDS]
        return max(statuses, key=_SEVERITY.__getitem__) if statuses else "none"

    def _verify(self, task: dict[str, Any]) -> None:
        """Deterministic checks on a finished result: EvidPort per cited claim, Validator per record."""
        run_id, task_id, spec, result = task["run_id"], task["task_id"], task["spec"], task["result"]
        round_no = task["exec_attempts"]
        findings: list[dict[str, Any]] = []

        def record(kind: str, status: str, detail: dict[str, Any]) -> None:
            self.store.add_check(run_id, task_id, kind, status, {**detail, "round": round_no})

        cited = [c for c in result["claims"] if c["citation"].strip()]
        for claim in result["claims"]:
            if not claim["citation"].strip():
                record("claim", "rejected", {"claim": claim["text"], "reason": "claim without a citation"})
                findings.append({"issue": f"Claim without a citation: {claim['text'][:200]!r}. Cite a listed "
                                          f"passage or move it to unresolved."})
        for claim in cited:
            if not self.evidence.enabled:
                record("evidport_check", "operational_error",
                       {"claim": claim["text"], "citation": claim["citation"],
                        "reason": "no EvidPort store is configured, so the citation was not checked"})
                continue
            verdict = self.evidence.check(claim["citation"], claim["quote"])
            record("evidport_check", verdict["status"], {"claim": claim["text"], **verdict})
            if verdict["status"] == "rejected":
                hint = f" Stored text that could be meant: {verdict['suggested_quotes']}" \
                    if verdict.get("suggested_quotes") else ""
                findings.append({"issue": f"Citation {claim['citation']} rejected: {verdict['reason']}.{hint}"})
        if spec["evidence"]["required"] and not cited:
            record("claim", "rejected", {"reason": "the task requires cited evidence; no claim carries a citation"})
            findings.append({"issue": "This task requires cited evidence, but no claim carries a citation."})
        for path in spec["validator"]["records"]:
            if not self.validator.enabled:
                record("validator", "operational_error", {"record": path, "reason": "Validator is not enabled"})
                continue
            verdict = self.validator.validate(path, str(self._task_dir(task) / "validator"))
            record("validator", verdict["status"], verdict)
            if verdict["status"] == "rejected":
                findings.append({"issue": f"Validator rejected {path}: {verdict['findings'][:5]}"})

        task = self.store.task(task_id)
        if self._evidence_status(task) == "rejected":
            self._rework_or_fail(task, findings, "evidence check rejected the result")
        elif self._needs_review(task):
            self.store.update_task(task_id, substate="review_ready")
        else:
            self._finalize(task, None, "")

    def _rework_or_fail(self, task: dict[str, Any], findings: list[dict[str, Any]], reason: str) -> None:
        if task["rework_rounds"] < int(self.limits["max_rework"]) and self.store.available(task["task_id"]) >= 1:
            substate = "synthesize" if self.store.children(task["task_id"]) else ""
            self.store.update_task(task["task_id"], status="ready", substate=substate,
                                   rework_rounds=task["rework_rounds"] + 1, feedback=task["feedback"] + findings)
            self.store.event(task["run_id"], "rework", task["task_id"], reason=reason, findings=len(findings))
        else:
            self._fail(task, f"{reason}; no rework left", acceptance="rejected")

    def _finish_review(self, task: dict[str, Any], attempt_id: str, role: str, status: str, result: Result,
                       error: str) -> None:
        kind = "plan_review" if role == "plan_reviewer" else "review"
        attempt = next(a for a in self.store.attempts(task_id=task["task_id"]) if a["attempt_id"] == attempt_id)
        detail = {"channel": attempt["channel"], "independent": (attempt["route"] or {}).get("independent", True),
                  "round": task["exec_attempts"]}
        if status != "succeeded":
            self.store.add_check(task["run_id"], task["task_id"], kind, "operational_error",
                                 {**detail, "reason": f"the review call did not complete: {error}"})
        else:
            verdict = result.data
            self.store.add_check(task["run_id"], task["task_id"], kind, verdict["verdict"],
                                 {**detail, "summary": verdict["summary"], "findings": verdict["findings"]})
        self._conclude_review(task)

    def _conclude_review(self, task: dict[str, Any]) -> None:
        """Once every reviewer has answered or dropped out, combine the verdicts.

        One request for revision sends the work (or the plan) back with every reviewer's findings.
        One escalation hands it to a person. It passes only when enough reviewers accept; agreement
        among the models is a check, not proof that the result is right."""
        task = self.store.task(task["task_id"])
        phase = self._phase(task)
        kind = _PHASES[phase][0]
        try:
            todo, running, routes, missing = self._review_state(task)
        except RoutingError as error:
            self._no_review(task, f"no reviewer channel: {error}")
            return
        if todo or running:
            return
        rule = self.config["routing"]["review"]
        panel = rule.get("panel", "single") == "all"
        reviews = [c for c in self._round_checks(task) if c["kind"] == kind]
        by = {status: [c for c in reviews if c["status"] == status]
              for status in ("accept", "revise", "escalate", "operational_error")}
        names = lambda group: ", ".join(c["channel"] + ("" if c.get("independent", True) else " [did the work]")
                                        for c in group)
        total = len(routes) + len(missing)
        self.store.event(task["run_id"], f"{kind}_concluded", task["task_id"],
                         verdicts={c["channel"]: c["status"] for c in reviews}, unusable=missing)
        findings = [{"issue": (f"[{c['channel']}] " if panel else "") + f["issue"]}
                    for c in by["revise"] for f in (c.get("findings") or [{"issue": c.get("summary", "")}])]
        findings += [{"issue": f"[{c['channel']}, escalated] {c.get('summary', '')}"} for c in by["escalate"]]
        problems = [f"{c['channel']}: {c.get('reason', 'failed')}" for c in by["operational_error"]]
        problems += [f"{name}: not usable ({why})" for name, why in missing.items()]
        quorum = int(rule.get("quorum", 0)) or (total if panel else 1)
        enough = len(by["accept"]) >= quorum and (not panel or any(c.get("independent") for c in by["accept"]))
        count = f"{len(by['accept'])} of {total} reviewers accepted" + (
            f" ({names(by['accept'])})" if by["accept"] else "") + ("; " + "; ".join(problems) if problems else "")
        escalated = "; ".join(f"{c['channel']} escalated: {c.get('summary', '')}" for c in by["escalate"])
        if phase == "plan":
            if by["revise"]:
                self._replan_or_hold(task, findings, f"{len(by['revise'])} of {total} reviewers "
                                                     f"({names(by['revise'])}) asked for a different split")
            elif by["escalate"]:
                self._hold_plan(task, escalated, findings)
            elif enough:
                self._accept_plan(task, count)
            else:
                self._hold_plan(task, count, findings)
            return
        if by["revise"]:
            who = f"{len(by['revise'])} of {total} reviewers ({names(by['revise'])})" if panel else "the reviewer"
            self._rework_or_fail(task, findings, f"{who} asked for a revision")
        elif by["escalate"]:
            self._finalize(task, "escalate", escalated if panel else by["escalate"][0].get("summary", ""))
        elif not panel:
            self._finalize(task, "accept" if enough else "unavailable",
                           by["accept"][0].get("summary", "") if enough else "; ".join(problems))
        else:
            self._finalize(task, "accept" if enough else "unavailable", count)

    # ------------------------------------------------------------------- plan
    def _accept_plan(self, task: dict[str, Any], note: str) -> None:
        specs, budgets, why = self._split(task, task["result"], plan_paid=True)
        if why:      # cannot normally happen: the same check passed before the review
            self._hold_plan(task, f"the reviewed plan no longer fits: {why}", [])
            return
        self.store.event(task["run_id"], "plan_accepted", task["task_id"], note=note)
        self._materialize(task, task["result"], specs, budgets)

    def _replan_or_hold(self, task: dict[str, Any], findings: list[dict[str, Any]], reason: str) -> None:
        """Send a split back to the lead with the reviewers' findings, a limited number of times."""
        done = sum(1 for e in self.store.events(task["run_id"])
                   if e["task_id"] == task["task_id"] and e["kind"] == "plan_rework")
        if done < int(self.limits["max_plan_rework"]) and self.store.available(task["task_id"]) >= 1:
            substate = "synthesize" if self.store.children(task["task_id"]) else ""
            self.store.update_task(task["task_id"], status="ready", substate=substate,
                                   feedback=task["feedback"] + findings)
            self.store.event(task["run_id"], "plan_rework", task["task_id"], reason=reason, findings=len(findings))
        else:
            self._hold_plan(task, f"{reason}, and the lead has already replanned", findings)

    def _hold_plan(self, task: dict[str, Any], why: str, findings: list[dict[str, Any]]) -> None:
        """The reviewers did not pass the split. Nothing below it runs until a person decides."""
        self.store.update_task(task["task_id"], status="blocked", substate="plan_held",
                               feedback=task["feedback"] + findings, status_reason=(
            f"plan: {why}. No subtask has run. Read the plan and the findings (ro status, tools/show_plan.py), "
            f"then `ro resume <run> --approve-plan` to run it as proposed, or `--retry-blocked` to have the "
            f"lead plan again."))
        self.store.event(task["run_id"], "plan_held", task["task_id"], reason=why)

    def _finalize(self, task: dict[str, Any], verdict: str | None, note: str) -> None:
        """Execution is over. Record separately how far the result was accepted."""
        evidence = self._evidence_status(task)
        if verdict == "accept":
            acceptance = "accepted" if evidence in ("none", "admitted") else "review_required"
        elif verdict in ("escalate", "unavailable"):
            acceptance = "review_required"
        else:   # nobody reviewed it
            acceptance = "not_reviewed" if evidence in ("none", "admitted") else "review_required"
        if acceptance == "review_required" and evidence not in ("none", "admitted"):
            note = (note + " " if note else "") + f"evidence status: {evidence}"
        self.store.update_task(task["task_id"], status="succeeded", substate="", acceptance=acceptance,
                               status_reason=note)
        (self._task_dir(task) / "result.json").write_text(
            json.dumps({"task_id": task["task_id"], "acceptance": acceptance, "note": note,
                        "result": task["result"], "checks": self._round_checks(task)},
                       ensure_ascii=False, indent=1), encoding="utf-8")
        self.store.event(task["run_id"], "task_finished", task["task_id"], acceptance=acceptance, note=note)

    def _reports(self, tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """What a parent or a dependent step is told about finished tasks, failures included."""
        reports = []
        for item in tasks:
            result = item["result"] or {}
            checks = {c.get("citation"): c["status"] for c in self._round_checks(item) if c.get("citation")}
            reports.append({
                "id": item["spec"]["label"], "goal": item["goal"], "status": item["status"],
                "acceptance": item["acceptance"], "note": item["status_reason"],
                "summary": result.get("summary", ""), "result": (result.get("result") or "")[:6000],
                "claims": [{**claim, "evidence_check": checks.get(claim["citation"], "not checked")}
                           for claim in result.get("claims", [])],
                "unresolved": result.get("unresolved", [])})
        return reports

    # ------------------------------------------------------------------ close
    def _close(self, run_id: str, stop: str, planned: bool = False) -> dict[str, Any]:
        run = self.store.run(run_id)
        root = self.store.task(run["root_task_id"])
        if stop:
            status = "cancelled" if stop == "cancelled" else "deadline_exceeded"
        elif planned:
            status = "planned"          # the split is laid out and waits for `resume`
        elif root["status"] == "succeeded":
            status = "completed"
        elif root["status"] == "failed":
            status = "failed"
        else:
            status = "blocked"
        self.store.update_run(run_id, status=status)
        self.store.event(run_id, "run_closed", root["task_id"], status=status, acceptance=root["acceptance"])
        from .report import summarize, write_report   # local import: report reads the store only
        summary = summarize(self.store, run_id)
        write_report(self.store, run_id, summary)
        return summary
