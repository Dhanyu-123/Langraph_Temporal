"""Versioned workflow state and idempotent event reducer (dedup IDs)."""
from __future__ import annotations

from typing import TypedDict


class WorkflowEvent(TypedDict):
    id: str
    kind: str
    detail: str


class WorkflowState(TypedDict, total=False):
    schema_version: int
    request_id: str
    thread_id: str
    employee_id: str
    message: str
    language: str
    policy_code: str
    product_id: str | None
    status: str
    provider_ref: str | None
    events: list[WorkflowEvent]


def merge_events_idempotent(
    existing: list[WorkflowEvent],
    incoming: list[WorkflowEvent],
) -> list[WorkflowEvent]:
    """Append-with-dedup-ID reducer so replay never wipes or duplicates events."""
    seen = {e["id"] for e in existing}
    merged = list(existing)
    for ev in incoming:
        if ev["id"] not in seen:
            seen.add(ev["id"])
            merged.append(ev)
    return merged

