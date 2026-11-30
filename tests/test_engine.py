"""Engine behaviour with scripted adapters. No model is called and nothing leaves the temp folder."""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from typing import Any, Callable

from research_orchestrator.adapters import MockAdapter, Request, Result
from research_orchestrator.config import load_config
from research_orchestrator.engine import Engine, EngineError
from research_orchestrator.store import Store

GOOD = "evidence:cv_" + "a" * 64 + "#b000001"


def done(result: str = "ok", claims: list | None = None, unresolved: list | None = None) -> dict[str, Any]:
    return {"action": "complete", "summary": "did it", "result": result, "claims": claims or [],
            "unresolved": unresolved or [], "subtasks": []}


def sub(goal: str, id: str | None = None, task_type: str = "general", difficulty: str = "basic",
        depends_on: list[str] | None = None, model_class: str = "main") -> dict[str, Any]:
    return {"id": id or goal.replace(" ", "_"), "goal": goal, "task_type": task_type, "difficulty": difficulty,
            "model_class": model_class, "depends_on": depends_on or [], "acceptance": [],
            "evidence_queries": [], "memory_queries": []}


def delegate(*parts: Any, task_type: str = "general") -> dict[str, Any]:
    return {"action": "delegate", "summary": "split", "result": "", "claims": [], "unresolved": [],
            "subtasks": [part if isinstance(part, dict) else sub(part, task_type=task_type) for part in parts]}


def review(verdict: str = "accept", *issues: str) -> dict[str, Any]:
    return {"verdict": verdict, "summary": verdict,
            "findings": [{"severity": "blocking", "issue": issue} for issue in issues]}


def goal_of(request: Request) -> str:
    return re.search(r"^Goal: (.*)$", request.prompt, re.M).group(1)


def is_review(request: Request) -> bool:
    """A review of a result or of a plan. (The lead's playbook also mentions reviewers, so match the
    sentence that opens a review prompt, not the bare words.)"""
    return ("You are the independent reviewer" in request.prompt
            or "You are an independent reviewer of a work plan" in request.prompt)


class FakeEvidence:
    """Stands in for EvidPort: a quotation's verdict is looked up in a table."""
    enabled = True

    def __init__(self, verdicts: dict[str, str]):
        self.verdicts = verdicts

    def search(self, queries: list[str]) -> dict[str, Any]:
        return {"passages": [{"citation": GOOD, "text": "the stored sentence"}], "errors": []}

    def check(self, citation: str, quote: str, *, refresh: bool = False) -> dict[str, Any]:
        status = self.verdicts.get(quote, "rejected")
        return {"status": status, "reason": "" if status == "admitted" else status, "citation": citation,
                "quote": quote, "suggested_quotes": ["the stored sentence"] if status == "rejected" else []}


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def build(self, responder: Callable[[Request], Any], limits: dict | None = None, evidence: Any = None,
              reviewer: Callable[[Request], Any] | None = None) -> tuple[Engine, MockAdapter, MockAdapter]:
        config = load_config(None, {"state_dir": str(Path(self.tmp.name) / "state"), "limits": limits or {}})
        self.store = Store(Path(config["state_dir"]) / "db.sqlite")
        self.addCleanup(self.store.close)
        work = MockAdapter("codex", {}, responder)
        check = MockAdapter("claude", {}, reviewer or responder)
        engine = Engine(config, self.store, {"codex": work, "claude": check}, evidence=evidence)
        return engine, work, check

    def start(self, engine: Engine, **spec: Any) -> dict[str, Any]:
        spec.setdefault("goal", "root")
        spec.setdefault("task_type", "general")
        spec.setdefault("workdir", self.tmp.name)
        self.run_id = engine.create_run(spec)
        return engine.run(self.run_id)

    def tasks(self) -> dict[str, dict[str, Any]]:
        return {t["goal"]: t for t in self.store.tasks(self.run_id)}

    def kinds(self) -> list[str]:
        return [e["kind"] for e in self.store.events(self.run_id)]


class Basics(Case):
    def test_single_task_reviewed_by_the_other_channel(self) -> None:
        engine, work, check = self.build(lambda r: review() if is_review(r) else done())
        summary = self.start(engine)
        self.assertEqual((summary["status"], summary["acceptance"], summary["calls_used"]),
                         ("completed", "accepted", 2))
        self.assertEqual((len(work.requests), len(check.requests)), (1, 1))
        self.assertTrue(is_review(check.requests[0]))
        self.assertTrue((Path(summary["run_dir"]) / "REPORT.md").is_file())

    def test_unreviewed_result_is_never_reported_as_accepted(self) -> None:
        engine, _, _ = self.build(lambda r: done())
        summary = self.start(engine, review="never")
        self.assertEqual((summary["status"], summary["acceptance"]), ("completed", "not_reviewed"))

    def test_medium_is_the_lowest_effort_sent(self) -> None:
        engine, work, _ = self.build(lambda r: done())
        self.start(engine, review="never")
        self.assertEqual(work.requests[0].effort, "medium")
        with self.assertRaises(ValueError):
            load_config(None, {"effort": {"minimum": "low"}})


class Delegation(Case):
    def responder(self, request: Request) -> Any:
        if is_review(request):
            return review()
        if "RESULTS FROM YOUR SUBTASKS" in request.prompt:
            return done("combined")
        return delegate("child A", "child B") if goal_of(request) == "root" else done(goal_of(request))

    def test_results_return_level_by_level(self) -> None:
        engine, work, _ = self.build(self.responder)
        summary = self.start(engine)
        tasks = self.tasks()
        self.assertEqual(summary["status"], "completed")
        self.assertEqual({g: t["status"] for g, t in tasks.items()},
                         {"root": "succeeded", "child A": "succeeded", "child B": "succeeded"})
        self.assertEqual({tasks["child A"]["depth"], tasks["child B"]["depth"]}, {1})
        synthesis = [r for r in work.requests if "RESULTS FROM YOUR SUBTASKS" in r.prompt]
        self.assertEqual(len(synthesis), 1)
        self.assertIn("child A", synthesis[0].prompt)
        self.assertEqual(summary["result"]["result"], "combined")

    def test_child_budgets_come_out_of_the_parent_budget(self) -> None:
        engine, _, _ = self.build(self.responder, {"max_calls": 9})
        summary = self.start(engine)
        tasks = self.tasks()
        shared = tasks["child A"]["budget_calls"] + tasks["child B"]["budget_calls"]
        # root: 1 call spent, 2 kept back for its own synthesis and review
        self.assertEqual(shared, 9 - 1 - 2)
        self.assertLessEqual(summary["calls_used"], 9)

    def test_delegation_beyond_the_depth_limit_is_refused(self) -> None:
        def responder(request: Request) -> Any:
            if is_review(request):
                return review()
            if "RESULTS FROM YOUR SUBTASKS" in request.prompt:
                return done("combined")
            if goal_of(request) == "root":
                return delegate("child")
            if "Your delegation was rejected" in request.prompt:
                return done("did it myself")
            return delegate("grandchild")     # the child ignores "Delegation: not available"
        engine, _, _ = self.build(responder, {"max_depth": 1})
        summary = self.start(engine)
        self.assertEqual(summary["status"], "completed")
        self.assertNotIn("grandchild", self.tasks())
        self.assertIn("delegation_rejected", self.kinds())
        self.assertEqual(self.tasks()["child"]["result"]["result"], "did it myself")

    def test_a_tree_that_always_delegates_stays_inside_every_limit(self) -> None:
        count = iter(range(10 ** 6))
        engine, _, _ = self.build(
            lambda r: review() if is_review(r) else delegate(f"part {next(count)}"),
            {"max_calls": 14, "max_depth": 2})
        summary = self.start(engine)
        self.assertLessEqual(summary["calls_used"], 14)
        self.assertEqual(max(t["depth"] for t in self.store.tasks(self.run_id)), 2)
        self.assertEqual(summary["status"], "failed")       # it never produced a result

    def test_too_many_subtasks_are_refused(self) -> None:
        engine, _, _ = self.build(lambda r: delegate(*"abcdefgh") if "rejected" not in r.prompt else done(),
                                  {"max_children": 3})
        self.start(engine, review="never")
        self.assertEqual(len(self.store.tasks(self.run_id)), 1)
        self.assertIn("delegation_rejected", self.kinds())


class Allocation(Case):
    """How a lead's split is turned into scheduled, routed work."""

    def lead(self, *parts: Any, tail: Any = None) -> Any:
        def responder(request: Request) -> Any:
            if is_review(request):
                return review()
            if "RESULTS FROM YOUR SUBTASKS" in request.prompt:
                return tail(request) if tail else done("combined")
            return delegate(*parts) if goal_of(request) == "root" else done("result of " + goal_of(request))
        return responder

    def test_a_step_waits_for_the_step_it_depends_on_and_receives_its_result(self) -> None:
        engine, work, _ = self.build(self.lead(sub("fit", "s1"), sub("plot", "s2", depends_on=["s1"]),
                                               sub("search", "s3")), {"max_parallel": 3})
        summary = self.start(engine, review="never")
        order = [goal_of(r) for r in work.requests]
        self.assertEqual(summary["status"], "completed")
        self.assertLess(order.index("fit"), order.index("plot"))
        plot = next(r for r in work.requests if goal_of(r) == "plot")
        self.assertIn("RESULTS OF THE STEPS THIS TASK DEPENDS ON", plot.prompt)
        self.assertIn("result of fit", plot.prompt)
        search = next(r for r in work.requests if goal_of(r) == "search")
        self.assertNotIn("RESULTS OF THE STEPS", search.prompt)

    def test_a_step_is_not_run_when_what_it_depends_on_failed(self) -> None:
        def responder(request: Request) -> Any:
            if "RESULTS FROM YOUR SUBTASKS" in request.prompt:
                return done("partial", unresolved=["fit failed"])
            if goal_of(request) == "root":
                return delegate(sub("fit", "s1"), sub("plot", "s2", depends_on=["s1"]))
            if goal_of(request) == "fit":
                raise RuntimeError("no convergence")
            return done()
        engine, work, _ = self.build(responder)
        self.start(engine, review="never")
        tasks = self.tasks()
        self.assertEqual((tasks["fit"]["status"], tasks["plot"]["status"]), ("failed", "failed"))
        self.assertIn("depends on s1", tasks["plot"]["status_reason"])
        self.assertNotIn("plot", [goal_of(r) for r in work.requests])

    def test_a_split_with_broken_dependencies_is_refused(self) -> None:
        cases = {
            "circle": (sub("a", "s1", depends_on=["s2"]), sub("b", "s2", depends_on=["s1"])),
            "not a subtask": (sub("a", "s1", depends_on=["s9"]),),
            "its own id": (sub("a", "s1"), sub("b", "s1")),
        }
        for expected, parts in cases.items():
            with self.subTest(expected):
                engine, _, _ = self.build(
                    lambda r, parts=parts: done() if "rejected" in r.prompt else delegate(*parts))
                self.start(engine, review="never")
                self.assertEqual(len(self.store.tasks(self.run_id)), 1)
                reason = next(e["data"]["reason"] for e in self.store.events(self.run_id)
                              if e["kind"] == "delegation_rejected")
                self.assertIn(expected, reason)

    def test_type_and_difficulty_decide_channel_and_effort(self) -> None:
        engine, work, check = self.build(self.lead(
            sub("read papers", "s1", task_type="literature"),
            sub("hard stats", "s2", task_type="analysis", difficulty="hard"),
            sub("tidy text", "s3", task_type="writing")), {"max_calls": 20})
        self.start(engine, review="never")
        sent = {goal_of(r): (name, r.effort) for name, adapter in (("codex", work), ("claude", check))
                for r in adapter.requests if not is_review(r)}
        self.assertEqual(sent["read papers"], ("claude", "medium"))      # gemini is not usable here
        self.assertEqual(sent["hard stats"], ("codex", "xhigh"))         # analysis starts high, hard adds one
        self.assertEqual(sent["tidy text"], ("claude", "medium"))
        plan = next(e["data"]["plan"] for e in self.store.events(self.run_id) if e["kind"] == "delegated")
        self.assertEqual([(p["id"], p["channel"], p["effort"]) for p in plan],
                         [("s1", "claude", "medium"), ("s2", "codex", "xhigh"), ("s3", "claude", "medium")])

    def test_a_subtask_type_without_a_routing_rule_is_a_protocol_error(self) -> None:
        engine, work, _ = self.build(lambda r: delegate(sub("x", task_type="astrology")), {"max_attempts": 1})
        summary = self.start(engine, review="never")
        self.assertEqual((summary["status"], summary["attempts"][0]["status"]), ("failed", "invalid_output"))

    def test_a_root_task_without_a_type_is_routed_as_the_lead(self) -> None:
        engine, work, _ = self.build(lambda r: done())
        self.run_id = engine.create_run({"goal": "root", "workdir": self.tmp.name, "review": "never"})
        engine.run(self.run_id)
        self.assertEqual((self.store.tasks(self.run_id)[0]["task_type"], work.requests[0].effort),
                         ("manage", "high"))
        self.assertIn("PLAYBOOK FOR 'manage' TASKS", work.requests[0].prompt)

    def test_the_lead_may_add_one_follow_up_round_and_no_more(self) -> None:
        rounds = iter([delegate(sub("gap", "s2")), delegate(sub("again", "s3")), done("final")])
        engine, work, _ = self.build(self.lead(sub("first", "s1"), tail=lambda r: next(rounds)),
                                     {"max_calls": 20})
        summary = self.start(engine, review="never")
        self.assertEqual((summary["status"], summary["result"]["result"]), ("completed", "final"))
        self.assertEqual(sorted(self.tasks()), ["first", "gap", "root"])      # "again" was refused
        self.assertIn("delegation rounds", next(e["data"]["reason"] for e in self.store.events(self.run_id)
                                                if e["kind"] == "delegation_rejected"))

    def test_a_task_marked_to_be_split_is_sent_back_when_answered_directly(self) -> None:
        def responder(request: Request) -> Any:
            if "RESULTS FROM YOUR SUBTASKS" in request.prompt or goal_of(request) != "root":
                return done("combined")
            return delegate("part") if "marked to be split" in request.prompt else done("did it alone")
        engine, _, _ = self.build(responder)
        summary = self.start(engine, review="never", delegate="require")
        self.assertIn("direct_answer_refused", self.kinds())
        self.assertEqual((summary["result"]["result"], len(self.tasks())), ("combined", 2))

    def test_a_task_marked_not_to_be_split_cannot_delegate(self) -> None:
        engine, work, _ = self.build(lambda r: done() if "not to be split" in r.prompt else delegate("part"))
        summary = self.start(engine, review="never", delegate="never")
        self.assertEqual((summary["status"], len(self.tasks())), ("completed", 1))

    def test_plan_only_stops_before_any_subtask_runs_and_resume_continues(self) -> None:
        engine, work, _ = self.build(self.lead(sub("a", "s1"), sub("b", "s2", depends_on=["s1"])))
        self.run_id = engine.create_run({"goal": "root", "workdir": self.tmp.name, "review": "never",
                                         "task_type": "general"})
        summary = engine.run(self.run_id, plan_only=True)
        self.assertEqual((summary["status"], len(work.requests)), ("planned", 1))
        self.assertEqual([(t["label"], t["status"], t["depends_on"]) for t in summary["tasks"][1:]],
                         [("s1", "ready", []), ("s2", "pending", ["t2"])])
        summary = engine.resume(self.run_id)
        self.assertEqual((summary["status"], len(work.requests)), ("completed", 4))

    def test_subtasks_share_the_project_index_of_their_parent(self) -> None:
        index = Path(self.tmp.name) / "PROJECT_INDEX.md"
        index.write_text("current goal: panel v2", encoding="utf-8")
        engine, work, _ = self.build(self.lead(sub("a", "s1")))
        self.start(engine, review="never", memory={"index_path": str(index)})
        child = next(r for r in work.requests if goal_of(r) == "a")
        self.assertIn("current goal: panel v2", child.prompt)


    def test_a_failed_call_while_combining_results_can_still_be_retried(self) -> None:
        replies = iter([RuntimeError("network"), done("combined")])

        def tail(request: Request) -> Any:
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            return reply
        engine, _, _ = self.build(self.lead(sub("a", "s1"), tail=tail))
        summary = self.start(engine, review="never")
        self.assertEqual((summary["status"], summary["result"]["result"]), ("completed", "combined"))


    def test_a_refused_follow_up_round_does_not_throw_away_finished_subtasks(self) -> None:
        """Seen in a real run: the lead asked for a follow-up the budget could not cover."""
        def tail(request: Request) -> Any:
            if "Your delegation was rejected" in request.prompt:
                return done("combined without the follow-up", unresolved=["gap left open"])
            return delegate(sub("gap", "s9", task_type="analysis"))       # reviewed type: needs 2 calls
        engine, _, _ = self.build(self.lead(sub("a", "s1"), sub("b", "s2"), tail=tail), {"max_calls": 5})
        summary = self.start(engine, review="never", delegate="require")
        self.assertIn("delegation_rejected", self.kinds())
        self.assertEqual((summary["status"], summary["result"]["result"]),
                         ("completed", "combined without the follow-up"))

    def test_the_lead_is_told_how_many_calls_it_can_hand_out(self) -> None:
        engine, work, _ = self.build(self.lead(sub("a", "s1")), {"max_calls": 9})
        self.start(engine)
        self.assertIn("Call budget for subtasks: 6 in total", work.requests[0].prompt)   # 9 - 1 - 2 kept back
        self.assertIn("manage, literature, analysis", work.requests[0].prompt)


class ModelAndEffort(Case):
    """Which model runs a part and how much effort it gets are two separate labels."""

    MODELS = {"channels": {"codex": {"model": "big-codex", "light_model": "small-codex"},
                           "claude": {"model": "big-claude", "light_model": "small-claude"}}}

    def build_with_models(self, responder: Callable[[Request], Any], limits: dict | None = None):
        config = load_config(None, {"state_dir": str(Path(self.tmp.name) / "state"),
                                    "limits": {"max_calls": 30, **(limits or {})}, **self.MODELS})
        self.store = Store(Path(config["state_dir"]) / "db.sqlite")
        self.addCleanup(self.store.close)
        self.work = MockAdapter("codex", {}, responder)
        self.check = MockAdapter("claude", {}, responder)
        return Engine(config, self.store, {"codex": self.work, "claude": self.check})

    def sent(self) -> dict[str, list[tuple[str, str]]]:
        """goal -> [(model, effort), ...] of every non-review call, in order."""
        out: dict[str, list[tuple[str, str]]] = {}
        for adapter in (self.work, self.check):
            for request in adapter.requests:
                if not is_review(request):
                    out.setdefault(goal_of(request), []).append((request.model, request.effort))
        return out

    def lead(self, *parts: Any) -> Callable[[Request], Any]:
        def responder(request: Request) -> Any:
            if is_review(request):
                return review()
            if "RESULTS FROM YOUR SUBTASKS" in request.prompt:
                return done("combined")
            return delegate(*parts) if goal_of(request) == "root" else done("did " + goal_of(request))
        return responder

    def test_effort_follows_difficulty_and_the_model_follows_the_model_class(self) -> None:
        engine = self.build_with_models(self.lead(
            sub("convert table", "s1", difficulty="speed", model_class="light"),
            sub("extract fields carefully", "s2", difficulty="basic", model_class="light"),
            sub("tricky cleanup", "s3", difficulty="hard", model_class="light"),
            sub("quick check", "s4", difficulty="speed"),
            sub("interpret result", "s5", task_type="analysis", difficulty="hard")), {"max_children": 5})
        self.start(engine, review="never")
        sent = self.sent()
        self.assertEqual(sent["convert table"], [("small-codex", "medium")])
        self.assertEqual(sent["extract fields carefully"], [("small-codex", "medium")])   # general starts at medium
        self.assertEqual(sent["tricky cleanup"], [("small-codex", "high")])               # light, yet one step up
        self.assertEqual(sent["quick check"], [("big-codex", "medium")])                  # main model, low effort
        self.assertEqual(sent["interpret result"], [("big-codex", "xhigh")])              # analysis: high + 1

    def test_light_work_is_not_reviewed_on_its_own_and_cannot_split(self) -> None:
        def responder(request: Request) -> Any:
            if is_review(request):
                return review()
            if "RESULTS FROM YOUR SUBTASKS" in request.prompt:
                return done("combined")
            if goal_of(request) == "root":
                return delegate(sub("tidy table", "s1", task_type="analysis", model_class="light"),
                                sub("interpret", "s2", task_type="analysis"))
            if goal_of(request) == "tidy table" and "light work is not split" not in request.prompt:
                return delegate(sub("deeper", "x1"))
            return done()
        engine = self.build_with_models(responder)
        summary = self.start(engine)
        tasks = self.tasks()
        self.assertEqual((tasks["tidy table"]["acceptance"], tasks["interpret"]["acceptance"]),
                         ("not_reviewed", "accepted"))
        self.assertNotIn("deeper", tasks)
        self.assertIn("Delegation: not available (light work is not split)", self.work.requests[1].prompt
                      if goal_of(self.work.requests[1]) == "tidy table" else
                      next(r.prompt for r in self.work.requests if goal_of(r) == "tidy table"))
        self.assertEqual(summary["status"], "completed")

    def test_light_work_that_fails_is_redone_by_the_main_model(self) -> None:
        calls = {"n": 0}

        def responder(request: Request) -> Any:
            if "RESULTS FROM YOUR SUBTASKS" in request.prompt:
                return done("combined")
            if goal_of(request) == "root":
                return delegate(sub("convert", "s1", difficulty="speed", model_class="light"))
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("garbled output")
            return done()
        engine = self.build_with_models(responder)
        self.start(engine, review="never")
        self.assertEqual(self.sent()["convert"], [("small-codex", "medium"), ("big-codex", "medium")])
        self.assertIn("light_escalated", self.kinds())

    def test_a_channel_without_a_second_tier_model_uses_its_main_model(self) -> None:
        engine, work, _ = self.build(self.lead(sub("convert", "s1", model_class="light")))
        self.start(engine, review="never")
        convert = next(r for r in work.requests if goal_of(r) == "convert")
        self.assertEqual(convert.model, "cli-default")

    def test_the_plan_shows_the_model_and_effort_each_part_would_get(self) -> None:
        engine = self.build_with_models(self.lead(sub("convert", "s1", difficulty="speed", model_class="light"),
                                                  sub("interpret", "s2", task_type="analysis", difficulty="hard")))
        self.start(engine, review="never")
        plan = next(e["data"]["plan"] for e in self.store.events(self.run_id) if e["kind"] == "delegated")
        self.assertEqual([(p["id"], p["model_class"], p["model"], p["effort"]) for p in plan],
                         [("s1", "light", "small-codex", "medium"), ("s2", "main", "big-codex", "xhigh")])


class Writers(Case):
    def test_only_one_task_that_may_write_works_at_a_time(self) -> None:
        import threading
        active, peak, lock = [0], [0], threading.Lock()
        # A worker stays busy until all three are busy, or until `hold` seconds have passed. Starting
        # a call takes a few database writes, so on a loaded machine a fixed short sleep could end
        # before the third call began and the read-only case failed by timing alone.
        all_busy, hold = [threading.Event()], [0.0]

        def responder(request: Request) -> Any:
            if "RESULTS FROM YOUR SUBTASKS" in request.prompt:
                return done("combined")
            if goal_of(request) == "root":
                return delegate("a", "b", "c")
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
                if active[0] == 3:
                    all_busy[0].set()
            all_busy[0].wait(hold[0])
            with lock:
                active[0] -= 1
            return done()
        for access, expected, seconds in (("workspace-write", 1, 0.15), ("read-only", 3, 20.0)):
            active[0], peak[0], all_busy[0], hold[0] = 0, 0, threading.Event(), seconds
            engine, _, _ = self.build(responder, {"max_parallel": 3})
            self.start(engine, review="never", access=access)
            self.assertEqual(peak[0], expected, access)


class Failures(Case):
    def test_a_failed_child_is_reported_to_the_parent_as_failed(self) -> None:
        def responder(request: Request) -> Any:
            if "RESULTS FROM YOUR SUBTASKS" in request.prompt:
                return done("partial", unresolved=["child B failed"])
            if goal_of(request) == "root":
                return delegate("child A", "child B")
            if goal_of(request) == "child B":
                raise RuntimeError("tool crashed")
            return done()
        engine, work, _ = self.build(responder)
        summary = self.start(engine, review="never")
        self.assertEqual(self.tasks()["child B"]["status"], "failed")
        synthesis = next(r for r in work.requests if "RESULTS FROM YOUR SUBTASKS" in r.prompt)
        self.assertRegex(synthesis.prompt, r'"goal": "child B",\s+"status": "failed"')
        self.assertEqual(summary["result"]["unresolved"], ["child B failed"])

    def test_a_reply_that_breaks_the_protocol_is_retried_then_fails(self) -> None:
        engine, work, _ = self.build(lambda r: {"action": "complete"})
        summary = self.start(engine, review="never")
        self.assertEqual(summary["status"], "failed")
        self.assertEqual(len(work.requests), 2)             # max_attempts
        self.assertIn("did not match the required JSON", work.requests[1].prompt)
        self.assertEqual({a["status"] for a in summary["attempts"]}, {"invalid_output"})

    def test_a_timeout_is_recorded_as_a_timeout(self) -> None:
        engine, _, _ = self.build(lambda r: Result(ok=False, error="took too long", kind="timeout"),
                                  {"max_attempts": 1})
        summary = self.start(engine, review="never")
        self.assertEqual((summary["status"], summary["attempts"][0]["status"]), ("failed", "timeout"))

    def test_cost_that_no_channel_reported_is_not_shown_as_zero(self) -> None:
        engine, _, _ = self.build(lambda r: done())
        summary = self.start(engine, review="never")
        self.assertIsNone(summary["cost_usd_reported"])
        self.assertEqual(summary["calls_without_cost"], 1)

    def test_the_working_directory_may_not_be_on_the_drive_volume(self) -> None:
        engine, _, _ = self.build(lambda r: done())
        with self.assertRaises(EngineError):
            engine.create_run({"goal": "x", "workdir": "D:/My Drive/resume"})


class Verification(Case):
    def claim(self, quote: str) -> list[dict[str, str]]:
        return [{"text": "a finding", "citation": GOOD, "quote": quote}]

    def test_a_rejected_quotation_goes_back_for_one_revision(self) -> None:
        def responder(request: Request) -> Any:
            if is_review(request):
                return review()
            fixed = "FINDINGS ON YOUR PREVIOUS ATTEMPT" in request.prompt
            return done(claims=self.claim("the stored sentence" if fixed else "an invented sentence"))
        engine, work, _ = self.build(responder, evidence=FakeEvidence({"the stored sentence": "admitted"}))
        summary = self.start(engine, evidence={"queries": ["anything"], "required": True})
        self.assertEqual((summary["status"], summary["acceptance"]), ("completed", "accepted"))
        self.assertIn("rework", self.kinds())
        self.assertEqual(work.requests[1].effort, "medium")  # escalate_on_rework=False keeps effort flat by default
        self.assertIn("the stored sentence", work.requests[1].prompt)

    def test_rework_effort_escalation_can_be_opted_into(self) -> None:
        def responder(request: Request) -> Any:
            if is_review(request):
                return review()
            fixed = "FINDINGS ON YOUR PREVIOUS ATTEMPT" in request.prompt
            return done(claims=self.claim("the stored sentence" if fixed else "an invented sentence"))
        config = load_config(None, {"state_dir": str(Path(self.tmp.name) / "state_esc"),
                                    "effort": {"escalate_on_rework": True}})
        store = Store(Path(config["state_dir"]) / "db.sqlite")
        self.addCleanup(store.close)
        work = MockAdapter("codex", {}, responder)
        check = MockAdapter("claude", {}, responder)
        engine = Engine(config, store, {"codex": work, "claude": check},
                        evidence=FakeEvidence({"the stored sentence": "admitted"}))
        self.run_id = engine.create_run({"goal": "root", "task_type": "general", "workdir": self.tmp.name,
                                         "evidence": {"queries": ["anything"], "required": True}})
        summary = engine.run(self.run_id)
        self.assertEqual((summary["status"], work.requests[1].effort), ("completed", "high"))

    def test_a_fabricated_quotation_that_is_not_fixed_fails_the_task(self) -> None:
        engine, _, _ = self.build(lambda r: review() if is_review(r) else done(claims=self.claim("invented")),
                                  evidence=FakeEvidence({}))
        summary = self.start(engine)
        self.assertEqual((summary["status"], summary["acceptance"]), ("failed", "rejected"))

    def test_evidence_awaiting_review_is_not_accepted_even_if_the_reviewer_agrees(self) -> None:
        engine, _, _ = self.build(lambda r: review() if is_review(r) else done(claims=self.claim("real")),
                                  evidence=FakeEvidence({"real": "review_required"}))
        summary = self.start(engine)
        self.assertEqual((summary["status"], summary["acceptance"]), ("completed", "review_required"))

    def test_a_citation_that_could_not_be_checked_is_not_accepted(self) -> None:
        engine, _, _ = self.build(lambda r: review() if is_review(r) else done(claims=self.claim("real")))
        summary = self.start(engine)                       # no evidence store configured
        self.assertEqual(summary["acceptance"], "review_required")
        self.assertIn("operational_error", summary["note"])

    def test_required_evidence_without_any_citation_is_rejected(self) -> None:
        engine, _, _ = self.build(lambda r: done(), {"max_rework": 0}, evidence=FakeEvidence({}))
        summary = self.start(engine, review="never", evidence={"queries": ["q"], "required": True})
        self.assertEqual((summary["status"], summary["acceptance"]), ("failed", "rejected"))

    def test_the_reviewer_can_send_work_back_once(self) -> None:
        verdicts = iter([review("revise", "the number is wrong"), review()])
        engine, work, _ = self.build(lambda r: next(verdicts) if is_review(r) else done())
        summary = self.start(engine)
        self.assertEqual((summary["status"], summary["acceptance"], len(work.requests)),
                         ("completed", "accepted", 2))
        self.assertIn("the number is wrong", work.requests[1].prompt)

    def test_a_second_request_for_revision_ends_in_rejection(self) -> None:
        engine, _, _ = self.build(lambda r: review("revise", "still wrong") if is_review(r)
                                  else done("the draft text"))
        summary = self.start(engine)
        self.assertEqual((summary["status"], summary["acceptance"]), ("failed", "rejected"))
        # the rejected work is kept, marked as not accepted, next to what the reviewer said
        saved = json.loads((Path(summary["run_dir"]) / "tasks" / "t1" / "result.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["status"], saved["acceptance"], saved["result"]["result"]),
                         ("failed", "rejected", "the draft text"))
        report = (Path(summary["run_dir"]) / "REPORT.md").read_text(encoding="utf-8")
        self.assertIn("## Root result (NOT ACCEPTED: rejected)", report)
        self.assertIn("Round 2, result, claude: revise.", report)
        self.assertIn("(blocking) still wrong", report)

    def test_work_sent_back_is_revised_from_the_previous_version(self) -> None:
        """Seen in a real run: the second version was written from scratch and took as long as the first."""
        verdicts = iter([review("revise", "the denominator is missing"), review()])
        engine, work, _ = self.build(lambda r: next(verdicts) if is_review(r) else done("VERSION-ONE-TEXT"))
        self.start(engine)
        first, second = work.requests
        self.assertNotIn("YOUR PREVIOUS RESULT", first.prompt)
        self.assertIn("YOUR PREVIOUS RESULT", second.prompt)
        self.assertIn("VERSION-ONE-TEXT", second.prompt)
        self.assertLess(second.prompt.index("YOUR PREVIOUS RESULT"),
                        second.prompt.index("the denominator is missing"))

    def test_a_call_that_merely_failed_is_not_shown_a_previous_version(self) -> None:
        replies = iter([RuntimeError("network"), done()])

        def responder(request: Request) -> Any:
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            return reply
        engine, work, _ = self.build(responder)
        self.start(engine, review="never")
        self.assertNotIn("YOUR PREVIOUS", work.requests[1].prompt)

    def test_an_escalation_waits_for_a_person(self) -> None:
        engine, _, _ = self.build(lambda r: review("escalate", "needs an expert") if is_review(r) else done())
        summary = self.start(engine)
        self.assertEqual((summary["status"], summary["acceptance"]), ("completed", "review_required"))

    def test_a_review_that_cannot_run_does_not_count_as_acceptance(self) -> None:
        engine, _, _ = self.build(lambda r: done(), {"max_calls": 1})
        summary = self.start(engine)
        self.assertEqual((summary["status"], summary["acceptance"]), ("completed", "review_required"))
        self.assertIn("no call budget", summary["note"])


class Recovery(Case):
    def interrupted(self, access: str) -> tuple[Engine, MockAdapter]:
        """A run whose only call was in flight when the orchestrator died."""
        engine, work, _ = self.build(lambda r: done("after restart"))
        self.run_id = engine.create_run({"goal": "root", "workdir": self.tmp.name, "review": "never",
                                         "access": access})
        task = self.store.tasks(self.run_id)[0]
        route = engine.router.route_task("general")
        attempt = self.store.insert_attempt(task, "worker", route, str(Path(self.tmp.name) / "a1"))
        self.store.update_attempt(attempt, pid=2 ** 22 + 12345)       # no such process
        self.store.update_task(task["task_id"], status="running", exec_attempts=1)
        return engine, work

    def test_an_interrupted_read_only_call_is_run_again(self) -> None:
        engine, work = self.interrupted("read-only")
        summary = engine.resume(self.run_id)
        self.assertEqual((summary["status"], summary["result"]["result"]), ("completed", "after restart"))
        self.assertEqual([a["status"] for a in summary["attempts"]], ["unknown", "succeeded"])
        self.assertEqual(len(work.requests), 1)

    def test_an_interrupted_write_capable_call_waits_for_a_manual_check(self) -> None:
        engine, work = self.interrupted("workspace-write")
        summary = engine.resume(self.run_id)
        self.assertEqual(summary["status"], "blocked")
        self.assertEqual(len(work.requests), 0)
        self.assertIn("needs_check", summary["note"])
        summary = engine.resume(self.run_id, retry_blocked=True)
        self.assertEqual((summary["status"], len(work.requests)), ("completed", 1))

    def test_an_interrupted_review_is_rerun_even_when_the_task_may_write(self) -> None:
        engine, work, check = self.build(lambda r: review() if is_review(r) else done())
        self.run_id = engine.create_run({"goal": "root", "workdir": self.tmp.name, "task_type": "general",
                                         "access": "workspace-write"})
        task = self.store.tasks(self.run_id)[0]
        self.store.update_task(task["task_id"], status="awaiting_validation", substate="review_running",
                               result=done(), exec_attempts=1)
        attempt = self.store.insert_attempt(task, "reviewer", engine.router.route_review("codex"), self.tmp.name)
        self.store.update_attempt(attempt, pid=2 ** 22 + 12345)
        summary = engine.resume(self.run_id)
        self.assertEqual((summary["status"], summary["acceptance"]), ("completed", "accepted"))
        self.assertEqual(len(work.requests), 0)             # the work itself is not repeated

    def test_a_failed_lead_can_be_retried_without_repeating_its_subtasks(self) -> None:
        state = {"broken": True}

        def responder(request: Request) -> Any:
            if "RESULTS FROM YOUR SUBTASKS" in request.prompt:
                if state["broken"]:
                    raise RuntimeError("service down")
                return done("combined")
            return delegate("child A", "child B") if goal_of(request) == "root" else done()
        engine, work, _ = self.build(responder)
        summary = self.start(engine, review="never")
        self.assertEqual(summary["status"], "failed")
        children_runs = sum(goal_of(r).startswith("child") for r in work.requests)
        state["broken"] = False
        self.assertEqual(engine.resume(self.run_id)["status"], "failed")          # not without approval
        summary = engine.resume(self.run_id, retry_failed=True)
        self.assertEqual((summary["status"], summary["result"]["result"]), ("completed", "combined"))
        self.assertEqual(sum(goal_of(r).startswith("child") for r in work.requests), children_runs)

    def test_a_rejected_result_that_is_retried_gets_a_fresh_review(self) -> None:
        """Seen in a real run: the retried version was judged by the verdicts on the first version."""
        verdicts = iter([review("revise", "wrong"), review("revise", "still wrong"), review()])
        engine, work, check = self.build(lambda r: next(verdicts) if is_review(r) else done())
        self.assertEqual(self.start(engine)["acceptance"], "rejected")
        summary = engine.resume(self.run_id, retry_failed=True)
        self.assertEqual((summary["status"], summary["acceptance"]), ("completed", "accepted"))
        self.assertEqual((len(work.requests), len(check.requests)), (3, 3))     # the third version was reviewed
        self.assertIn("still wrong", work.requests[2].prompt)                   # and was told what was wrong

    def test_finished_tasks_are_not_run_again_on_resume(self) -> None:
        engine, work, _ = self.build(lambda r: done())
        self.start(engine, review="never")
        engine.resume(self.run_id)
        self.assertEqual(len(work.requests), 1)

    def test_cancelling_stops_new_work_and_keeps_what_was_done(self) -> None:
        box: dict[str, Any] = {}

        def responder(request: Request) -> Any:
            if goal_of(request) == "root":
                return delegate("child A", "child B", "child C")
            box["engine"].cancel(self.run_id)
            return done()
        engine, work, _ = self.build(responder, {"max_parallel": 1})
        box["engine"] = engine
        summary = self.start(engine, review="never")
        self.assertEqual(summary["status"], "cancelled")
        self.assertEqual(len(work.requests), 2)             # root, then one child; the rest never start
        self.assertEqual({t["status"] for t in self.store.tasks(self.run_id)}, {"cancelled"})
        with self.assertRaises(EngineError):
            engine.resume(self.run_id)

    def test_the_deadline_stops_the_run(self) -> None:
        engine, _, _ = self.build(lambda r: done())
        self.run_id = engine.create_run({"goal": "root", "workdir": self.tmp.name})
        self.store.update_run(self.run_id, deadline="2000-01-01T00:00:00+00:00")
        self.assertEqual(engine.run(self.run_id)["status"], "deadline_exceeded")

    def test_accept_rejected_promotes_reviewer_rejection_but_refuses_evidport_rejection(self) -> None:
        engine, work, _ = self.build(lambda r: review("revise", "subjective nit") if is_review(r) else done("draft"))
        summary = self.start(engine)
        self.assertEqual((summary["status"], summary["acceptance"]), ("failed", "rejected"))
        calls_before = len(work.requests)
        resumed = engine.resume(self.run_id, accept_rejected=True)
        self.assertEqual((resumed["status"], resumed["acceptance"], len(work.requests)),
                         ("completed", "accepted_with_dissent", calls_before))
        self.assertIn("rejected_accepted_by_person", self.kinds())
        self.assertEqual([(f["round"], f["adjudication"]) for f in resumed["review_findings"]],
                         [(1, "upheld"), (2, "overruled")])

        # Fabricated EvidPort quotation cannot be overridden by --accept-rejected
        ev_engine, _, _ = self.build(
            lambda r: review() if is_review(r) else done(claims=[{"text": "x", "citation": GOOD, "quote": "fake"}]),
            evidence=FakeEvidence({}))
        ev_run = ev_engine.create_run({"goal": "root", "task_type": "general", "workdir": self.tmp.name})
        self.assertEqual(ev_engine.run(ev_run)["acceptance"], "rejected")
        with self.assertRaises(EngineError):
            ev_engine.resume(ev_run, accept_rejected=True)


class WarmReworkAndCli(Case):
    def test_warm_rework_resumes_session_skips_on_mismatch_and_falls_back_to_cold(self) -> None:
        seen_sessions: list[str | None] = []
        seen_prompts: list[str] = []

        def worker(request: Request) -> Result:
            seen_sessions.append(request.resume_session_id)
            seen_prompts.append(request.prompt)
            return Result(ok=True, data=done("draft"),
                          actual={"session_id": "thread-42", "model": request.model, "model_mismatch": False})

        verdicts = iter([review("revise", "fix caption"), review()])
        engine, _, _ = self.build(worker, reviewer=lambda r: next(verdicts))
        summary = self.start(engine)
        self.assertEqual((summary["status"], seen_sessions), ("completed", [None, "thread-42"]))
        self.assertNotIn("YOUR PREVIOUS RESULT", seen_prompts[1])
        self.assertIn("fix caption", seen_prompts[1])

        # Biology safety-classifier fallback (model_mismatch=True) must NOT warm-resume the downgraded session
        mismatch_sessions: list[str | None] = []

        def mismatched_worker(request: Request) -> Result:
            mismatch_sessions.append(request.resume_session_id)
            return Result(ok=True, data=done("draft"),
                          actual={"session_id": "downgraded-sess", "model": "claude-opus-5", "model_mismatch": True})

        verdicts2 = iter([review("revise", "fix it"), review()])
        engine2, _, _ = self.build(mismatched_worker, reviewer=lambda r: next(verdicts2))
        self.start(engine2)
        self.assertEqual(mismatch_sessions, [None, None])

        # Warm resume failure transparently falls back to cold prompt within the same attempt
        fallback_calls: list[tuple[str | None, bool]] = []

        def flaky_resume_worker(request: Request) -> Result:
            fallback_calls.append((request.resume_session_id, "YOUR PREVIOUS RESULT" in request.prompt))
            if request.resume_session_id:
                return Result(ok=False, error="session expired", kind="exit")
            return Result(ok=True, data=done("recovered"), actual={"session_id": "thread-99"})

        verdicts3 = iter([review("revise", "try again"), review()])
        engine3, _, _ = self.build(flaky_resume_worker, reviewer=lambda r: next(verdicts3))
        summary3 = self.start(engine3)
        self.assertEqual(summary3["status"], "completed")
        self.assertEqual(fallback_calls, [(None, False), ("thread-99", False), (None, True)])
        self.assertIn("warm_resume_fallback", self.kinds())

    def test_cli_check_evidence_panel_diff_gate_record_and_accept_rejected(self) -> None:
        import io
        import subprocess
        from contextlib import redirect_stdout
        from unittest import mock
        from research_orchestrator import cli

        repo = Path(self.tmp.name) / "repo"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        (repo / "note.md").write_text("line 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "note.md"], check=True)
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@e",
                        "commit", "-q", "-m", "init"], check=True)
        (repo / "note.md").write_text("line 1\nline 2\n", encoding="utf-8")

        cfg_path = Path(self.tmp.name) / "mock.toml"
        state_dir = Path(self.tmp.name) / "state"
        cfg_path.write_text(
            f'state_dir = "{state_dir.as_posix()}"\n'
            '[channels.codex]\nadapter = "mock"\n[channels.claude]\nadapter = "mock"\n'
            '[channels.gemini]\nadapter = "mock"\n'
            '[routing.review]\nchannels = ["claude", "codex", "gemini"]\npanel = "all"\nquorum = 2\n',
            encoding="utf-8")
        artifact = Path(self.tmp.name) / "artifact.json"
        artifact.write_text(json.dumps(done("verified output", claims=[])), encoding="utf-8")

        def run_cli(*argv: str) -> tuple[int, dict[str, Any]]:
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cli.main(["--config", str(cfg_path), *argv])
            return code, json.loads(buf.getvalue())

        # 1. check-evidence
        code, ev_out = run_cli("check-evidence", "--artifact", str(artifact))
        self.assertEqual((code, ev_out["evidence_status"]), (0, "none"))

        # 2. panel + gate with --diff and MockAdapter responder returning review JSON
        def mock_review_adapters(config: dict[str, Any]):
            return {name: MockAdapter(name, {}, lambda req: review("accept") if is_review(req) else done("ok"))
                    for name in ("codex", "claude", "gemini")}

        with mock.patch("research_orchestrator.cli.build_adapters", side_effect=mock_review_adapters):
            p_code, p_out = run_cli("panel", "--goal", "review diff", "--workdir", str(repo),
                                    "--diff", "--executor", "gemini")
            self.assertEqual((p_code, p_out["verdict"], p_out["accept_count"]), (0, "accept", 3))
            g_code, g_out = run_cli("gate", "--goal", "gate artifact", "--artifact", str(artifact),
                                    "--workdir", str(repo), "--executor", "gemini")
            self.assertEqual((g_code, g_out["overall"]), (0, "accepted"))

        # 3. run ending in rejection -> ro resume --accept-rejected -> ro record --run-id
        def always_revise_adapters(config: dict[str, Any]):
            return {name: MockAdapter(name, {}, lambda req: review("revise", "nit") if is_review(req) else done("v1"))
                    for name in ("codex", "claude", "gemini")}

        with mock.patch("research_orchestrator.cli.build_adapters", side_effect=always_revise_adapters):
            r_code, r_out = run_cli("run", "--goal", "draft plan", "--workdir", str(repo), "--json",
                                    "--review", "always")
            self.assertEqual((r_code, r_out["acceptance"]), (1, "rejected"))
            acc_code, acc_out = run_cli("resume", r_out["run_id"], "--accept-rejected", "--json")
            self.assertEqual((acc_code, acc_out["status"], acc_out["acceptance"]),
                             (0, "completed", "accepted_with_dissent"))

        def fake_pkn(argv, timeout):
            if "lint-round" in argv:
                return 0, json.dumps({"valid": True, "round_id": "ok"}), ""
            return 0, json.dumps({"status": "updated", "round": "demo:round:ok"}), ""

        with mock.patch("research_orchestrator.components._run", side_effect=fake_pkn):
            rec_code, rec_out = run_cli("record", "--run-id", r_out["run_id"], "--project", "demo",
                                        "--memory-state", str(Path(self.tmp.name) / "pkn"))
            self.assertEqual((rec_code, rec_out["ok"], rec_out["project"]), (0, True, "demo"))
            card = json.loads(Path(rec_out["card_path"]).read_text(encoding="utf-8"))
            self.assertEqual((card["schema_version"], card["project"]), (1, "demo"))
            self.assertTrue(any("Dissent on" in u["title"] for u in card["unresolved"]))


if __name__ == "__main__":
    unittest.main()
