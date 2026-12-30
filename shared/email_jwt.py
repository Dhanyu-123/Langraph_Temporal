"""Approval email outbox, JWT binding, fake threaded transport & inbound reply parser."""
from __future__ import annotations

import json
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Callable

import jwt

from shared.config import Clock
from shared.db import connect_app_db
from shared.models import ReplyClassification, compute_payload_hash

SendTransportFn = Callable[[dict[str, str]], str]  # returns 'SENT' | 'SEND_FAILED' | 'DELIVERY_UNKNOWN'


def _default_send_ok(message: dict[str, str]) -> str:
    del message
    return "SENT"


def _strip_quoted_reply(body: str) -> str:
    lines = []
    for line in body.splitlines():
        if line.lstrip().startswith(">"):
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def classify_reply_text(body: str) -> ReplyClassification:
    """Offline semantic classifier for free-form/poem/multilingual replies (DATA only)."""
    text = _strip_quoted_reply(body)
    low = text.lower()
    if any(w in low for w in ("if ", "provided that", "only if", "conditional", "assuming", "budget allows")):
        return ReplyClassification(
            decision="CONDITIONAL",
            confidence=0.82,
            supporting_text=text[:120],
            brief_rationale="Reply attaches a condition.",
            conditions=["condition_present"],
        )
    has_yes = any(w in low for w in ("approve", "approved", "granted", "yes", "स्वीकृत", "aprobado", "let them edit", "blessing"))
    has_no = any(w in low for w in ("reject", "rejected", "denied", "deny", "no ", "do not", "cannot", "अस्वीकृत", "rechazado", "nope"))
    if has_yes and has_no:
        return ReplyClassification(
            decision="UNCLEAR",
            confidence=0.4,
            supporting_text=text[:120],
            brief_rationale="Reply contains conflicting signals.",
            ambiguity_flags=["conflicting_signals"],
        )
    if has_no:
        return ReplyClassification(
            decision="REJECT",
            confidence=0.9,
            supporting_text=text[:120],
            brief_rationale="Reply declines the request.",
        )
    if has_yes:
        return ReplyClassification(
            decision="APPROVE",
            confidence=0.9,
            supporting_text=text[:120],
            brief_rationale="Reply clearly approves the request.",
        )
    return ReplyClassification(
        decision="UNCLEAR",
        confidence=0.2,
        supporting_text=text[:120],
        brief_rationale="No clear decision found.",
        ambiguity_flags=["ambiguous_text"],
    )


def prepare_and_send_approval_email(
    db_path: Path,
    *,
    request_id: str,
    request_version: int,
    employee_id: str,
    manager_id: str,
    product_id: str,
    quantity: int,
    jwt_secret: str,
    clock: Clock,
    reminder_seconds: int = 3600,
    escalation_seconds: int = 14400,
    expiry_seconds: int = 86400,
    action: str = "ALLOCATE",
    send_fn: SendTransportFn | None = None,
) -> dict[str, object]:
    """Write approval_emails BEFORE sending; reuse same Message-ID/jti on DELIVERY_UNKNOWN."""
    now = clock.now()
    now_iso = now.isoformat()
    payload_hash = compute_payload_hash(
        request_id=request_id,
        request_version=request_version,
        employee_id=employee_id,
        product_id=product_id,
        quantity=quantity,
        action=action,
    )
    conn = connect_app_db(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT * FROM approval_emails WHERE request_id = ? AND request_version = ?",
            (request_id, request_version),
        ).fetchone()
        if existing is not None:
            if existing["email_status"] == "SENT":
                conn.execute("COMMIT")
                return dict(existing) | {"reused": True, "token": None}
            # DELIVERY_UNKNOWN / SEND_FAILED / PENDING: reuse exact same Message-ID & jti
            approval_id = str(existing["approval_id"])
            message_id = str(existing["message_id"])
            thread_id = str(existing["thread_id"])
            jti = str(existing["jti"])
            expires_at = str(existing["expires_at"])
        else:
            approval_id = f"APR-{uuid.uuid4().hex[:10].upper()}"
            message_id = f"<{approval_id}.{uuid.uuid4().hex[:8]}@local.test>"
            thread_id = f"THR-{approval_id}"
            jti = str(uuid.uuid4())
            remind_at = (now + timedelta(seconds=reminder_seconds)).isoformat()
            escalate_at = (now + timedelta(seconds=escalation_seconds)).isoformat()
            expires_at = (now + timedelta(seconds=expiry_seconds)).isoformat()
            conn.execute(
                """
                INSERT INTO approval_emails (
                    approval_id, request_id, request_version, employee_id, manager_id,
                    product_id, quantity, action, payload_hash, message_id, thread_id,
                    jti, expires_at, remind_at, escalate_at, email_status, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', 'AWAITING_APPROVAL', ?)
                """,
                (
                    approval_id, request_id, request_version, employee_id, manager_id,
                    product_id, quantity, action, payload_hash, message_id, thread_id,
                    jti, expires_at, remind_at, escalate_at, now_iso,
                ),
            )
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()

    token = jwt.encode(
        {
            "jti": jti,
            "approval_id": approval_id,
            "request_id": request_id,
            "request_version": request_version,
            "employee_id": employee_id,
            "manager_id": manager_id,
            "product_id": product_id,
            "quantity": quantity,
            "action": action,
            "payload_hash": payload_hash,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(seconds=expiry_seconds)).timestamp()),
        },
        jwt_secret,
        algorithm="HS256",
    )

    transport = send_fn or _default_send_ok
    outcome = transport({
        "approval_id": approval_id,
        "message_id": message_id,
        "thread_id": thread_id,
        "token": token,
    })
    if outcome not in ("SENT", "SEND_FAILED", "DELIVERY_UNKNOWN"):
        outcome = "DELIVERY_UNKNOWN"

    conn2 = connect_app_db(db_path)
    try:
        conn2.execute(
            "UPDATE approval_emails SET email_status = ? WHERE approval_id = ?",
            (outcome, approval_id),
        )
    finally:
        conn2.close()

    return {
        "approval_id": approval_id,
        "request_id": request_id,
        "request_version": request_version,
        "message_id": message_id,
        "thread_id": thread_id,
        "jti": jti,
        "payload_hash": payload_hash,
        "expires_at": expires_at,
        "email_status": outcome,
        "token": token,
        "reused": existing is not None,
    }


def record_inbound_reply(
    db_path: Path,
    *,
    message_id: str,
    sender_email: str,
    body: str,
    clock: Clock,
    thread_id: str | None = None,
    in_reply_to: str | None = None,
    token_jti: str | None = None,
) -> dict[str, object]:
    """Persist inbound reply row with UNIQUE(message_id); return existing on duplicate."""
    now_iso = clock.now_iso()
    inbound_id = f"INB-{uuid.uuid4().hex[:10].upper()}"
    conn = connect_app_db(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT * FROM inbound_emails WHERE message_id = ?",
            (message_id,),
        ).fetchone()
        if existing is not None:
            conn.execute("COMMIT")
            return dict(existing) | {"duplicate": True}
        conn.execute(
            """
            INSERT INTO inbound_emails (
                inbound_id, message_id, thread_id, in_reply_to, sender_email,
                body, token_jti, status, received_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'RECEIVED', ?, ?)
            """,
            (inbound_id, message_id, thread_id, in_reply_to, sender_email, body, token_jti, now_iso, now_iso),
        )
        conn.execute("COMMIT")
        return {"inbound_id": inbound_id, "message_id": message_id, "status": "RECEIVED", "duplicate": False}
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def process_inbound_email(
    db_path: Path,
    *,
    inbound_id: str,
    jwt_secret: str,
    clock: Clock,
    token: str | None = None,
) -> dict[str, object]:
    """Recover RECEIVED or CLASSIFIED inbound email and apply atomically with resume_pending=1."""
    now = clock.now()
    now_iso = now.isoformat()
    conn = connect_app_db(db_path)
    try:
        row = conn.execute("SELECT * FROM inbound_emails WHERE inbound_id = ?", (inbound_id,)).fetchone()
        if row is None:
            return {"status": "NOT_FOUND"}
        if row["status"] in ("APPLIED", "UNMATCHED", "IGNORED"):
            return {"status": row["status"], "decision": row["decision"], "already_processed": True}

        # Step 1: classify if still RECEIVED (skip reclassification if already CLASSIFIED!)
        if row["status"] == "RECEIVED":
            cls = classify_reply_text(str(row["body"]))
            conn.execute(
                """
                UPDATE inbound_emails
                SET status = 'CLASSIFIED', decision = ?, confidence = ?, classifier_json = ?, updated_at = ?
                WHERE inbound_id = ? AND status = 'RECEIVED'
                """,
                (cls.decision, cls.confidence, cls.model_dump_json(), now_iso, inbound_id),
            )
            decision = cls.decision
        else:
            decision = str(row["decision"])

        # Step 2: correlate strictly via thread_id + In-Reply-To (never guess oldest/newest)
        thread_id = row["thread_id"]
        in_reply_to = row["in_reply_to"]
        if not thread_id or not in_reply_to:
            conn.execute(
                "UPDATE inbound_emails SET status = 'UNMATCHED', updated_at = ? WHERE inbound_id = ?",
                (now_iso, inbound_id),
            )
            return {"status": "UNMATCHED", "reason": "missing_thread_or_in_reply_to"}

        conn.execute("BEGIN IMMEDIATE")
        apr = conn.execute(
            "SELECT * FROM approval_emails WHERE thread_id = ? AND message_id = ?",
            (thread_id, in_reply_to),
        ).fetchone()
        if apr is None:
            conn.execute(
                "UPDATE inbound_emails SET status = 'UNMATCHED', updated_at = ? WHERE inbound_id = ?",
                (now_iso, inbound_id),
            )
            conn.execute("COMMIT")
            return {"status": "UNMATCHED", "reason": "thread_message_mismatch"}

        # Verify assigned manager sender
        mgr = conn.execute("SELECT email FROM users WHERE user_id = ?", (apr["manager_id"],)).fetchone()
        if mgr is None or str(mgr["email"]).lower() != str(row["sender_email"]).lower():
            conn.execute(
                "UPDATE inbound_emails SET status = 'IGNORED', updated_at = ? WHERE inbound_id = ?",
                (now_iso, inbound_id),
            )
            conn.execute("COMMIT")
            return {"status": "IGNORED", "reason": "wrong_sender"}

        # Verify JWT if provided (sig, exp, jti, request/version/payload_hash binding)
        if token is not None:
            try:
                claims = jwt.decode(
                    token,
                    jwt_secret,
                    algorithms=["HS256"],
                    options={"verify_exp": False, "verify_iat": False},
                )
            except jwt.PyJWTError:
                conn.execute(
                    "UPDATE inbound_emails SET status = 'IGNORED', updated_at = ? WHERE inbound_id = ?",
                    (now_iso, inbound_id),
                )
                conn.execute("COMMIT")
                return {"status": "IGNORED", "reason": "invalid_jwt"}

            exp_ts = float(claims.get("exp", 0))
            if now.timestamp() >= exp_ts:
                conn.execute(
                    "UPDATE inbound_emails SET status = 'IGNORED', updated_at = ? WHERE inbound_id = ?",
                    (now_iso, inbound_id),
                )
                conn.execute("COMMIT")
                return {"status": "IGNORED", "reason": "expired_jwt"}

            expected_hash = compute_payload_hash(
                request_id=str(apr["request_id"]),
                request_version=int(apr["request_version"]),
                employee_id=str(apr["employee_id"]),
                product_id=str(apr["product_id"]),
                quantity=int(apr["quantity"]),
                action=str(apr["action"]),
            )
            if (
                claims.get("jti") != apr["jti"]
                or claims.get("request_id") != apr["request_id"]
                or claims.get("request_version") != apr["request_version"]
                or claims.get("payload_hash") != expected_hash
            ):
                conn.execute(
                    "UPDATE inbound_emails SET status = 'IGNORED', updated_at = ? WHERE inbound_id = ?",
                    (now_iso, inbound_id),
                )
                conn.execute("COMMIT")
                return {"status": "IGNORED", "reason": "jwt_binding_mismatch"}

        # Check approval still awaiting decision & not expired & jti unused
        if apr["status"] != "AWAITING_APPROVAL" or apr["used_at"] is not None:
            conn.execute(
                "UPDATE inbound_emails SET status = 'IGNORED', updated_at = ? WHERE inbound_id = ?",
                (now_iso, inbound_id),
            )
            conn.execute("COMMIT")
            return {"status": "IGNORED", "reason": "approval_already_decided_or_expired"}

        # UNCLEAR / CONDITIONAL fail closed (0 writes, hold request)
        if decision in ("UNCLEAR", "CONDITIONAL"):
            conn.execute(
                "UPDATE inbound_emails SET status = 'APPLIED', updated_at = ? WHERE inbound_id = ?",
                (now_iso, inbound_id),
            )
            conn.execute("COMMIT")
            return {"status": "APPLIED", "decision": decision, "approval_id": apr["approval_id"], "authorized": False}

        # Atomic decision commit + jti consume + resume_pending=1 in ONE transaction
        new_apr_status = "APPROVED" if decision == "APPROVE" else "REJECTED"
        new_req_status = "APPROVED" if decision == "APPROVE" else "STOPPED"
        cur = conn.execute(
            """
            UPDATE approval_emails
            SET status = ?, used_at = ?
            WHERE approval_id = ? AND status = 'AWAITING_APPROVAL' AND used_at IS NULL
            """,
            (new_apr_status, now_iso, apr["approval_id"]),
        )
        if cur.rowcount != 1:
            conn.execute(
                "UPDATE inbound_emails SET status = 'IGNORED', updated_at = ? WHERE inbound_id = ?",
                (now_iso, inbound_id),
            )
            conn.execute("COMMIT")
            return {"status": "IGNORED", "reason": "concurrent_transition"}

        conn.execute(
            """
            UPDATE requests
            SET status = ?, resume_pending = 1, updated_at = ?
            WHERE request_id = ? AND request_version = ?
            """,
            (new_req_status, now_iso, apr["request_id"], apr["request_version"]),
        )
        conn.execute(
            "UPDATE inbound_emails SET status = 'APPLIED', updated_at = ? WHERE inbound_id = ?",
            (now_iso, inbound_id),
        )
        conn.execute(
            """
            INSERT INTO audit_events (request_id, actor_id, event_type, details_json, created_at)
            VALUES (?, ?, 'APPROVAL_DECISION', ?, ?)
            """,
            (
                apr["request_id"],
                apr["manager_id"],
                json.dumps({"approval_id": apr["approval_id"], "decision": decision}),
                now_iso,
            ),
        )
        conn.execute("COMMIT")
        return {
            "status": "APPLIED",
            "decision": decision,
            "approval_id": apr["approval_id"],
            "authorized": decision == "APPROVE",
            "resume_pending": True,
        }
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
