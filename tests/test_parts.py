"""Routing, configuration, protocol and adapter parsing."""
from __future__ import annotations

import unittest
from typing import Any

from research_orchestrator.adapters.claude_cli import ClaudeCliAdapter, parse_result
from research_orchestrator.adapters.codex_cli import CodexCliAdapter, parse_events
from research_orchestrator.adapters.base import Request
from research_orchestrator.config import ConfigError, load_config, on_cloud_drive
from research_orchestrator.protocol import WORK_SCHEMA, check_schema, extract_json, normalize_spec
from research_orchestrator.routing import Router, RoutingError


class Routing(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config(None, {"state_dir": "C:/tmp/ro-state"})

    def test_an_unusable_channel_is_skipped_and_the_reason_is_kept(self) -> None:
        router = Router(self.config, {"codex": "", "claude": "", "gemini": "CLI not installed"})
        route = router.route_task("literature")
        self.assertEqual(route["channel"], "claude")
        self.assertEqual(route["skipped"], {"gemini": "CLI not installed"})
        self.assertIn("gemini", route["reason"])

    def test_the_reviewer_is_a_different_channel_when_one_exists(self) -> None:
        router = Router(self.config, {"codex": "", "claude": "", "gemini": "x"})
        self.assertEqual(router.route_review("claude")["channel"], "codex")
        self.assertEqual(router.route_review("codex")["channel"], "claude")

    def test_a_lone_channel_reviewing_itself_is_flagged(self) -> None:
        router = Router(self.config, {"codex": "", "claude": "down", "gemini": "x"})
        route = router.route_review("codex")
        self.assertEqual((route["channel"], route["independent"]), ("codex", False))

    def test_effort_rises_one_step_per_rework_and_stops_at_the_maximum(self) -> None:
        router = Router(self.config, {"codex": "", "claude": ""})
        self.assertEqual([router.route_task("general", n)["effort"] for n in range(4)],
                         ["medium", "high", "xhigh", "xhigh"])     # these channels map nothing above xhigh

    def test_no_usable_channel_is_an_error_not_a_silent_fallback(self) -> None:
        with self.assertRaises(RoutingError):
            Router(self.config, {"codex": "down", "claude": "down"}).route_task("general")

    def test_an_unknown_task_type_uses_the_general_rule_and_says_so(self) -> None:
        route = Router(self.config, {"codex": "", "claude": ""}).route_task("poetry")
        self.assertIn("used 'general'", route["reason"])


class Config(unittest.TestCase):
    def test_low_effort_is_refused_everywhere(self) -> None:
        with self.assertRaises(ConfigError):
            load_config(None, {"effort": {"minimum": "low"}})
        with self.assertRaises(ConfigError):
            load_config(None, {"routing": {"review": {"channels": ["claude"], "effort": "low"}}})

    def test_the_effort_floor_cannot_be_bypassed_through_a_channel(self) -> None:
        """Found by a real audit run: only policy names were checked, not what is sent."""
        with self.assertRaises(ConfigError):
            load_config(None, {"channels": {"claude": {"effort_map": {"medium": "low"}}}})
        with self.assertRaises(ConfigError):
            load_config(None, {"channels": {"codex": {"effort_map": {"low": "low"}}}})
        with self.assertRaises(ConfigError):
            load_config(None, {"channels": {"claude": {"extra_args": ["--effort", "low"]}}})
        with self.assertRaises(ConfigError):
            load_config(None, {"channels": {"claude": {"command": ["claude", "--effort", "low"]}}})
        load_config(None, {"channels": {"claude": {"effort_map": {"medium": "think"}}}})   # a channel's own word

    def test_a_config_file_can_build_on_another(self) -> None:
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "base.toml").write_text(
                '[limits]\nmax_calls = 30\nmax_depth = 1\n[channels.claude]\nmodel = "claude-fable-5-2"\n',
                encoding="utf-8")
            Path(folder, "site.toml").write_text(
                'include = ["base.toml"]\n[limits]\nmax_depth = 3\n[channels.claude]\ncommand = ["claude.exe"]\n',
                encoding="utf-8")
            config = load_config(Path(folder, "site.toml"), {"state_dir": "C:/tmp/ro-state"})
        self.assertEqual((config["limits"]["max_calls"], config["limits"]["max_depth"]), (30, 3))
        self.assertEqual((config["channels"]["claude"]["model"], config["channels"]["claude"]["command"]),
                         ("claude-fable-5-2", ["claude.exe"]))

    def test_the_recommended_settings_load_and_keep_the_floor(self) -> None:
        from research_orchestrator.config import repo_root
        config = load_config(repo_root() / "configs" / "recommended.toml", {"state_dir": "C:/tmp/ro-state"})
        router = Router(config, {"codex": "", "claude": "", "gemini": ""})
        routes = {t: router.route_task(t) for t in router.task_types()}
        self.assertEqual({t: r["channel"] for t, r in routes.items()},
                         {"manage": "claude", "literature": "gemini", "analysis": "codex", "code": "codex",
                          "figure": "codex", "writing": "claude", "general": "claude"})
        self.assertEqual(config["channels"]["claude"]["model"], "claude-fable-5-2")
        self.assertEqual({t: r["effort"] for t, r in routes.items() if r["effort"] != "high"},
                         {"manage": "xhigh"})                    # the lead decides at its ceiling
        # ordinary tasks use 1 asymmetric cross-vendor reviewer; deep & budget tiers run 2/3 majority-quorum panels
        self.assertEqual((config["default_tier"], config["tiers"]["standard"]),
                         ("standard", {"plan": "none", "panel": "single"}))
        self.assertEqual(config["tiers"]["deep"],
                         {"plan": "root", "panel": "all", "majority_quorum": True, "effort": {"manage": "xhigh"}})
        self.assertEqual(config["tiers"]["budget"],
                         {"plan": "none", "panel": "all", "majority_quorum": True,
                          "review_models": {"claude": "claude-haiku-5-5", "codex": "gpt-6.1-terra",
                                            "gemini": "gemini-3.8-flash"}})
        self.assertEqual({k: config["channels"][k]["review_model"] for k in ("claude", "codex", "gemini")},
                         {"claude": "claude-opus-5-5", "codex": "gpt-6.2-astra", "gemini": "gemini-3.8-flash"})
        self.assertTrue(config["validator"]["auto_from_claims"])
        self.assertNotIn("default_tier", config["routing"]["review"])
        self.assertEqual(router.route_task("analysis", effort="xhigh")["effort_param"], "max")   # codex: xhigh -> max
        # hard analysis: one step up is "xhigh", which this channel sends as max
        self.assertEqual(router.route_task("analysis", hard=True)["effort_param"], "max")
        # Carbon has nothing above high; Claude is capped at xhigh
        self.assertEqual(router.route_task("literature", escalation=3)["effort_param"], "high")
        self.assertEqual(router.route_task("general", escalation=3)["effort_param"], "xhigh")   # claude ceiling
        self.assertEqual(router.route_task("manage", escalation=3)["effort_param"], "xhigh")
        # Asymmetric review routing: authors stay on flagship models while reviewers use high-specificity review_model
        std_panel, std_missing = router.review_panel("codex")
        self.assertEqual(([(r["channel"], r["model"]) for r in std_panel], [r["independent"] for r in std_panel], std_missing),
                         ([("claude", "claude-opus-5-5")], [True], {}))
        claude_rev = router.route_review("claude")              # when claude did the work -> gemini-3.8-flash reviews
        self.assertEqual((claude_rev["channel"], claude_rev["model"], claude_rev["independent"]),
                         ("gemini", "gemini-3.8-flash", True))
        panel, missing = router.review_panel("codex", tier="deep")  # deep: asymmetric 3-vendor 2/3 panel
        self.assertEqual(([(r["channel"], r["model"]) for r in panel], [r["independent"] for r in panel], missing),
                         ([("claude", "claude-opus-5-5"), ("gemini", "gemini-3.8-flash"), ("codex", "gpt-6.2-astra")],
                          [True, True, False], {}))
        budget_panel, _ = router.review_panel("codex", tier="budget")
        self.assertEqual([(r["channel"], r["model"]) for r in budget_panel],
                         [("claude", "claude-haiku-5-5"), ("gemini", "gemini-3.8-flash"), ("codex", "gpt-6.1-terra")])
        self.assertEqual({r["effort_param"] for r in panel}, {"high"})
        self.assertTrue(router.review_rule("deep")["majority_quorum"])
        self.assertTrue(router.review_rule("budget")["majority_quorum"])
        self.assertFalse(router.review_rule("standard")["majority_quorum"])
        leaf_panel, _ = router.review_panel("codex", depth=1, tier="deep")   # leaf: single independent reviewer
        self.assertEqual([(r["channel"], r["model"]) for r in leaf_panel], [("claude", "claude-opus-5-5")])
        self.assertFalse(config["effort"]["escalate_on_rework"])
        self.assertEqual(config["routing"]["review"]["dissent_quorum_after_rework"], 1)

    def test_the_recommended_light_models_and_easy_effort(self) -> None:
        from research_orchestrator.config import repo_root
        config = load_config(repo_root() / "configs" / "recommended.toml", {"state_dir": "C:/tmp/ro-state"})
        router = Router(config, {"codex": "", "claude": "", "gemini": ""})
        self.assertEqual({name: channel["light_model"] for name, channel in config["channels"].items()},
                         {"claude": "claude-opus-5-5", "codex": "gpt-6.2-sol", "gemini": "gemini-4-neon"})
        light = router.route_task("code", light=True)                       # second-tier model, usual effort
        self.assertEqual((light["model"], light["effort_param"]), ("gpt-6.2-sol", "high"))
        speed = router.route_task("analysis", speed=True)                     # main model, low effort
        self.assertEqual((speed["model"], speed["effort_param"]), ("gpt-6.2-astra", "medium"))
        both = router.route_task("literature", speed=True, light=True)
        self.assertEqual((both["model"], both["effort_param"]), ("gemini-4-neon", "medium"))
        with self.assertRaises(ConfigError):
            load_config(None, {"effort": {"speed": "low"}})
        with self.assertRaises(ConfigError):
            load_config(None, {"channels": {"gemini": {"light_model": "gemini-4-neon-low"}}})

    def test_the_earlier_difficulty_names_are_still_read(self) -> None:
        self.assertEqual(normalize_spec({"goal": "x", "difficulty": "easy"})["difficulty"], "speed")
        self.assertEqual(normalize_spec({"goal": "x", "difficulty": "routine"})["difficulty"], "basic")
        self.assertEqual(normalize_spec({"goal": "x"})["difficulty"], "basic")
        with self.assertRaises(ValueError):
            normalize_spec({"goal": "x", "difficulty": "trivial"})

    def test_tier_settings_are_checked(self) -> None:
        with self.assertRaises(ConfigError):
            load_config(None, {"default_tier": "nonexistent"})
        with self.assertRaises(ConfigError):
            load_config(None, {"tiers": {"deep": {"effort": {"manage": "low"}}}})
        with self.assertRaises(ConfigError):
            load_config(None, {"tiers": {"deep": {"plan": "sometimes"}}})
        with self.assertRaises(ConfigError):
            load_config(None, {"tiers": {"deep": {"panel": "two"}}})
        with self.assertRaises(ConfigError):
            load_config(None, {"tiers": {"deep": {"majority_quorum": "yes"}}})
        with self.assertRaises(ConfigError):
            load_config(None, {"routing": {"review": {"channels": ["claude"], "majority_quorum": 1}}})
        with self.assertRaises(ConfigError):
            load_config(None, {"channels": {"gemini": {"review_model": "gemini-3.8-flash-low"}}})
        with self.assertRaises(ConfigError):
            load_config(None, {"tiers": {"budget": {"review_models": {"unknown": "m"}}}})
        with self.assertRaises(ConfigError):
            load_config(None, {"tiers": {"budget": {"review_models": {"gemini": "gemini-3.8-flash-low"}}}})
        with self.assertRaises(ConfigError):
            load_config(None, {"routing": {"review": {"channels": ["claude"],
                                                      "review_models": {"gemini": "gemini-3.8-flash-low"}}}})
        import contextlib
        import io
        from research_orchestrator.cli import main
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["route", "analysis", "--tier", "bogus"]), 2)

    def test_drive_paths_are_recognised(self) -> None:
        for path in ("D:\\My Drive\\resume", "d:/x", "/mnt/d/My Drive", "/d/My Drive"):
            self.assertTrue(on_cloud_drive(path), path)
        for path in ("C:/example/x", "G:/workspace", "/mnt/g/x", "/srv/x/d"):
            self.assertFalse(on_cloud_drive(path), path)
        with self.assertRaises(ConfigError):
            load_config(None, {"state_dir": "D:/My Drive/state"})


class Protocol(unittest.TestCase):
    def test_json_is_found_inside_surrounding_text(self) -> None:
        self.assertEqual(extract_json('{"a": 1}'), {"a": 1})
        self.assertEqual(extract_json('Here:\n```json\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(extract_json('note {"a": {"b": 2}} tail'), {"a": {"b": 2}})
        self.assertIsNone(extract_json("no json"))

    def test_schema_violations_are_named(self) -> None:
        errors = check_schema({"action": "stop", "extra": 1}, WORK_SCHEMA)
        self.assertTrue(any("action" in e and "not in" in e for e in errors))
        self.assertTrue(any("extra" in e for e in errors))
        self.assertTrue(any("claims: missing" in e for e in errors))

    def test_a_spec_needs_a_goal(self) -> None:
        with self.assertRaises(ValueError):
            normalize_spec({"goal": "  "})
        self.assertEqual(normalize_spec({"goal": "x"})["access"], "read-only")


class AdapterCommands(unittest.TestCase):
    def request(self, access: str = "read-only") -> Request:
        return Request(prompt="p", schema=WORK_SCHEMA, model="cli-default", effort="high", effort_param="high",
                       access=access, workdir="C:/work", out_dir="C:/out", timeout_s=5)

    def test_codex_runs_read_only_with_the_requested_effort(self) -> None:
        from pathlib import Path
        argv = CodexCliAdapter("codex", {"command": ["codex"]}).argv(self.request(), Path("s.json"), Path("l.txt"))
        self.assertIn("model_reasoning_effort=high", argv)
        self.assertEqual(argv[argv.index("-s") + 1], "read-only")
        self.assertNotIn("-m", argv)                       # cli-default leaves the model to the CLI
        self.assertEqual(argv[-1], "-")

    def test_claude_gets_only_read_tools_unless_writing_is_allowed(self) -> None:
        adapter = ClaudeCliAdapter("claude", {"command": ["claude"]})
        argv = adapter.argv(self.request())
        self.assertEqual(argv[argv.index("--tools") + 1], "Read,Grep,Glob")
        self.assertEqual(argv[argv.index("--effort") + 1], "high")
        self.assertIn("Edit", adapter.argv(self.request("workspace-write"))[argv.index("--tools") + 1])

    def test_codex_event_stream_is_reduced_to_what_is_recorded(self) -> None:
        stream = "\n".join([
            '{"type":"thread.started","thread_id":"T1"}',
            'not json',
            '{"type":"item.completed","item":{"type":"agent_message","text":"{\\"a\\":1}"}}',
            '{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":2}}'])
        info = parse_events(stream)
        self.assertEqual((info["thread_id"], info["usage"]["input_tokens"], info["last_message"]),
                         ("T1", 10, '{"a":1}'))

    def test_an_answer_from_another_claude_model_is_flagged(self) -> None:
        """A request flagged by a content classifier is re-run on a fallback model."""
        import json
        from unittest import mock
        adapter = ClaudeCliAdapter("claude", {"command": ["claude"]})
        request = Request(prompt="p", schema=WORK_SCHEMA, model="claude-fable-5-2", effort="high",
                          effort_param="high", access="read-only", workdir=".", out_dir=".", timeout_s=5)
        for reported, expected in ((["claude-fable-5-2"], False), (["claude-opus-5"], True),
                                   (["claude-fable-5-2", "claude-opus-5"], True)):
            printed = json.dumps({"type": "result", "result": "{}", "structured_output": {"a": 1},
                                  "modelUsage": {name: {} for name in reported}})
            with mock.patch.object(ClaudeCliAdapter, "execute", return_value=(0, printed, "", 1.0, "")):
                actual = adapter.run(request).actual
            self.assertEqual(actual["model_mismatch"], expected, reported)

    def test_claude_result_is_read_from_an_object_or_an_event_list(self) -> None:
        self.assertEqual(parse_result('{"type":"result","result":"x"}')["result"], "x")
        self.assertEqual(parse_result('[{"type":"system"},{"type":"result","result":"y"}]')["result"], "y")
        self.assertIsNone(parse_result("oops"))


class Antigravity(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def request(self, access: str = "read-only", model: str = "cli-default",
                out_dir: str | None = None, resume_session_id: str | None = None) -> Request:
        return Request(prompt="p", schema=WORK_SCHEMA, model=model, effort="high", effort_param="high",
                       access=access, workdir=r"G:\work", out_dir=out_dir or self.tmp.name, timeout_s=600,
                       resume_session_id=resume_session_id)

    def adapter(self, **extra: Any):
        from research_orchestrator.adapters.antigravity_cli import AntigravityCliAdapter
        return AntigravityCliAdapter("gemini", {"command": ["wsl.exe", "--exec", "/bin/bash", "-lc"],
                                                "binary": "agy", "wsl": True, **extra})

    def test_the_prompt_is_handed_over_from_a_file_in_plan_mode_by_default_for_read_only(self) -> None:
        """Read-only calls default to --mode plan --sandbox (agy 1.5.18 denies Bash outside plan mode);
        read_only_commands = true opts read-only calls back into default mode."""
        from pathlib import Path
        argv = self.adapter().argv(self.request(), Path(r"C:\out\prompt.txt"), Path(r"C:\out\schema.json"))
        script = argv.index('cd "$2" && exec "$0" -p="$(cat "$1")" "${@:3}"')
        self.assertEqual(argv[script + 1:script + 4], ["agy", "/mnt/c/out/prompt.txt", "/mnt/g/work"])
        self.assertEqual(argv[argv.index("--mode") + 1], "plan")
        self.assertEqual(argv[argv.index("--effort") + 1], "high")
        self.assertEqual(argv[argv.index("--json-schema") + 1], "/mnt/c/out/schema.json")
        self.assertIn("--sandbox", argv)
        self.assertNotIn("--model", argv)
        self.assertNotIn("--dangerously-skip-permissions", argv)
        opt_in = self.adapter(read_only_commands=True).argv(
            self.request(), Path(r"C:\out\prompt.txt"), Path(r"C:\out\schema.json"))
        self.assertNotIn("--mode", opt_in)
        self.assertFalse(load_config(None, {})["channels"]["gemini"]["read_only_commands"])

    def test_writing_and_a_pinned_model_change_the_flags(self) -> None:
        from pathlib import Path
        argv = self.adapter().argv(self.request("workspace-write", "gemini-4-carbon-high"),
                                   Path("p.txt"), Path("s.json"))
        self.assertNotIn("--mode", argv)
        self.assertIn("--sandbox", argv)
        self.assertEqual(argv[argv.index("--model") + 1], "gemini-4-carbon-high")

    def test_commands_can_be_switched_off(self) -> None:
        from pathlib import Path
        from research_orchestrator.adapters.antigravity_cli import AntigravityCliAdapter
        adapter = AntigravityCliAdapter("gemini", {"command": ["/bin/bash", "-lc"], "run_commands": False})
        read = adapter.argv(self.request(), Path("p.txt"), Path("s.json"))
        write = adapter.argv(self.request("workspace-write"), Path("p.txt"), Path("s.json"))
        self.assertEqual((read[read.index("--mode") + 1], write[write.index("--mode") + 1]), ("plan", "accept-edits"))
        self.assertTrue(load_config(None, {})["channels"]["gemini"]["run_commands"])

    def test_the_result_object_printed_by_agy_is_read(self) -> None:
        from research_orchestrator.adapters.antigravity_cli import parse_result
        printed = ('{"conversation_id":"c1","status":"SUCCESS","response":"{}","num_turns":1,'
                   '"structured_output":{"a":1},"usage":{"input_tokens":10,"output_tokens":2}}')
        reply = parse_result(printed)
        self.assertEqual((reply["structured_output"], reply["usage"]["input_tokens"]), ({"a": 1}, 10))
        self.assertIsNone(parse_result("Error: -p took ..."))

    def test_the_effort_level_can_be_part_of_the_model_id(self) -> None:
        from pathlib import Path
        from research_orchestrator.adapters.antigravity_cli import AntigravityCliAdapter
        adapter = AntigravityCliAdapter("gemini", {"command": ["/bin/bash", "-lc"], "model_effort_suffix": True})
        argv = adapter.argv(self.request(model="gemini-4-carbon"), Path("p.txt"), Path("s.json"))
        self.assertEqual(argv[argv.index("--model") + 1], "gemini-4-carbon-high")
        self.assertEqual(argv[argv.index("--effort") + 1], "high")

    def test_a_denied_command_is_reported_as_what_it_is(self) -> None:
        """Seen in a real run: agy tried to run a command, was denied, and returned an empty answer
        with status SUCCESS."""
        import json
        from unittest import mock
        from research_orchestrator.adapters.antigravity_cli import AntigravityCliAdapter
        printed = json.dumps({"conversation_id": "c", "status": "SUCCESS", "response": "", "num_turns": 1,
                              "denied_actions": [{"action": "command", "display_name": "Bash"}]})
        seen = {}

        def fake(self, argv, request, send_prompt=True):
            seen["prompt"] = request.prompt
            return 0, printed, "", 1.0, ""
        with mock.patch.object(AntigravityCliAdapter, "execute", fake):          # default read-only -> plan mode
            result = self.adapter().run(self.request())
        self.assertFalse(result.ok)
        self.assertIn("a tool call was denied (command: Bash)", result.error)
        self.assertEqual(result.actual["denied_actions"], ["command: Bash"])
        self.assertTrue(seen["prompt"].startswith("SESSION LIMITS: you can read and search files, but you cannot run"))
        self.assertEqual((result.actual["mode"], result.actual["commands_allowed"],
                          result.actual["read_only_enforced"]), ("plan", False, True))
        with mock.patch.object(AntigravityCliAdapter, "execute", fake):          # explicit read_only_commands opt-in
            opt_res = self.adapter(read_only_commands=True).run(self.request())
        self.assertTrue(seen["prompt"].startswith("SESSION LIMITS: this task is read-only. You may run shell"))
        self.assertEqual((opt_res.actual["mode"], opt_res.actual["commands_allowed"],
                          opt_res.actual["read_only_enforced"]), ("default", True, False))
        with mock.patch.object(AntigravityCliAdapter, "execute", fake):          # a task that may write
            self.adapter().run(self.request("workspace-write"))
        self.assertTrue(seen["prompt"].startswith("SESSION LIMITS: Shell commands run in a sandbox"))
        plan = AntigravityCliAdapter("gemini", {"command": ["/bin/bash", "-lc"], "run_commands": False})
        with mock.patch.object(AntigravityCliAdapter, "execute", fake):          # commands switched off
            result = plan.run(self.request())
        self.assertTrue(seen["prompt"].startswith("SESSION LIMITS: you can read and search files, but you cannot run"))
        self.assertEqual((result.actual["mode"], result.actual["read_only_enforced"]), ("plan", True))

    def test_a_model_id_that_carries_low_effort_is_refused(self) -> None:
        with self.assertRaises(ConfigError):
            load_config(None, {"channels": {"gemini": {"model": "gemini-4-neon-low"}}})
        load_config(None, {"channels": {"gemini": {"model": "gemini-4-neon-high"}}})


class CodexInWsl(unittest.TestCase):
    def test_paths_are_converted_for_wsl(self) -> None:
        from pathlib import Path
        from research_orchestrator.adapters.codex_cli import to_wsl_path
        self.assertEqual(to_wsl_path(r"G:\workspace\x y"), "/mnt/g/workspace/x y")
        self.assertEqual(to_wsl_path("/srv/fixture/x"), "/srv/fixture/x")
        adapter = CodexCliAdapter("codex", {"command": ["wsl.exe", "--exec", "codex"], "wsl": True})
        request = Request(prompt="p", schema=WORK_SCHEMA, model="cli-default", effort="high", effort_param="high",
                          access="read-only", workdir=r"G:\work", out_dir=r"C:\out", timeout_s=5)
        argv = adapter.argv(request, Path("C:/out/schema.json"), Path("C:/out/last.txt"))
        self.assertEqual(argv[argv.index("-C") + 1], "/mnt/g/work")
        self.assertEqual(argv[argv.index("-o") + 1], "/mnt/c/out/last.txt")
        self.assertIn("model_reasoning_effort=high", argv)

    def test_a_tool_that_could_not_start_is_recorded(self) -> None:
        stream = ('{"type":"item.completed","item":{"type":"error","message":"Code Mode is unavailable because x"}}\n'
                  '{"type":"item.completed","item":{"type":"command_execution","command":"cat README.md"}}')
        info = parse_events(stream)
        self.assertEqual((info["commands"], len(info["tool_errors"])), (1, 1))


class WarmResumeAndMemoryParts(unittest.TestCase):
    def test_warm_resume_flags_for_all_three_cli_adapters(self) -> None:
        from pathlib import Path
        from research_orchestrator.adapters.antigravity_cli import AntigravityCliAdapter
        req = Request(prompt="fix it", schema=WORK_SCHEMA, model="m1", effort="high", effort_param="high",
                      access="workspace-write", workdir="/tmp/work", out_dir="/tmp/out", timeout_s=60,
                      resume_session_id="sess-123")
        claude_argv = ClaudeCliAdapter("claude", {"command": ["claude"]}).argv(req)
        self.assertEqual(claude_argv[claude_argv.index("--resume") + 1], "sess-123")

        codex_argv = CodexCliAdapter("codex", {"command": ["codex"]}).argv(
            req, Path("/tmp/out/schema.json"), Path("/tmp/out/last.txt"))
        self.assertEqual(codex_argv[-3:], ["resume", "sess-123", "-"])
        self.assertLess(codex_argv.index("-s"), codex_argv.index("resume"))
        self.assertLess(codex_argv.index("-C"), codex_argv.index("resume"))

        agy = AntigravityCliAdapter("gemini", {"command": ["/bin/bash", "-lc"], "binary": "agy"})
        agy_argv = agy.argv(req, Path("/tmp/out/prompt.txt"), Path("/tmp/out/schema.json"))
        self.assertEqual(agy_argv[agy_argv.index("--conversation") + 1], "sess-123")
        self.assertEqual(agy.note(req), "")

    def test_warm_work_prompt_omits_static_packs_and_keeps_findings(self) -> None:
        from research_orchestrator.prompts import work_prompt
        task = {"task_id": "r1.t1", "depth": 0, "feedback": [{"issue": "fix denominator"}],
                "spec": {"goal": "check table", "task_type": "analysis", "access": "read-only",
                         "workdir": "/tmp", "acceptance": ["exact counts"], "inputs": ["a.tsv"]}}
        prompt = work_prompt(task, max_depth=2, delegation=(False, "depth limit"), max_children=4,
                             task_types={"analysis": "stats"}, memory={"queries": ["old"]},
                             evidence={"passages": [{"text": "long"}]}, playbook="PLAYBOOK-TEXT",
                             dependencies=[], children=None, previous={"result": "OLD-DRAFT"}, warm=True)
        self.assertIn("fix denominator", prompt)
        self.assertNotIn("PLAYBOOK-TEXT", prompt)
        self.assertNotIn("OLD-DRAFT", prompt)
        self.assertNotIn("EVIDENCE PACK", prompt)

    def test_new_config_knobs_are_validated(self) -> None:
        for bad in ({"limits": {"warm_rework": "yes"}},
                    {"effort": {"escalate_on_rework": 1}},
                    {"routing": {"review": {"channels": ["claude"], "leaf_panel": "half"}}},
                    {"routing": {"review": {"channels": ["claude"], "rework_on_minor": "no"}}},
                    {"routing": {"review": {"channels": ["claude"], "dissent_quorum_after_rework": -1}}},
                    {"memory": {"brief_bytes": 100}},
                    {"memory": {"auto_record": "yes"}}):
            with self.assertRaises(ConfigError):
                load_config(None, {"state_dir": "/tmp/ro-state", **bad})

    def test_memory_fetches_v1_brief_fallbacks_on_main_and_ingests_rounds(self) -> None:
        import json
        import tempfile
        from pathlib import Path
        from unittest import mock
        from research_orchestrator.components import Memory

        with tempfile.TemporaryDirectory() as folder:
            card = Path(folder) / "r1.json"
            card.write_text('{"schema_version": 1, "project": "example-project", "round_id": "r1"}', encoding="utf-8")
            mem = Memory({"enabled": True, "command": ["python3", "network_update.py"],
                          "state_dir": folder, "projects": ["example-project"], "brief_bytes": 4096})

            def fake_v1(argv, timeout):
                self.assertIn("--state", argv)
                if "brief" in argv:
                    return 0, json.dumps({"standing_decisions": [{"id": "d1"}]}), ""
                if "query" in argv:
                    return 0, json.dumps({"results": [{"id": "n1", "type": "decision", "status": "NOT_VERIFIED",
                                                       "label": "L", "summary": "S", "locator": "p"}]}), ""
                if "lint-round" in argv:
                    return 0, json.dumps({"valid": True, "round_id": "r1"}), ""
                if "ingest-round" in argv:
                    return 0, json.dumps({"status": "updated", "round": "example-project:round:r1"}), ""
                return 1, "", "unexpected"

            with mock.patch("research_orchestrator.components._run", side_effect=fake_v1):
                pack = mem.context({"memory": {"project": "example-project", "queries": ["panel"]}})
                self.assertEqual(pack["brief"]["standing_decisions"][0]["id"], "d1")
                self.assertEqual(len(pack["queries"][0]["results"]), 1)
                ing = mem.ingest_round("example-project", card)
                self.assertTrue(ing["ok"])
                self.assertEqual(ing["receipt"]["round"], "example-project:round:r1")

            # Legacy main branch has no `brief` subcommand: context degrades gracefully with no error
            def fake_main(argv, timeout):
                if "brief" in argv:
                    return 2, "", "error: argument command: invalid choice: 'brief'"
                return 0, json.dumps({"results": []}), ""

            with mock.patch("research_orchestrator.components._run", side_effect=fake_main):
                pack = mem.context({"memory": {"project": "example-project", "queries": ["panel"]}})
                self.assertIsNone(pack["brief"])
                self.assertEqual(pack["errors"], [])

    def test_hyphen_prefixed_cli_arguments_parse_cleanly_under_argparse(self) -> None:
        import argparse
        import json
        from unittest import mock
        from research_orchestrator.components import Evidence, Memory

        cit = "evidence:cv_" + "a" * 64 + "#b1"

        def parse_evidence_argv(argv, timeout):
            parser = argparse.ArgumentParser(prog="evidence-db")
            parser.add_argument("--db", required=True)
            sub = parser.add_subparsers(dest="cmd", required=True)
            p_check = sub.add_parser("check")
            p_check.add_argument("--citation", required=True)
            p_check.add_argument("--quote", required=True)
            p_check.add_argument("--accept-independent-reading", action="store_true")
            p_search = sub.add_parser("search")
            p_search.add_argument("query")
            p_search.add_argument("--limit", type=int, default=5)
            p_show = sub.add_parser("show")
            p_show.add_argument("--citation", required=True)
            ns = parser.parse_args(argv[1:])
            if ns.cmd == "check":
                return 0, json.dumps({"admitted": True, "quote_matches": True, "quote": ns.quote}), ""
            if ns.cmd == "search":
                return 0, json.dumps([{"citation": cit, "text": ns.query, "source": {"document_id": "d1"}}]), ""
            return 0, json.dumps({"source": {"source_id": "s1", "document_id": "d1"}}), ""

        ev = Evidence({"enabled": True, "command": ["evidence-db"], "store": "/tmp/ro-ev"})
        with mock.patch("research_orchestrator.components._run", side_effect=parse_evidence_argv):
            for hyph_quote in ("-33.33%", "-c.123A>G", "-p<0.001"):
                verdict = ev.check(cit, hyph_quote, refresh=True)
                self.assertEqual(verdict["status"], "admitted")
            pack = ev.search(["-log10(p)"])
            self.assertEqual(pack["errors"], [])
            self.assertEqual(pack["passages"][0]["text"], "-log10(p)")

        def parse_memory_argv(argv, timeout):
            parser = argparse.ArgumentParser(prog="memory")
            parser.add_argument("--state")
            sub = parser.add_subparsers(dest="cmd", required=True)
            p_brief = sub.add_parser("brief")
            p_brief.add_argument("--project", required=True)
            p_brief.add_argument("--role", default="manager")
            p_brief.add_argument("--max-bytes", type=int, default=8192)
            p_brief.add_argument("--question")
            p_brief.add_argument("--topic")
            p_query = sub.add_parser("query")
            p_query.add_argument("--project", required=True)
            p_query.add_argument("--search", required=True)
            p_query.add_argument("--limit", type=int, default=5)
            ns = parser.parse_args(argv[2:])
            if ns.cmd == "brief":
                return 0, json.dumps({"question": ns.question, "topic": ns.topic}), ""
            return 0, json.dumps({"results": [{"id": "n1", "label": ns.search}]}), ""

        mem = Memory({"enabled": True, "command": ["python3", "network_update.py"],
                      "state_dir": "/tmp/ro-mem", "projects": ["p1"]})
        with mock.patch("research_orchestrator.components._run", side_effect=parse_memory_argv):
            brief_data, brief_err = mem.brief("p1", question="-33.33% delta?", topic="-log10(p)")
            self.assertEqual(brief_err, "")
            self.assertEqual(brief_data, {"question": "-33.33% delta?", "topic": "-log10(p)"})
            q_res = mem._query("p1", "-log10(p)")
            self.assertNotIn("error", q_res)
            self.assertEqual(q_res["results"][0]["label"], "-log10(p)")

    def test_extract_json_only_returns_dict_and_limits_and_show_plan_and_build_config(self) -> None:
        import contextlib
        import importlib.util
        import io
        import os
        import tempfile
        from pathlib import Path
        from unittest import mock
        from research_orchestrator.config import repo_root

        # extract_json must never return non-dict primitives or top-level arrays
        self.assertIsNone(extract_json("123"))
        self.assertIsNone(extract_json('"plain string"'))
        self.assertIsNone(extract_json("true"))
        self.assertIsNone(extract_json("[1, 2, 3]"))
        self.assertEqual(extract_json('[{"action": "complete"}]'), {"action": "complete"})

        # validate_config must reject negative/zero/bool numeric limits
        for bad_limits in (
            {"deadline_s": -5},
            {"max_rework": -2},
            {"max_plan_rework": -1},
            {"call_timeout_s": 0},
            {"call_timeout_s": -10},
            {"deadline_s": True},
            {"max_rework": False},
            {"max_plan_rework": True},
            {"call_timeout_s": True},
            {"max_calls": True},
        ):
            with self.assertRaises(ConfigError, msg=str(bad_limits)):
                load_config(None, {"state_dir": "/tmp/ro-state", "limits": bad_limits})

        ok_cfg = load_config(None, {"state_dir": "/tmp/ro-state",
                                    "limits": {"deadline_s": 0, "max_rework": 0,
                                               "max_plan_rework": 0, "call_timeout_s": 1}})
        self.assertEqual(ok_cfg["limits"]["call_timeout_s"], 1)

        # configs/build.toml loads cleanly even without untracked configs/local.toml
        build_cfg = load_config(repo_root() / "configs" / "build.toml", {"state_dir": "/tmp/ro-state"})
        self.assertEqual(build_cfg["limits"]["call_timeout_s"], 7200)

        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "child.toml").write_text(
                'optional_include = ["missing.toml", "present.toml"]\n[limits]\ncall_timeout_s = 7200\n',
                encoding="utf-8",
            )
            Path(folder, "present.toml").write_text('[limits]\nmax_calls = 25\n', encoding="utf-8")
            merged = load_config(Path(folder, "child.toml"), {"state_dir": "/tmp/ro-state"})
            self.assertEqual((merged["limits"]["max_calls"], merged["limits"]["call_timeout_s"]), (25, 7200))

            # tools/show_plan.py handles empty store and unknown run_id cleanly and closes Store
            spec = importlib.util.spec_from_file_location("show_plan", repo_root() / "tools" / "show_plan.py")
            assert spec is not None and spec.loader is not None
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            with mock.patch.dict(os.environ, {"RO_STATE_DIR": folder}, clear=False):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    rc_empty = mod.main([])
                self.assertEqual(rc_empty, 1)
                self.assertIn("no runs recorded", err.getvalue())

                err2 = io.StringIO()
                with contextlib.redirect_stderr(err2):
                    rc_unknown = mod.main(["nonexistent-run"])
                self.assertEqual(rc_unknown, 1)
                self.assertIn("unknown run", err2.getvalue())

    def test_validator_reference_standard_config_parsing_and_resolution(self) -> None:
        import tempfile
        from pathlib import Path
        from research_orchestrator.config import repo_root, validate_config

        default_cfg = load_config(None, {"state_dir": "/tmp/ro-state"})
        self.assertEqual(default_cfg["validator"]["reference_standard"], [])
        rec_cfg = load_config(repo_root() / "configs" / "recommended.toml", {"state_dir": "/tmp/ro-state"})
        self.assertEqual(rec_cfg["validator"]["reference_standard"], [])

        single_cfg = load_config(None, {"state_dir": "/tmp/ro-state",
                                        "validator": {"reference_standard": "/tmp/frozen_ref"}})
        self.assertEqual(single_cfg["validator"]["reference_standard"], ["/tmp/frozen_ref"])

        multi_cfg = load_config(None, {"state_dir": "/tmp/ro-state",
                                       "validator": {"reference_standard": ["/tmp/ref_a", "/tmp/ref_b.json"]}})
        self.assertEqual(multi_cfg["validator"]["reference_standard"], ["/tmp/ref_a", "/tmp/ref_b.json"])

        cleared_cfg = load_config(None, {"state_dir": "/tmp/ro-state",
                                         "validator": {"reference_standard": ""}})
        self.assertEqual(cleared_cfg["validator"]["reference_standard"], [])

        with tempfile.TemporaryDirectory() as folder:
            rel_dir = Path(folder) / "frozen_release"
            rel_dir.mkdir()
            rel_json = Path(folder) / "sub" / "project_ref.json"
            rel_json.parent.mkdir()
            rel_json.write_text("{}", encoding="utf-8")
            base_toml = Path(folder) / "base.toml"
            base_toml.write_text(
                '[validator]\nreference_standard = ["frozen_release", "sub/project_ref.json", "workdir_rel.json"]\n',
                encoding="utf-8",
            )
            loaded = load_config(base_toml, {"state_dir": "/tmp/ro-state"})
            self.assertEqual(
                loaded["validator"]["reference_standard"],
                [str(rel_dir.resolve()), str(rel_json.resolve()), "workdir_rel.json"],
            )
            child_toml = Path(folder) / "child.toml"
            child_toml.write_text('include = ["base.toml"]\n[validator]\nreference_standard = ""\n', encoding="utf-8")
            cleared = load_config(child_toml, {"state_dir": "/tmp/ro-state"})
            self.assertEqual(cleared["validator"]["reference_standard"], [])

        for bad_ref in ("   ", [""], ["/tmp/ok", "  "], [123], 123, True, {"path": "/tmp/ref"}):
            with self.assertRaises(ConfigError, msg=repr(bad_ref)):
                load_config(None, {"state_dir": "/tmp/ro-state", "validator": {"reference_standard": bad_ref}})
            mutated = load_config(None, {"state_dir": "/tmp/ro-state"})
            mutated["validator"]["reference_standard"] = bad_ref
            with self.assertRaises(ConfigError, msg=f"validate_config:{bad_ref!r}"):
                validate_config(mutated)

    def test_validator_reference_standard_arg_framing_and_missing_path_error(self) -> None:
        import argparse
        import contextlib
        import hashlib
        import io
        import json
        import os
        import tempfile
        from pathlib import Path
        from unittest import mock
        from research_orchestrator import cli
        from research_orchestrator.components import Validator

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            rec = root / "claim.record.json"
            rec.write_text('{"record_id": "rec-1"}', encoding="utf-8")
            out_dir = root / "val_out"
            workdir = root / "work"
            workdir.mkdir()
            hyphen_ref = root / "-frozen-gold-v1"
            hyphen_ref.mkdir()
            rel_ref = workdir / "gold" / "reference_standard.json"
            rel_ref.parent.mkdir()
            rel_ref.write_text("{}", encoding="utf-8")

            seen_argvs: list[list[str]] = []

            def parse_bioevidence_argv(argv: list[str], timeout: int):
                seen_argvs.append(list(argv))
                parser = argparse.ArgumentParser(prog="bioevidence")
                sub = parser.add_subparsers(dest="cmd", required=True)
                p_val = sub.add_parser("validate")
                p_val.add_argument("record")
                p_val.add_argument("--profile", required=True)
                p_val.add_argument("--evidence-library")
                p_val.add_argument("--accept-independent-reading", action="store_true")
                p_val.add_argument("--reference-standard", action="append", default=[])
                p_val.add_argument("--output", required=True)
                ns = parser.parse_args(argv[1:])
                Path(ns.output).write_text(
                    json.dumps({
                        "overall_status": "review_required" if ns.reference_standard else "admitted",
                        "findings": (
                            [{"rule_id": "BEV025", "message": f"back-loop hit ({len(ns.reference_standard)} stds)"}]
                            if ns.reference_standard else []
                        ),
                    }),
                    encoding="utf-8",
                )
                return (2 if ns.reference_standard else 0), "", ""

            with mock.patch("research_orchestrator.components._run", side_effect=parse_bioevidence_argv):
                plain = Validator({"enabled": True, "command": ["bioevidence"], "profile": "literature-claim"}, {})
                res_plain = plain.validate(str(rec), str(out_dir))
                self.assertEqual(res_plain["status"], "admitted")
                self.assertFalse(any(arg.startswith("--reference-standard") for arg in seen_argvs[-1]))

                # Single path string (including hyphen-prefixed name) uses joined `--reference-standard=<path>`
                single = Validator(
                    {"enabled": True, "command": ["bioevidence"], "profile": "literature-claim",
                     "reference_standard": str(hyphen_ref)},
                    {},
                )
                res_single = single.validate(str(rec), str(out_dir))
                self.assertEqual(res_single["status"], "review_required")
                self.assertIn(f"--reference-standard={hyphen_ref}", seen_argvs[-1])
                self.assertEqual(res_single["findings"], [{"code": "BEV025", "message": "back-loop hit (1 stds)"}])

                # Layered list of paths (absolute + workdir-relative)
                layered = Validator(
                    {"enabled": True, "command": ["bioevidence"], "profile": "literature-claim",
                     "reference_standard": [str(hyphen_ref), "gold/reference_standard.json"]},
                    {},
                )
                res_layered = layered.validate(str(rec), str(out_dir), workdir=workdir)
                self.assertEqual(res_layered["status"], "review_required")
                ref_flags = [arg for arg in seen_argvs[-1] if arg.startswith("--reference-standard=")]
                self.assertEqual(
                    ref_flags,
                    [f"--reference-standard={hyphen_ref}", f"--reference-standard={rel_ref.resolve()}"],
                )
                self.assertEqual(res_layered["findings"], [{"code": "BEV025", "message": "back-loop hit (2 stds)"}])

            # Missing reference_standard path fails closed cleanly without calling subprocess and removes stale reports
            rec_key = hashlib.sha256(os.path.abspath(str(rec)).encode("utf-8")).hexdigest()[:8]
            stale_report = out_dir / f"{rec.stem}.{rec_key}.validation.json"
            self.assertTrue(stale_report.is_file())

            missing_path = root / "does_not_exist_release"
            missing_val = Validator(
                {"enabled": True, "command": ["bioevidence"], "profile": "literature-claim",
                 "reference_standard": [str(hyphen_ref), str(missing_path)]},
                {},
            )
            with mock.patch("research_orchestrator.components._run") as not_called:
                res_missing = missing_val.validate(str(rec), str(out_dir))
                not_called.assert_not_called()
            self.assertEqual(res_missing["status"], "operational_error")
            self.assertIsNone(res_missing["exit_code"])
            self.assertIsNone(res_missing["report"])
            self.assertFalse(stale_report.exists())
            self.assertEqual(res_missing["findings"][0]["code"], "REFERENCE_STANDARD_MISSING")
            self.assertIn(str(missing_path), res_missing["findings"][0]["message"])

            # End-to-end CLI `ro check-evidence --reference-standard ...` surfaces missing-path operational_error
            cfg_file = root / "ro.toml"
            cfg_file.write_text(
                f'state_dir = "{(root / "state").as_posix()}"\n[validator]\nenabled = true\n',
                encoding="utf-8",
            )
            stdout_buf = io.StringIO()
            with mock.patch("research_orchestrator.components._run") as not_called, \
                 contextlib.redirect_stdout(stdout_buf):
                rc = cli.main([
                    "--config", str(cfg_file), "check-evidence",
                    "--record", str(rec),
                    f"--reference-standard={missing_path}",
                ])
                not_called.assert_not_called()
            self.assertEqual(rc, 1)
            cli_payload = json.loads(stdout_buf.getvalue())
            self.assertEqual(cli_payload["evidence_status"], "operational_error")
            self.assertEqual(cli_payload["findings"][0]["source"], "validator")
            self.assertIn("configured reference_standard not found", cli_payload["findings"][0]["issue"])


if __name__ == "__main__":
    unittest.main()
