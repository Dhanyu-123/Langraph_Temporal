"""Phase 1 tests: seed, durability PRAGMAs, CHECK >= 0, race safety, canonical hash."""
from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

from provider.db import allocate_seat_atomic, connect_provider_db, get_inventory, reset_provider_db
from provider.server import create_provider_app
from shared.db import check_integrity, connect_app_db
from shared.models import compute_payload_hash
from shared.seed import reset_app_db


def test_app_db_seed_and_integrity(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    reset_app_db(db_path)

    assert check_integrity(db_path) == "ok"
    conn = connect_app_db(db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 5
        assert conn.execute("SELECT COUNT(*) FROM users WHERE role='employee'").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM policies").fetchone()[0] == 3
        assert conn.execute("PRAGMA foreign_keys;").fetchone()[0] == 1
        assert conn.execute("PRAGMA journal_mode;").fetchone()[0].lower() == "wal"
    finally:
        conn.close()


def test_provider_check_constraint_blocks_negative_seats(tmp_path: Path) -> None:
    pdb = tmp_path / "provider.db"
    reset_provider_db(pdb, editor_seats=1)

    conn = connect_provider_db(pdb)
    try:
        try:
            conn.execute("UPDATE inventory SET seats_available = -1 WHERE product_id = 'prod_editor'")
            assert False, "CHECK constraint must reject negative seats"
        except sqlite3.IntegrityError:
            pass
    finally:
        conn.close()


def test_concurrent_race_for_last_editor_seat(tmp_path: Path) -> None:
    pdb = tmp_path / "provider.db"
    reset_provider_db(pdb, editor_seats=1)

    def attempt(idx: int) -> dict[str, object]:
        op_id = f"op-{idx}"
        h = compute_payload_hash(
            request_id=f"req-{idx}",
            request_version=1,
            employee_id="emp_1",
            product_id="prod_editor",
            quantity=1,
        )
        return allocate_seat_atomic(
            pdb,
            operation_id=op_id,
            request_id=f"req-{idx}",
            employee_id="emp_1",
            product_id="prod_editor",
            quantity=1,
            payload_hash=h,
            mode="keyed",
        )

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(attempt, range(5)))

    succeeded = [r for r in results if r["status"] == "SUCCEEDED"]
    waiting = [r for r in results if r["status"] == "WAITING_CAPACITY"]
    assert len(succeeded) == 1
    assert len(waiting) == 4
    assert get_inventory(pdb, "prod_editor") == 0


def test_canonical_payload_hash_and_keyed_dedup(tmp_path: Path, monkeypatch) -> None:
    pdb = tmp_path / "provider.db"
    reset_provider_db(pdb, editor_seats=1)
    monkeypatch.setenv("PROVIDER_DB_PATH", str(pdb))
    monkeypatch.setenv("PROVIDER_WRITE_MODE", "keyed")

    client = TestClient(create_provider_app())
    assert client.get("/health").json()["status"] == "ok"

    h1 = compute_payload_hash(
        request_id="REQ-1", request_version=1, employee_id="emp_1", product_id="prod_editor", quantity=1
    )
    h2 = compute_payload_hash(
        request_id="REQ-1", request_version=1, employee_id="emp_1", product_id="prod_editor", quantity=2
    )
    assert h1 != h2

    payload = {
        "operation_id": "OP-1",
        "request_id": "REQ-1",
        "employee_id": "emp_1",
        "product_id": "prod_editor",
        "quantity": 1,
        "payload_hash": h1,
    }
    r1 = client.post("/allocations", json=payload)
    assert r1.status_code == 200 and r1.json()["deduplicated"] is False

    # Exact replay returns stored receipt without taking a second seat
    r2 = client.post("/allocations", json=payload)
    assert r2.status_code == 200 and r2.json()["deduplicated"] is True
    assert r2.json()["provider_ref"] == r1.json()["provider_ref"]

    # Changed payload_hash under same operation_id returns 409 Conflict
    drift = dict(payload, quantity=2, payload_hash=h2)
    r3 = client.post("/allocations", json=drift)
    assert r3.status_code == 409

