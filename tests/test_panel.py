"""Cross-validation: every channel reviews the same result on its own (routing.review.panel = "all")."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any, Callable

from research_orchestrator.adapters import MockAdapter, Request
from research_orchestrator.config import load_config
from research_orchestrator.engine import Engine
from research_orchestrator.store import Store

from test_engine import delegate, done, goal_of, is_review, review, sub


class Unusable(MockAdapter):
    def availability(self) -> str:
        return "signed out"


class Panel(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def build(self, verdicts: dict[str, Any] | None = None, work: Callable[[Request], Any] | None = None,
              limits: dict | None = None, quorum: int = 0, gemini: type = MockAdapter) -> Engine:
        """codex does the work; claude, gemini and codex each review it. `verdicts` gives, per channel,
        a reply, a list of replies used in turn, or an exception to raise."""
        verdicts = dict(verdicts or {})
        config = load_config(None, {
            "state_dir": str(Path(self.tmp.name) / "state"), "limits": {"max_parallel": 3, **(limits or {})},
            "routing": {"review": {"channels": ["claude", "gemini", "codex"], "effort": "high",
                                   "panel": "all", "quorum": quorum}}})
        self.store = Store(Path(config["state_dir"]) / "db.sqlite")
        self.addCleanup(self.store.close)

        def responder(channel: str) -> Callable[[Request], Any]:
            def reply(request: Request) -> Any:
                if not is_review(request):
                    return (work or (lambda r: done()))(request)
                verdict = verdicts.get(channel, review())
                if isinstance(verdict, list):
                    verdict = verdict.pop(0)
                if isinstance(verdict, Exception):
                    raise verdict
                return verdict
            return reply
        self.adapters = {"codex": MockAdapter("codex", {}, responder("codex")),
                         "claude": MockAdapter("claude", {}, responder("claude")),
                         "gemini": gemini("gemini", {}, responder("gemini"))}
        return Engine(config, self.store, self.adapters)

    def start(self, engine: Engine, **spec: Any) -> dict[str, Any]:
        spec = {"goal": "root", "task_type": "general", "workdir": self.tmp.name, **spec}
        self.run_id = engine.create_run(spec)
        return engine.run(self.run_id)

    def reviews(self, channel: str) -> list[Request]:
        return [r for r in self.adapters[channel].requests if is_review(r)]

    def test_all_three_review_and_all_must_accept(self) -> None:
        summary = self.start(self.build())
        self.assertEqual((summary["status"], summary["acceptance"], summary["calls_used"]),
                         ("completed", "accepted", 4))
        self.assertEqual([len(self.reviews(c)) for c in ("claude", "gemini", "codex")], [1, 1, 1])
        self.assertIn("3 of 3 reviewers accepted", summary["note"])
        independent = {a["channel"]: a["independent"] for a in summary["attempts"] if a["role"] == "reviewer"}
        self.assertEqual(independent, {"claude": True, "gemini": True, "codex": False})   # codex did the work

    def test_reviewers_do_not_see_each_others_verdicts(self) -> None:
        verdict = review()
        verdict["summary"] = "CLAUDE-SAYS-FINE"
        self.start(self.build({"claude": verdict}, limits={"max_parallel": 1}))    # one after another
        for channel in ("gemini", "codex"):
            self.assertNotIn("CLAUDE-SAYS-FINE", self.reviews(channel)[0].prompt)

    def test_one_request_for_revision_sends_the_work_back_with_its_source(self) -> None:
        engine = self.build({"gemini": [review("revise", "the denominator is wrong"), review()]})
        summary = self.start(engine)
        self.assertEqual((summary["status"], summary["acceptance"], summary["calls_used"]),
                         ("completed", "accepted", 8))                 # work, 3 reviews, rework, 3 reviews
        rework = [r for r in self.adapters["codex"].requests if not is_review(r)][1]
        self.assertIn("[gemini] the denominator is wrong", rework.prompt)

    def test_one_escalation_hands_the_result_to_a_person(self) -> None:
        summary = self.start(self.build({"claude": review("escalate", "needs a geneticist")}))
        self.assertEqual((summary["status"], summary["acceptance"]), ("completed", "review_required"))
        self.assertIn("claude escalated", summary["note"])

    def test_a_reviewer_that_fails_means_no_acceptance(self) -> None:
        summary = self.start(self.build({"gemini": RuntimeError("timed out")}))
        self.assertEqual(summary["acceptance"], "review_required")
        self.assertIn("2 of 3 reviewers accepted", summary["note"])
        self.assertIn("gemini", summary["note"])

    def test_a_quorum_of_two_tolerates_one_failed_reviewer(self) -> None:
        summary = self.start(self.build({"gemini": RuntimeError("timed out")}, quorum=2))
        self.assertEqual(summary["acceptance"], "accepted")
        # the note says who accepted, that one of them also did the work, and who dropped out
        self.assertIn("2 of 3 reviewers accepted (claude, codex [did the work])", summary["note"])
        self.assertIn("gemini: the review call did not complete", summary["note"])

    def test_a_quorum_of_two_still_sends_work_back_when_the_third_reviewer_objects(self) -> None:
        engine = self.build({"gemini": review("revise", "wrong unit")}, limits={"max_rework": 0}, quorum=2)
        summary = self.start(engine)
        self.assertEqual((summary["status"], summary["acceptance"]), ("failed", "rejected"))

    def test_a_quorum_of_two_still_waits_for_a_person_when_one_reviewer_escalates(self) -> None:
        summary = self.start(self.build({"claude": review("escalate", "needs a geneticist")}, quorum=2))
        self.assertEqual(summary["acceptance"], "review_required")

    def test_two_failed_reviewers_are_too_many_for_a_quorum_of_two(self) -> None:
        engine = self.build({"gemini": RuntimeError("down"), "claude": RuntimeError("down")}, quorum=2)
        self.assertEqual(self.start(engine)["acceptance"], "review_required")

    def test_the_recommended_settings_use_a_quorum_of_two(self) -> None:
        from research_orchestrator.config import repo_root
        config = load_config(repo_root() / "configs" / "recommended.toml", {"state_dir": "C:/tmp/ro-state"})
        self.assertEqual((config["routing"]["review"]["panel"], config["routing"]["review"]["quorum"]), ("all", 2))

    def test_the_channel_that_did_the_work_cannot_supply_the_only_acceptance(self) -> None:
        engine = self.build({"claude": RuntimeError("down"), "gemini": RuntimeError("down")}, quorum=1)
        self.assertEqual(self.start(engine)["acceptance"], "review_required")

    def test_a_reviewer_that_is_not_usable_is_named_and_blocks_acceptance(self) -> None:
        summary = self.start(self.build(gemini=Unusable))
        self.assertEqual(summary["acceptance"], "review_required")
        self.assertIn("gemini: not usable (signed out)", summary["note"])
        self.assertEqual(summary["calls_used"], 3)

    def test_reviews_that_do_not_fit_the_budget_are_reported_not_skipped_silently(self) -> None:
        summary = self.start(self.build(limits={"max_calls": 3}))
        self.assertEqual((summary["acceptance"], summary["calls_used"]), ("review_required", 3))
        self.assertIn("no call budget left for this review", summary["note"])

    def test_a_split_keeps_back_calls_for_every_reviewer(self) -> None:
        def work(request: Request) -> Any:
            if "RESULTS FROM YOUR SUBTASKS" in request.prompt:
                return done("combined")
            return delegate(sub("a", "s1", task_type="analysis"), sub("b", "s2")) if goal_of(request) == "root" \
                else done()
        engine = self.build(work=work, limits={"max_calls": 20})
        summary = self.start(engine)
        tasks = {t["goal"]: t for t in self.store.tasks(self.run_id)}
        # root: 1 used, 1 for combining and 3 for its reviews kept back; 15 shared between two subtasks
        self.assertEqual(tasks["a"]["budget_calls"] + tasks["b"]["budget_calls"], 20 - 1 - 4)
        self.assertEqual((summary["status"], summary["acceptance"]), ("completed", "accepted"))
        self.assertIn("or 4 when its type is one of", self.adapters["codex"].requests[0].prompt)
        # the reviewed subtask (analysis) took work + 3 reviews; the other was not reviewed
        self.assertEqual((tasks["a"]["calls_used"], tasks["b"]["calls_used"]), (4, 1))

    def test_after_a_restart_only_the_missing_review_is_run(self) -> None:
        engine = self.build()
        self.run_id = engine.create_run({"goal": "root", "task_type": "general", "workdir": self.tmp.name})
        task = self.store.tasks(self.run_id)[0]
        worker = self.store.insert_attempt(task, "worker", engine.router.route_task("general"), self.tmp.name)
        self.store.update_attempt(worker, status="succeeded")
        self.store.update_task(task["task_id"], status="awaiting_validation", substate="review_running",
                               result=done(), exec_attempts=1)
        task = self.store.task(task["task_id"])
        routes, _ = engine.router.review_panel("codex")
        for route in routes:
            if route["channel"] == "gemini":      # this one was in flight when the orchestrator stopped
                lost = self.store.insert_attempt(task, "reviewer", {**route, "round": 1}, self.tmp.name)
                self.store.update_attempt(lost, pid=2 ** 22 + 12345)
            else:
                self.store.add_check(self.run_id, task["task_id"], "review", "accept",
                                     {"channel": route["channel"], "independent": route["independent"],
                                      "round": 1, "summary": "fine", "findings": []})
        summary = engine.resume(self.run_id)
        self.assertEqual((summary["status"], summary["acceptance"]), ("completed", "accepted"))
        self.assertEqual([len(self.reviews(c)) for c in ("claude", "gemini", "codex")], [0, 1, 0])


if __name__ == "__main__":
    unittest.main()
