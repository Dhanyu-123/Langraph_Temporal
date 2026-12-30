"""Phase 4 tests: dry_run, A10 (keyed), A11 (lookup), A12 (manual), A13 (receipt replay), CAS review."""
from __future__ import annotations

from pathlib import Path

import pytest

from provider.db import allocate_seat_atomic, get_inventory, lookup_allocation, reset_provider_db
from shared.config import FakeClock
from shared.db import connect_app_db
from shared.email_jwt import prepare_and_send_approval_email, process_inbound_email, record_inbound_reply
from shared.gateway import dispatch_allocation, resolve_review_item
from shared.seed import reset_app_db

SECRET = "phase4-unit-test-secret-32-bytes"


def _prepare_approved(tmp_path: Path, req_id: str) -> tuple[Path, Path, FakeClock]:
    adb = tmp_path / "app.db"
    pdb = tmp_path / "provider.db"
    clock = FakeClock()
    reset_app_db(adb)
    reset_provider_db(pdb, editor_seats=1)
    conn = connect_app_db(adb)
    try:
        conn.execute(
            """
            INSERT INTO requests (
                request_id, thread_id, idempotency_key, employee_id, product_id,
                quantity, action, request_version, status, created_at, updated_at
            ) VALUES (?, ?, ?, 'emp_1', 'prod_editor', 1, 'ALLOCATE', 1, 'AWAITING_APPROVAL', ?, ?)
            """,
            (req_id, f"T-{req_id}", f"ID-{req_id}", clock.now_iso(), clock.now_iso()),
        )
    finally:
        conn.close()

    em = prepare_and_send_approval_email(
        adb, request_id=req_id, request_version=1, employee_id="emp_1",
        manager_id="mgr_1", product_id="prod_editor", quantity=1, jwt_secret=SECRET, clock=clock,
    )
    inb = record_inbound_reply(
        adb, message_id=f"<ok-{req_id}@t>", sender_email="maya.mgr@example.test",
        thread_id=str(em["thread_id"]), in_reply_to=str(em["message_id"]),
        body="APPROVED", clock=clock,
    )
    process_inbound_email(adb, inbound_id=str(inb["inbound_id"]), jwt_secret=SECRET, clock=clock, token=str(em["token"]))
    return adb, pdb, clock


def test_a10_keyed_replay_and_a13_stored_receipt(tmp_path: Path) -> None:
    adb, pdb, clock = _prepare_approved(tmp_path, "REQ-A10")

    def drop_after_commit(payload: dict[str, object]) -> dict[str, object]:
        allocate_seat_atomic(
            pdb,
            operation_id=str(payload["operation_id"]),
            request_id=str(payload["request_id"]),
            employee_id=str(payload["employee_id"]),
            product_id=str(payload["product_id"]),
            quantity=int(payload["quantity"]),  # type: ignore[arg-type]
            payload_hash=str(payload["payload_hash"]),
            mode="keyed",
            clock=clock,
        )
        raise TimeoutError("simulated lost reply after provider commit")

    r1 = dispatch_allocation(
        adb, operation_id="OP-A10", request_id="REQ-A10", request_version=1,
        employee_id="emp_1", product_id="prod_editor", quantity=1,
        recovery_class="IDEMPOTENT_KEYED", write_fn=drop_after_commit, clock=clock,
    )
    assert r1["status"] == "UNKNOWN" and get_inventory(pdb, "prod_editor") == 0

    # Keyed replay returns stored receipt without taking a second seat
    r2 = dispatch_allocation(
        adb, operation_id="OP-A10", request_id="REQ-A10", request_version=1,
        employee_id="emp_1", product_id="prod_editor", quantity=1,
        recovery_class="IDEMPOTENT_KEYED",
        write_fn=lambda p: allocate_seat_atomic(
            pdb, operation_id=str(p["operation_id"]), request_id=str(p["request_id"]),
            employee_id=str(p["employee_id"]), product_id=str(p["product_id"]),
            quantity=int(p["quantity"]), payload_hash=str(p["payload_hash"]), mode="keyed", clock=clock,  # type: ignore[arg-type]
        ),
        clock=clock,
    )
    assert r2["status"] == "SUCCEEDED" and get_inventory(pdb, "prod_editor") == 0

    # A13: subsequent call returns stored receipt with zero provider calls
    called = {"n": 0}
    r3 = dispatch_allocation(
        adb, operation_id="OP-A10", request_id="REQ-A10", request_version=1,
        employee_id="emp_1", product_id="prod_editor", quantity=1,
        recovery_class="IDEMPOTENT_KEYED",
        write_fn=lambda _: (called.__setitem__("n", called["n"] + 1) or {}),
        clock=clock,
    )
    assert r3["replayed_receipt"] is True and called["n"] == 0


def test_a11_lookup_reconcile_never_blind_retries(tmp_path: Path) -> None:
    adb, pdb, clock = _prepare_approved(tmp_path, "REQ-A11")
    writes = {"n": 0}

    def fail_once(payload: dict[str, object]) -> dict[str, object]:
        writes["n"] += 1
        allocate_seat_atomic(
            pdb,
            operation_id=str(payload["operation_id"]),
            request_id=str(payload["request_id"]),
            employee_id=str(payload["employee_id"]),
            product_id=str(payload["product_id"]),
            quantity=int(payload["quantity"]),  # type: ignore[arg-type]
            payload_hash=str(payload["payload_hash"]),
            mode="lookup",
            clock=clock,
        )
        raise TimeoutError("lost reply")

    r1 = dispatch_allocation(
        adb, operation_id="OP-A11", request_id="REQ-A11", request_version=1,
        employee_id="emp_1", product_id="prod_editor", quantity=1,
        recovery_class="LOOKUP_RECONCILE", write_fn=fail_once, clock=clock,
    )
    assert r1["status"] == "UNKNOWN"

    # Lookup finds committed write -> reconciles without calling write_fn again
    r2 = dispatch_allocation(
        adb, operation_id="OP-A11", request_id="REQ-A11", request_version=1,
        employee_id="emp_1", product_id="prod_editor", quantity=1,
        recovery_class="LOOKUP_RECONCILE", write_fn=fail_once,
        lookup_fn=lambda oid: lookup_allocation(pdb, oid), clock=clock,
    )
    assert r2["status"] == "SUCCEEDED" and r2["reconciled"] is True and writes["n"] == 1


def test_a12_manual_recovery_and_reviewer_cas(tmp_path: Path) -> None:
    adb, _pdb, clock = _prepare_approved(tmp_path, "REQ-A12")
    writes = {"n": 0}

    def boom(_: dict[str, object]) -> dict[str, object]:
        writes["n"] += 1
        raise TimeoutError("manual mode timeout")

    r1 = dispatch_allocation(
        adb, operation_id="OP-A12", request_id="REQ-A12", request_version=1,
        employee_id="emp_1", product_id="prod_editor", quantity=1,
        recovery_class="MANUAL_RECOVERY", write_fn=boom, clock=clock,
    )
    assert r1["status"] == "UNKNOWN" and r1["review_id"] is not None

    # Recovery performs ZERO automatic retry writes
    r2 = dispatch_allocation(
        adb, operation_id="OP-A12", request_id="REQ-A12", request_version=1,
        employee_id="emp_1", product_id="prod_editor", quantity=1,
        recovery_class="MANUAL_RECOVERY", write_fn=boom, clock=clock,
    )
    assert r2["status"] == "UNKNOWN" and r2["auto_retried"] is False and writes["n"] == 1

    # Employee & Manager cannot close review item
    with pytest.raises(PermissionError):
        resolve_review_item(adb, review_id=str(r1["review_id"]), reviewer_id="emp_1", resolution="CONFIRMED", evidence="x", clock=clock)
    with pytest.raises(PermissionError):
        resolve_review_item(adb, review_id=str(r1["review_id"]), reviewer_id="mgr_1", resolution="CONFIRMED", evidence="x", clock=clock)

    # Authorised reviewer closes once; second close returns CONFLICT
    c1 = resolve_review_item(
        adb, review_id=str(r1["review_id"]), reviewer_id="rev_1",
        resolution="CONFIRMED", evidence="Vendor portal receipt #991", clock=clock,
    )
    assert c1["status"] == "CONFIRMED"
    c2 = resolve_review_item(
        adb, review_id=str(r1["review_id"]), reviewer_id="rev_1",
        resolution="UNEXECUTED", evidence="late check", clock=clock,
    )
    assert c2["status"] == "CONFLICT"


def test_dry_run_performs_zero_writes(tmp_path: Path) -> None:
    adb, _pdb, clock = _prepare_approved(tmp_path, "REQ-DRY")
    res = dispatch_allocation(
        adb, operation_id="OP-DRY", request_id="REQ-DRY", request_version=1,
        employee_id="emp_1", product_id="prod_editor", quantity=1,
        recovery_class="IDEMPOTENT_KEYED",
        write_fn=lambda _: (_ for _ in ()).throw(AssertionError("must not be called")),
        clock=clock, dry_run=True,
    )
    assert res["status"] == "DRY_RUN" and res["writes_performed"] == 0

