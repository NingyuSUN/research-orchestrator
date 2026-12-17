"""SQLite task state: runs, tasks, attempts, checks and an append-only event log.

One connection guarded by a lock. The engine makes every state decision on its own
thread; worker threads only record a subprocess id.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .protocol import TERMINAL

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(
  run_id TEXT PRIMARY KEY, created_at TEXT, updated_at TEXT, status TEXT,
  root_task_id TEXT, config_json TEXT, deadline TEXT, cancel_requested INTEGER DEFAULT 0,
  engine_pid INTEGER, run_dir TEXT);
CREATE TABLE IF NOT EXISTS tasks(
  task_id TEXT PRIMARY KEY, run_id TEXT, parent_id TEXT, depth INTEGER, seq INTEGER,
  goal TEXT, task_type TEXT, spec_json TEXT,
  status TEXT, substate TEXT DEFAULT '', acceptance TEXT DEFAULT 'none', status_reason TEXT DEFAULT '',
  budget_calls INTEGER, calls_used INTEGER DEFAULT 0,
  exec_attempts INTEGER DEFAULT 0, delegation_rounds INTEGER DEFAULT 0, rework_rounds INTEGER DEFAULT 0,
  feedback_json TEXT DEFAULT '[]', result_json TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS attempts(
  attempt_id TEXT PRIMARY KEY, task_id TEXT, run_id TEXT, n INTEGER, role TEXT,
  channel TEXT, model_requested TEXT, effort_requested TEXT, route_json TEXT, actual_json TEXT,
  status TEXT, pid INTEGER, started_at TEXT, ended_at TEXT, duration_s REAL,
  usage_json TEXT, cost_usd REAL, error TEXT, out_dir TEXT);
CREATE TABLE IF NOT EXISTS checks(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, task_id TEXT, kind TEXT, status TEXT,
  detail_json TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, task_id TEXT, attempt_id TEXT,
  ts TEXT, kind TEXT, data_json TEXT);
CREATE INDEX IF NOT EXISTS tasks_run ON tasks(run_id, seq);
CREATE INDEX IF NOT EXISTS attempts_task ON attempts(task_id, n);
CREATE TABLE IF NOT EXISTS call_outcome(
  outcome_id TEXT PRIMARY KEY, attempt_id TEXT, run_id TEXT, task_id TEXT, round INTEGER, role TEXT,
  channel TEXT, model_requested TEXT, model_served TEXT, model_mismatch INTEGER DEFAULT 0, effort TEXT,
  task_type TEXT, difficulty TEXT, model_class TEXT, warm_attempted INTEGER DEFAULT 0,
  warm_fallback INTEGER DEFAULT 0, physical_calls INTEGER DEFAULT 1, started_at TEXT, ended_at TEXT,
  duration_s REAL, cost_usd REAL, status TEXT, verdict TEXT);
CREATE INDEX IF NOT EXISTS call_outcome_run ON call_outcome(run_id, task_id, round);
CREATE TABLE IF NOT EXISTS review_finding(
  finding_id TEXT PRIMARY KEY, run_id TEXT, task_id TEXT, attempt_id TEXT, round INTEGER, phase TEXT,
  reviewer_channel TEXT, independent INTEGER, severity TEXT, issue TEXT,
  adjudication TEXT DEFAULT 'open' CHECK(adjudication IN ('upheld','overruled','unverifiable','open')), ts TEXT);
CREATE INDEX IF NOT EXISTS review_finding_run ON review_finding(run_id, task_id, round);
"""

_JSON_COLUMNS = {"spec_json": "spec", "result_json": "result", "feedback_json": "feedback",
                 "route_json": "route", "actual_json": "actual", "usage_json": "usage",
                 "detail_json": "detail", "data_json": "data", "config_json": "config"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    out: dict[str, Any] = {}
    for key in row.keys():
        value = row[key]
        if key in _JSON_COLUMNS:
            out[_JSON_COLUMNS[key]] = json.loads(value) if value else None
        else:
            out[key] = value
    return out


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    @contextmanager
    def transaction(self):
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            with self._db:
                yield

    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, args)

    def _all(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [_row(r) for r in self._db.execute(sql, args).fetchall()]  # type: ignore[misc]

    def _one(self, sql: str, args: tuple = ()) -> dict[str, Any] | None:
        with self._lock:
            return _row(self._db.execute(sql, args).fetchone())

    # ---- runs -----------------------------------------------------------------
    def insert_run(self, run_id: str, config: dict, deadline: str | None, run_dir: str, pid: int) -> None:
        stamp = now()
        self._exec("INSERT INTO runs(run_id, created_at, updated_at, status, config_json, deadline,"
                   " engine_pid, run_dir) VALUES(?,?,?,?,?,?,?,?)",
                   (run_id, stamp, stamp, "created", json.dumps(config), deadline, pid, run_dir))

    def update_run(self, run_id: str, **fields: Any) -> None:
        self._update("runs", "run_id", run_id, fields)

    def run(self, run_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM runs WHERE run_id=?", (run_id,))

    def runs(self) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM runs ORDER BY created_at DESC")

    # ---- tasks ----------------------------------------------------------------
    def insert_task(self, run_id: str, parent_id: str | None, depth: int, spec: dict,
                    budget_calls: int, status: str = "ready") -> str:
        with self._lock:
            seq = self._db.execute("SELECT COUNT(*) FROM tasks WHERE run_id=?", (run_id,)).fetchone()[0] + 1
            task_id = f"{run_id}.t{seq}"
            stamp = now()
            self._db.execute(
                "INSERT INTO tasks(task_id, run_id, parent_id, depth, seq, goal, task_type, spec_json,"
                " status, budget_calls, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (task_id, run_id, parent_id, depth, seq, spec["goal"], spec["task_type"],
                 json.dumps(spec), status, budget_calls, stamp, stamp))
            return task_id

    def update_task(self, task_id: str, **fields: Any) -> None:
        self._update("tasks", "task_id", task_id, fields)

    def task(self, task_id: str) -> dict[str, Any]:
        row = self._one("SELECT * FROM tasks WHERE task_id=?", (task_id,))
        if row is None:
            raise KeyError(task_id)
        return row

    def tasks(self, run_id: str) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM tasks WHERE run_id=? ORDER BY seq", (run_id,))

    def children(self, task_id: str) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM tasks WHERE parent_id=? ORDER BY seq", (task_id,))

    def subtree_used(self, task_id: str) -> int:
        task = self.task(task_id)
        return task["calls_used"] + sum(self.subtree_used(c["task_id"]) for c in self.children(task_id))

    def available(self, task_id: str) -> int:
        """Calls this task may still spend: its allocation minus its own calls minus what its
        children hold (their full allocation while live, what they actually used once done)."""
        task = self.task(task_id)
        held = 0
        for child in self.children(task_id):
            held += self.subtree_used(child["task_id"]) if child["status"] in TERMINAL else child["budget_calls"]
        return task["budget_calls"] - task["calls_used"] - held

    # ---- attempts -------------------------------------------------------------
    def insert_attempt(self, task: dict, role: str, route: dict, out_dir: str) -> str:
        with self._lock:
            n = self._db.execute("SELECT COUNT(*) FROM attempts WHERE task_id=?",
                                 (task["task_id"],)).fetchone()[0] + 1
            attempt_id = f"{task['task_id']}.a{n}"
            self._db.execute(
                "INSERT INTO attempts(attempt_id, task_id, run_id, n, role, channel, model_requested,"
                " effort_requested, route_json, status, started_at, out_dir) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (attempt_id, task["task_id"], task["run_id"], n, role, route["channel"], route["model"],
                 route["effort"], json.dumps(route), "running", now(), out_dir))
            self._db.execute("UPDATE tasks SET calls_used = calls_used + 1, updated_at=? WHERE task_id=?",
                             (now(), task["task_id"]))
            return attempt_id

    def update_attempt(self, attempt_id: str, **fields: Any) -> None:
        self._update("attempts", "attempt_id", attempt_id, fields)

    def attempt(self, attempt_id: str) -> dict:
        row = self._one("SELECT * FROM attempts WHERE attempt_id=?", (attempt_id,))
        if row is None:
            raise KeyError(attempt_id)
        return row

    def attempts(self, task_id: str | None = None, run_id: str | None = None,
                 status: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM attempts WHERE 1=1", []
        for column, value in (("task_id", task_id), ("run_id", run_id), ("status", status)):
            if value is not None:
                sql += f" AND {column}=?"
                args.append(value)
        return self._all(sql + " ORDER BY started_at, attempt_id", tuple(args))

    # ---- checks and events ----------------------------------------------------
    def record_call_outcome(self, attempt: dict, task: dict, verdict: str | None) -> None:
        actual = attempt["actual"] or {}
        route = attempt["route"] or {}
        self._exec(
            "INSERT OR REPLACE INTO call_outcome(outcome_id, attempt_id, run_id, task_id, round, role, channel,"
            " model_requested, model_served, model_mismatch, effort, task_type, difficulty, model_class,"
            " warm_attempted, warm_fallback, physical_calls, started_at, ended_at, duration_s, cost_usd,"
            " status, verdict) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (attempt["attempt_id"], attempt["attempt_id"], task["run_id"], task["task_id"],
             route.get("round", task["exec_attempts"]), attempt["role"], attempt["channel"],
             attempt["model_requested"], actual.get("model"), bool(actual.get("model_mismatch")),
             attempt["effort_requested"], task["task_type"], task["spec"].get("difficulty", "basic"),
             "light" if route.get("light") else "main", bool(actual.get("warm_attempted")),
             bool(actual.get("warm_fallback")), actual.get("physical_calls", 1), attempt["started_at"],
             attempt["ended_at"], attempt["duration_s"], attempt["cost_usd"], attempt["status"], verdict))

    def call_outcomes(self, run_id: str | None = None, task_id: str | None = None) -> list[dict]:
        return self._run_rows("call_outcome", run_id, task_id)

    def record_review_finding(self, finding_id: str, run_id: str, task_id: str, attempt_id: str,
                              round_no: int, phase: str, reviewer_channel: str, independent: bool,
                              severity: str, issue: str) -> None:
        self._exec("INSERT INTO review_finding(finding_id, run_id, task_id, attempt_id, round, phase,"
                   " reviewer_channel, independent, severity, issue, ts) VALUES(?,?,?,?,?,?,?,?,?,?,?)"
                   " ON CONFLICT(finding_id) DO NOTHING",
                   (finding_id, run_id, task_id, attempt_id, round_no, phase, reviewer_channel,
                    independent, severity, issue, now()))

    def adjudicate_findings(self, task_id: str, round_no: int, phase: str, channels: list[str],
                            adjudication: str) -> None:
        if channels:
            placeholders = ", ".join("?" for _ in channels)
            self._exec("UPDATE review_finding SET adjudication=? WHERE task_id=? AND round=? AND phase=?"
                       f" AND severity='blocking' AND reviewer_channel IN ({placeholders})",
                       (adjudication, task_id, round_no, phase, *channels))

    def review_findings(self, run_id: str | None = None, task_id: str | None = None) -> list[dict]:
        return self._run_rows("review_finding", run_id, task_id)

    def _run_rows(self, table: str, run_id: str | None, task_id: str | None) -> list[dict]:
        sql, args = f"SELECT * FROM {table} WHERE 1=1", []
        for column, value in (("run_id", run_id), ("task_id", task_id)):
            if value is not None:
                sql += f" AND {column}=?"
                args.append(value)
        return self._all(sql + " ORDER BY rowid", tuple(args))

    def add_check(self, run_id: str, task_id: str, kind: str, status: str, detail: Any) -> None:
        self._exec("INSERT INTO checks(run_id, task_id, kind, status, detail_json, ts) VALUES(?,?,?,?,?,?)",
                   (run_id, task_id, kind, status, json.dumps(detail), now()))

    def checks(self, task_id: str) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM checks WHERE task_id=? ORDER BY id", (task_id,))

    def event(self, run_id: str, kind: str, task_id: str | None = None,
              attempt_id: str | None = None, **data: Any) -> None:
        self._exec("INSERT INTO events(run_id, task_id, attempt_id, ts, kind, data_json) VALUES(?,?,?,?,?,?)",
                   (run_id, task_id, attempt_id, now(), kind, json.dumps(data)))

    def events(self, run_id: str) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM events WHERE run_id=? ORDER BY id", (run_id,))

    # ---- helpers --------------------------------------------------------------
    def _update(self, table: str, key: str, value: str, fields: dict[str, Any]) -> None:
        if not fields:
            return
        columns, args = [], []
        for name, item in fields.items():
            if name in ("result", "feedback", "actual", "usage", "config"):
                name, item = f"{name}_json", json.dumps(item)
            columns.append(f"{name}=?")
            args.append(item)
        if table in ("runs", "tasks"):
            columns.append("updated_at=?")
            args.append(now())
        args.append(value)
        self._exec(f"UPDATE {table} SET {', '.join(columns)} WHERE {key}=?", tuple(args))
