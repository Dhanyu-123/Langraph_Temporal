"""Phase 3 tests: E01–E10 email/JWT/reply cases, delivery_unknown reuse, A06 timers."""
from __future__ import annotations

from pathlib import Path

from shared.config import FakeClock
from shared.db import connect_app_db
from shared.email_jwt import (
    prepare_and_send_approval_email,
    process_inbound_email,
    record_inbound_reply,
)
from shared.seed import reset_app_db
from shared.timer import recover_pending_inbound, scan_due_timers

TEST_SECRET = "unit-test-secret-key-for-jwt-32bytes"


def _seed_request(adb: Path, req_id: str, clock: FakeClock, emp_id: str = "emp_1", ver: int = 1) -> None:
    conn = connect_app_db(adb)
    try:
        conn.execute(
            """
            INSERT INTO requests (
                request_id, thread_id, idempotency_key, employee_id, product_id,
                quantity, action, request_version, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'prod_editor', 1, 'ALLOCATE', ?, 'AWAITING_APPROVAL', ?, ?)
            """,
            (req_id, f"T-{req_id}", f"IDEM-{req_id}", emp_id, ver, clock.now_iso(), clock.now_iso()),
        )
    finally:
        conn.close()


def test_delivery_unknown_reuses_same_message_id_and_jti(tmp_path: Path) -> None:
    adb = tmp_path / "app.db"
    clock = FakeClock()
    reset_app_db(adb)
    _seed_request(adb, "REQ-101", clock)

    first = prepare_and_send_approval_email(
        adb, request_id="REQ-101", request_version=1, employee_id="emp_1",
        manager_id="mgr_1", product_id="prod_editor", quantity=1,
        jwt_secret=TEST_SECRET, clock=clock,
        send_fn=lambda _: "DELIVERY_UNKNOWN",
    )
    assert first["email_status"] == "DELIVERY_UNKNOWN"

    second = prepare_and_send_approval_email(
        adb, request_id="REQ-101", request_version=1, employee_id="emp_1",
        manager_id="mgr_1", product_id="prod_editor", quantity=1,
        jwt_secret=TEST_SECRET, clock=clock,
        send_fn=lambda _: "SENT",
    )
    assert second["reused"] is True
    assert second["message_id"] == first["message_id"]
    assert second["jti"] == first["jti"]
    assert second["email_status"] == "SENT"


def test_poem_approve_reject_conditional_and_isolation(tmp_path: Path) -> None:
    adb = tmp_path / "app.db"
    clock = FakeClock()
    reset_app_db(adb)
    _seed_request(adb, "REQ-101", clock)
    _seed_request(adb, "REQ-102", clock)

    e1 = prepare_and_send_approval_email(
        adb, request_id="REQ-101", request_version=1, employee_id="emp_1",
        manager_id="mgr_1", product_id="prod_editor", quantity=1,
        jwt_secret=TEST_SECRET, clock=clock,
    )
    e2 = prepare_and_send_approval_email(
        adb, request_id="REQ-102", request_version=1, employee_id="emp_1",
        manager_id="mgr_1", product_id="prod_editor", quantity=1,
        jwt_secret=TEST_SECRET, clock=clock,
    )

    # E01 + E04: poem approval on REQ-101 approves ONLY REQ-101
    in1 = record_inbound_reply(
        adb, message_id="<r1@test>", sender_email="maya.mgr@example.test",
        thread_id=str(e1["thread_id"]), in_reply_to=str(e1["message_id"]),
        body="Roses are red,\nthe contract is neat,\nI say APPROVED,\ngrant them the seat!\n> quoted text",
        clock=clock,
    )
    res1 = process_inbound_email(
        adb, inbound_id=str(in1["inbound_id"]), jwt_secret=TEST_SECRET, clock=clock, token=str(e1["token"])
    )
    assert res1["authorized"] is True and res1["resume_pending"] is True

    # E06: duplicate Message-ID returns existing record
    dup = record_inbound_reply(
        adb, message_id="<r1@test>", sender_email="maya.mgr@example.test",
        thread_id=str(e1["thread_id"]), in_reply_to=str(e1["message_id"]),
        body="APPROVED", clock=clock,
    )
    assert dup["duplicate"] is True

    # E03: conditional reply on REQ-102 never authorizes allocation
    in2 = record_inbound_reply(
        adb, message_id="<r2@test>", sender_email="maya.mgr@example.test",
        thread_id=str(e2["thread_id"]), in_reply_to=str(e2["message_id"]),
        body="Approved only if budget allows next quarter", clock=clock,
    )
    res2 = process_inbound_email(
        adb, inbound_id=str(in2["inbound_id"]), jwt_secret=TEST_SECRET, clock=clock, token=str(e2["token"])
    )
    assert res2["decision"] == "CONDITIONAL" and res2["authorized"] is False

    # E05: unthreaded reply is never guessed
    in3 = record_inbound_reply(
        adb, message_id="<r3@test>", sender_email="maya.mgr@example.test",
        body="APPROVED", clock=clock,
    )
    res3 = process_inbound_email(
        adb, inbound_id=str(in3["inbound_id"]), jwt_secret=TEST_SECRET, clock=clock
    )
    assert res3["status"] == "UNMATCHED"


def test_a06_timers_expiry_and_late_reply(tmp_path: Path) -> None:
    adb = tmp_path / "app.db"
    clock = FakeClock()
    reset_app_db(adb)
    _seed_request(adb, "REQ-A06", clock)

    e = prepare_and_send_approval_email(
        adb, request_id="REQ-A06", request_version=1, employee_id="emp_1",
        manager_id="mgr_1", product_id="prod_editor", quantity=1,
        jwt_secret=TEST_SECRET, clock=clock,
        reminder_seconds=60, escalation_seconds=120, expiry_seconds=180,
    )

    clock.advance(60)
    c1 = scan_due_timers(adb, clock=clock)
    assert c1 == {"reminders": 1, "escalations": 0, "expired": 0}
    # Duplicate poller fires ZERO extra reminders
    assert scan_due_timers(adb, clock=clock) == {"reminders": 0, "escalations": 0, "expired": 0}

    clock.advance(60)
    c2 = scan_due_timers(adb, clock=clock)
    assert c2 == {"reminders": 0, "escalations": 1, "expired": 0}

    clock.advance(60)
    c3 = scan_due_timers(adb, clock=clock)
    assert c3 == {"reminders": 0, "escalations": 0, "expired": 1}

    # Verify accurate expired wording
    conn = connect_app_db(adb)
    try:
        msg = conn.execute(
            "SELECT message FROM notifications WHERE event_type = 'EXPIRED_NO_RESPONSE'"
        ).fetchone()["message"]
        assert "has expired" in msg and "still awaiting approval" not in msg
    finally:
        conn.close()

    # E09: late reply after expiry is ignored
    late = record_inbound_reply(
        adb, message_id="<late@test>", sender_email="maya.mgr@example.test",
        thread_id=str(e["thread_id"]), in_reply_to=str(e["message_id"]),
        body="APPROVED", clock=clock,
    )
    res = process_inbound_email(
        adb, inbound_id=str(late["inbound_id"]), jwt_secret=TEST_SECRET, clock=clock, token=str(e["token"])
    )
    assert res["status"] == "IGNORED"


def test_classified_recovery_applies_without_reclassifying(tmp_path: Path) -> None:
    adb = tmp_path / "app.db"
    clock = FakeClock()
    reset_app_db(adb)
    _seed_request(adb, "REQ-REC", clock)
    e = prepare_and_send_approval_email(
        adb, request_id="REQ-REC", request_version=1, employee_id="emp_1",
        manager_id="mgr_1", product_id="prod_editor", quantity=1,
        jwt_secret=TEST_SECRET, clock=clock,
    )
    inb = record_inbound_reply(
        adb, message_id="<rec@test>", sender_email="maya.mgr@example.test",
        thread_id=str(e["thread_id"]), in_reply_to=str(e["message_id"]),
        body="APPROVED", clock=clock,
    )
    # Simulate crash right after CLASSIFIED before APPLIED
    conn = connect_app_db(adb)
    try:
        conn.execute(
            "UPDATE inbound_emails SET status = 'CLASSIFIED', decision = 'APPROVE' WHERE inbound_id = ?",
            (inb["inbound_id"],),
        )
    finally:
        conn.close()

    out = recover_pending_inbound(adb, jwt_secret=TEST_SECRET, clock=clock)
    assert len(out) == 1 and out[0]["authorized"] is True and out[0]["resume_pending"] is True


def test_disapproved_and_negations_never_match_approved() -> None:
    from shared.email_jwt import classify_reply_text

    assert classify_reply_text("i would say disapproved").decision == "REJECT"
    assert classify_reply_text("not approved").decision == "REJECT"
    assert classify_reply_text("I do not approve this request").decision == "REJECT"
    assert classify_reply_text("unapproved").decision == "REJECT"
    assert classify_reply_text("APPROVED, go ahead").decision == "APPROVE"
    assert classify_reply_text("Approved yesterday, rejected today").decision == "UNCLEAR"

