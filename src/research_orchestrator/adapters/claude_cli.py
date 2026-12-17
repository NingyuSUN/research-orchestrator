"""`claude -p` (Claude Code print mode) as an execution channel."""
from __future__ import annotations

import json
from typing import Any

from ..protocol import extract_json
from .base import CliAdapter, Request, Result

READ_ONLY_TOOLS = "Read,Grep,Glob"
WRITE_TOOLS = "Read,Grep,Glob,Edit,Write"


def parse_result(stdout: str) -> dict[str, Any] | None:
    """`--output-format json` prints one result object (older builds print an array of events)."""
    try:
        value = json.loads(stdout)
    except ValueError:
        return None
    if isinstance(value, list):
        results = [item for item in value if isinstance(item, dict) and item.get("type") == "result"]
        value = results[-1] if results else None
    return value if isinstance(value, dict) else None


class ClaudeCliAdapter(CliAdapter):
    name = "claude_cli"

    def environment(self) -> dict[str, str]:
        env = super().environment()
        # When the orchestrator itself is started from inside a Claude Code session, do not let
        # the child believe it is that session.
        for key in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT"):
            env.pop(key, None)
        return env

    def argv(self, request: Request) -> list[str]:
        exe = self.executable() or self.settings["command"][0]
        write = request.access == "workspace-write"
        argv = [exe, *self.settings["command"][1:], "-p", "--output-format", "json",
                "--effort", request.effort_param,
                "--json-schema", json.dumps(request.schema, separators=(",", ":")),
                "--tools", WRITE_TOOLS if write else READ_ONLY_TOOLS,
                "--permission-mode", "acceptEdits" if write else "dontAsk"]
        if request.model and request.model != "cli-default":
            argv += ["--model", request.model]
        if request.resume_session_id:
            argv += ["--resume", request.resume_session_id]
        return argv + list(self.settings.get("extra_args") or [])

    def run(self, request: Request) -> Result:
        code, stdout, stderr, seconds, kind = self.execute(self.argv(request), request)
        result = parse_result(stdout) or {}
        text = result.get("result") if isinstance(result.get("result"), str) else ""
        models = sorted((result.get("modelUsage") or {}).keys())
        asked = request.model if request.model and request.model != "cli-default" else ""
        # Claude Code can answer with another model than the one asked for: a request flagged by a
        # content classifier is re-run on a fallback model. The result names the models that ran.
        strangers = [name for name in models if asked and asked.lower() not in name.lower()]
        actual = {"model": ", ".join(models) or request.model, "model_reported": bool(models),
                  "model_mismatch": bool(strangers), "other_models": strangers,
                  "effort_param": request.effort_param,
                  "session_id": result.get("session_id") or request.resume_session_id,
                  "resumed_session_id": request.resume_session_id,
                  "tools": WRITE_TOOLS if request.access == "workspace-write" else READ_ONLY_TOOLS}
        cost = result.get("total_cost_usd")
        base = dict(text=text, exit_code=code, duration_s=seconds, usage=result.get("usage"),
                    cost_usd=float(cost) if isinstance(cost, (int, float)) else None, actual=actual)
        if kind:
            return Result(ok=False, error=f"claude {kind}: {text or stderr.strip()[-800:] or kind}",
                          kind=kind, **base)
        if not result:
            return Result(ok=False, error="claude printed no JSON result", kind="parse", **base)
        if result.get("is_error"):
            return Result(ok=False, error=f"claude error ({result.get('subtype')}): {text}", kind="exit", **base)
        data = result.get("structured_output")
        if not isinstance(data, dict):
            data = extract_json(text)
        if data is None:
            return Result(ok=False, error="claude returned no JSON object", kind="parse", **base)
        return Result(ok=True, data=data, **base)
