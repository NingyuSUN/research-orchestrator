"""Routing, configuration, protocol and adapter parsing."""
from __future__ import annotations

import unittest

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
                         {"manage": "claude", "literature": "gemini", "analysis": "codex", "code": "claude",
                          "figure": "codex", "writing": "claude", "general": "claude"})
        self.assertEqual({r["effort"] for r in routes.values()}, {"high"})
        # ordinary tasks are handed out directly; only the deep tier reviews the split and raises the lead
        self.assertEqual((config["default_tier"], config["tiers"]["standard"]["plan"]), ("standard", "none"))
        self.assertEqual(config["tiers"]["deep"], {"plan": "root", "effort": {"manage": "xhigh"}})
        self.assertNotIn("default_tier", config["routing"]["review"])
        self.assertEqual(router.route_task("manage", effort="xhigh")["effort_param"], "xhigh")
        # hard analysis: one step up is "xhigh", which this channel sends as max
        self.assertEqual(router.route_task("analysis", hard=True)["effort_param"], "max")
        # Carbon has nothing above high; Claude is capped at xhigh
        self.assertEqual(router.route_task("literature", escalation=3)["effort_param"], "high")
        self.assertEqual(router.route_task("manage", escalation=3)["effort_param"], "xhigh")
        panel, missing = router.review_panel("codex")       # all three review; codex did the work
        self.assertEqual(([r["channel"] for r in panel], [r["independent"] for r in panel], missing),
                         (["claude", "gemini", "codex"], [True, True, False], {}))
        self.assertEqual({r["effort_param"] for r in panel}, {"high"})

    def test_the_recommended_light_models_and_easy_effort(self) -> None:
        from research_orchestrator.config import repo_root
        config = load_config(repo_root() / "configs" / "recommended.toml", {"state_dir": "C:/tmp/ro-state"})
        router = Router(config, {"codex": "", "claude": "", "gemini": ""})
        self.assertEqual({name: channel["light_model"] for name, channel in config["channels"].items()},
                         {"claude": "claude-opus-5-5", "codex": "gpt-6.2-sol", "gemini": "gemini-4-neon"})
        light = router.route_task("code", light=True)                       # second-tier model, usual effort
        self.assertEqual((light["model"], light["effort_param"]), ("claude-opus-5-5", "high"))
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

    def test_drive_paths_are_recognised(self) -> None:
        for path in ("D:\\My Drive\\resume", "d:/x", "/mnt/d/My Drive", "/d/My Drive"):
            self.assertTrue(on_cloud_drive(path), path)
        for path in ("C:/Users/x", "G:/projects", "/mnt/g/x", "/home/x/d"):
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
    def request(self, access: str = "read-only", model: str = "cli-default") -> Request:
        return Request(prompt="p", schema=WORK_SCHEMA, model=model, effort="high", effort_param="high",
                       access=access, workdir=r"G:\work", out_dir=r"C:\out", timeout_s=600)

    def adapter(self):
        from research_orchestrator.adapters.antigravity_cli import AntigravityCliAdapter
        return AntigravityCliAdapter("gemini", {"command": ["wsl.exe", "--exec", "/bin/bash", "-lc"],
                                                "binary": "agy", "wsl": True})

    def test_the_prompt_is_handed_over_from_a_file_in_the_default_mode(self) -> None:
        """--mode plan and --mode accept-edits both make every shell command need approval, which
        headless agy can only deny; the default mode with --sandbox runs them (agy 1.5.13)."""
        from pathlib import Path
        argv = self.adapter().argv(self.request(), Path(r"C:\out\prompt.txt"), Path(r"C:\out\schema.json"))
        script = argv.index('cd "$2" && exec "$0" -p="$(cat "$1")" "${@:3}"')
        self.assertEqual(argv[script + 1:script + 4], ["agy", "/mnt/c/out/prompt.txt", "/mnt/g/work"])
        self.assertNotIn("--mode", argv)
        self.assertEqual(argv[argv.index("--effort") + 1], "high")
        self.assertEqual(argv[argv.index("--json-schema") + 1], "/mnt/c/out/schema.json")
        self.assertIn("--sandbox", argv)
        self.assertNotIn("--model", argv)
        self.assertNotIn("--dangerously-skip-permissions", argv)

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
        with mock.patch.object(AntigravityCliAdapter, "execute", fake):
            result = self.adapter().run(self.request())
        self.assertFalse(result.ok)
        self.assertIn("a tool call was denied (command: Bash)", result.error)
        self.assertEqual(result.actual["denied_actions"], ["command: Bash"])
        self.assertTrue(seen["prompt"].startswith("SESSION LIMITS: this task is read-only. You may run shell"))
        self.assertEqual((result.actual["mode"], result.actual["commands_allowed"],
                          result.actual["read_only_enforced"]), ("default", True, False))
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
        self.assertEqual(to_wsl_path(r"G:\projects\x y"), "/mnt/g/projects/x y")
        self.assertEqual(to_wsl_path("/home/me/x"), "/home/me/x")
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


if __name__ == "__main__":
    unittest.main()
