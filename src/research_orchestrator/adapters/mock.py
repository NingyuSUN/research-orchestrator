"""A scripted adapter for tests and dry runs. Its output is simulated, never a model result."""
from __future__ import annotations

import time
from typing import Any, Callable

from .base import Adapter, Request, Result

Responder = Callable[[Request], Any]


def _default_reply(request: Request, settings: dict[str, Any]) -> dict[str, Any]:
    props = request.schema.get("properties") if isinstance(request.schema, dict) else {}
    if isinstance(props, dict) and "verdict" in props:
        verdict = str(settings.get("mock_verdict") or "accept")
        findings = settings.get("mock_findings")
        if findings is None:
            sev = str(settings.get("mock_severity") or "blocking")
            findings = [{"severity": sev, "issue": "simulated finding"}] if verdict == "revise" else []
        return {"verdict": verdict, "summary": str(settings.get("mock_summary") or f"simulated {verdict}"),
                "findings": list(findings)}
    return {"action": "complete", "summary": "simulated",
            "result": str(settings.get("mock_result") or "simulated result"),
            "claims": list(settings.get("mock_claims") or []),
            "unresolved": list(settings.get("mock_unresolved") or []), "subtasks": []}


class MockAdapter(Adapter):
    name = "mock"

    def __init__(self, channel: str = "mock", settings: dict[str, Any] | None = None,
                 responder: Responder | None = None):
        cfg = settings or {}
        super().__init__(channel, cfg)
        self.responder = responder or (lambda request: _default_reply(request, cfg))
        self.requests: list[Request] = []

    def run(self, request: Request) -> Result:
        self.requests.append(request)
        started = time.monotonic()
        try:
            reply = self.responder(request)
        except Exception as error:  # a scripted failure
            return Result(ok=False, error=str(error), kind="exit", exit_code=1,
                          duration_s=time.monotonic() - started, actual={"simulated": True})
        if isinstance(reply, Result):
            return reply
        return Result(ok=True, text="", data=reply, duration_s=time.monotonic() - started,
                      usage=None, cost_usd=None,
                      actual={"simulated": True, "model": request.model, "effort": request.effort_param})
