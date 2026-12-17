"""Configuration: built-in defaults merged with an optional TOML file."""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10, using the CPython 3.12 stdlib reader
    from . import _tomllib as tomllib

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
        "warm_rework": True,     # continue the worker's CLI session on rework when safe
    },
    # Policy levels. Each channel maps them to what it is actually sent (see effort_map); a level a
    # channel lacks falls to the nearest lower one it has.
    # `speed` is the starting level for work marked speed; it may not be below the minimum.
    "effort": {"minimum": "medium", "maximum": "max", "speed": "medium", "escalate_on_rework": False},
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
            "review_model": "",   # asymmetric reviewer model; empty = use `model`
            "effort_map": {"medium": "medium", "high": "high", "xhigh": "xhigh"},
            "extra_args": [],
        },
        "claude": {
            "adapter": "claude_cli",
            "command": ["claude"],
            "model": "",
            "light_model": "",
            "review_model": "",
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
            "review_model": "",
            "model_effort_suffix": False,   # true: send "<model>-<effort>", e.g. gemini-4-carbon-high
            # workspace-write uses default mode with --sandbox when run_commands is true (else accept-edits);
            # read-only tasks and reviews use --mode plan unless both run_commands and read_only_commands are true
            "run_commands": True,
            "read_only_commands": False,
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
        "review": {"channels": ["claude", "gemini", "codex"], "effort": "high", "panel": "single",
                   "leaf_panel": None, "quorum": 0, "plan": "none", "majority_quorum": False,
                   "rework_on_minor": False, "dissent_quorum_after_rework": 1},
    },
    "memory": {
        "enabled": False,
        "command": ["python3", "network_update.py"],   # set the real command in configs/local.toml
        "state_dir": "",
        "projects": [],
        "limit": 5,
        "brief_bytes": 8192,
        "auto_record": False,
        "timeout_s": 120,
    },
    "evidence": {
        "enabled": False,
        "command": ["evidence-db"],
        "store": "",
        "memory_db": "",
        "search_limit": 5,
        "accept_independent_reading": False,
        "timeout_s": 180,
    },
    "validator": {
        "enabled": False,
        "command": ["bioevidence"],
        "profile": "literature-claim",
        "auto_from_claims": False,
        "reference_standard": [],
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


def _normalize_reference_standard(raw: Any) -> list[str]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        if not raw.strip():
            raise ConfigError("validator.reference_standard may not be blank")
        return [raw.strip()]
    if isinstance(raw, list):
        items: list[str] = []
        for entry in raw:
            if not isinstance(entry, str) or not entry.strip():
                raise ConfigError("validator.reference_standard entries must be non-empty strings")
            items.append(entry.strip())
        return items
    raise ConfigError("validator.reference_standard must be a path string or list of path strings")


def _read(path: Path, depth: int) -> dict[str, Any]:
    """One TOML file, with `include` and existing `optional_include` files merged underneath it."""
    if depth > 5:
        raise ConfigError(f"include nesting is too deep at {path}")
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    merged: dict[str, Any] = {}
    parent = path.resolve().parent
    if isinstance(data.get("validator"), dict) and "reference_standard" in data["validator"]:
        refs = _normalize_reference_standard(data["validator"]["reference_standard"])
        checkout = repo_root().resolve()
        configs_dir = (checkout / "configs").resolve()
        resolved_refs: list[str] = []
        for ref in refs:
            candidate = Path(ref)
            if not candidate.is_absolute():
                if (parent / candidate).exists():
                    ref = str((parent / candidate).resolve())
                elif parent == configs_dir and (checkout / candidate).exists():
                    ref = str((checkout / candidate).resolve())
            resolved_refs.append(ref)
        data["validator"]["reference_standard"] = resolved_refs
    for name in data.pop("include", []):
        _merge(merged, _read(parent / name, depth + 1))
    for name in data.pop("optional_include", []):
        candidate = parent / name
        if candidate.is_file():
            _merge(merged, _read(candidate, depth + 1))
    return _merge(merged, data)


def load_config(path: str | os.PathLike[str] | None = None,
                overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Defaults <- TOML file <- overrides. A relative state_dir is placed under the checkout."""
    config = copy.deepcopy(DEFAULTS)
    if path:
        _merge(config, _read(Path(path), depth=0))
    if overrides:
        _merge(config, overrides)
    config["validator"]["reference_standard"] = _normalize_reference_standard(
        config["validator"].get("reference_standard")
    )
    raw_state = os.environ.get("RO_STATE_DIR") or config["state_dir"]
    if on_cloud_drive(raw_state):
        raise ConfigError("state_dir may not be on the Google Drive volume (D:)")
    state = Path(raw_state)
    if not state.is_absolute():
        state = repo_root() / state
    config["state_dir"] = str(state)
    validate_config(config)
    return config


def _validate_review_models(rev_models: Any, prefix: str, config: dict[str, Any], floor: int) -> None:
    if rev_models is None:
        return
    if not isinstance(rev_models, dict):
        raise ConfigError(f"{prefix} must be a table of channel -> model")
    for ch_name, rev_model in rev_models.items():
        if ch_name not in config["channels"]:
            raise ConfigError(f"{prefix} names unknown channel {ch_name!r}")
        if not isinstance(rev_model, str) or not rev_model.strip():
            raise ConfigError(f"{prefix}.{ch_name} must be a non-empty string")
        for level in EFFORT_ORDER[:floor]:
            if rev_model.lower().endswith(f"-{level}"):
                raise ConfigError(f"{prefix}.{ch_name} {rev_model!r} names an effort below the minimum")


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
    if type(effort.get("escalate_on_rework", False)) is not bool:
        raise ConfigError("effort.escalate_on_rework must be a boolean")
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
        for key in ("model", "light_model", "review_model"):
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
        if tier.get("panel") not in (None, "", "single", "all"):
            raise ConfigError(f"tiers.{name}.panel must be 'single', 'all' or unset")
        if tier.get("leaf_panel") not in (None, "", "single", "all"):
            raise ConfigError(f"tiers.{name}.leaf_panel must be 'single', 'all' or unset")
        if type(tier.get("quorum", 0)) is bool or int(tier.get("quorum", 0)) < 0:
            raise ConfigError(f"tiers.{name}.quorum may not be negative")
        if type(tier.get("majority_quorum", False)) is not bool:
            raise ConfigError(f"tiers.{name}.majority_quorum must be a boolean")
        if tier.get("dissent_quorum_after_rework") is not None and (
            type(tier["dissent_quorum_after_rework"]) is bool or int(tier["dissent_quorum_after_rework"]) < 0
        ):
            raise ConfigError(f"tiers.{name}.dissent_quorum_after_rework may not be negative")
        _validate_review_models(tier.get("review_models"), f"tiers.{name}.review_models", config, floor)
        for task_type, level in (tier.get("effort") or {}).items():
            if level not in EFFORT_ORDER or EFFORT_ORDER.index(level) < floor:
                raise ConfigError(f"tiers.{name}.effort.{task_type} = {level!r} is below the minimum")
    review = config["routing"]["review"]
    _validate_review_models(review.get("review_models"), "routing.review.review_models", config, floor)
    if review.get("panel", "single") not in ("single", "all"):
        raise ConfigError("routing.review.panel must be 'single' or 'all'")
    if review.get("leaf_panel") not in (None, "", "single", "all"):
        raise ConfigError("routing.review.leaf_panel must be 'single', 'all' or unset")
    if review.get("plan", "none") not in ("none", "root", "all"):
        raise ConfigError("routing.review.plan must be 'none', 'root' or 'all'")
    if type(review.get("quorum", 0)) is bool or int(review.get("quorum", 0)) < 0:
        raise ConfigError("routing.review.quorum may not be negative")
    if type(review.get("majority_quorum", False)) is not bool:
        raise ConfigError("routing.review.majority_quorum must be a boolean")
    if type(review.get("rework_on_minor", False)) is not bool:
        raise ConfigError("routing.review.rework_on_minor must be a boolean")
    if type(review.get("dissent_quorum_after_rework", 0)) is bool or int(review.get("dissent_quorum_after_rework", 0)) < 0:
        raise ConfigError("routing.review.dissent_quorum_after_rework may not be negative")
    if not any(rule.get("task_type") == "general" for rule in config["routing"]["rules"]):
        raise ConfigError("routing.rules needs a 'general' fallback rule")
    limits = config["limits"]
    if type(limits.get("warm_rework", True)) is not bool:
        raise ConfigError("limits.warm_rework must be a boolean")
    zero_ok = {"max_depth", "max_rework", "max_plan_rework", "deadline_s"}
    for key in ("max_depth", "max_children", "max_calls", "max_attempts", "max_rework",
                "max_delegation_rounds", "max_plan_rework", "max_parallel",
                "call_timeout_s", "deadline_s"):
        val = limits.get(key)
        if type(val) is bool or not isinstance(val, int) or val < (0 if key in zero_ok else 1):
            raise ConfigError(f"limits.{key} is invalid or too small")
    memory = config.get("memory") or {}
    if int(memory.get("brief_bytes", 8192)) < 1024:
        raise ConfigError("memory.brief_bytes must be at least 1024")
    if type(memory.get("auto_record", False)) is not bool:
        raise ConfigError("memory.auto_record must be a boolean")
    if type(config["validator"].get("auto_from_claims", False)) is not bool:
        raise ConfigError("validator.auto_from_claims must be a boolean")
    _normalize_reference_standard(config["validator"].get("reference_standard"))
    if on_cloud_drive(config["state_dir"]):
        raise ConfigError("state_dir may not be on the Google Drive volume (D:)")
