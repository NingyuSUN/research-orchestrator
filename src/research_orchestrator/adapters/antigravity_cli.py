"""Gemini through the Antigravity command line (`agy --print`).

`agy` takes the prompt as the value of `-p` and does not read it from stdin, so the prompt is
written to a file and a one-line shell script hands it over. `command` is the shell that runs
that script: a local one, or a WSL login shell when `agy` is installed inside WSL.

Commands. Headless `agy` cannot ask for permission, so anything that needs approval is denied.
Read-only tasks and reviews default to `--mode plan --sandbox` (`read_only_commands = false`),
where `agy` enforces read-only access and denies shell commands (headless `agy` 1.5.18 denies Bash
outside plan mode unless opted in). Setting both `run_commands = true` and `read_only_commands = true`
switches read-only calls to the default mode with `--sandbox`, where sandboxed shell commands can run
and read-only access is enforced only by instruction. `workspace-write` tasks use the default mode with
`--sandbox` when `run_commands = true` (no network, writes only in the working directory and temp
folders), or `--mode accept-edits --sandbox` when `run_commands = false`.
"""
from __future__ import annotations

import dataclasses
import json
import subprocess
from pathlib import Path
from typing import Any

from ..protocol import extract_json
from .base import CliAdapter, Request, Result
from .codex_cli import to_wsl_path

# $0 = the agy binary, $1 = prompt file, $2 = working directory, the rest = agy flags.
SCRIPT = 'cd "$2" && exec "$0" -p="$(cat "$1")" "${@:3}"'
MAX_PROMPT_BYTES = 120_000      # one argument on Linux may not exceed 128 KiB
# Prepended to the prompt so the model knows its limits before it tries anything.
SANDBOX_LIMITS = ("Shell commands run in a sandbox: no network access, and files can be written only "
                  "inside the working directory and temporary folders. A command that needs more is "
                  "denied, and a denied command can end the session without an answer.")
READ_ONLY_NOTE = ("SESSION LIMITS: this task is read-only. You may run shell commands, scripts and code "
                  "to read, search, count and recompute, but do not create, change or delete any file in "
                  "the working directory, with commands or with your editing tools. " + SANDBOX_LIMITS
                  + "\n\n")
WRITE_NOTE = "SESSION LIMITS: " + SANDBOX_LIMITS + "\n\n"
# run_commands = false: plan mode, where a shell command is denied and the run then ends with an
# empty answer while still reporting success.
NO_SHELL_NOTE = ("SESSION LIMITS: you can read and search files, but you cannot run shell commands, "
                 "scripts or code in this session. An attempt is denied and ends the session without "
                 "an answer. Do any counting or arithmetic yourself from what you read, and say when a "
                 "figure could not be recomputed.\n\n")


def parse_result(stdout: str) -> dict[str, Any] | None:
    try:
        value = json.loads(stdout)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


class AntigravityCliAdapter(CliAdapter):
    """Settings: command (shell prefix, e.g. ["/bin/bash", "-lc"] or
    ["wsl.exe", "-d", "Ubuntu", "--exec", "/bin/bash", "-lc"]), binary ("agy"), wsl, model, extra_args,
    run_commands (default true: workspace-write may run sandboxed shell commands), and
    read_only_commands (default false: read-only calls stay in --mode plan unless opted in)."""
    name = "antigravity_cli"

    def mode(self, request: Request) -> str:
        """The agy execution mode: workspace-write uses "default" (sent as no --mode flag) when
        run_commands is true, else "accept-edits"; read-only uses "plan" unless both run_commands and
        read_only_commands are explicitly true (headless agy 1.5.18 denies Bash outside plan mode)."""
        if request.access == "workspace-write":
            return "default" if self.settings.get("run_commands", True) else "accept-edits"
        if self.settings.get("run_commands", True) and self.settings.get("read_only_commands", False):
            return "default"
        return "plan"

    def note(self, request: Request) -> str:
        if request.resume_session_id:
            return ""
        if self.mode(request) != "default":
            return "" if request.access == "workspace-write" else NO_SHELL_NOTE
        return WRITE_NOTE if request.access == "workspace-write" else READ_ONLY_NOTE

    def _shell(self) -> list[str]:
        exe = self.executable() or self.settings["command"][0]
        return [exe, *self.settings["command"][1:]]

    def _binary(self) -> str:
        return self.settings.get("binary") or "agy"

    def version(self) -> str:
        if not self.executable():
            return ""
        try:
            done = subprocess.run([*self._shell(), 'exec "$0" --version', self._binary()], capture_output=True,
                                  text=True, timeout=60, encoding="utf-8", errors="replace")
        except (OSError, subprocess.SubprocessError):
            return ""
        lines = (done.stdout or "").strip().splitlines()
        return f"agy {lines[0]}" if done.returncode == 0 and lines else ""

    def availability(self) -> str:
        reason = super().availability()
        if reason:
            return reason
        if not hasattr(self, "_version"):
            self._version = self.version()
        return "" if self._version else f"{self._binary()!r} did not answer through {self.settings['command'][0]}"

    def argv(self, request: Request, prompt_path: Path, schema_path: Path) -> list[str]:
        convert = to_wsl_path if self.settings.get("wsl") else str
        mode = self.mode(request)
        argv = [*self._shell(), SCRIPT, self._binary(), convert(prompt_path), convert(request.workdir),
                "--output-format", "json", "--json-schema", convert(schema_path),
                "--effort", request.effort_param,
                *([] if mode == "default" else ["--mode", mode]), "--sandbox",
                "--print-timeout", f"{max(request.timeout_s - 15, 30)}s"]
        model = self.model_id(request)
        if model:
            argv += ["--model", model]
        if request.resume_session_id:
            argv += ["--conversation", request.resume_session_id]
        return argv + list(self.settings.get("extra_args") or [])

    def model_id(self, request: Request) -> str:
        """agy publishes one model id per effort level ("gemini-4-carbon-high"). With
        model_effort_suffix the configured base name gets the level appended, so the id and
        --effort always agree; an id that does not exist makes agy fail loudly."""
        if not request.model or request.model == "cli-default":
            return ""
        if self.settings.get("model_effort_suffix"):
            return f"{request.model}-{request.effort_param}"
        return request.model

    def run(self, request: Request) -> Result:
        out_dir = Path(request.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        if len(request.prompt.encode("utf-8")) > MAX_PROMPT_BYTES:
            return Result(ok=False, kind="exit", error=(
                f"prompt is larger than {MAX_PROMPT_BYTES} bytes, which agy cannot take as one argument"))
        note = self.note(request)
        if note:
            request = dataclasses.replace(request, prompt=note + request.prompt)
        schema_path = out_dir / "schema.json"
        schema_path.write_text(json.dumps(request.schema), encoding="utf-8")
        argv = self.argv(request, out_dir / "prompt.txt", schema_path)       # execute() writes prompt.txt
        code, stdout, stderr, seconds, kind = self.execute(argv, request, send_prompt=False)
        reply = parse_result(stdout) or {}
        text = reply.get("response") if isinstance(reply.get("response"), str) else ""
        actual = {"model": self.model_id(request) or request.model,
                  "model_reported": False,      # agy does not say which model ran
                  "effort_param": request.effort_param,
                  "session_id": reply.get("conversation_id") or request.resume_session_id,
                  "resumed_session_id": request.resume_session_id,
                  "mode": self.mode(request), "sandbox": True,
                  "commands_allowed": self.mode(request) == "default",
                  # read-only access is enforced by agy only in plan mode; otherwise only the prompt asks
                  "read_only_enforced": request.access != "workspace-write" and self.mode(request) == "plan",
                  "via_wsl": bool(self.settings.get("wsl")), "turns": reply.get("num_turns")}
        denied = [f"{d.get('action')}: {d.get('display_name')}" for d in reply.get("denied_actions") or []
                  if isinstance(d, dict)]
        if denied:
            actual["denied_actions"] = denied
        base = dict(text=text, exit_code=code, duration_s=seconds, usage=reply.get("usage"), cost_usd=None,
                    actual=actual)
        if kind:
            return Result(ok=False, error=f"agy {kind}: {text or stderr.strip()[-800:] or kind}", kind=kind, **base)
        if not reply:
            return Result(ok=False, error="agy printed no JSON result", kind="parse", **base)
        if denied and not text.strip() and not isinstance(reply.get("structured_output"), dict):
            return Result(ok=False, kind="exit", error=(
                f"agy gave no answer: a tool call was denied ({'; '.join(denied)}); headless mode "
                f"cannot ask for permission"), **base)
        if reply.get("status") != "SUCCESS":
            return Result(ok=False, error=f"agy status {reply.get('status')}: {text[:400]}", kind="exit", **base)
        data = reply.get("structured_output")
        if not isinstance(data, dict):
            data = extract_json(text)
        if data is None:
            return Result(ok=False, error="agy returned no JSON object", kind="parse", **base)
        return Result(ok=True, data=data, **base)
