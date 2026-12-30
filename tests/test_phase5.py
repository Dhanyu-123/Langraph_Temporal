"""Phase 5 end-to-end tests: P1/P2/P3 happy path, poem approval -> 1 seat, idempotent reducer, cancel."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from api.server import create_api_app
from langgraph_app.state import WorkflowEvent, merge_events_idempotent
from provider.db import get_inventory, reset_provider_db
from shared.config import FakeClock
from shared.contract import RequestService
from shared.seed import reset_app_db


def _make_client(tmp_path: Path) -> tuple[TestClient, Path, Path]:
    adb = tmp_path / "app.db"
    pdb = tmp_path / "provider.db"
    reset_app_db(adb)
    reset_provider_db(pdb, editor_seats=1)
    svc = RequestService(
        app_db_path=adb,
        provider_db_path=pdb,
        jwt_secret="e2e-test-secret-key-32-bytes-long",
        clock=FakeClock(),
        provider_mode="keyed",
    )
    return TestClient(create_api_app(svc)), adb, pdb


def test_e2e_p1_p3_and_p2_poem_allocation(tmp_path: Path) -> None:
    client, _adb, pdb = _make_client(tmp_path)

    # P1: read-only closes advised (0 seats)
    p1 = client.post("/requests", json={"employee_id": "emp_1", "message": "just read contracts", "idempotency_key": "k-p1"}).json()
    assert p1["policy_code"] == "P1" and p1["status"] == "CLOSED_ADVISED"
    assert get_inventory(pdb, "prod_editor") == 1

    # P3: public converter declined (0 seats)
    p3 = client.post("/requests", json={"employee_id": "emp_1", "message": "upload to public converter", "idempotency_key": "k-p3"}).json()
    assert p3["policy_code"] == "P3" and p3["status"] == "CLOSED_ADVISED"
    assert get_inventory(pdb, "prod_editor") == 1

    # P2: submit -> duplicate submit deduped -> confirm -> poem approval -> 1 seat allocated
    p2 = client.post("/requests", json={"employee_id": "emp_1", "message": "URGENT edit contracts", "idempotency_key": "k-p2"}).json()
    assert p2["policy_code"] == "P2" and p2["status"] == "WAITING_CONFIRMATION"
    dup = client.post("/requests", json={"employee_id": "emp_1", "message": "URGENT edit contracts", "idempotency_key": "k-p2"}).json()
    assert dup["deduplicated"] is True and dup["request_id"] == p2["request_id"]

    em = client.post(f"/requests/{p2['request_id']}/confirm").json()
    assert em["email_status"] == "SENT"

    done = client.post("/email/inbound", json={
        "message_id": "<mgr-e2e-1@test>",
        "sender_email": "maya.mgr@example.test",
        "thread_id": em["thread_id"],
        "in_reply_to": em["message_id"],
        "body": "Oh brave request, I say APPROVED!",
        "token": em["token"],
    }).json()
    assert done["status"] == "SUCCEEDED" and get_inventory(pdb, "prod_editor") == 0

    st = client.get(f"/requests/{p2['request_id']}").json()
    assert st["status"] == "ALLOCATED" and st["provider_ref"] == done["provider_ref"]


def test_idempotent_event_reducer_deduplicates_on_replay() -> None:
    e1: WorkflowEvent = {"id": "ev-1", "kind": "submit", "detail": "submitted"}
    e2: WorkflowEvent = {"id": "ev-2", "kind": "policy", "detail": "P2"}
    merged = merge_events_idempotent([e1], [e1, e2, e2])
    assert [e["id"] for e in merged] == ["ev-1", "ev-2"]


def test_cancel_stops_workflow(tmp_path: Path) -> None:
    client, _adb, pdb = _make_client(tmp_path)
    r = client.post("/requests", json={"employee_id": "emp_2", "message": "edit contracts", "idempotency_key": "k-c1"}).json()
    c = client.post(f"/requests/{r['request_id']}/cancel").json()
    assert c["status"] == "CANCELLED"
    assert get_inventory(pdb, "prod_editor") == 1

