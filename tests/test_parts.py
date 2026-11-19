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
                         ["medium", "high", "xhigh", "xhigh"])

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

    def test_claude_result_is_read_from_an_object_or_an_event_list(self) -> None:
        self.assertEqual(parse_result('{"type":"result","result":"x"}')["result"], "x")
        self.assertEqual(parse_result('[{"type":"system"},{"type":"result","result":"y"}]')["result"], "y")
        self.assertIsNone(parse_result("oops"))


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
