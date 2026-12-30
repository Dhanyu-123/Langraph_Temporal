"""Unified 7-action application service interface shared by FastAPI and CLI."""
from __future__ import annotations

import uuid
from pathlib import Path

from provider.db import allocate_seat_atomic
from shared.config import Clock
from shared.db import connect_app_db
from shared.email_jwt import (
    prepare_and_send_approval_email,
    process_inbound_email,
    record_inbound_reply,
)
from shared.gateway import dispatch_allocation, resolve_review_item
from shared.llm import extract_request
from shared.policy import evaluate_policy
from shared.retrieval import retrieve_policy_passages


class RequestService:
    """Thin stateless service orchestrating shared/ modules across API & CLI."""

    def __init__(
        self,
        *,
        app_db_path: Path,
        provider_db_path: Path,
        jwt_secret: str,
        clock: Clock | None = None,
        provider_mode: str = "keyed",
    ) -> None:
        self.app_db_path = app_db_path
        self.provider_db_path = provider_db_path
        self.jwt_secret = jwt_secret
        self.clock = clock or Clock()
        self.provider_mode = provider_mode

    def submit(
        self,
        *,
        employee_id: str,
        message: str,
        idempotency_key: str,
    ) -> dict[str, object]:
        now_iso = self.clock.now_iso()
        conn = connect_app_db(self.app_db_path)
        try:
            existing = conn.execute(
                "SELECT request_id, status, product_id, provider_ref FROM requests WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                return dict(existing) | {"deduplicated": True}

            req_id = f"REQ-{uuid.uuid4().hex[:8].upper()}"
            thread_id = f"THR-{req_id}"
            extraction, repairs = extract_request(message)
            policy_hits = retrieve_policy_passages(self.app_db_path, message, top_k=1)
            policy = evaluate_policy(extraction)

            if policy.policy_code in ("P1", "P3"):
                status = "CLOSED_ADVISED"
            elif policy.policy_code == "P2":
                status = "WAITING_CONFIRMATION"
            else:
                status = "WAITING_CLARIFICATION"

            conn.execute(
                """
                INSERT INTO requests (
                    request_id, thread_id, idempotency_key, employee_id, product_id,
                    quantity, action, request_version, status, language, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 1, 'ALLOCATE', 1, ?, ?, ?, ?)
                """,
                (
                    req_id, thread_id, idempotency_key, employee_id,
                    policy.recommended_product_id, status, extraction.language,
                    now_iso, now_iso,
                ),
            )
            return {
                "request_id": req_id,
                "thread_id": thread_id,
                "status": status,
                "policy_code": policy.policy_code,
                "product_id": policy.recommended_product_id,
                "language": extraction.language,
                "repair_attempts": repairs,
                "cited_policy": policy_hits[0]["policy_id"] if policy_hits else None,
                "message": policy.message,
                "deduplicated": False,
            }
        finally:
            conn.close()

    def confirm_and_send_approval(self, *, request_id: str) -> dict[str, object]:
        now_iso = self.clock.now_iso()
        conn = connect_app_db(self.app_db_path)
        try:
            row = conn.execute("SELECT * FROM requests WHERE request_id = ?", (request_id,)).fetchone()
            if row is None:
                return {"status": "NOT_FOUND"}
            if row["status"] == "AWAITING_APPROVAL":
                return {"status": "AWAITING_APPROVAL", "request_id": request_id, "deduplicated": True}
            if row["status"] != "WAITING_CONFIRMATION":
                return {"status": "INVALID_STATE", "current": row["status"]}
            emp = conn.execute("SELECT manager_id FROM users WHERE user_id = ?", (row["employee_id"],)).fetchone()
            if emp is None or not emp["manager_id"]:
                return {"status": "BLOCKED", "reason": "no_assigned_manager"}
            conn.execute(
                "UPDATE requests SET status = 'AWAITING_APPROVAL', updated_at = ? WHERE request_id = ?",
                (now_iso, request_id),
            )
            emp_id = str(row["employee_id"])
            mgr_id = str(emp["manager_id"])
            prod_id = str(row["product_id"])
            qty = int(row["quantity"])
            ver = int(row["request_version"])
        finally:
            conn.close()

        return prepare_and_send_approval_email(
            self.app_db_path,
            request_id=request_id,
            request_version=ver,
            employee_id=emp_id,
            manager_id=mgr_id,
            product_id=prod_id,
            quantity=qty,
            jwt_secret=self.jwt_secret,
            clock=self.clock,
        )

    def handle_manager_reply_and_fulfil(
        self,
        *,
        message_id: str,
        sender_email: str,
        thread_id: str,
        in_reply_to: str,
        body: str,
        token: str | None = None,
    ) -> dict[str, object]:
        inb = record_inbound_reply(
            self.app_db_path,
            message_id=message_id,
            sender_email=sender_email,
            thread_id=thread_id,
            in_reply_to=in_reply_to,
            body=body,
            clock=self.clock,
        )
        res = process_inbound_email(
            self.app_db_path,
            inbound_id=str(inb["inbound_id"]),
            jwt_secret=self.jwt_secret,
            clock=self.clock,
            token=token,
        )
        if not res.get("authorized"):
            return res

        conn = connect_app_db(self.app_db_path)
        try:
            apr = conn.execute(
                "SELECT * FROM approval_emails WHERE approval_id = ?",
                (res["approval_id"],),
            ).fetchone()
            assert apr is not None
            rid = str(apr["request_id"])
            ver = int(apr["request_version"])
            emp = str(apr["employee_id"])
            pid = str(apr["product_id"])
            qty = int(apr["quantity"])
        finally:
            conn.close()

        rec_class = {
            "keyed": "IDEMPOTENT_KEYED",
            "lookup": "LOOKUP_RECONCILE",
            "manual": "MANUAL_RECOVERY",
        }.get(self.provider_mode, "IDEMPOTENT_KEYED")

        op_id = f"OP-{rid}-V{ver}"
        return dispatch_allocation(
            self.app_db_path,
            operation_id=op_id,
            request_id=rid,
            request_version=ver,
            employee_id=emp,
            product_id=pid,
            quantity=qty,
            recovery_class=rec_class,
            write_fn=lambda p: allocate_seat_atomic(
                self.provider_db_path,
                operation_id=str(p["operation_id"]),
                request_id=str(p["request_id"]),
                employee_id=str(p["employee_id"]),
                product_id=str(p["product_id"]),
                quantity=int(p["quantity"]),  # type: ignore[arg-type]
                payload_hash=str(p["payload_hash"]),
                mode=self.provider_mode,
                clock=self.clock,
            ),
            clock=self.clock,
        )

    def get_status(self, request_id: str) -> dict[str, object]:
        conn = connect_app_db(self.app_db_path)
        try:
            row = conn.execute("SELECT * FROM requests WHERE request_id = ?", (request_id,)).fetchone()
            return dict(row) if row else {"status": "NOT_FOUND"}
        finally:
            conn.close()

    def cancel(self, request_id: str) -> dict[str, object]:
        now_iso = self.clock.now_iso()
        conn = connect_app_db(self.app_db_path)
        try:
            cur = conn.execute(
                """
                UPDATE requests SET status = 'CANCELLED', updated_at = ?
                WHERE request_id = ? AND status IN ('WAITING_CLARIFICATION', 'WAITING_CONFIRMATION', 'AWAITING_APPROVAL')
                """,
                (now_iso, request_id),
            )
            if cur.rowcount != 1:
                return {"status": "NOT_CANCELLABLE", "request_id": request_id}
            return {"status": "CANCELLED", "request_id": request_id}
        finally:
            conn.close()

    def resolve_review(self, *, review_id: str, reviewer_id: str, resolution: str, evidence: str) -> dict[str, object]:
        return resolve_review_item(
            self.app_db_path,
            review_id=review_id,
            reviewer_id=reviewer_id,
            resolution=resolution,
            evidence=evidence,
            clock=self.clock,
        )

