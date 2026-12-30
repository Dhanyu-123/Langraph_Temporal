"""Deterministic P1–P3 policy engine (urgency never overrides policy)."""
from __future__ import annotations

from dataclasses import dataclass

from shared.models import ExtractionResult, PolicyCode


@dataclass(frozen=True)
class PolicyOutcome:
    policy_code: PolicyCode
    recommended_product_id: str | None
    requires_confirmation: bool
    requires_manager_approval: bool
    message: str


def evaluate_policy(extraction: ExtractionResult) -> PolicyOutcome:
    """Evaluate normalized ExtractionResult strictly in Python (never by the LLM)."""
    if extraction.conflicting or extraction.intent == "UNKNOWN":
        return PolicyOutcome(
            policy_code="REVIEW",
            recommended_product_id=None,
            requires_confirmation=False,
            requires_manager_approval=False,
            message="Clarification required before applying policy.",
        )
    if extraction.intent == "OUT_OF_SCOPE":
        return PolicyOutcome(
            policy_code="REVIEW",
            recommended_product_id=None,
            requires_confirmation=False,
            requires_manager_approval=False,
            message="Only software licence requests are supported.",
        )
    if extraction.intent == "READ_ONLY":
        return PolicyOutcome(
            policy_code="P1",
            recommended_product_id="prod_reader",
            requires_confirmation=False,
            requires_manager_approval=False,
            message="P1: Recommend the Free PDF Reader (0 paid seats allocated).",
        )
    if extraction.intent == "PUBLIC_UPLOAD":
        return PolicyOutcome(
            policy_code="P3",
            recommended_product_id="prod_local_alt",
            requires_confirmation=False,
            requires_manager_approval=False,
            message="P3: Public online converter uploads are declined. Use the approved Local PDF Converter.",
        )
    # EDIT_CONTRACTS — urgency never bypasses confirmation or manager approval
    return PolicyOutcome(
        policy_code="P2",
        recommended_product_id="prod_editor",
        requires_confirmation=True,
        requires_manager_approval=True,
        message="P2: Offer Approved PDF Editor. Employee confirmation and manager approval are required before allocating 1 seat.",
    )

