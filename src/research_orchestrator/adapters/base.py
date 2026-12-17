"""Execution adapters turn one task request into one model call and report what happened."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


@dataclass
class Request:
    prompt: str
    schema: dict[str, Any]
    model: str                 # "" or "cli-default" = leave the choice to the CLI
    effort: str                # policy level, e.g. "high"
    effort_param: str          # what this channel calls that level
    access: str                # "read-only" | "workspace-write"
    workdir: str
    out_dir: str               # where raw output of this attempt is kept
    timeout_s: int
    on_process: Callable[[subprocess.Popen], None] | None = None
    resume_session_id: str | None = None   # warm continuation of an earlier session on the same channel


@dataclass
class Result:
    ok: bool
    text: str = ""
    data: Any = None           # parsed structured output, when the channel returned one
    error: str = ""
    kind: str = ""             # "", "timeout", "exit", "missing", "cancelled", "parse"
    exit_code: int | None = None
    duration_s: float = 0.0
    usage: dict[str, Any] | None = None     # None = the channel reported nothing
    cost_usd: float | None = None           # None = unavailable (never written as 0)
    actual: dict[str, Any] = field(default_factory=dict)   # parameters really sent / reported back


class Adapter:
    name = "base"

    def __init__(self, channel: str, settings: dict[str, Any]):
        self.channel = channel
        self.settings = settings

    def availability(self) -> str:
        """"" when the channel can be used, otherwise the reason it cannot."""
        return ""

    def version(self) -> str:
        return ""

    def run(self, request: Request) -> Result:  # pragma: no cover - interface
        raise NotImplementedError


class CliAdapter(Adapter):
    """Shared subprocess handling for command-line channels."""

    def executable(self) -> str | None:
        command = self.settings.get("command") or []
        return shutil.which(command[0]) if command else None

    def availability(self) -> str:
        if not self.settings.get("command"):
            return "no command configured"
        return "" if self.executable() else f"{self.settings['command'][0]!r} not found on PATH"

    def version(self) -> str:
        exe = self.executable()
        if not exe:
            return ""
        try:
            done = subprocess.run([exe, *self.settings["command"][1:], "--version"], capture_output=True,
                                  text=True, timeout=30, encoding="utf-8", errors="replace")
            return (done.stdout or done.stderr).strip().splitlines()[0]
        except (OSError, subprocess.SubprocessError, IndexError):
            return ""

    def environment(self) -> dict[str, str]:
        return dict(os.environ)

    def execute(self, argv: list[str], request: Request,
                send_prompt: bool = True) -> tuple[int | None, str, str, float, str]:
        """Run argv, with the prompt on stdin unless the channel reads it from prompt.txt.
        Returns (exit, stdout, stderr, seconds, kind)."""
        out_dir = Path(request.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "prompt.txt").write_text(request.prompt, encoding="utf-8")
        (out_dir / "argv.json").write_text(json.dumps(argv, indent=1), encoding="utf-8")
        started = time.monotonic()
        try:
            process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, cwd=request.workdir, env=self.environment(),
                                       text=True, encoding="utf-8", errors="replace")
        except OSError as error:
            return None, "", str(error), 0.0, "missing"
        if request.on_process:
            request.on_process(process)
        kind = ""
        try:
            stdout, stderr = process.communicate(request.prompt if send_prompt else "",
                                                 timeout=request.timeout_s)
        except subprocess.TimeoutExpired:
            process.kill()
            stdout, stderr = process.communicate()
            kind = "timeout"
        seconds = time.monotonic() - started
        (out_dir / "stdout.txt").write_text(stdout or "", encoding="utf-8")
        (out_dir / "stderr.txt").write_text(stderr or "", encoding="utf-8")
        if not kind and process.returncode != 0:
            kind = "exit"
        return process.returncode, stdout or "", stderr or "", seconds, kind
