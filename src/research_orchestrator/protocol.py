"""Task protocol: statuses, structured-output schemas and their validation.

The schemas are deliberately "strict" (every property required, no extras) so the
same file works for `codex exec --output-schema` and `claude -p --json-schema`.
"""
from __future__ import annotations

import json
import re
from typing import Any

# Execution lifecycle of a task. "succeeded" means execution finished; whether the
# result was accepted is recorded separately in `acceptance`.
TASK_STATUSES = (
    "pending", "ready", "running", "waiting_children", "awaiting_validation",
    "succeeded", "failed", "blocked", "cancelled",
)
TERMINAL = frozenset({"succeeded", "failed", "cancelled"})

# accepted               reviewer accepted and every cited claim was admitted
# accepted_with_dissent  quorum accepted after rework while a dissenting reviewer still asked to revise
# not_reviewed           execution finished, nobody checked it (never reported as accepted)
# review_required        a person has to decide (evidence pending review, reviewer escalated, ...)
# rejected               evidence or reviewer rejected it and no rework was left
ACCEPTANCE = ("none", "accepted", "accepted_with_dissent", "not_reviewed", "review_required", "rejected")

EFFORT_ORDER = ("low", "medium", "high", "xhigh", "max")

CITATION_RE = re.compile(r"^evidence:cv_[0-9a-f]{64}#b\d+\Z")
LIBRARY_CITATION_RE = re.compile(r"^evidence:cv_[0-9a-f]{64}#[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}\Z")

_STR = {"type": "string"}
_STR_LIST = {"type": "array", "items": _STR}


def _obj(props: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False,
            "required": list(props), "properties": props}


# Two labels, set independently, decide how a piece of work is run.
# Difficulty sets the effort:
#   speed  clear steps, little to reason about: the lowest allowed effort, so it comes back fast
#   basic  the ordinary case and the default: the starting effort of the task type's rule
#   hard     multi-constraint reasoning: one step above that
DIFFICULTY = ("speed", "basic", "hard")
# Model class sets the model:
#   main   the channel's strongest model
#   light  its second-tier model, for plain work whose result can be checked directly
MODEL_CLASSES = ("main", "light")
DEFAULT_TASK_TYPES = ("manage", "literature", "analysis", "code", "figure", "writing", "general")


def work_schema(task_types: list[str] | tuple[str, ...]) -> dict[str, Any]:
    """The reply format for workers. A subtask's type must be one the router has a rule for."""
    return _obj({
        "action": {"type": "string", "enum": ["complete", "delegate"]},
        "summary": _STR,
        "result": _STR,
        "claims": {"type": "array", "items": _obj({"text": _STR, "citation": _STR, "quote": _STR})},
        "unresolved": _STR_LIST,
        "subtasks": {"type": "array", "items": _obj({
            "id": _STR,                                   # short label, e.g. "s1"
            "goal": _STR,
            "task_type": {"type": "string", "enum": list(task_types)},
            "difficulty": {"type": "string", "enum": list(DIFFICULTY)},
            "model_class": {"type": "string", "enum": list(MODEL_CLASSES)},
            "depends_on": _STR_LIST,                      # ids of subtasks whose results this one needs
            "acceptance": _STR_LIST,
            "evidence_queries": _STR_LIST,
            "memory_queries": _STR_LIST,
        })},
    })


WORK_SCHEMA: dict[str, Any] = work_schema(DEFAULT_TASK_TYPES)

REVIEW_SCHEMA: dict[str, Any] = _obj({
    "verdict": {"type": "string", "enum": ["accept", "revise", "escalate"]},
    "summary": _STR,
    "findings": {"type": "array", "items": _obj({
        "severity": {"type": "string", "enum": ["blocking", "minor"]},
        "issue": _STR,
    })},
})


def check_schema(value: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """Validate `value` against the small JSON-Schema subset used above."""
    errors: list[str] = []
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            return [f"{path}: expected object"]
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}.{key}: missing")
        if schema.get("additionalProperties") is False:
            errors += [f"{path}.{key}: unexpected field" for key in value if key not in props]
        for key, sub in props.items():
            if key in value:
                errors += check_schema(value[key], sub, f"{path}.{key}")
    elif kind == "array":
        if not isinstance(value, list):
            return [f"{path}: expected array"]
        for i, item in enumerate(value):
            errors += check_schema(item, schema.get("items", {}), f"{path}[{i}]")
    elif kind == "string":
        if not isinstance(value, str):
            return [f"{path}: expected string"]
        if "enum" in schema and value not in schema["enum"]:
            errors.append(f"{path}: {value!r} not in {schema['enum']}")
    return errors


def extract_json(text: str) -> dict[str, Any] | None:
    """Return the first JSON object found in a model reply, or None."""
    if not text:
        return None
    text = text.strip()
    try:
        value = json.loads(text)
        if isinstance(value, dict):
            return value
    except ValueError:
        pass
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if fenced:
        try:
            value = json.loads(fenced.group(1))
            if isinstance(value, dict):
                return value
        except ValueError:
            pass
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text[match.start():])
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None


def normalize_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """Fill defaults for a task spec and reject unusable input."""
    goal = str(spec.get("goal") or "").strip()
    if not goal:
        raise ValueError("task spec needs a non-empty 'goal'")
    access = spec.get("access", "read-only")
    if access not in ("read-only", "workspace-write"):
        raise ValueError("access must be 'read-only' or 'workspace-write'")
    review = spec.get("review", "auto")
    if review not in ("auto", "always", "never"):
        raise ValueError("review must be auto, always or never")
    # Names used before 2026-11-20 are still read, so older task files keep working.
    difficulty = {"easy": "speed", "routine": "basic"}.get(spec.get("difficulty", "basic"),
                                                           spec.get("difficulty", "basic"))
    if difficulty not in DIFFICULTY:
        raise ValueError(f"difficulty must be one of {DIFFICULTY}")
    model_class = spec.get("model_class", "main")
    if model_class not in MODEL_CLASSES:
        raise ValueError(f"model_class must be one of {MODEL_CLASSES}")
    delegate = spec.get("delegate", "auto")
    if delegate not in ("auto", "never", "require"):
        raise ValueError("delegate must be auto, never or require")
    memory = dict(spec.get("memory") or {})
    evidence = dict(spec.get("evidence") or {})
    validator = dict(spec.get("validator") or {})
    return {
        "goal": goal,
        "task_type": str(spec.get("task_type") or "general"),
        "acceptance": [str(x) for x in spec.get("acceptance") or []],
        "inputs": [str(x) for x in spec.get("inputs") or []],
        "access": access,
        "workdir": spec.get("workdir"),
        "review": review,
        "difficulty": difficulty,
        "model_class": model_class,
        "delegate": delegate,
        "label": str(spec.get("label") or ""),
        "tier": str(spec.get("tier") or ""),            # "" = the configured default tier
        "depends_on": [str(x) for x in spec.get("depends_on") or []],   # task ids, set by the engine
        "memory": {"project": memory.get("project"),
                   "queries": [str(x) for x in memory.get("queries") or []],
                   "index_path": memory.get("index_path")},
        "evidence": {"queries": [str(x) for x in evidence.get("queries") or []],
                     "required": bool(evidence.get("required", False))},
        "validator": {"records": [str(x) for x in validator.get("records") or []],
                      "auto_from_claims": bool(validator.get("auto_from_claims", False))},
    }
