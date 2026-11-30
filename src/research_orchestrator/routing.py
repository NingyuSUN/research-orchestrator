"""Rule-based choice of channel, model and effort, with the reason kept for audit."""
from __future__ import annotations

from typing import Any

from .protocol import EFFORT_ORDER


class RoutingError(RuntimeError):
    pass


class Router:
    def __init__(self, config: dict[str, Any], available: dict[str, str]):
        """`available` maps channel name -> "" when usable, or the reason it is not."""
        self.config = config
        self.available = available

    def _rule(self, task_type: str) -> dict[str, Any]:
        rules = self.config["routing"]["rules"]
        for rule in rules:
            if rule["task_type"] == task_type:
                return rule
        return next(rule for rule in rules if rule["task_type"] == "general")

    def _effort(self, base: str, escalation: int, channel: str) -> tuple[str, str]:
        limits = self.config["effort"]
        floor, ceiling = EFFORT_ORDER.index(limits["minimum"]), EFFORT_ORDER.index(limits["maximum"])
        level = min(max(EFFORT_ORDER.index(base), floor) + escalation, ceiling)
        mapping = self.config["channels"][channel].get("effort_map", {})
        # A channel that lacks a level falls back to the nearest lower one it has, never below the floor.
        while level >= floor and EFFORT_ORDER[level] not in mapping:
            level -= 1
        if level < floor:
            raise RoutingError(f"channel {channel!r} supports no effort level at or above {limits['minimum']!r}")
        return EFFORT_ORDER[level], mapping[EFFORT_ORDER[level]]

    def _review_model(self, channel_name: str, rule: dict[str, Any]) -> str:
        override = (rule.get("review_models") or {}).get(channel_name)
        if override:
            return str(override)
        channel = self.config["channels"][channel_name]
        return str(channel.get("review_model") or channel.get("model") or "")

    def _pick(self, rule: dict[str, Any], escalation: int, exclude: str | None,
              purpose: str, light: bool = False, review: bool = False) -> dict[str, Any]:
        candidates = list(rule["channels"])
        skipped: dict[str, str] = {}
        chosen = None
        for name in candidates:
            if self.available.get(name, "not configured"):
                skipped[name] = self.available.get(name, "not configured")
            elif name == exclude:
                skipped[name] = "same channel as the work being reviewed"
            else:
                chosen = name
                break
        independent = True
        if chosen is None and exclude and not self.available.get(exclude, "x"):
            chosen, independent = exclude, False     # nobody else can review: say so, do not pretend
        if chosen is None:
            raise RoutingError(f"no usable channel for {purpose}: {skipped}")
        level, actual = self._effort(rule.get("effort", self.config["effort"]["minimum"]), escalation, chosen)
        channel = self.config["channels"][chosen]
        if review:
            model = self._review_model(chosen, rule)
        else:
            model = (channel.get("light_model") if light else "") or channel.get("model") or ""
        reason = f"{purpose}: first usable of {candidates}"
        if skipped:
            reason += f"; skipped {skipped}"
        if escalation:
            reason += f"; effort raised {escalation} step(s)"
        if rule.get("note"):
            reason += f"; rule source: {rule['note']}"
        return {"channel": chosen, "model": model or "cli-default", "effort": level,
                "effort_param": actual, "candidates": candidates, "skipped": skipped,
                "independent": independent, "reason": reason, "light": light}

    def route_task(self, task_type: str, escalation: int = 0, hard: bool = False,
                   effort: str | None = None, speed: bool = False, light: bool = False) -> dict[str, Any]:
        """Channel, model and effort for a piece of work.

        Effort follows difficulty and nothing else. The starting level is the rule's, unless the
        run's tier names another (`effort`); `speed` starts at the configured speed level instead and
        `hard` one step higher; each revision already asked for (`escalation`) adds a step.

        The model follows the model class: `light` picks the channel's second-tier model, at
        whatever effort the difficulty calls for. The engine asks for it on a first attempt only,
        so light work that failed or was sent back is redone by the main model."""
        rule = self._rule(task_type)
        note = "" if rule["task_type"] == task_type else f" (no rule for {task_type!r}, used 'general')"
        purpose = f"task type {task_type!r}{note}"
        if effort and effort != rule.get("effort"):
            rule = {**rule, "effort": effort}
            purpose += f", starting effort {effort} set by the tier"
        if speed:
            level = self.config["effort"].get("speed") or self.config["effort"]["minimum"]
            rule = {**rule, "effort": level}
            purpose += f", marked speed: starts at {level}"
        elif hard:
            purpose += ", marked hard"
        if light:
            purpose += ", light work: second-tier model"
        return self._pick(rule, escalation + (1 if hard else 0), None, purpose, light=light)

    def task_types(self) -> dict[str, str]:
        return {rule["task_type"]: rule.get("describe", "") for rule in self.config["routing"]["rules"]}

    def review_rule(self, tier: str | None = None) -> dict[str, Any]:
        """Effective review rule after merging any tier-level overrides."""
        rule = dict(self.config["routing"]["review"])
        merged_models = dict(rule.get("review_models") or {})
        tiers = self.config.get("tiers") or {}
        tier_cfg = tiers.get(tier or self.config.get("default_tier", ""), {})
        for key in ("panel", "leaf_panel", "quorum", "majority_quorum", "dissent_quorum_after_rework"):
            if key in tier_cfg and tier_cfg[key] not in (None, ""):
                rule[key] = tier_cfg[key]
        if tier_cfg.get("review_models"):
            merged_models.update(tier_cfg["review_models"])
        if merged_models:
            rule["review_models"] = merged_models
        return rule

    def panel_mode(self, depth: int = 0, phase: str = "result", mode_override: str | None = None,
                   tier: str | None = None) -> str:
        """Review topology ('single' or 'all') for a task depth, phase and tier."""
        if mode_override:
            if mode_override not in ("single", "all"):
                raise RoutingError(f"panel mode must be 'single' or 'all', not {mode_override!r}")
            return mode_override
        rule = self.review_rule(tier)
        if depth > 0 and phase != "plan" and rule.get("leaf_panel"):
            return str(rule["leaf_panel"])
        return str(rule.get("panel", "single"))

    def review_panel(self, executor_channel: str, *, depth: int = 0, phase: str = "result",
                     mode_override: str | None = None,
                     tier: str | None = None) -> tuple[list[dict[str, Any]], dict[str, str]]:
        """The reviewers for one result, and the configured reviewers that cannot be used (with why).

        In "all" mode every usable channel in the list reviews the same result on its own, including
        the channel that produced it; that one is marked as not independent."""
        rule = self.review_rule(tier)
        if self.panel_mode(depth=depth, phase=phase, mode_override=mode_override, tier=tier) != "all":
            return [self.route_review(executor_channel, tier=tier)], {}
        routes: list[dict[str, Any]] = []
        missing: dict[str, str] = {}
        for name in rule["channels"]:
            reason = self.available.get(name, "not configured")
            if not reason:
                try:
                    level, actual = self._effort(rule.get("effort", self.config["effort"]["minimum"]), 0, name)
                except RoutingError as error:
                    reason = str(error)
            if reason:
                missing[name] = reason
                continue
            independent = name != executor_channel
            routes.append({"channel": name, "model": self._review_model(name, rule) or "cli-default",
                           "effort": level, "effort_param": actual, "candidates": list(rule["channels"]),
                           "skipped": {}, "independent": independent,
                           "reason": "cross-validation: every usable channel reviews the result independently"
                                     + ("" if independent else "; this channel also produced the work")})
        if not routes:
            raise RoutingError(f"no usable channel for cross-validation: {missing}")
        routes.sort(key=lambda route: not route["independent"])
        return routes, missing

    def route_review(self, executor_channel: str, *, tier: str | None = None) -> dict[str, Any]:
        return self._pick(self.review_rule(tier), 0, executor_channel, "independent review", review=True)
