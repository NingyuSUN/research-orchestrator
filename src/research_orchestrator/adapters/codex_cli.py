"""`codex exec` as an execution channel, natively or inside WSL."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..protocol import extract_json
from .base import CliAdapter, Request, Result


def to_wsl_path(path: str | Path) -> str:
    """C:\\a\\b -> /mnt/c/a/b. Other paths are returned with forward slashes."""
    text = str(path).replace("\\", "/")
    drive = re.match(r"^([A-Za-z]):/(.*)$", text)
    return f"/mnt/{drive.group(1).lower()}/{drive.group(2)}" if drive else text


def parse_events(stdout: str) -> dict[str, Any]:
    """Pull the thread id, token usage, last agent message, tool use and errors out of the JSONL stream."""
    info: dict[str, Any] = {"thread_id": None, "usage": None, "last_message": "", "errors": [], "model": None,
                            "commands": 0, "tool_errors": []}
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type", "")
        if kind == "thread.started":
            info["thread_id"] = event.get("thread_id")
        elif kind == "turn.completed" and isinstance(event.get("usage"), dict):
            info["usage"] = event["usage"]
        elif kind in ("error", "turn.failed"):
            message = event.get("message") or (event.get("error") or {}).get("message") or json.dumps(event)
            info["errors"].append(str(message))
        elif kind == "item.completed":
            item = event.get("item") or {}
            if item.get("type") == "agent_message" and item.get("text"):
                info["last_message"] = item["text"]
            elif item.get("type") == "command_execution":
                info["commands"] += 1
            elif item.get("type") == "error" and "unavailable" in str(item.get("message", "")).lower():
                info["tool_errors"].append(str(item["message"])[:300])
        if isinstance(event.get("model"), str):
            info["model"] = event["model"]
    return info


class CodexCliAdapter(CliAdapter):
    """Settings: command, model, extra_args, and wsl = true when `command` starts the CLI inside
    WSL (for example ["wsl.exe", "-d", "Ubuntu", "--exec", "/path/to/codex"])."""
    name = "codex_cli"

    def availability(self) -> str:
        reason = super().availability()
        if reason or not self.settings.get("wsl"):
            return reason
        if not hasattr(self, "_wsl_version"):
            self._wsl_version = self.version()
        return "" if self._wsl_version else "the codex command did not answer inside WSL"

    def argv(self, request: Request, schema_path: Path, last_path: Path) -> list[str]:
        convert = to_wsl_path if self.settings.get("wsl") else str
        exe = self.executable() or self.settings["command"][0]
        argv = [exe, *self.settings["command"][1:], "exec", "--json", "--skip-git-repo-check",
                "--color", "never", "-s", request.access, "-C", convert(request.workdir),
                # Unquoted on purpose: Codex takes a value that is not valid TOML as a literal
                # string, and no quoting has to survive the hop into WSL.
                "-c", f"model_reasoning_effort={request.effort_param}",
                "--output-schema", convert(schema_path), "-o", convert(last_path)]
        if request.model and request.model != "cli-default":
            argv += ["-m", request.model]
        argv += list(self.settings.get("extra_args") or [])
        if request.resume_session_id:
            return argv + ["resume", request.resume_session_id, "-"]
        return argv + ["-"]          # prompt comes from stdin

    def run(self, request: Request) -> Result:
        out_dir = Path(request.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        schema_path, last_path = out_dir / "schema.json", out_dir / "last_message.txt"
        schema_path.write_text(json.dumps(request.schema), encoding="utf-8")
        code, stdout, stderr, seconds, kind = self.execute(self.argv(request, schema_path, last_path), request)
        info = parse_events(stdout)
        text = last_path.read_text(encoding="utf-8", errors="replace") if last_path.is_file() else ""
        text = text or info["last_message"]
        actual = {"model": info["model"] or request.model, "model_reported": info["model"] is not None,
                  "effort_param": request.effort_param, "sandbox": request.access,
                  "session_id": info["thread_id"] or request.resume_session_id,
                  "resumed_session_id": request.resume_session_id,
                  "commands_run": info["commands"],
                  "via_wsl": bool(self.settings.get("wsl"))}
        if info["tool_errors"]:
            actual["tool_errors"] = info["tool_errors"]
        base = dict(text=text, exit_code=code, duration_s=seconds, usage=info["usage"], cost_usd=None,
                    actual=actual)
        if kind:
            detail = "; ".join(info["errors"]) or stderr.strip()[-800:] or kind
            return Result(ok=False, error=f"codex {kind}: {detail}", kind=kind, **base)
        data = extract_json(text)
        if data is None:
            return Result(ok=False, error="codex returned no JSON object", kind="parse", **base)
        return Result(ok=True, data=data, **base)
