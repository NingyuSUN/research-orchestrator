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
              limits: dict | None = None, quorum: int = 0, gemini: type = MockAdapter,
              plan: str = "none") -> Engine:
        """codex does the work; claude, gemini and codex each review it. `verdicts` gives, per channel,
        a reply, a list of replies used in turn, or an exception to raise."""
        verdicts = dict(verdicts or {})
        config = load_config(None, {
            "state_dir": str(Path(self.tmp.name) / "state"), "limits": {"max_parallel": 3, **(limits or {})},
            "routing": {"review": {"channels": ["claude", "gemini", "codex"], "effort": "high",
                                   "panel": "all", "quorum": quorum, "plan": plan}}})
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
        self.assertEqual((config["routing"]["review"]["panel"], config["routing"]["review"]["quorum"]), ("single", 2))
        self.assertEqual((config["tiers"]["deep"]["panel"], config["tiers"]["deep"]["majority_quorum"]),
                         ("all", True))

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


def is_plan_review(request: Request) -> bool:
    return "WORK PLAN UNDER REVIEW" in request.prompt


class PlanReview(Panel):
    """The split proposed by the lead is cross-validated before any subtask exists."""

    def lead(self, *plans: Any) -> Callable[[Request], Any]:
        """A lead that proposes `plans` in turn, and combines once its subtasks are done."""
        queue = list(plans)

        def work(request: Request) -> Any:
            if "RESULTS FROM YOUR SUBTASKS" in request.prompt:
                return done("combined")
            return queue.pop(0) if goal_of(request) == "root" else done("did " + goal_of(request))
        return work

    def goals(self) -> list[str]:
        return [t["goal"] for t in self.store.tasks(self.run_id)]

    def kinds(self) -> list[str]:
        return [e["kind"] for e in self.store.events(self.run_id)]

    def test_no_subtask_exists_until_the_reviewers_pass_the_plan(self) -> None:
        engine = self.build(work=self.lead(delegate(sub("fit", "s1"), sub("plot", "s2", depends_on=["s1"]))),
                            plan="root", limits={"max_calls": 30})
        summary = self.start(engine)
        self.assertEqual((summary["status"], summary["acceptance"]), ("completed", "accepted"))
        kinds = self.kinds()
        self.assertLess(kinds.index("plan_proposed"), kinds.index("plan_review_concluded"))
        self.assertLess(kinds.index("plan_review_concluded"), kinds.index("delegated"))
        # lead, 3 plan reviews, 2 subtasks, combining, 3 result reviews
        self.assertEqual(summary["calls_used"], 10)
        plan_prompt = next(r for c in self.adapters.values() for r in c.requests if is_plan_review(r))
        for expected in ('"id": "s2"', '"depends_on": [\n    "s1"', '"would_run_on": "codex"', "Coverage:"):
            self.assertIn(expected, plan_prompt.prompt)

    def test_an_objection_sends_the_plan_back_to_the_lead_before_anything_runs(self) -> None:
        engine = self.build({"gemini": [review("revise", "s1 mixes fitting and plotting"), review(), review()]},
                            work=self.lead(delegate(sub("everything", "s1")),
                                           delegate(sub("fit", "s1"), sub("plot", "s2", depends_on=["s1"]))),
                            plan="root", limits={"max_calls": 30})
        summary = self.start(engine)
        self.assertEqual((summary["status"], summary["acceptance"]), ("completed", "accepted"))
        self.assertEqual(self.goals(), ["root", "fit", "plot"])            # "everything" was never created
        root_calls = [r for r in self.adapters["codex"].requests if goal_of(r) == "root" and not is_review(r)]
        replan = root_calls[1]
        self.assertIn("[gemini] s1 mixes fitting and plotting", replan.prompt)
        self.assertIn("YOUR PREVIOUS PLAN", replan.prompt)                 # it revises the plan it made
        self.assertIn('"goal": "everything"', replan.prompt)
        combine = root_calls[2]                                            # the accepted plan is not a "previous" one
        self.assertIn("RESULTS FROM YOUR SUBTASKS", combine.prompt)
        self.assertNotIn("YOUR PREVIOUS", combine.prompt)

    def test_a_plan_rejected_twice_waits_for_a_person_who_can_approve_it(self) -> None:
        objection = review("revise", "still wrong")
        engine = self.build({"claude": [objection, objection, review()]},
                            work=self.lead(delegate(sub("a", "s1")), delegate(sub("b", "s1"))),
                            plan="root", limits={"max_calls": 30})
        summary = self.start(engine)
        self.assertEqual(summary["status"], "blocked")
        self.assertEqual(self.goals(), ["root"])
        self.assertTrue(summary["note"].startswith("plan: 1 of 3 reviewers (claude) asked for a different split"))
        self.assertIn("--approve-plan", summary["note"])
        self.assertEqual(engine.resume(self.run_id)["status"], "blocked")       # not without a decision
        summary = engine.resume(self.run_id, approve_plan=True)
        self.assertEqual((summary["status"], self.goals()), ("completed", ["root", "b"]))
        self.assertIn("plan_approved_by_person", self.kinds())
        self.assertEqual([(f["round"], f["phase"], f["adjudication"]) for f in summary["review_findings"]],
                         [(1, "plan", "upheld"), (2, "plan", "overruled")])
        self.assertIn("delegate", [r["verdict"] for r in summary["call_outcomes"]])

    def test_an_escalated_plan_can_be_sent_back_for_another_try(self) -> None:
        engine = self.build({"codex": [review("escalate", "which cohort is in scope?"), review(), review()]},
                            work=self.lead(delegate(sub("a", "s1")), delegate(sub("b", "s1"))),
                            plan="root", limits={"max_calls": 30})
        summary = self.start(engine)
        self.assertEqual((summary["status"], self.goals()), ("blocked", ["root"]))
        self.assertTrue(summary["note"].startswith("plan: codex escalated"))
        summary = engine.resume(self.run_id, retry_blocked=True)
        self.assertEqual((summary["status"], self.goals()), ("completed", ["root", "b"]))

    def test_two_reviewers_passing_a_plan_is_enough_when_the_third_drops_out(self) -> None:
        engine = self.build({"gemini": [RuntimeError("timed out"), review()]},
                            work=self.lead(delegate(sub("a", "s1"))), plan="root", quorum=2,
                            limits={"max_calls": 30})
        summary = self.start(engine)
        self.assertEqual((summary["status"], self.goals()), ("completed", ["root", "a"]))
        self.assertIn("plan_accepted", self.kinds())

    def test_the_calls_for_the_plan_review_are_kept_back_from_the_subtasks(self) -> None:
        engine = self.build(work=self.lead(delegate(sub("a", "s1"), sub("b", "s2"))), plan="root",
                            limits={"max_calls": 20})
        self.start(engine)
        tasks = {t["goal"]: t for t in self.store.tasks(self.run_id)}
        # 20 - 1 (lead) - 3 (plan reviews) - 1 (combining) - 3 (result reviews) = 12 for the subtasks
        self.assertEqual(tasks["a"]["budget_calls"] + tasks["b"]["budget_calls"], 12)
        self.assertIn("Call budget for subtasks: 12 in total", self.adapters["codex"].requests[0].prompt)

    def test_plan_only_stops_after_the_plan_has_passed_review(self) -> None:
        engine = self.build(work=self.lead(delegate(sub("a", "s1"))), plan="root", limits={"max_calls": 30})
        self.run_id = engine.create_run({"goal": "root", "task_type": "general", "workdir": self.tmp.name})
        summary = engine.run(self.run_id, plan_only=True)
        self.assertEqual((summary["status"], summary["calls_used"], self.goals()), ("planned", 4, ["root", "a"]))

    def test_an_ordinary_task_is_handed_out_directly(self) -> None:
        """The standard tier: no review of the split, the lead at its usual effort."""
        engine = self.build(work=self.lead(delegate(sub("a", "s1"))), limits={"max_calls": 30})
        summary = self.start(engine, task_type="manage")
        self.assertEqual((summary["status"], summary["tier"]), ("completed", "standard"))
        self.assertNotIn("plan_proposed", self.kinds())
        self.assertEqual(sum(is_plan_review(r) for c in self.adapters.values() for r in c.requests), 0)
        self.assertEqual(self.adapters["codex"].requests[0].effort, "high")

    def test_the_deep_tier_reviews_the_split_and_raises_the_lead(self) -> None:
        engine = self.build(work=self.lead(delegate(sub("a", "s1"))), limits={"max_calls": 30})
        summary = self.start(engine, task_type="manage", tier="deep")
        self.assertEqual((summary["status"], summary["tier"]), ("completed", "deep"))
        self.assertLess(self.kinds().index("plan_review_concluded"), self.kinds().index("delegated"))
        self.assertEqual(self.adapters["codex"].requests[0].effort, "xhigh")
        child = next(t for t in self.store.tasks(self.run_id) if t["goal"] == "a")
        self.assertEqual(child["spec"]["tier"], "deep")                    # subtasks inherit the tier
        self.assertIn("[deep tier]", __import__("research_orchestrator.report", fromlist=["tree"]).tree(summary))

    def test_an_unknown_tier_is_refused(self) -> None:
        from research_orchestrator.engine import EngineError
        engine = self.build()
        with self.assertRaises(EngineError):
            engine.create_run({"goal": "x", "workdir": self.tmp.name, "tier": "extreme"})

    def test_only_the_root_plan_is_reviewed_in_root_mode(self) -> None:
        def work(request: Request) -> Any:
            if "RESULTS FROM YOUR SUBTASKS" in request.prompt:
                return done("combined")
            return {"root": delegate(sub("mid", "s1")), "mid": delegate(sub("leaf", "s1"))}.get(
                goal_of(request), done())
        engine = self.build(work=work, plan="root", limits={"max_calls": 40})
        summary = self.start(engine)
        self.assertEqual((summary["status"], self.goals()), ("completed", ["root", "mid", "leaf"]))
        plan_reviews = sum(is_plan_review(r) for c in self.adapters.values() for r in c.requests)
        self.assertEqual(plan_reviews, 3)                                   # the root's plan only


def minor_review(*issues: str) -> dict[str, Any]:
    return {"verdict": "revise", "summary": "minor suggestions",
            "findings": [{"severity": "minor", "issue": issue} for issue in issues]}


class QuorumDissentAndGates(Panel):
    def build_custom(self, verdicts: dict[str, Any] | None = None, work: Callable[[Request], Any] | None = None,
                     review_cfg: dict[str, Any] | None = None, limits: dict | None = None,
                     evidence: Any = None) -> Engine:
        verdicts = dict(verdicts or {})
        config = load_config(None, {
            "state_dir": str(Path(self.tmp.name) / "state"),
            "limits": {"max_parallel": 3, "max_calls": 30, **(limits or {})},
            "routing": {"review": {"channels": ["claude", "gemini", "codex"], "effort": "high",
                                   "panel": "all", "quorum": 2, **(review_cfg or {})}}})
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
                         "gemini": MockAdapter("gemini", {}, responder("gemini"))}
        return Engine(config, self.store, self.adapters, evidence=evidence)

    def test_minor_only_revise_does_not_force_rework_by_default(self) -> None:
        engine = self.build_custom({"gemini": minor_review("prefer a clearer axis label")})
        summary = self.start(engine)
        self.assertEqual((summary["status"], summary["acceptance"], summary["calls_used"]),
                         ("completed", "accepted", 4))
        self.assertIn("minor notes from gemini", summary["note"])
        events = [e["kind"] for e in self.store.events(self.run_id)]
        self.assertIn("minor_revise_noted", events)

    def test_rework_on_minor_can_be_re_enabled(self) -> None:
        engine = self.build_custom({"gemini": [minor_review("nit"), review()]},
                                   review_cfg={"rework_on_minor": True})
        summary = self.start(engine)
        self.assertEqual((summary["status"], summary["calls_used"]), ("completed", 8))

    def test_round_two_quorum_accepts_with_dissent_when_one_reviewer_persists(self) -> None:
        objection = review("revise", "theoretical FIFO edge case")
        engine = self.build_custom({"codex": [objection, objection]})
        summary = self.start(engine)
        self.assertEqual((summary["status"], summary["acceptance"], summary["calls_used"]),
                         ("completed", "accepted_with_dissent", 8))
        self.assertIn("dissent from codex", summary["note"])
        self.assertEqual([(f["round"], f["reviewer_channel"], f["independent"], f["adjudication"])
                          for f in summary["review_findings"]], [(1, "codex", 0, "upheld"), (2, "codex", 0, "overruled")])
        report = (Path(summary["run_dir"]) / "REPORT.md").read_text(encoding="utf-8")
        self.assertIn("## Root result (ACCEPTED WITH DISSENT:", report)
        self.assertIn("theoretical FIFO edge case", report)

    def test_dissent_quorum_still_requires_an_independent_acceptance(self) -> None:
        # codex did the work; if both claude and gemini keep objecting, 1 non-independent accept < quorum
        objection = review("revise", "broken")
        engine = self.build_custom({"claude": [objection, objection], "gemini": [objection, objection]})
        summary = self.start(engine)
        self.assertEqual((summary["status"], summary["acceptance"]), ("failed", "rejected"))

    def test_leaf_panel_single_uses_one_independent_reviewer_while_root_uses_all_three(self) -> None:
        def work(request: Request) -> Any:
            if "RESULTS FROM YOUR SUBTASKS" in request.prompt:
                return done("combined")
            return delegate(sub("analyse", "s1", task_type="analysis"), sub("plain", "s2")) \
                if goal_of(request) == "root" else done()

        engine = self.build_custom(work=work, review_cfg={"leaf_panel": "single"}, limits={"max_calls": 20})
        summary = self.start(engine)
        tasks = {t["goal"]: t for t in self.store.tasks(self.run_id)}
        self.assertEqual((summary["status"], summary["acceptance"]), ("completed", "accepted"))
        # leaf analysis subtask: 1 work + 1 single cross-vendor review = 2 calls (not 4!)
        self.assertEqual((tasks["analyse"]["calls_used"], tasks["plain"]["calls_used"]), (2, 1))
        self.assertIn("or 2 when its type is one of", self.adapters["codex"].requests[0].prompt)

    def test_composable_run_panel_and_run_gate_without_rework_loop(self) -> None:
        from test_engine import FakeEvidence, GOOD
        engine = self.build_custom(
            verdicts={"codex": minor_review("small style note")},
            evidence=FakeEvidence({"exact quote": "admitted"}))
        # Passing executor="gemini" marks claude and codex independent=True and gemini independent=False
        good_result = {"summary": "s", "result": "deliverable",
                       "claims": [{"text": "c1", "citation": GOOD, "quote": "exact quote"}], "unresolved": []}
        gate = engine.run_gate(goal="verify claim", result=good_result, acceptance=["accurate"],
                               executor="gemini", workdir=self.tmp.name)
        self.assertEqual((gate["overall"], gate["evidence_status"]), ("accepted", "admitted"))
        indep = {r["channel"]: r["independent"] for r in gate["panel"]["reviews"]}
        self.assertEqual(indep, {"claude": True, "codex": True, "gemini": False})
        self.assertEqual(len(gate["minor_findings"]), 1)
        self.assertEqual(gate["blocking_findings"], [])

        # Stage-4 rejected quotation short-circuits before any LLM reviewer is called
        bad_result = {"summary": "s", "result": "deliverable",
                      "claims": [{"text": "c1", "citation": GOOD, "quote": "fabricated"}], "unresolved": []}
        before = sum(len(a.requests) for a in self.adapters.values())
        rejected = engine.run_gate(goal="verify claim", result=bad_result, executor="gemini", workdir=self.tmp.name)
        after = sum(len(a.requests) for a in self.adapters.values())
        self.assertEqual((rejected["overall"], rejected["evidence_status"], rejected["panel"]),
                         ("rejected", "rejected", None))
        self.assertEqual(after, before)

    def test_p3_kill_rule_standard_single_vs_deep_majority_quorum_panel(self) -> None:
        from research_orchestrator.config import repo_root
        config = load_config(repo_root() / "configs" / "recommended.toml",
                             {"state_dir": str(Path(self.tmp.name) / "rec-state")})
        store = Store(Path(config["state_dir"]) / "db.sqlite")
        self.addCleanup(store.close)
        verdicts: dict[str, Any] = {"codex": review("revise", "single-vendor false positive")}

        def responder(channel: str) -> Callable[[Request], Any]:
            def reply(request: Request) -> Any:
                if not is_review(request):
                    return done("deliverable")
                v = verdicts.get(channel, review())
                return v.pop(0) if isinstance(v, list) else v
            return reply

        adapters = {c: MockAdapter(c, {}, responder(c)) for c in ("codex", "claude", "gemini")}
        engine = Engine(config, store, adapters)

        # 1. Standard tier: 1 work (analysis -> codex Astra 6.2) + 1 asymmetric review (claude Opus 5.5) = 2 calls
        std_id = engine.create_run({"goal": "std", "task_type": "analysis", "workdir": self.tmp.name})
        std_summary = engine.run(std_id)
        self.assertEqual((std_summary["status"], std_summary["acceptance"], std_summary["calls_used"]),
                         ("completed", "accepted", 2))
        self.assertEqual(adapters["codex"].requests[-1].model, "gpt-6.2-astra")
        self.assertEqual(adapters["claude"].requests[-1].model, "claude-opus-5-5")

        # 2. Deep tier: 3-vendor asymmetric panel (Opus 5.5 + Flash 3.8 + Astra 6.2) with 2/3 majority_quorum
        deep_id = engine.create_run({"goal": "deep", "task_type": "analysis", "tier": "deep",
                                     "workdir": self.tmp.name})
        deep_summary = engine.run(deep_id)
        self.assertEqual((deep_summary["status"], deep_summary["acceptance"], deep_summary["calls_used"]),
                         ("completed", "accepted_with_dissent", 4))
        self.assertIn("dissent from codex", deep_summary["note"])
        self.assertEqual(adapters["gemini"].requests[-1].model, "gemini-3.8-flash")

        # 3. Budget tier: 3-vendor ultra-low-quota 2/3 panel (Haiku 5.5 + Flash 3.8 + Terra 6.1)
        gate = engine.run_gate(goal="gate-budget",
                               result={"summary": "s", "result": "r", "claims": [], "unresolved": []},
                               executor="codex", tier="budget", workdir=self.tmp.name)
        self.assertEqual((gate["overall"], gate["panel"]["panel_mode"], gate["panel"]["tier"]),
                         ("accepted_with_dissent", "all", "budget"))
        self.assertEqual({r["channel"]: r["model"] for r in gate["panel"]["reviews"]},
                         {"claude": "claude-haiku-5-5", "gemini": "gemini-3.8-flash", "codex": "gpt-6.1-terra"})


if __name__ == "__main__":
    unittest.main()
