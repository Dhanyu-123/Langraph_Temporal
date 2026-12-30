"""Allowlisted Gateway: sole owner of provider writes, journal, retries<=3 & review queue."""
from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from pathlib import Path

from shared.config import Clock
from shared.db import connect_app_db
from shared.models import compute_payload_hash

WriteTransportFn = Callable[[dict[str, object]], dict[str, object]]
LookupTransportFn = Callable[[str], dict[str, object] | None]

MAX_WRITE_ATTEMPTS = 3


def _open_review_item(
    conn,
    *,
    request_id: str,
    operation_id: str,
    reason: str,
    now_iso: str,
) -> str:
    existing = conn.execute(
        "SELECT review_id FROM review_queue WHERE operation_id = ? AND status = 'OPEN'",
        (operation_id,),
    ).fetchone()
    if existing is not None:
        return str(existing["review_id"])
    review_id = f"REV-{uuid.uuid4().hex[:10].upper()}"
    conn.execute(
        """
        INSERT INTO review_queue (review_id, request_id, operation_id, reason, status, created_at)
        VALUES (?, ?, ?, ?, 'OPEN', ?)
        """,
        (review_id, request_id, operation_id, reason, now_iso),
    )
    return review_id


def dispatch_allocation(
    app_db_path: Path,
    *,
    operation_id: str,
    request_id: str,
    request_version: int,
    employee_id: str,
    product_id: str,
    quantity: int,
    recovery_class: str,
    write_fn: WriteTransportFn,
    lookup_fn: LookupTransportFn | None = None,
    clock: Clock | None = None,
    dry_run: bool = False,
    action: str = "ALLOCATE",
) -> dict[str, object]:
    """Dispatch a seat allocation through the single gateway with write-ahead journaling."""
    clk = clock or Clock()
    now_iso = clk.now_iso()
    payload_hash = compute_payload_hash(
        request_id=request_id,
        request_version=request_version,
        employee_id=employee_id,
        product_id=product_id,
        quantity=quantity,
        action=action,
    )

    if dry_run:
        return {
            "status": "DRY_RUN",
            "operation_id": operation_id,
            "payload_hash": payload_hash,
            "writes_performed": 0,
        }

    conn = connect_app_db(app_db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        # A13: Return stored receipt immediately without calling provider again
        jrow = conn.execute(
            "SELECT * FROM operation_journal WHERE operation_id = ?",
            (operation_id,),
        ).fetchone()
        if jrow is not None:
            if jrow["payload_hash"] != payload_hash:
                conn.execute("ROLLBACK")
                return {"status": "CONFLICT", "reason": "payload_hash_mismatch"}
            if jrow["state"] == "SUCCEEDED":
                conn.execute("COMMIT")
                return {
                    "status": "SUCCEEDED",
                    "operation_id": operation_id,
                    "provider_ref": jrow["provider_ref"],
                    "replayed_receipt": True,
                }
            if int(jrow["attempt_count"]) >= MAX_WRITE_ATTEMPTS:
                rev_id = _open_review_item(
                    conn, request_id=request_id, operation_id=operation_id,
                    reason="RETRY_CAP_EXHAUSTED", now_iso=now_iso,
                )
                conn.execute("UPDATE requests SET status = 'UNDER_REVIEW', updated_at = ? WHERE request_id = ?", (now_iso, request_id))
                conn.execute("COMMIT")
                return {"status": "UNKNOWN", "message": "Under review", "review_id": rev_id}
            prior_state = str(jrow["state"])
            attempt_count = int(jrow["attempt_count"])
        else:
            # Pre-dispatch approval + binding gate
            apr = conn.execute(
                """
                SELECT status, payload_hash FROM approval_emails
                WHERE request_id = ? AND request_version = ?
                """,
                (request_id, request_version),
            ).fetchone()
            if apr is None or apr["status"] != "APPROVED":
                conn.execute("ROLLBACK")
                return {"status": "BLOCKED", "reason": "missing_valid_approval"}
            if apr["payload_hash"] != payload_hash:
                conn.execute("ROLLBACK")
                return {"status": "CONFLICT", "reason": "approval_payload_hash_mismatch"}

            prior_state = "READY"
            attempt_count = 0
            conn.execute(
                """
                INSERT INTO operation_journal (
                    operation_id, request_id, request_version, payload_hash,
                    recovery_class, state, attempt_count, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'READY', 0, ?)
                """,
                (operation_id, request_id, request_version, payload_hash, recovery_class, now_iso),
            )

        # Handle uncertain prior IN_PROGRESS / UNKNOWN state according to recovery class
        if prior_state in ("IN_PROGRESS", "UNKNOWN"):
            if recovery_class == "MANUAL_RECOVERY":
                rev_id = _open_review_item(
                    conn, request_id=request_id, operation_id=operation_id,
                    reason="MANUAL_RECOVERY_A12", now_iso=now_iso,
                )
                conn.execute("UPDATE operation_journal SET state = 'UNKNOWN', updated_at = ? WHERE operation_id = ?", (now_iso, operation_id))
                conn.execute("UPDATE requests SET status = 'UNDER_REVIEW', updated_at = ? WHERE request_id = ?", (now_iso, request_id))
                conn.execute("COMMIT")
                return {"status": "UNKNOWN", "message": "Under review", "review_id": rev_id, "auto_retried": False}

            if recovery_class == "LOOKUP_RECONCILE":
                conn.execute("COMMIT")
                found = lookup_fn(operation_id) if lookup_fn else None
                conn.execute("BEGIN IMMEDIATE")
                if found is not None and found.get("provider_ref"):
                    pref = str(found["provider_ref"])
                    conn.execute(
                        "UPDATE operation_journal SET state = 'SUCCEEDED', provider_ref = ?, updated_at = ? WHERE operation_id = ?",
                        (pref, now_iso, operation_id),
                    )
                    conn.execute(
                        "UPDATE requests SET status = 'ALLOCATED', provider_ref = ?, resume_pending = 0, updated_at = ? WHERE request_id = ?",
                        (pref, now_iso, request_id),
                    )
                    conn.execute("COMMIT")
                    return {"status": "SUCCEEDED", "operation_id": operation_id, "provider_ref": pref, "reconciled": True}
                # Absent/inconclusive lookup NEVER triggers blind retry write!
                rev_id = _open_review_item(
                    conn, request_id=request_id, operation_id=operation_id,
                    reason="LOOKUP_INCONCLUSIVE_A11", now_iso=now_iso,
                )
                conn.execute("UPDATE operation_journal SET state = 'UNKNOWN', updated_at = ? WHERE operation_id = ?", (now_iso, operation_id))
                conn.execute("UPDATE requests SET status = 'UNDER_REVIEW', updated_at = ? WHERE request_id = ?", (now_iso, request_id))
                conn.execute("COMMIT")
                return {"status": "UNKNOWN", "message": "Under review", "review_id": rev_id, "auto_retried": False}

        # Commit IN_PROGRESS intent + audit row BEFORE making external write
        next_attempt = attempt_count + 1
        conn.execute(
            "UPDATE operation_journal SET state = 'IN_PROGRESS', attempt_count = ?, updated_at = ? WHERE operation_id = ?",
            (next_attempt, now_iso, operation_id),
        )
        conn.execute(
            """
            INSERT INTO audit_events (request_id, actor_id, event_type, details_json, created_at)
            VALUES (?, 'gateway', 'PRE_DISPATCH', ?, ?)
            """,
            (request_id, json.dumps({"operation_id": operation_id, "attempt": next_attempt, "recovery_class": recovery_class}), now_iso),
        )
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()

    # External write call (single attempt; HTTP retries=0 owned here)
    try:
        resp = write_fn({
            "operation_id": operation_id,
            "request_id": request_id,
            "employee_id": employee_id,
            "product_id": product_id,
            "quantity": quantity,
            "payload_hash": payload_hash,
            "action": action,
        })
    except Exception as exc:
        conn2 = connect_app_db(app_db_path)
        try:
            conn2.execute("BEGIN IMMEDIATE")
            conn2.execute(
                "UPDATE operation_journal SET state = 'UNKNOWN', last_error = ?, updated_at = ? WHERE operation_id = ?",
                (str(exc), now_iso, operation_id),
            )
            rev_id = None
            if recovery_class in ("MANUAL_RECOVERY", "LOOKUP_RECONCILE"):
                rev_id = _open_review_item(
                    conn2, request_id=request_id, operation_id=operation_id,
                    reason=f"{recovery_class}_TIMEOUT", now_iso=now_iso,
                )
                conn2.execute("UPDATE requests SET status = 'UNDER_REVIEW', updated_at = ? WHERE request_id = ?", (now_iso, request_id))
            conn2.execute("COMMIT")
            return {"status": "UNKNOWN", "message": "Under review", "review_id": rev_id, "error": str(exc)}
        finally:
            conn2.close()

    st = str(resp.get("status", "UNKNOWN"))
    pref = resp.get("provider_ref")
    conn3 = connect_app_db(app_db_path)
    try:
        conn3.execute("BEGIN IMMEDIATE")
        if st == "SUCCEEDED" and pref:
            conn3.execute(
                "UPDATE operation_journal SET state = 'SUCCEEDED', provider_ref = ?, updated_at = ? WHERE operation_id = ?",
                (str(pref), now_iso, operation_id),
            )
            conn3.execute(
                "UPDATE requests SET status = 'ALLOCATED', provider_ref = ?, resume_pending = 0, updated_at = ? WHERE request_id = ?",
                (str(pref), now_iso, request_id),
            )
        elif st == "WAITING_CAPACITY":
            conn3.execute(
                "UPDATE operation_journal SET state = 'WAITING_CAPACITY', updated_at = ? WHERE operation_id = ?",
                (now_iso, operation_id),
            )
            conn3.execute(
                "UPDATE requests SET status = 'WAITING_CAPACITY', resume_pending = 0, updated_at = ? WHERE request_id = ?",
                (now_iso, request_id),
            )
        else:
            conn3.execute(
                "UPDATE operation_journal SET state = 'UNKNOWN', updated_at = ? WHERE operation_id = ?",
                (now_iso, operation_id),
            )
            conn3.execute(
                "UPDATE requests SET status = 'UNDER_REVIEW', updated_at = ? WHERE request_id = ?",
                (now_iso, request_id),
            )
        conn3.execute("COMMIT")
        return {"status": st, "operation_id": operation_id, "provider_ref": pref}
    finally:
        conn3.close()


def resolve_review_item(
    app_db_path: Path,
    *,
    review_id: str,
    reviewer_id: str,
    resolution: str,
    evidence: str,
    clock: Clock | None = None,
) -> dict[str, object]:
    """Only an authorised reviewer (role='reviewer') may close an OPEN review item via CAS."""
    if resolution not in ("CONFIRMED", "UNEXECUTED"):
        raise ValueError("resolution must be CONFIRMED or UNEXECUTED")
    if not evidence.strip():
        raise ValueError("external evidence is required to close a review item")
    now_iso = (clock or Clock()).now_iso()

    conn = connect_app_db(app_db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        user = conn.execute("SELECT role FROM users WHERE user_id = ?", (reviewer_id,)).fetchone()
        if user is None or user["role"] != "reviewer":
            conn.execute("ROLLBACK")
            raise PermissionError("Only an authorised reviewer may resolve review items.")

        cur = conn.execute(
            """
            UPDATE review_queue
            SET status = ?, evidence = ?, resolved_by = ?, resolved_at = ?
            WHERE review_id = ? AND status = 'OPEN'
            """,
            (resolution, evidence, reviewer_id, now_iso, review_id),
        )
        if cur.rowcount != 1:
            conn.execute("ROLLBACK")
            return {"status": "CONFLICT", "reason": "review_item_already_resolved_or_missing"}
        conn.execute("COMMIT")
        return {"status": resolution, "review_id": review_id, "resolved_by": reviewer_id}
    finally:
        conn.close()

