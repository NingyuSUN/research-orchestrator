"""Execution channels."""
from __future__ import annotations

from typing import Any

from .antigravity_cli import AntigravityCliAdapter
from .base import Adapter, CliAdapter, Request, Result
from .claude_cli import ClaudeCliAdapter
from .codex_cli import CodexCliAdapter
from .mock import MockAdapter

__all__ = ["Adapter", "Request", "Result", "MockAdapter", "CodexCliAdapter", "ClaudeCliAdapter",
           "AntigravityCliAdapter", "build_adapters"]


class UnsupportedAdapter(CliAdapter):
    """A channel that is named in the configuration but has no adapter yet."""

    def availability(self) -> str:
        found = "installed" if self.executable() else "not installed"
        return f"no adapter implemented for {self.settings.get('adapter')!r} (CLI {found})"


_KINDS = {"codex_cli": CodexCliAdapter, "claude_cli": ClaudeCliAdapter,
          "antigravity_cli": AntigravityCliAdapter, "mock": MockAdapter}


def build_adapters(config: dict[str, Any]) -> dict[str, Adapter]:
    adapters: dict[str, Adapter] = {}
    for name, settings in config["channels"].items():
        kind = _KINDS.get(settings.get("adapter"), UnsupportedAdapter)
        adapters[name] = kind(name, settings)
    return adapters
