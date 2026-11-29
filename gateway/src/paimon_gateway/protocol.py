from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

CLIENT_METHODS = frozenset(
    {
        "session.open",
        "session.history",
        "session.private.open",
        "session.canonical.open",
        "session.private.delete",
        "prompt.submit",
        "vision.submit",
        "file.submit",
        "session.interrupt",
        "model.options",
        "model.set",
        "clarify.respond",
        "approval.respond",
        "independent.session.open",
        "independent.prompt.submit",
        "independent.vision.submit",
        "independent.file.submit",
        "independent.turn.interrupt",
        "independent.model.options",
        "independent.model.set",
    }
)

SAFE_HERMES_EVENTS = frozenset(
    {
        "gateway.ready",
        "session.info",
        "status.update",
        "lifecycle",
        "message.start",
        "message.delta",
        "message.complete",
        "reasoning.delta",
        "reasoning.available",
        "thinking.delta",
        "tool.start",
        "tool.progress",
        "tool.complete",
        "tool.output_risk",
        "notification.show",
        "notification.clear",
        "clarify.request",
        "approval.request",
        "error",
    }
)

BLOCKED_HERMES_EVENTS = frozenset({"secret.request", "sudo.request"})


class ClientFrame(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(min_length=1, max_length=64)
    request_id: str | None = Field(default=None, max_length=128)
    payload: dict[str, Any] = Field(default_factory=dict)


def event_frame(
    event_type: str,
    *,
    payload: dict[str, Any] | None = None,
    session_id: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    frame: dict[str, Any] = {"type": event_type, "payload": payload or {}}
    if session_id:
        frame["session_id"] = session_id
    if request_id:
        frame["request_id"] = request_id
    return frame
