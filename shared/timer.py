"""Persistent SQLite timer & inbound-email recovery poller (never retries provider writes)."""
from __future__ import annotations

import uuid
from pathlib import Path

from shared.config import Clock
from shared.db import connect_app_db
from shared.email_jwt import process_inbound_email


def scan_due_timers(db_path: Path, *, clock: Clock) -> dict[str, int]:
    """Fire 1h reminder, 4h escalation (NO approval!), and conditional final expiry."""
    now_iso = clock.now_iso()
    counts = {"reminders": 0, "escalations": 0, "expired": 0}
    conn = connect_app_db(db_path)
    try:
        rows = conn.execute(
            """
            SELECT a.*, p.name AS product_name
            FROM approval_emails a
            JOIN products p ON p.product_id = a.product_id
            WHERE a.status = 'AWAITING_APPROVAL'
            """
        ).fetchall()

        for row in rows:
            aid = str(row["approval_id"])
            rid = str(row["request_id"])

            if row["remind_at"] and now_iso >= str(row["remind_at"]):
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO notifications
                    (notification_id, approval_id, request_id, event_type, recipient, message, created_at)
                    VALUES (?, ?, ?, 'REMINDER_1H', ?, ?, ?)
                    """,
                    (
                        f"NTF-{uuid.uuid4().hex[:10].upper()}",
                        aid,
                        rid,
                        str(row["manager_id"]),
                        f"Reminder: approval needed for {row['product_name']} ({rid}).",
                        now_iso,
                    ),
                )
                counts["reminders"] += cur.rowcount

            if row["escalate_at"] and now_iso >= str(row["escalate_at"]):
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO notifications
                    (notification_id, approval_id, request_id, event_type, recipient, message, created_at)
                    VALUES (?, ?, ?, 'ESCALATION_4H', 'it_review_queue', ?, ?)
                    """,
                    (
                        f"NTF-{uuid.uuid4().hex[:10].upper()}",
                        aid,
                        rid,
                        f"IT escalation: manager has not replied to {rid} (grants NO approval).",
                        now_iso,
                    ),
                )
                counts["escalations"] += cur.rowcount

            if row["expires_at"] and now_iso >= str(row["expires_at"]):
                conn.execute("BEGIN IMMEDIATE")
                upd = conn.execute(
                    """
                    UPDATE approval_emails
                    SET status = 'EXPIRED_NO_RESPONSE'
                    WHERE approval_id = ? AND status = 'AWAITING_APPROVAL'
                    """,
                    (aid,),
                )
                if upd.rowcount == 1:
                    conn.execute(
                        "UPDATE requests SET status = 'EXPIRED_NO_RESPONSE', updated_at = ? WHERE request_id = ?",
                        (now_iso, rid),
                    )
                    msg = (
                        f"Your request for {row['product_name']} has expired because your manager did not respond "
                        "before the approval deadline. No licence has been allocated. Please submit a new request if you still need it."
                    )
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO notifications
                        (notification_id, approval_id, request_id, event_type, recipient, message, created_at)
                        VALUES (?, ?, ?, 'EXPIRED_NO_RESPONSE', ?, ?, ?)
                        """,
                        (f"NTF-{uuid.uuid4().hex[:10].upper()}", aid, rid, str(row["employee_id"]), msg, now_iso),
                    )
                    counts["expired"] += 1
                conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    return counts


def recover_pending_inbound(
    db_path: Path,
    *,
    jwt_secret: str,
    clock: Clock,
) -> list[dict[str, object]]:
    """Recover both unprocessed RECEIVED and unapplied CLASSIFIED inbound emails."""
    conn = connect_app_db(db_path)
    try:
        rows = conn.execute(
            "SELECT inbound_id FROM inbound_emails WHERE status IN ('RECEIVED', 'CLASSIFIED') ORDER BY received_at"
        ).fetchall()
    finally:
        conn.close()

    return [
        process_inbound_email(db_path, inbound_id=str(r["inbound_id"]), jwt_secret=jwt_secret, clock=clock)
        for r in rows
    ]

