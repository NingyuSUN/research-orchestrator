"""Configuration: built-in defaults merged with an optional TOML file."""
from __future__ import annotations

import copy
import os
import tomllib
from pathlib import Path
from typing import Any

from .protocol import EFFORT_ORDER


class ConfigError(ValueError):
    pass


DEFAULTS: dict[str, Any] = {
    "state_dir": "state",
    "skills_dir": "skills",       # one <task_type>.md playbook per task type, sent with the task
    # Tiers: how much scrutiny a run gets. A task names one (`"tier": "deep"`, `ro run --tier deep`);
    # subtasks inherit it. A tier may set `plan` (overrides routing.review.plan) and `effort`
    # (a starting effort per task type, overriding the routing rule).
    "default_tier": "standard",
    "tiers": {
        "standard": {},                                   # the lead's split runs as proposed
        "deep": {"plan": "root", "effort": {"manage": "xhigh"}},   # the split is reviewed first
    },
    "limits": {
        "max_depth": 2,          # root is depth 0; at most two parent->child edges
        "max_children": 4,
        "max_calls": 12,         # every model call in the whole tree, reviews included
        "max_attempts": 2,       # executions of one task before it fails
        "max_rework": 1,         # extra rounds after evidence/review findings
        "max_delegation_rounds": 2,   # a lead may add one follow-up round after seeing results
        "max_plan_rework": 1,         # times a split may be sent back by its reviewers before a person decides
        "max_parallel": 2,
        "call_timeout_s": 900,
        "deadline_s": 0,         # 0 = no wall-clock limit for the run
    },
    # Policy levels. Each channel maps them to what it is actually sent (see effort_map); a level a
    # channel lacks falls to the nearest lower one it has.
    # `speed` is the starting level for work marked speed; it may not be below the minimum.
    "effort": {"minimum": "medium", "maximum": "max", "speed": "medium"},
    "review": {
        # auto: review the root task and the task types listed here
        "task_types": ["manage", "literature", "analysis"],
    },
    "channels": {
        "codex": {
            "adapter": "codex_cli",
            "command": ["codex"],
            "model": "",          # empty = the CLI's own default (recorded as "cli-default")
            "light_model": "",    # second-tier model for work marked light; empty = use `model`
            "effort_map": {"medium": "medium", "high": "high", "xhigh": "xhigh"},
            "extra_args": [],
        },
        "claude": {
            "adapter": "claude_cli",
            "command": ["claude"],
            "model": "",
            "light_model": "",
            "effort_map": {"medium": "medium", "high": "high", "xhigh": "xhigh"},
            "extra_args": ["--strict-mcp-config"],
        },
        "gemini": {
            # Gemini through the Antigravity CLI (`agy`). `command` is the shell that starts it;
            # set a WSL login shell and wsl = true when agy lives inside WSL.
            "adapter": "antigravity_cli",
            "command": ["/bin/bash", "-lc"],
            "binary": "agy",
            "wsl": False,
            "model": "",          # a full agy id, or a base name when model_effort_suffix is true
            "light_model": "",
            "model_effort_suffix": False,   # true: send "<model>-<effort>", e.g. gemini-4-carbon-high
            # true: agy's default mode with --sandbox, so Gemini can run shell commands (read-only
            # work is then read-only only by instruction); false: plan mode, no commands at all
            "run_commands": True,
            "effort_map": {"medium": "medium", "high": "high", "xhigh": "xhigh"},
            "extra_args": [],
        },
    },
    "routing": {
        # First available channel wins; the reason and the full candidate list are recorded.
        # `describe` is shown to the lead so it can label subtasks; `note` says where the rule
        # comes from and is stored with every routing decision.
        "rules": [
            {"task_type": "manage", "channels": ["codex", "claude"], "effort": "high",
             "describe": "split a large task, coordinate the parts and combine their results",
             "note": "lead role; working split from the plan of 2026-11-18"},
            {"task_type": "literature", "channels": ["gemini", "claude", "codex"], "effort": "medium",
             "describe": "find, read and quote published sources",
             "note": "working split from the plan of 2026-11-18"},
            {"task_type": "analysis", "channels": ["codex", "claude"], "effort": "high",
             "describe": "statistics, modelling, interpreting data or results",
             "note": "default; not measured"},
            {"task_type": "code", "channels": ["claude", "codex"], "effort": "medium",
             "describe": "write, change or debug code",
             "note": "working split from the plan of 2026-11-18"},
            {"task_type": "figure", "channels": ["codex", "claude"], "effort": "medium",
             "describe": "make or redraw a figure from data",
             "note": "default; not measured"},
            {"task_type": "writing", "channels": ["claude", "codex"], "effort": "medium",
             "describe": "draft or revise text, summaries and reports",
             "note": "default; not measured"},
            {"task_type": "general", "channels": ["codex", "claude"], "effort": "medium",
             "describe": "anything that fits none of the above",
             "note": "fallback"},
        ],
        # panel = "single": the first usable channel that did not do the work reviews it.
        # panel = "all": cross-validation, every channel in the list reviews independently.
        # quorum = how many must accept (0 = every reviewer in the panel).
        # plan = "root": the split proposed by the root task is reviewed before any subtask is
        # created; "all": every split; "none": splits are executed as proposed.
        "review": {"channels": ["claude", "gemini", "codex"], "effort": "high", "panel": "single", "quorum": 0,
                   "plan": "none"},
    },
    "memory": {
        "enabled": False,
        "command": ["python3", "network_update.py"],   # set the real command in configs/local.toml
        "projects": [],
        "limit": 5,
        "timeout_s": 120,
    },
    "evidence": {
        "enabled": False,
        "command": ["evidence-db"],
        "store": "",
        "search_limit": 5,
        "accept_independent_reading": False,
        "timeout_s": 180,
    },
    "validator": {
        "enabled": False,
        "command": ["bioevidence"],
        "profile": "literature-claim",
        "timeout_s": 300,
    },
}


def _merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    for key, value in extra.items():
        # An effort map states everything a channel may be sent, so it replaces the earlier map.
        if key != "effort_map" and isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def on_cloud_drive(path: str | os.PathLike[str]) -> bool:
    """True for the Google Drive virtual drive, which must never be a work area."""
    text = str(path).replace("\\", "/").lower()
    return text.startswith("d:/") or text == "d:" or text.startswith("/mnt/d/") or text.startswith("/d/")


def repo_root() -> Path:
    """The checkout this package runs from (src/research_orchestrator/ -> repository root)."""
    return Path(__file__).resolve().parents[2]


def default_config_path() -> Path | None:
    """RO_CONFIG, else configs/local.toml in the checkout when it exists."""
    if os.environ.get("RO_CONFIG"):
        return Path(os.environ["RO_CONFIG"])
    local = repo_root() / "configs" / "local.toml"
    return local if local.is_file() else None


def _read(path: Path, depth: int) -> dict[str, Any]:
    """One TOML file, with the files named in its `include` list merged in underneath it."""
    if depth > 5:
        raise ConfigError(f"include nesting is too deep at {path}")
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    merged: dict[str, Any] = {}
    for name in data.pop("include", []):
        _merge(merged, _read(path.resolve().parent / name, depth + 1))
    return _merge(merged, data)


def load_config(path: str | os.PathLike[str] | None = None,
                overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Defaults <- TOML file <- overrides. A relative state_dir is placed under the checkout."""
    config = copy.deepcopy(DEFAULTS)
    if path:
        _merge(config, _read(Path(path), depth=0))
    if overrides:
        _merge(config, overrides)
    state = Path(os.environ.get("RO_STATE_DIR") or config["state_dir"])
    if not state.is_absolute():
        state = repo_root() / state
    config["state_dir"] = str(state)
    validate_config(config)
    return config


def validate_config(config: dict[str, Any]) -> None:
    effort = config["effort"]
    for key in ("minimum", "maximum"):
        if effort[key] not in EFFORT_ORDER:
            raise ConfigError(f"effort.{key} must be one of {EFFORT_ORDER}")
    floor = EFFORT_ORDER.index(effort["minimum"])
    if floor < EFFORT_ORDER.index("medium"):
        raise ConfigError("effort.minimum may not be below medium (low effort is not used)")
    speed = effort.get("speed", effort["minimum"])
    if speed not in EFFORT_ORDER or EFFORT_ORDER.index(speed) < floor:
        raise ConfigError(f"effort.speed {speed!r} is below the minimum {effort['minimum']!r}")
    if EFFORT_ORDER.index(effort["maximum"]) < floor:
        raise ConfigError("effort.maximum is below effort.minimum")
    rules = config["routing"]["rules"] + [config["routing"]["review"]]
    for rule in rules:
        level = rule.get("effort", effort["minimum"])
        if level not in EFFORT_ORDER or EFFORT_ORDER.index(level) < floor:
            raise ConfigError(f"routing effort {level!r} is below the minimum {effort['minimum']!r}")
        for channel in rule.get("channels", []):
            if channel not in config["channels"]:
                raise ConfigError(f"routing names unknown channel {channel!r}")
    for name, channel in config["channels"].items():
        # The floor is on what is sent, not only on the policy name: a map entry may not
        # translate a level into a lower one, and extra arguments may not set effort at all.
        for level, sent in (channel.get("effort_map") or {}).items():
            if level not in EFFORT_ORDER or EFFORT_ORDER.index(level) < floor:
                raise ConfigError(f"channels.{name}.effort_map has level {level!r} below the minimum")
            if sent in EFFORT_ORDER and EFFORT_ORDER.index(sent) < floor:
                raise ConfigError(f"channels.{name}.effort_map sends {sent!r} for {level!r}, below the minimum")
        # Some CLIs put the effort in the model id (for example "...-low").
        for key in ("model", "light_model"):
            model = str(channel.get(key) or "")
            for level in EFFORT_ORDER[:floor]:
                if model.lower().endswith(f"-{level}"):
                    raise ConfigError(f"channels.{name}.{key} {model!r} names an effort below the minimum")
        for key in ("command", "extra_args"):
            for arg in (channel.get(key) or [])[1 if key == "command" else 0:]:
                if "effort" in str(arg).lower():
                    raise ConfigError(f"channels.{name}.{key} may not set effort ({arg!r}); use effort_map")
    tiers = config.get("tiers") or {}
    if config.get("default_tier") not in tiers:
        raise ConfigError(f"default_tier {config.get('default_tier')!r} is not one of the tiers {sorted(tiers)}")
    for name, tier in tiers.items():
        if tier.get("plan", "none") not in ("none", "root", "all"):
            raise ConfigError(f"tiers.{name}.plan must be 'none', 'root' or 'all'")
        for task_type, level in (tier.get("effort") or {}).items():
            if level not in EFFORT_ORDER or EFFORT_ORDER.index(level) < floor:
                raise ConfigError(f"tiers.{name}.effort.{task_type} = {level!r} is below the minimum")
    review = config["routing"]["review"]
    if review.get("panel", "single") not in ("single", "all"):
        raise ConfigError("routing.review.panel must be 'single' or 'all'")
    if review.get("plan", "none") not in ("none", "root", "all"):
        raise ConfigError("routing.review.plan must be 'none', 'root' or 'all'")
    if int(review.get("quorum", 0)) < 0:
        raise ConfigError("routing.review.quorum may not be negative")
    if not any(rule.get("task_type") == "general" for rule in config["routing"]["rules"]):
        raise ConfigError("routing.rules needs a 'general' fallback rule")
    limits = config["limits"]
    for key in ("max_depth", "max_children", "max_calls", "max_attempts", "max_parallel",
                "max_delegation_rounds"):
        if int(limits[key]) < (0 if key == "max_depth" else 1):
            raise ConfigError(f"limits.{key} is too small")
    if on_cloud_drive(config["state_dir"]):
        raise ConfigError("state_dir may not be on the Google Drive volume (D:)")
