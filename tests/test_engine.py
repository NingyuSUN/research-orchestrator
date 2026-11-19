"""Engine behaviour with scripted adapters. No model is called and nothing leaves the temp folder."""
from __future__ import annotations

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


def delegate(*goals: str, task_type: str = "general") -> dict[str, Any]:
    return {"action": "delegate", "summary": "split", "result": "", "claims": [], "unresolved": [],
            "subtasks": [{"goal": g, "task_type": task_type, "acceptance": [], "evidence_queries": [],
                          "memory_queries": []} for g in goals]}


def review(verdict: str = "accept", *issues: str) -> dict[str, Any]:
    return {"verdict": verdict, "summary": verdict,
            "findings": [{"severity": "blocking", "issue": issue} for issue in issues]}


def goal_of(request: Request) -> str:
    return re.search(r"^Goal: (.*)$", request.prompt, re.M).group(1)


def is_review(request: Request) -> bool:
    return "independent reviewer" in request.prompt


class FakeEvidence:
    """Stands in for EvidPort: a quotation's verdict is looked up in a table."""
    enabled = True

    def __init__(self, verdicts: dict[str, str]):
        self.verdicts = verdicts

    def search(self, queries: list[str]) -> dict[str, Any]:
        return {"passages": [{"citation": GOOD, "text": "the stored sentence"}], "errors": []}

    def check(self, citation: str, quote: str) -> dict[str, Any]:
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
        engine, _, _ = self.build(lambda r: review() if is_review(r) else delegate("a", "b", "c"),
                                  {"max_calls": 10, "max_depth": 2})
        summary = self.start(engine)
        self.assertLessEqual(summary["calls_used"], 10)
        self.assertLessEqual(max(t["depth"] for t in self.store.tasks(self.run_id)), 2)
        self.assertEqual(summary["status"], "failed")       # it never produced a result

    def test_too_many_subtasks_are_refused(self) -> None:
        engine, _, _ = self.build(lambda r: delegate(*"abcdefgh") if "rejected" not in r.prompt else done(),
                                  {"max_children": 3})
        self.start(engine, review="never")
        self.assertEqual(len(self.store.tasks(self.run_id)), 1)
        self.assertIn("delegation_rejected", self.kinds())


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
        self.assertEqual(work.requests[1].effort, "high")    # raised one step for the second attempt
        self.assertIn("the stored sentence", work.requests[1].prompt)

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
        engine, _, _ = self.build(lambda r: review("revise", "still wrong") if is_review(r) else done())
        summary = self.start(engine)
        self.assertEqual((summary["status"], summary["acceptance"]), ("failed", "rejected"))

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


if __name__ == "__main__":
    unittest.main()
