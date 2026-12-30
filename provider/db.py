"""Isolated provider.db owning the live 1 editor seat (CHECK >= 0)."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from shared.config import Clock

PROVIDER_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS inventory (
    product_id      TEXT PRIMARY KEY,
    seats_available INTEGER NOT NULL CHECK (seats_available >= 0)
);

CREATE TABLE IF NOT EXISTS allocations (
    provider_ref    TEXT PRIMARY KEY,
    operation_id    TEXT NOT NULL UNIQUE,
    request_id      TEXT NOT NULL,
    employee_id     TEXT NOT NULL,
    product_id      TEXT NOT NULL REFERENCES inventory(product_id),
    quantity        INTEGER NOT NULL CHECK (quantity > 0),
    payload_hash    TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
"""


def connect_provider_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = FULL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def reset_provider_db(db_path: Path, editor_seats: int = 1) -> None:
    """Reset isolated provider.db with exactly 1 editor seat by default."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        p = Path(f"{db_path}{suffix}")
        if p.exists():
            p.unlink()

    conn = connect_provider_db(db_path)
    try:
        conn.executescript(PROVIDER_SCHEMA_SQL)
        conn.execute(
            "INSERT INTO inventory (product_id, seats_available) VALUES (?, ?)",
            ("prod_editor", editor_seats),
        )
    finally:
        conn.close()


def allocate_seat_atomic(
    db_path: Path,
    *,
    operation_id: str,
    request_id: str,
    employee_id: str,
    product_id: str,
    quantity: int,
    payload_hash: str,
    mode: str = "keyed",
    clock: Clock | None = None,
) -> dict[str, object]:
    """Atomically allocate seat(s) with durable idempotency in keyed mode."""
    now_iso = (clock or Clock()).now_iso()
    conn = connect_provider_db(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT provider_ref, payload_hash, product_id, quantity FROM allocations WHERE operation_id = ?",
            (operation_id,),
        ).fetchone()
        if existing is not None:
            if mode == "keyed":
                if existing["payload_hash"] != payload_hash:
                    conn.execute("ROLLBACK")
                    return {"status": "CONFLICT", "detail": "payload_hash mismatch for operation_id"}
                conn.execute("COMMIT")
                return {
                    "status": "SUCCEEDED",
                    "provider_ref": existing["provider_ref"],
                    "deduplicated": True,
                }

        cur = conn.execute(
            "UPDATE inventory SET seats_available = seats_available - ? WHERE product_id = ? AND seats_available >= ?",
            (quantity, product_id, quantity),
        )
        if cur.rowcount != 1:
            conn.execute("ROLLBACK")
            return {"status": "WAITING_CAPACITY", "provider_ref": None}

        provider_ref = f"PROV-{operation_id[:16]}"
        conn.execute(
            """
            INSERT INTO allocations (provider_ref, operation_id, request_id, employee_id, product_id, quantity, payload_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (provider_ref, operation_id, request_id, employee_id, product_id, quantity, payload_hash, now_iso),
        )
        conn.execute("COMMIT")
        return {"status": "SUCCEEDED", "provider_ref": provider_ref, "deduplicated": False}
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def get_inventory(db_path: Path, product_id: str) -> int | None:
    conn = connect_provider_db(db_path)
    try:
        row = conn.execute(
            "SELECT seats_available FROM inventory WHERE product_id = ?",
            (product_id,),
        ).fetchone()
        return int(row["seats_available"]) if row else None
    finally:
        conn.close()


def lookup_allocation(db_path: Path, operation_id: str) -> dict[str, object] | None:
    conn = connect_provider_db(db_path)
    try:
        row = conn.execute(
            "SELECT provider_ref, request_id, product_id, quantity, payload_hash, created_at FROM allocations WHERE operation_id = ?",
            (operation_id,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()

