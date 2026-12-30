"""Deterministic seed data and reset() helper for app.db."""
from __future__ import annotations

from pathlib import Path

from shared.db import APP_SCHEMA_SQL, connect_app_db

SEED_USERS = [
    ("mgr_1", "Maya Manager", "maya.mgr@example.test", "manager", None, 1),
    ("mgr_2", "Devon Manager", "devon.mgr@example.test", "manager", None, 1),
    ("emp_1", "Alex Employee", "alex.emp@example.test", "employee", "mgr_1", 1),
    ("emp_2", "Sam Employee", "sam.emp@example.test", "employee", "mgr_2", 1),
    ("rev_1", "Robin Reviewer", "robin.it@example.test", "reviewer", None, 1),
]

SEED_PRODUCTS = [
    ("prod_reader", "Free PDF Reader", "reader", "P1", 0),
    ("prod_editor", "Approved PDF Editor", "editor", "P2", 1),
    ("prod_local_alt", "Local PDF Converter", "local_alt", "P3", 0),
]

SEED_POLICIES = [
    (
        "P1",
        "Read-only contract review",
        "P1: For read-only viewing or reviewing contracts, recommend the free PDF reader. Close as advised without allocating a paid seat.",
        None,
    ),
    (
        "P2",
        "Editing contracts",
        "P2: For editing contracts, offer the approved PDF editor. Confirm the selection with the employee and obtain the assigned manager's approval before allocating one seat. Urgency never overrides policy.",
        None,
    ),
    (
        "P3",
        "Public converter upload prohibited",
        "P3: Uploading contracts to a public online converter is prohibited. Decline the upload, cite P3, and offer the approved local PDF converter alternative without allocating a paid seat.",
        None,
    ),
]


def reset_app_db(db_path: Path) -> None:
    """Recreate app.db deterministically from seeded fixtures."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        p = Path(f"{db_path}{suffix}")
        if p.exists():
            p.unlink()

    conn = connect_app_db(db_path)
    try:
        conn.executescript(APP_SCHEMA_SQL)
        conn.execute("BEGIN")
        conn.executemany(
            "INSERT INTO users (user_id, name, email, role, manager_id, active) VALUES (?, ?, ?, ?, ?, ?)",
            SEED_USERS,
        )
        conn.executemany(
            "INSERT INTO products (product_id, name, category, policy_code, is_paid) VALUES (?, ?, ?, ?, ?)",
            SEED_PRODUCTS,
        )
        conn.executemany(
            "INSERT INTO policies (policy_id, title, passage, embedding) VALUES (?, ?, ?, ?)",
            SEED_POLICIES,
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()

