"""The orchestrator: a bounded task tree with routing, budgets, verification and recovery.

All state decisions happen on the calling thread. Model calls run in a small thread pool
and only hand back a Result. Limits (depth, children, calls, attempts) are enforced here,
in code, and not left to the prompt.
"""
from __future__ import annotations

import dataclasses
import inspect
import json
import os
import re
import secrets
import subprocess
import tempfile
import threading
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from .adapters import Adapter, Request, Result
from .components import Evidence, Memory, Validator, claims_to_validator_record, normalize_quote, quote_sha256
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


def _write_json_atomic(target: Path, value: dict) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=target.parent,
                                         delete=False) as handle:
            tmp_path = Path(handle.name)
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp_path, target)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _claim_key(claim: dict) -> str | tuple[str, str]:
    return (str(claim.get("claim_id") or claim.get("id") or "")
            or (claim.get("citation", ""), normalize_quote(claim.get("quote"))))


def _quote_checks(rows: list[dict]) -> dict[str | tuple[str, str], dict]:
    """Most severe round check for each quote and claim ID. Later rows win ties."""
    checks = {}
    for row in rows:
        if row["kind"] != "evidport_check":
            continue
        keys: list[str | tuple[str, str]] = [(row.get("citation") or "", normalize_quote(row.get("quote")))]
        if row.get("claim_id"):
            keys.append(str(row["claim_id"]))
        for key in keys:
            previous = checks.get(key)
            if previous is None or _SEVERITY[row["status"]] >= _SEVERITY[previous["status"]]:
                checks[key] = row
    return checks


def evaluate_reviews(reviews: list[dict[str, Any]], routes: list[dict[str, Any]],
                     missing: dict[str, str], rule: dict[str, Any], *, panel: bool,
                     phase: str = "result", rework_rounds: int = 0) -> dict[str, Any]:
    """Combine blind reviewer verdicts with minor-only filtering and post-rework dissent quorum."""
    by = {status: [c for c in reviews if c["status"] == status]
          for status in ("accept", "revise", "escalate", "operational_error")}

    def names(group: list[dict[str, Any]]) -> str:
        return ", ".join(c["channel"] + ("" if c.get("independent", True) else " [did the work]")
                         for c in group)

    total = len(routes) + len(missing)
    blocking_revise: list[dict[str, Any]] = []
    minor_revise: list[dict[str, Any]] = []
    for item in by["revise"]:
        raw = item.get("findings") or []
        if not raw or any(f.get("severity", "blocking") != "minor" for f in raw):
            blocking_revise.append(item)
        else:
            minor_revise.append(item)
    rework_on_minor = bool(rule.get("rework_on_minor", False))
    effective_revise = by["revise"] if rework_on_minor else blocking_revise
    effective_accept = by["accept"] if rework_on_minor else (by["accept"] + minor_revise)
    blocking_findings: list[dict[str, Any]] = []
    minor_findings: list[dict[str, Any]] = []
    for item in reviews:
        for finding in item.get("findings") or []:
            sev = finding.get("severity", "blocking")
            entry = {"severity": sev, "channel": item["channel"],
                     "issue": (f"[{item['channel']}] " if panel else "") + finding["issue"]}
            if sev == "minor":
                minor_findings.append(entry)
            elif item in effective_revise:
                blocking_findings.append(entry)
        if item in effective_revise and not (item.get("findings") or []):
            blocking_findings.append({"severity": "blocking", "channel": item["channel"],
                                      "issue": (f"[{item['channel']}] " if panel else "") + item.get("summary", "")})
    feedback = [{"severity": f.get("severity", "blocking"),
                 "issue": (f"[{c['channel']}] " if panel else "") + f["issue"]}
                for c in effective_revise
                for f in (c.get("findings") or [{"severity": "blocking", "issue": c.get("summary", "")}])]
    feedback += [{"severity": "blocking", "issue": f"[{c['channel']}, escalated] {c.get('summary', '')}"}
                 for c in by["escalate"]]
    problems = [f"{c['channel']}: {c.get('reason', 'failed')}" for c in by["operational_error"]]
    problems += [f"{name}: not usable ({why})" for name, why in missing.items()]
    quorum = (int(rule.get("quorum", 0)) or total) if panel else 1
    independent_ok = (not panel) or any(c.get("independent") for c in effective_accept)
    enough = len(effective_accept) >= quorum and independent_ok
    count = f"{len(effective_accept)} of {total} reviewers accepted" + (
        f" ({names(effective_accept)})" if effective_accept else "") + ("; " + "; ".join(problems) if problems else "")
    if minor_revise and not rework_on_minor:
        count += f"; minor notes from {names(minor_revise)}"
    escalated = "; ".join(f"{c['channel']} escalated: {c.get('summary', '')}" for c in by["escalate"])
    majority_quorum = bool(rule.get("majority_quorum", False))
    dissent_after = int(rule.get("dissent_quorum_after_rework", 0))
    dissent_allowed = majority_quorum or (dissent_after > 0 and rework_rounds >= dissent_after)
    if phase == "plan":
        if effective_revise:
            verdict = "revise"
            note = f"{len(effective_revise)} of {total} reviewers ({names(effective_revise)}) asked for a different split"
        elif by["escalate"]:
            verdict, note = "escalate", escalated
        elif enough:
            verdict, note = "accept", count
        else:
            verdict, note = "unavailable", count
    elif effective_revise:
        if panel and not by["escalate"] and dissent_allowed and enough:
            verdict = "accept_with_dissent"
            note = f"{count}; dissent from {names(effective_revise)}"
        else:
            who = f"{len(effective_revise)} of {total} reviewers ({names(effective_revise)})" if panel else "the reviewer"
            verdict, note = "revise", f"{who} asked for a revision"
    elif by["escalate"]:
        verdict = "escalate"
        note = escalated if panel else by["escalate"][0].get("summary", "")
    elif not panel:
        verdict = "accept" if enough else "unavailable"
        if enough:
            note = effective_accept[0].get("summary", "")
            if minor_revise and not rework_on_minor:
                note = (note + "; " if note else "") + "minor findings noted"
        else:
            note = "; ".join(problems)
    else:
        verdict = "accept" if enough else "unavailable"
        note = count
    return {
        "verdict": verdict, "note": note, "quorum": quorum, "total": total,
        "accept_count": len(effective_accept), "independent_accept": independent_ok, "enough": enough,
        "verdicts": {c["channel"]: c["status"] for c in reviews}, "unusable": missing,
        "blocking_revise": blocking_revise, "minor_revise": minor_revise,
        "effective_revise": effective_revise, "effective_accept": effective_accept,
        "blocking_findings": blocking_findings, "minor_findings": minor_findings,
        "feedback": feedback, "escalated": escalated,
    }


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
        self.review_cost = self._review_cost(0, "result")
        self._procs: dict[str, subprocess.Popen] = {}
        self._procs_lock = threading.Lock()

    def _review_cost(self, depth: int = 0, phase: str = "result", tier: str | None = None) -> int:
        try:        # calls one review takes: 1, or one per reviewer when cross-validating
            return len(self.router.review_panel("", depth=depth, phase=phase, tier=tier)[0])
        except RoutingError:
            return 1

    # ------------------------------------------------------------------ create
    def create_run(self, spec: dict[str, Any]) -> str:
        if not spec.get("task_type"):
            spec = {**spec, "task_type": "manage"}    # the root is the lead unless told otherwise
        spec = normalize_spec(spec)
        spec["tier"] = spec["tier"] or self.config["default_tier"]
        if spec["tier"] not in self.config["tiers"]:
            raise EngineError(f"unknown tier {spec['tier']!r}; configured tiers: {sorted(self.config['tiers'])}")
        raw_workdir = spec["workdir"] or os.getcwd()
        if on_cloud_drive(raw_workdir):
            raise EngineError("the working directory may not be on the Google Drive volume (D:)")
        spec["workdir"] = str(Path(raw_workdir).resolve())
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
                        # Tasks that may write share one working directory, so only one of them
                        # works at a time. Reviews and read-only tasks still run alongside.
                        if any(role not in _REVIEW_ROLES and self._may_write(task_id)
                               for task_id, _, role in inflight.values()):
                            ready = [t for t in ready if t["status"] != "ready"
                                     or t["spec"]["access"] != "workspace-write"]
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
               approve_plan: bool = False, accept_rejected: bool = False) -> dict[str, Any]:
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
                    self._overrule_blockers(task, "plan")
                    self.store.event(run_id, "plan_approved_by_person", task["task_id"])
                    self._materialize(task, task["result"], specs, budgets)
        if accept_rejected:
            self._accept_rejected(run_id)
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
            # The attempt count is not reset: it numbers the review rounds, and a new version must
            # get a new round, or the verdicts on an old version would be taken for verdicts on it.
            self.store.update_task(task["task_id"], acceptance="none", status_reason="", **fields)
            self.store.event(run_id, "failed_retry_approved", task["task_id"], **fields)
            requeued.add(task["task_id"])

    def _accept_rejected(self, run_id: str) -> None:
        """Promote reviewer-rejected tasks to accepted_with_dissent after human review, never bypassing EvidPort."""
        accepted_ids: set[str] = set()
        for task in reversed(self.store.tasks(run_id)):
            if task["status"] != "failed" or task["acceptance"] != "rejected":
                continue
            if not (isinstance(task["result"], dict) and task["result"].get("action") == "complete"):
                raise EngineError(f"task {task['task_id']} has no completed result to accept")
            self._finalize(task, "accept_with_dissent", "accepted by person over reviewer rejection",
                           refuse_rejected=True)
            self._overrule_blockers(task, "result")
            self.store.event(run_id, "rejected_accepted_by_person", task["task_id"])
            accepted_ids.add(task["task_id"])
        if accepted_ids:
            for task in reversed(self.store.tasks(run_id)):
                if task["status"] == "failed" and task["task_id"] not in accepted_ids:
                    children = self.store.children(task["task_id"])
                    if children and any(c["task_id"] in accepted_ids for c in children):
                        self.store.update_task(task["task_id"], status="ready", substate="synthesize",
                                               acceptance="none", status_reason="")

    # --------------------------------------------------------- loop internals
    def _may_write(self, task_id: str) -> bool:
        return self.store.task(task_id)["spec"]["access"] == "workspace-write"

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
        tier = task["spec"].get("tier")
        mode = self._tier(task["spec"]).get("plan", self.config["routing"]["review"].get("plan", "none"))
        return self._review_cost(task["depth"], "plan", tier=tier) if mode == "all" or (mode == "root" and task["depth"] == 0) else 0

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
        tier = task["spec"].get("tier")
        reserve = 1 + (self._review_cost(task["depth"], tier=tier) if self._needs_review(task) else 0)   # its own synthesis and review
        reserve += 0 if plan_paid else self._plan_cost(task)                   # and the review of the split
        if self.store.available(task["task_id"]) - pending_call - reserve < 1:
            return False, "not enough call budget left"
        return True, ""

    def _subtask_budget(self, task: dict[str, Any], pending_call: int) -> tuple[int, list[str], int]:
        """Calls this task could hand to subtasks, the task types that are reviewed, and how many
        calls one review takes."""
        tier = task["spec"].get("tier")
        reserve = 1 + (self._review_cost(task["depth"], tier=tier) if self._needs_review(task) else 0) + self._plan_cost(task)
        spare = self.store.available(task["task_id"]) - pending_call - reserve
        return max(spare, 0), list(self.config["review"]["task_types"]), self._review_cost(task["depth"] + 1, tier=tier)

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
            escalation = task["rework_rounds"] if self.config["effort"].get("escalate_on_rework", False) else 0
            route = self.router.route_task(task["task_type"], escalation=escalation,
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
        common = dict(max_depth=int(self.limits["max_depth"]),
                      delegation=self._delegation(task, pending_call=1),
                      max_children=int(self.limits["max_children"]),
                      task_types=self.router.task_types(), memory=memory, evidence=evidence,
                      playbook=self._playbook(task["task_type"]), dependencies=needs,
                      children=children, budget=self._subtask_budget(task, pending_call=1),
                      previous=self._previous_output(task))
        cold_prompt = work_prompt(task, **common, warm=False)
        session_id = self._warm_session_id(task, route)
        prompt = work_prompt(task, **common, warm=True) if session_id else cold_prompt
        job = self._launch(task, role, route, prompt, self.work_schema, task["spec"]["access"],
                           resume_session_id=session_id,
                           fallback_prompt=cold_prompt if session_id else None)
        self.store.update_task(task["task_id"], status="running", exec_attempts=task["exec_attempts"] + 1)
        return job

    def _warm_session_id(self, task: dict[str, Any], route: dict[str, Any]) -> str | None:
        """Session id for warm rework continuation when channel and model match and no classifier fallback ran."""
        if not self.limits.get("warm_rework", True) or not task["feedback"]:
            return None
        done = [a for a in self.store.attempts(task_id=task["task_id"])
                if a["role"] not in _REVIEW_ROLES and a["status"] == "succeeded"]
        if not done:
            return None
        last = done[-1]
        actual = last["actual"] or {}
        session_id = actual.get("session_id")
        if not isinstance(session_id, str) or not session_id.strip():
            return None
        if last["channel"] != route["channel"] or last["model_requested"] != route["model"]:
            return None
        if actual.get("model_mismatch"):
            return None
        return session_id

    @staticmethod
    def _previous_output(task: dict[str, Any]) -> dict[str, Any] | None:
        """What this task last produced, when it is being done again because of findings. A stored
        result together with findings means a result or a plan was sent back; a call that merely
        failed leaves no result, and an accepted plan is cleared once its subtasks exist."""
        result = task["result"]
        return result if isinstance(result, dict) and task["feedback"] else None   # findings are cleared once answered

    def _launch(self, task: dict[str, Any], role: str, route: dict[str, Any], prompt: str,
                schema: dict[str, Any], access: str, *, resume_session_id: str | None = None,
                fallback_prompt: str | None = None) -> tuple[str, str, Callable[[], Result]]:
        out_dir = self._task_dir(task) / f"a{len(self.store.attempts(task_id=task['task_id'])) + 1}_{role}"
        attempt_id = self.store.insert_attempt(task, role, route, str(out_dir))
        self.store.event(task["run_id"], "attempt_started", task["task_id"], attempt_id, role=role, route=route,
                         warm_resume=bool(resume_session_id))
        request = Request(prompt=prompt, schema=schema, model=route["model"], effort=route["effort"],
                          effort_param=route["effort_param"], access=access,
                          workdir=task["spec"]["workdir"], out_dir=str(out_dir),
                          timeout_s=int(self.limits["call_timeout_s"]),
                          on_process=lambda process: self._register(attempt_id, process),
                          resume_session_id=resume_session_id)
        adapter = self.adapters[route["channel"]]

        def invoke(req: Request) -> Result:
            try:
                return adapter.run(req)
            except Exception as error:  # an adapter bug must not take the whole run down
                return Result(ok=False, error=f"adapter raised {error!r}", kind="exit")

        def call() -> Result:
            res = invoke(request)
            fallback = bool(not res.ok and resume_session_id and fallback_prompt is not None)
            if fallback:
                self.store.event(task["run_id"], "warm_resume_fallback", task["task_id"], attempt_id,
                                 session_id=resume_session_id, error=res.error[:300])
                cold_req = dataclasses.replace(request, prompt=fallback_prompt, resume_session_id=None,
                                               out_dir=str(out_dir / "cold_fallback"))
                cold_res = invoke(cold_req)
                costs = [c for c in (res.cost_usd, cold_res.cost_usd) if c is not None]
                seconds = round((res.duration_s or 0.0) + (cold_res.duration_s or 0.0), 2)
                res = dataclasses.replace(cold_res, duration_s=seconds,
                                          cost_usd=sum(costs) if costs else None)
            return dataclasses.replace(res, actual={**(res.actual or {}), "physical_calls": 2 if fallback else 1,
                                                    "warm_attempted": bool(resume_session_id), "warm_fallback": fallback})
        return attempt_id, role, call

    # ----------------------------------------------------------------- review
    @staticmethod
    def _phase(task: dict[str, Any]) -> str:
        return "plan" if task["substate"].startswith("plan_review") else "result"

    def _review_state(self, task: dict[str, Any]) -> tuple[list[dict[str, Any]], set[str],
                                                           list[dict[str, Any]], dict[str, str]]:
        """For what is now under review (a result or a plan): reviewers still to start, channels
        with a review in flight, the whole panel, and configured reviewers that cannot be used."""
        phase = self._phase(task)
        kind, role, _ = _PHASES[phase]
        round_no = task["exec_attempts"]
        routes, missing = self.router.review_panel(self._executor_channel(task), depth=task["depth"],
                                                   phase=phase, tier=task["spec"].get("tier"))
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
        schema = REVIEW_SCHEMA if role in _REVIEW_ROLES else self.work_schema
        problems = check_schema(result.data, schema) if result.ok and not stop else []
        if stop or result.kind == "cancelled":
            status = "cancelled"
        elif not result.ok:
            status = result.kind if result.kind in ("timeout", "missing", "parse") else "failed"
        else:
            status = "invalid_output" if problems else "succeeded"
        if problems:
            record["error"] = "; ".join(problems[:6])
        verdict = None
        if status == "succeeded":
            verdict = result.data["verdict" if role in _REVIEW_ROLES else "action"]
        elif role in _REVIEW_ROLES:
            verdict = "operational_error"
        with self.store.transaction():
            self.store.update_attempt(attempt_id, status=status, **record)
            attempt = self.store.attempt(attempt_id)
            self.store.record_call_outcome(attempt, task, verdict)
        if status == "cancelled":
            self._set_cancelled(task, stop or result.error or status)
            return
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
        tier = parent.get("tier")
        reserve = 1 + (self._review_cost(task["depth"], tier=tier) if self._needs_review(task) else 0)
        reserve += 0 if plan_paid else self._plan_cost(task)
        pool = self.store.available(task["task_id"]) - reserve
        base, extra = divmod(pool, len(specs))
        budgets = [base + (1 if i < extra else 0) for i in range(len(specs))]
        child = {"depth": task["depth"] + 1}
        child_review = self._review_cost(task["depth"] + 1, tier=tier)
        need = [1 + (child_review if self._needs_review(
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

    def _evidence_check(self, citation: str, quote: str, *, refresh: bool = False) -> dict[str, Any]:
        check = self.evidence.check
        try:
            inspect.signature(check).bind(citation, quote, refresh=refresh)
        except TypeError:  # Older adapters expose only the two positional arguments.
            return check(citation, quote)
        return check(citation, quote, refresh=refresh)

    def _claim_check(self, claim: dict, *, refresh: bool) -> dict[str, Any]:
        citation, quote = str(claim["citation"]), str(claim.get("quote") or "")
        if self.evidence.enabled:
            verdict = self._evidence_check(citation, quote, refresh=refresh)
        else:
            verdict = {"status": "operational_error",
                       "reason": "no EvidPort store is configured, so the citation was not checked"}
        claim_id = str(claim.get("claim_id") or claim.get("id") or "")
        return {**verdict, "claim": str(claim.get("text") or ""), "citation": citation, "quote": quote,
                "quote_sha256": verdict.get("quote_sha256") or quote_sha256(quote),
                "admission_route": verdict.get("admission_route"),
                "review_id": verdict.get("review_id"), **({"claim_id": claim_id} if claim_id else {})}

    def check_artifact(self, *, claims: list[dict[str, Any]], records: list[str] = (),
                       require_evidence: bool = False, refresh: bool = False,
                       auto_validator_record: bool | None = None, summary: str = "",
                       out_dir: str | Path | None = None,
                       workdir: str | Path | None = None) -> dict[str, Any]:
        """Run deterministic Stage-4 checks (EvidPort per cited claim, Validator per record)."""
        checks: list[dict[str, Any]] = []
        findings: list[dict[str, Any]] = []

        def add(kind: str, status: str, detail: dict[str, Any]) -> None:
            checks.append({"kind": kind, "status": status, "detail": detail})

        cited = [c for c in claims if str(c.get("citation") or "").strip()]
        for claim in claims:
            text, citation = str(claim.get("text") or ""), str(claim.get("citation") or "")
            if not citation.strip():
                add("claim", "rejected", {"claim": text, "reason": "claim without a citation"})
                findings.append({"severity": "blocking", "source": "claim",
                                 "issue": f"Claim without a citation: {text[:200]!r}. Cite a listed "
                                          f"passage or move it to unresolved."})
        for claim in cited:
            verdict = self._claim_check(claim, refresh=refresh)
            add("evidport_check", verdict["status"], verdict)
            if verdict["status"] == "rejected":
                hint = f" Stored text that could be meant: {verdict['suggested_quotes']}" \
                    if verdict.get("suggested_quotes") else ""
                findings.append({"severity": "blocking", "source": "evidport",
                                 "issue": f"Citation {claim['citation']} rejected: {verdict.get('reason', '')}.{hint}"})
        if require_evidence and not cited:
            add("claim", "rejected", {"reason": "the task requires cited evidence; no claim carries a citation"})
            findings.append({"severity": "blocking", "source": "claim",
                             "issue": "This task requires cited evidence, but no claim carries a citation."})
        val_dir = Path(out_dir) if out_dir else (Path(self.config["state_dir"]) / "gates" / "validator")
        auto_use = (auto_validator_record if auto_validator_record is not None
                    else self.config["validator"].get("auto_from_claims", False))
        inputs = [(path, {}) for path in records]
        if auto_use and cited:
            if self.validator.enabled:
                val_dir.mkdir(parents=True, exist_ok=True)
                fd, raw_auto = tempfile.mkstemp(prefix="auto_claims_", suffix=".record.json", dir=str(val_dir))
                os.close(fd)
                auto_path = Path(raw_auto)
                record = claims_to_validator_record(cited, evidence=self.evidence if self.evidence.enabled else None,
                                                    profile=self.config["validator"]["profile"], summary=summary)
                _write_json_atomic(auto_path, record)
                inputs.append((str(auto_path), {"auto_generated": True}))
            else:
                inputs.append(("auto_claims.record.json", {"auto_generated": True}))
        for path, metadata in inputs:
            if not self.validator.enabled:
                add("validator", "operational_error", {"record": path, **metadata, "reason": "Validator is not enabled"})
                continue
            validate = self.validator.validate
            target_fn = validate.side_effect if callable(getattr(validate, "side_effect", None)) else validate
            if workdir is not None and "workdir" in inspect.signature(target_fn).parameters:
                verdict = validate(path, str(val_dir), workdir=workdir)
            else:
                verdict = validate(path, str(val_dir))
            add("validator", verdict["status"], {**verdict, **metadata})
            if verdict["status"] == "rejected":
                findings.append({"severity": "blocking", "source": "validator",
                                 "issue": f"Validator rejected {path}: {verdict['findings'][:5]}"})
            elif verdict["status"] == "operational_error" and any(
                f.get("code") == "REFERENCE_STANDARD_MISSING" for f in verdict.get("findings") or []
            ):
                findings.append({"severity": "blocking", "source": "validator",
                                 "issue": f"Validator error for {path}: {verdict['findings'][0]['message']}"})
        statuses = [c["status"] for c in checks]
        evidence_status = max(statuses, key=_SEVERITY.__getitem__) if statuses else "none"
        flat_checks = [{"kind": c["kind"], "status": c["status"], **c["detail"]} for c in checks]
        return {"evidence_status": evidence_status, "checks": flat_checks, "raw_checks": checks,
                "findings": findings}

    def run_panel(self, *, goal: str, result: dict[str, Any], acceptance: list[str] = (),
                  inputs: list[str] = (), checks: list[dict[str, Any]] = (),
                  executor: str = "external", workdir: str | None = None,
                  out_dir: str | Path | None = None,
                  panel_mode: str | None = None,
                  tier: str | None = None,
                  rework_rounds: int = 0) -> dict[str, Any]:
        """Run one blind parallel cross-model review round without an auto-rework loop."""
        if isinstance(rework_rounds, bool) or int(rework_rounds) < 0:
            raise EngineError("rework_rounds must be >= 0")
        rework_rounds = int(rework_rounds)
        tiers = self.config.get("tiers") or {}
        if tier is not None and tier not in tiers:
            raise EngineError(f"unknown tier {tier!r}; configured tiers: {sorted(tiers)}")
        raw_workdir = workdir or os.getcwd()
        if on_cloud_drive(raw_workdir):
            raise EngineError("the working directory may not be on the Google Drive volume (D:)")
        resolved_workdir = str(Path(raw_workdir).resolve())
        if on_cloud_drive(resolved_workdir):
            raise EngineError("the working directory may not be on the Google Drive volume (D:)")
        gate_id = "g" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + secrets.token_hex(2)
        folder = Path(out_dir) if out_dir else (Path(self.config["state_dir"]) / "gates" / gate_id)
        folder.mkdir(parents=True, exist_ok=True)
        rule = self.router.review_rule(tier)
        routes, missing = self.router.review_panel(executor, depth=0, phase="result",
                                                   mode_override=panel_mode, tier=tier)
        is_panel = self.router.panel_mode(depth=0, phase="result",
                                          mode_override=panel_mode, tier=tier) == "all"
        synthetic = {"task_id": gate_id, "depth": 0,
                     "spec": {"goal": goal, "task_type": "review", "access": "read-only",
                              "workdir": resolved_workdir, "acceptance": list(acceptance), "inputs": list(inputs)}}
        prompt = review_prompt(synthetic, max_depth=int(self.limits["max_depth"]), result=result,
                               checks=list(checks), executor=executor or "external")

        def run_one(route: dict[str, Any]) -> tuple[dict[str, Any], Result]:
            c_dir = folder / f"review_{route['channel']}"
            req = Request(prompt=prompt, schema=REVIEW_SCHEMA, model=route["model"], effort=route["effort"],
                          effort_param=route["effort_param"], access="read-only", workdir=resolved_workdir,
                          out_dir=str(c_dir), timeout_s=int(self.limits["call_timeout_s"]))
            try:
                res = self.adapters[route["channel"]].run(req)
            except Exception as error:
                res = Result(ok=False, error=f"adapter raised {error!r}", kind="exit")
            return route, res

        reviews: list[dict[str, Any]] = []
        detailed: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=max(1, len(routes))) as pool:
            for route, res in pool.map(run_one, routes):
                problems = [] if not res.ok else check_schema(res.data, REVIEW_SCHEMA)
                if not res.ok or problems:
                    err = "; ".join(problems[:6]) if problems else res.error
                    reviews.append({"channel": route["channel"], "independent": route["independent"],
                                    "status": "operational_error",
                                    "reason": f"the review call did not complete: {err}"})
                    detailed.append({"channel": route["channel"], "model": route["model"],
                                     "effort": route["effort"], "independent": route["independent"],
                                     "verdict": "operational_error", "summary": "", "findings": [],
                                     "error": err, "seconds": round(res.duration_s, 2),
                                     "session_id": (res.actual or {}).get("session_id"),
                                     "cost_usd": res.cost_usd})
                else:
                    data = res.data
                    reviews.append({"channel": route["channel"], "independent": route["independent"],
                                    "status": data["verdict"], "summary": data["summary"],
                                    "findings": data["findings"]})
                    detailed.append({"channel": route["channel"], "model": route["model"],
                                     "effort": route["effort"], "independent": route["independent"],
                                     "verdict": data["verdict"], "summary": data["summary"],
                                     "findings": data["findings"], "error": "",
                                     "seconds": round(res.duration_s, 2),
                                     "session_id": (res.actual or {}).get("session_id"),
                                     "cost_usd": res.cost_usd})
        evaluated = evaluate_reviews(reviews, routes, missing, rule,
                                     panel=is_panel, phase="result", rework_rounds=rework_rounds)
        dissent_channels = ({c["channel"] for c in evaluated["effective_revise"]}
                            if evaluated["verdict"] == "accept_with_dissent" else set())
        payload = {
            "gate_id": gate_id, "verdict": evaluated["verdict"], "note": evaluated["note"],
            "panel_mode": "all" if is_panel else "single",
            "tier": tier or self.config.get("default_tier", "standard"),
            "executor": executor,
            "rework_rounds": rework_rounds,
            "quorum": evaluated["quorum"], "accept_count": evaluated["accept_count"],
            "independent_accept": evaluated["independent_accept"],
            "verdicts": evaluated["verdicts"], "unusable": missing,
            "blocking_findings": evaluated["blocking_findings"],
            "minor_findings": evaluated["minor_findings"],
            "dissenting_reviews": [r for r in detailed if r["channel"] in dissent_channels],
            "reviews": detailed, "out_dir": str(folder),
        }
        (folder / "panel.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        return payload

    def run_gate(self, *, goal: str, result: dict[str, Any], acceptance: list[str] = (),
                 inputs: list[str] = (), records: list[str] = (), require_evidence: bool = False,
                 executor: str = "external", workdir: str | None = None,
                 out_dir: str | Path | None = None, panel_mode: str | None = None,
                 tier: str | None = None,
                 panel_on_rejected: bool = False, auto_validator_record: bool | None = None,
                 rework_rounds: int = 0) -> dict[str, Any]:
        """Run Stage 4 (EvidPort + Validator) followed by Stage 5 (blind panel) in one shot."""
        if isinstance(rework_rounds, bool) or int(rework_rounds) < 0:
            raise EngineError("rework_rounds must be >= 0")
        rework_rounds = int(rework_rounds)
        tiers = self.config.get("tiers") or {}
        if tier is not None and tier not in tiers:
            raise EngineError(f"unknown tier {tier!r}; configured tiers: {sorted(tiers)}")
        gate_id = "g" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + secrets.token_hex(2)
        folder = Path(out_dir) if out_dir else (Path(self.config["state_dir"]) / "gates" / gate_id)
        folder.mkdir(parents=True, exist_ok=True)
        ev = self.check_artifact(claims=result.get("claims") or [], records=records, refresh=True,
                                 auto_validator_record=auto_validator_record, summary=result.get("summary", ""),
                                 require_evidence=require_evidence, out_dir=folder / "validator",
                                 workdir=workdir)
        ev_status = ev["evidence_status"]
        ev_block = {"evidence_status": ev_status, "checks": ev["checks"], "findings": ev["findings"]}
        if ev_status == "rejected" and not panel_on_rejected:
            payload = {
                "gate_id": gate_id, "overall": "rejected", "evidence_status": ev_status,
                "rework_rounds": rework_rounds,
                "evidence": ev_block, "evidence_checks": ev["checks"], "panel": None,
                "blocking_findings": ev["findings"], "minor_findings": [], "out_dir": str(folder),
            }
            (folder / "gate.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
            return payload
        panel_res = self.run_panel(goal=goal, result=result, acceptance=acceptance, inputs=inputs,
                                   checks=ev["checks"], executor=executor, workdir=workdir,
                                   out_dir=folder, panel_mode=panel_mode, tier=tier,
                                   rework_rounds=rework_rounds)
        if (result.get("claims") or []) or records:
            ev = self.check_artifact(claims=result.get("claims") or [], records=records, refresh=True,
                                     auto_validator_record=auto_validator_record, summary=result.get("summary", ""),
                                     require_evidence=require_evidence, out_dir=folder / "validator_post_panel",
                                     workdir=workdir)
            ev_status = ev["evidence_status"]
            ev_block = {"evidence_status": ev_status, "checks": ev["checks"], "findings": ev["findings"]}
        p_verdict = panel_res["verdict"]
        if ev_status == "rejected":
            overall = "rejected"
        elif p_verdict == "revise":
            overall = "revise"
        elif p_verdict == "accept":
            overall = "accepted" if ev_status in ("none", "admitted") else "review_required"
        elif p_verdict == "accept_with_dissent":
            overall = "accepted_with_dissent" if ev_status in ("none", "admitted") else "review_required"
        else:
            overall = "review_required"
        payload = {
            "gate_id": gate_id, "overall": overall, "evidence_status": ev_status,
            "rework_rounds": rework_rounds,
            "evidence": ev_block, "evidence_checks": ev["checks"], "panel": panel_res,
            "blocking_findings": ev["findings"] + panel_res["blocking_findings"],
            "minor_findings": panel_res["minor_findings"], "out_dir": str(folder),
        }
        (folder / "gate.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        return payload

    def _verify(self, task: dict[str, Any], *, auto_validator_record: bool | None = None) -> None:
        """Deterministic checks on a finished result: EvidPort per cited claim, Validator per record."""
        run_id, task_id, spec, result = task["run_id"], task["task_id"], task["spec"], task["result"]
        round_no = task["exec_attempts"]
        if auto_validator_record is None:
            auto_validator_record = spec["validator"].get("auto_from_claims") or None
        checked = self.check_artifact(claims=result["claims"], records=spec["validator"]["records"],
                                      auto_validator_record=auto_validator_record,
                                      summary=result.get("summary", ""),
                                      require_evidence=spec["evidence"]["required"],
                                      out_dir=self._task_dir(task) / "validator",
                                      workdir=spec.get("workdir"))
        for item in checked["raw_checks"]:
            self.store.add_check(run_id, task_id, item["kind"], item["status"],
                                 {**item["detail"], "round": round_no})
        findings = [{"issue": f["issue"]} for f in checked["findings"]]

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
            # Keep the last findings with the task: if a person later approves another try
            # (resume --retry-failed), that attempt must be told what was wrong.
            self.store.update_task(task["task_id"], feedback=task["feedback"] + findings)
            self._fail(task, f"{reason}; no rework left", acceptance="rejected")

    def _finish_review(self, task: dict[str, Any], attempt_id: str, role: str, status: str, result: Result,
                       error: str) -> None:
        kind = "plan_review" if role == "plan_reviewer" else "review"
        attempt = self.store.attempt(attempt_id)
        detail = {"channel": attempt["channel"], "independent": (attempt["route"] or {}).get("independent", True),
                  "round": task["exec_attempts"]}
        if status != "succeeded":
            self.store.add_check(task["run_id"], task["task_id"], kind, "operational_error",
                                 {**detail, "reason": f"the review call did not complete: {error}"})
        else:
            verdict = result.data
            with self.store.transaction():
                self.store.add_check(task["run_id"], task["task_id"], kind, verdict["verdict"],
                                     {**detail, "summary": verdict["summary"], "findings": verdict["findings"]})
                for i, finding in enumerate(verdict["findings"]):
                    self.store.record_review_finding(f"{attempt_id}.f{i + 1}", task["run_id"], task["task_id"],
                                                     attempt_id, task["exec_attempts"], self._phase(task),
                                                     detail["channel"], detail["independent"],
                                                     finding["severity"], finding["issue"])
        self._conclude_review(task)

    def _overrule_blockers(self, task: dict, phase: str) -> None:
        channels = [c["channel"] for c in self._round_checks(task) if c["kind"] == _PHASES[phase][0]
                    and c["status"] in ("revise", "escalate")]
        self.store.adjudicate_findings(task["task_id"], task["exec_attempts"], phase, channels, "overruled")

    def _conclude_review(self, task: dict[str, Any]) -> None:
        """Once every reviewer has answered or dropped out, combine the verdicts.

        One blocking request for revision sends the work (or the plan) back with every reviewer's
        findings; after rework, a quorum with at least one independent reviewer may accept with
        dissent recorded. One escalation hands it to a person."""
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
        tier = task["spec"].get("tier")
        rule = self.router.review_rule(tier)
        panel = self.router.panel_mode(depth=task["depth"], phase=phase, tier=tier) == "all"
        reviews = [c for c in self._round_checks(task) if c["kind"] == kind]
        ev = evaluate_reviews(reviews, routes, missing, rule, panel=panel, phase=phase,
                              rework_rounds=task["rework_rounds"])
        if ev["verdict"] in ("revise", "accept_with_dissent") or (phase == "plan" and ev["verdict"] == "escalate"):
            channels = [review["channel"] for review in ev["effective_revise"]]
            if phase == "plan":
                channels.extend(c["channel"] for c in reviews if c["status"] == "escalate")
            adjudication = "overruled" if ev["verdict"] == "accept_with_dissent" else "upheld"
            self.store.adjudicate_findings(task["task_id"], task["exec_attempts"], phase, channels, adjudication)
        self.store.event(task["run_id"], f"{kind}_concluded", task["task_id"],
                         verdicts=ev["verdicts"], unusable=missing)
        if ev["minor_revise"] and not rule.get("rework_on_minor", False):
            self.store.event(task["run_id"], "minor_revise_noted", task["task_id"],
                             channels=[c["channel"] for c in ev["minor_revise"]])
        if phase == "plan":
            if ev["verdict"] == "revise":
                self._replan_or_hold(task, ev["feedback"], ev["note"])
            elif ev["verdict"] == "escalate":
                self._hold_plan(task, ev["note"], ev["feedback"])
            elif ev["verdict"] == "accept":
                self._accept_plan(task, ev["note"])
            else:
                self._hold_plan(task, ev["note"], ev["feedback"])
            return
        if ev["verdict"] == "revise":
            self._rework_or_fail(task, ev["feedback"], ev["note"])
        elif ev["verdict"] == "accept_with_dissent":
            self.store.update_task(task["task_id"], feedback=ev["feedback"])
            task = self.store.task(task["task_id"])
            self.store.event(task["run_id"], "accepted_with_dissent", task["task_id"],
                             dissenting=[c["channel"] for c in ev["effective_revise"]])
            self._finalize(task, "accept_with_dissent", ev["note"])
        elif ev["verdict"] == "escalate":
            self._finalize(task, "escalate", ev["note"])
        else:
            self._finalize(task, ev["verdict"], ev["note"])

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

    def _refresh_claim_checks(self, task: dict[str, Any]) -> None:
        if not self.evidence.enabled:
            return
        previous = {_claim_key(c): c for c in self._round_checks(task) if c["kind"] == "evidport_check"}
        for claim in (task.get("result") or {}).get("claims", []):
            if not str(claim.get("citation") or "").strip():
                continue
            fresh = self._claim_check(claim, refresh=True)
            key = _claim_key(claim)
            old = previous.get(key, {})
            if fresh != {k: v for k, v in old.items() if k not in ("kind", "refreshed")}:
                self.store.add_check(task["run_id"], task["task_id"], "evidport_check", fresh["status"],
                                     {**fresh, "round": task["exec_attempts"], "refreshed": True})
                previous[key] = fresh

    def _finalize(self, task: dict[str, Any], verdict: str | None, note: str, *, refuse_rejected: bool = False) -> None:
        """Execution is over. Record separately how far the result was accepted."""
        self._refresh_claim_checks(task)
        evidence = self._evidence_status(task)
        if evidence == "rejected":
            if refuse_rejected:
                raise EngineError(f"cannot accept {task['task_id']}: deterministic evidence check rejected it")
            self._fail(task, (note + " " if note else "") + "evidence status: rejected", acceptance="rejected")
            return
        if verdict == "accept":
            acceptance = "accepted" if evidence in ("none", "admitted") else "review_required"
        elif verdict == "accept_with_dissent":
            acceptance = "accepted_with_dissent" if evidence in ("none", "admitted") else "review_required"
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
            checks = _quote_checks(self._round_checks(item))
            claims = []
            for claim in result.get("claims", []):
                matched = checks.get(_claim_key(claim), {})
                claims.append({**claim, "evidence_check": matched.get("status", "not checked"),
                               "quote_sha256": matched.get("quote_sha256") or quote_sha256(claim.get("quote")),
                               "admission_route": matched.get("admission_route"), "review_id": matched.get("review_id")})
            reports.append({
                "id": item["spec"]["label"], "goal": item["goal"], "status": item["status"],
                "acceptance": item["acceptance"], "note": item["status_reason"],
                "summary": result.get("summary", ""), "result": (result.get("result") or "")[:6000],
                "claims": claims,
                "unresolved": result.get("unresolved", [])})
        return reports

    def record_run(self, run_id: str, *, project: str | None = None, round_id: str | None = None,
                   card_path: str | Path | None = None, require_enabled: bool = False) -> dict[str, Any]:
        """Build a ROUND_RECORD v1 JSON card for `run_id` and submit it via lint-round + ingest-round."""
        run = self.store.run(run_id)
        if run is None:
            raise EngineError(f"unknown run {run_id}")
        root = self.store.task(run["root_task_id"])
        proj = project or (root["spec"].get("memory") or {}).get("project")
        if not proj:
            raise EngineError("record_run requires a project id (--project or spec.memory.project)")
        safe_rid = re.sub(r"[^A-Za-z0-9_.-]+", "-", (round_id or f"ro-{run_id}")).strip("-:")
        workdir = Path(root["spec"]["workdir"])
        target = Path(card_path) if card_path else (workdir / "knowledge_network" / "rounds" / f"{safe_rid}.json")
        with self.store.transaction():
            reused = target.is_file()
            if reused:
                try:
                    existing = json.loads(target.read_text(encoding="utf-8-sig"))
                except (OSError, ValueError) as error:
                    raise EngineError(f"cannot read existing round card {target}: {error}") from error
                if (not isinstance(existing, dict) or type(existing.get("schema_version")) is not int
                        or existing["schema_version"] != 1 or existing.get("project") != proj
                        or existing.get("round_id") != safe_rid):
                    raise EngineError(f"existing card {target} does not match schema 1, project {proj}, round {safe_rid}")
            else:
                _write_json_atomic(target, self._round_card(run, root, proj, safe_rid))
        outcome = self.memory.ingest_round(proj, target, require_enabled=require_enabled)
        return {**outcome, "round_id": safe_rid, "project": proj, "card_path": str(target.resolve()),
                "reused_existing_card": reused}

    def _round_card(self, run: dict, root: dict, proj: str, safe_rid: str) -> dict:
        run_id = run["run_id"]
        run_dir = Path(run["run_dir"])
        result = root["result"] or {}
        ev_refs: list[dict[str, Any]] = []
        for fname in ("REPORT.md", "summary.json"):
            fpath = run_dir / fname
            if fpath.is_file():
                ev_refs.append({"kind": "file", "path": str(fpath.resolve()), "locator": run_id})
        store_path = str(self.config.get("evidence", {}).get("store") or "")
        rows = self._round_checks(root)
        for check in rows:
            if check["kind"] == "validator" and check.get("report"):
                ev_refs.append({"kind": "bioai_validator", "path": str(check["report"]),
                                "reported_status": str(check["status"])})
        for key, check in _quote_checks(rows).items():
            if not isinstance(key, tuple) or check["status"] != "admitted" or not store_path:
                continue
            cit, quote = key
            if not quote:
                continue
            m = re.match(r"^evidence:(cv_[0-9a-f]{64})#([A-Za-z0-9][A-Za-z0-9_.:-]{0,199})\Z", cit)
            if m:
                conv_file = Path(store_path) / "records" / "conversions" / f"{m.group(1)}.json"
                ev_refs.append({"kind": "evidport", "path": str(conv_file) if conv_file.is_file() else store_path,
                                "version": m.group(1), "paragraph": m.group(2), "locator": cit,
                                "quote_sha256": quote_sha256(quote), "reported_status": "admitted"})
        summary_text = (result.get("summary") or root["status_reason"] or root["goal"])[:2000]
        body_preview = (result.get("result") or summary_text)[:2000]
        decisions = [{"title": f"Completed {run_id} ({root['acceptance']})",
                      "summary": summary_text, "status": "PROPOSED", "evidence": ev_refs}]
        results = [{"title": f"Result of {run_id}", "summary": body_preview,
                    "status": "PROPOSED", "evidence": ev_refs}]
        unresolved_items = [{"title": str(u)[:200], "summary": str(u), "status": "OPEN"}
                            for u in (result.get("unresolved") or []) if str(u).strip()]
        if root["acceptance"] == "accepted_with_dissent":
            for item in (root["feedback"] or []):
                issue = str(item.get("issue") or "").strip()
                if issue:
                    unresolved_items.append({"title": f"Dissent on {run_id}: {issue[:140]}",
                                             "summary": issue, "status": "OPEN",
                                             "action": f"Review recorded panel dissent on {run_id}",
                                             "acceptance": "Owner confirms whether dissent requires follow-up"})
        return {
            "schema_version": 1, "project": proj, "round_id": safe_rid,
            "date": str(run.get("updated_at") or run.get("created_at") or ""),
            "question": root["goal"], "summary": summary_text,
            "decisions": decisions, "results": results, "unresolved": unresolved_items,
        }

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
        mem_cfg = self.config.get("memory") or {}
        proj = (root["spec"].get("memory") or {}).get("project")
        if (status == "completed" and mem_cfg.get("enabled") and mem_cfg.get("auto_record")
                and proj and root["acceptance"] in ("accepted", "accepted_with_dissent")):
            rec = self.record_run(run_id, project=proj, require_enabled=True)
            self.store.event(run_id, "round_recorded", root["task_id"], ok=rec.get("ok"),
                             card_path=rec.get("card_path"), error=rec.get("error", ""))
            summary["round_record"] = rec
        return summary
