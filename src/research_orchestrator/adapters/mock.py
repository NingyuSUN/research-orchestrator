"""A scripted adapter for tests and dry runs. Its output is simulated, never a model result."""
from __future__ import annotations

import time
from typing import Any, Callable

from .base import Adapter, Request, Result

Responder = Callable[[Request], Any]


class MockAdapter(Adapter):
    name = "mock"

    def __init__(self, channel: str = "mock", settings: dict[str, Any] | None = None,
                 responder: Responder | None = None):
        super().__init__(channel, settings or {})
        self.responder = responder or (lambda request: {
            "action": "complete", "summary": "simulated", "result": "simulated result",
            "claims": [], "unresolved": [], "subtasks": []})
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
