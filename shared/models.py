"""Shared Pydantic DTOs and canonical payload_hash helper."""
from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, Field

PolicyCode = Literal["P1", "P2", "P3", "REVIEW"]
ReplyDecision = Literal["APPROVE", "REJECT", "UNCLEAR", "CONDITIONAL"]
WriteMode = Literal["keyed", "lookup", "manual"]


def compute_payload_hash(
    *,
    request_id: str,
    request_version: int,
    employee_id: str,
    product_id: str,
    quantity: int,
    action: str = "ALLOCATE",
) -> str:
    """Single canonical SHA-256 helper reused across approval, validation & gateway."""
    canonical = json.dumps(
        {
            "action": action,
            "employee_id": employee_id,
            "product_id": product_id,
            "quantity": quantity,
            "request_id": request_id,
            "request_version": request_version,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ExtractionResult(BaseModel):
    language: str = "en"
    intent: Literal["READ_ONLY", "EDIT_CONTRACTS", "PUBLIC_UPLOAD", "OUT_OF_SCOPE", "UNKNOWN"]
    product_name: str | None = None
    purpose: str | None = None
    deadline: str | None = None
    missing_fields: list[str] = Field(default_factory=list)
    conflicting: bool = False


class ReplyClassification(BaseModel):
    decision: ReplyDecision
    confidence: float = Field(ge=0.0, le=1.0, default=0.0)
    supporting_text: str = ""
    brief_rationale: str = ""
    conditions: list[str] = Field(default_factory=list)
    ambiguity_flags: list[str] = Field(default_factory=list)


class AllocationRequest(BaseModel):
    operation_id: str = Field(min_length=1, max_length=128)
    request_id: str = Field(min_length=1, max_length=128)
    employee_id: str = Field(min_length=1, max_length=128)
    product_id: str = Field(min_length=1, max_length=128)
    quantity: int = Field(gt=0, default=1)
    payload_hash: str = Field(min_length=16, max_length=128)
    action: str = Field(default="ALLOCATE", max_length=64)

