"""SQLite app.db connection factory and schema (WAL, synchronous=FULL, FK=ON)."""
from __future__ import annotations

import sqlite3
from pathlib import Path

APP_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    user_id    TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    email      TEXT NOT NULL UNIQUE,
    role       TEXT NOT NULL CHECK (role IN ('employee', 'manager', 'reviewer')),
    manager_id TEXT REFERENCES users(user_id),
    active     INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS products (
    product_id  TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    category    TEXT NOT NULL CHECK (category IN ('reader', 'editor', 'local_alt')),
    policy_code TEXT NOT NULL,
    is_paid     INTEGER NOT NULL CHECK (is_paid IN (0, 1))
);

CREATE TABLE IF NOT EXISTS policies (
    policy_id   TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    passage     TEXT NOT NULL,
    embedding   TEXT
);

CREATE TABLE IF NOT EXISTS requests (
    request_id      TEXT PRIMARY KEY,
    thread_id       TEXT NOT NULL UNIQUE,
    idempotency_key TEXT NOT NULL UNIQUE,
    employee_id     TEXT NOT NULL REFERENCES users(user_id),
    product_id      TEXT REFERENCES products(product_id),
    quantity        INTEGER NOT NULL DEFAULT 1 CHECK (quantity > 0),
    action          TEXT NOT NULL DEFAULT 'ALLOCATE',
    request_version INTEGER NOT NULL DEFAULT 1,
    payload_hash    TEXT,
    status          TEXT NOT NULL,
    language        TEXT NOT NULL DEFAULT 'en',
    resume_pending  INTEGER NOT NULL DEFAULT 0 CHECK (resume_pending IN (0, 1)),
    provider_ref    TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approval_emails (
    approval_id     TEXT PRIMARY KEY,
    request_id      TEXT NOT NULL REFERENCES requests(request_id),
    request_version INTEGER NOT NULL,
    employee_id     TEXT NOT NULL REFERENCES users(user_id),
    manager_id      TEXT NOT NULL REFERENCES users(user_id),
    product_id      TEXT NOT NULL REFERENCES products(product_id),
    quantity        INTEGER NOT NULL CHECK (quantity > 0),
    action          TEXT NOT NULL,
    payload_hash    TEXT NOT NULL,
    message_id      TEXT NOT NULL UNIQUE,
    thread_id       TEXT NOT NULL UNIQUE,
    jti             TEXT NOT NULL UNIQUE,
    expires_at      TEXT NOT NULL,
    remind_at       TEXT,
    escalate_at     TEXT,
    email_status    TEXT NOT NULL DEFAULT 'PENDING' CHECK (email_status IN ('PENDING', 'SENT', 'SEND_FAILED', 'DELIVERY_UNKNOWN')),
    status          TEXT NOT NULL DEFAULT 'AWAITING_APPROVAL',
    used_at         TEXT,
    created_at      TEXT NOT NULL,
    UNIQUE (request_id, request_version)
);

CREATE TABLE IF NOT EXISTS inbound_emails (
    inbound_id      TEXT PRIMARY KEY,
    message_id      TEXT NOT NULL UNIQUE,
    thread_id       TEXT,
    in_reply_to     TEXT,
    sender_email    TEXT NOT NULL,
    body            TEXT NOT NULL,
    token_jti       TEXT,
    status          TEXT NOT NULL DEFAULT 'RECEIVED' CHECK (status IN ('RECEIVED', 'CLASSIFIED', 'APPLIED', 'UNMATCHED', 'IGNORED')),
    decision        TEXT,
    confidence      REAL,
    classifier_json TEXT,
    received_at     TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications (
    notification_id TEXT PRIMARY KEY,
    approval_id     TEXT,
    request_id      TEXT NOT NULL REFERENCES requests(request_id),
    event_type      TEXT NOT NULL,
    recipient       TEXT NOT NULL,
    message         TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    UNIQUE (approval_id, event_type)
);

CREATE TABLE IF NOT EXISTS operation_journal (
    operation_id    TEXT PRIMARY KEY,
    request_id      TEXT NOT NULL REFERENCES requests(request_id),
    request_version INTEGER NOT NULL,
    payload_hash    TEXT NOT NULL,
    recovery_class  TEXT NOT NULL CHECK (recovery_class IN ('REPLAY_SAFE', 'IDEMPOTENT_KEYED', 'LOOKUP_RECONCILE', 'MANUAL_RECOVERY')),
    state           TEXT NOT NULL CHECK (state IN ('READY', 'IN_PROGRESS', 'SUCCEEDED', 'WAITING_CAPACITY', 'UNKNOWN', 'FAILED')),
    attempt_count   INTEGER NOT NULL DEFAULT 0,
    provider_ref    TEXT,
    last_error      TEXT,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_queue (
    review_id       TEXT PRIMARY KEY,
    request_id      TEXT NOT NULL REFERENCES requests(request_id),
    operation_id    TEXT REFERENCES operation_journal(operation_id),
    reason          TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CONFIRMED', 'UNEXECUTED')),
    evidence        TEXT,
    resolved_by     TEXT REFERENCES users(user_id),
    created_at      TEXT NOT NULL,
    resolved_at     TEXT
);

CREATE TABLE IF NOT EXISTS audit_events (
    event_seq       INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id      TEXT,
    actor_id        TEXT,
    event_type      TEXT NOT NULL,
    details_json    TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
"""


def connect_app_db(db_path: Path) -> sqlite3.Connection:
    """Open app.db with durability & foreign-key PRAGMAs enforced."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = FULL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_app_db(db_path: Path) -> None:
    conn = connect_app_db(db_path)
    try:
        conn.executescript(APP_SCHEMA_SQL)
    finally:
        conn.close()


def check_integrity(db_path: Path) -> str:
    conn = connect_app_db(db_path)
    try:
        row = conn.execute("PRAGMA integrity_check;").fetchone()
        return str(row[0]) if row else "unknown"
    finally:
        conn.close()

