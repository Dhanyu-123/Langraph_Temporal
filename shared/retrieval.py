"""Local SQLite policy embeddings + pure Python cosine similarity (no external vector DB)."""
from __future__ import annotations

import json
import math
from pathlib import Path

from shared.db import connect_app_db

VOCAB = (
    "read", "view", "reader", "free", "contract",
    "edit", "modify", "editor", "approve", "seat", "urgency",
    "upload", "public", "online", "converter", "local", "prohibited",
)


def embed_text(text: str) -> list[float]:
    """Deterministic bag-of-keywords embedding for offline local retrieval."""
    low = text.lower()
    return [1.0 if term in low else 0.0 for term in VOCAB]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def index_policy_embeddings(db_path: Path) -> int:
    """Persist policy passage embeddings in app.db policies table."""
    conn = connect_app_db(db_path)
    try:
        rows = conn.execute("SELECT policy_id, passage FROM policies").fetchall()
        conn.execute("BEGIN")
        for row in rows:
            vec = embed_text(row["passage"])
            conn.execute(
                "UPDATE policies SET embedding = ? WHERE policy_id = ?",
                (json.dumps(vec), row["policy_id"]),
            )
        conn.execute("COMMIT")
        return len(rows)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def retrieve_policy_passages(db_path: Path, query: str, top_k: int = 2) -> list[dict[str, object]]:
    """Return top_k matching policy passages using cosine similarity over app.db."""
    qvec = embed_text(query)
    conn = connect_app_db(db_path)
    try:
        rows = conn.execute("SELECT policy_id, title, passage, embedding FROM policies").fetchall()
    finally:
        conn.close()

    scored: list[dict[str, object]] = []
    for row in rows:
        vec = json.loads(row["embedding"]) if row["embedding"] else embed_text(row["passage"])
        scored.append({
            "policy_id": row["policy_id"],
            "title": row["title"],
            "passage": row["passage"],
            "score": cosine_similarity(qvec, vec),
        })
    scored.sort(key=lambda item: float(item["score"]), reverse=True)
    return scored[:top_k]

