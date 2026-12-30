"""Real Week 1 LangGraph StateGraph + SqliteSaver (checkpoints.db) wrapping shared/."""
from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from langgraph_app.state import WorkflowState
from provider.db import allocate_seat_atomic
from shared.config import Clock
from shared.db import connect_app_db
from shared.email_jwt import prepare_and_send_approval_email
from shared.gateway import dispatch_allocation
from shared.llm import extract_request
from shared.policy import evaluate_policy
from shared.retrieval import retrieve_policy_passages


def build_langgraph(
    *,
    app_db_path: Path,
    provider_db_path: Path,
    checkpoints_db_path: Path,
    jwt_secret: str,
    clock: Clock | None = None,
    provider_mode: str = "keyed",
):
    """Compile a LangGraph StateGraph backed by SqliteSaver (checkpoints.db)."""
    clk = clock or Clock()
    checkpoints_db_path.parent.mkdir(parents=True, exist_ok=True)
    cp_conn = sqlite3.connect(str(checkpoints_db_path), check_same_thread=False)
    checkpointer = SqliteSaver(cp_conn)

    def extract_node(state: WorkflowState) -> dict[str, Any]:
        ex, _repairs = extract_request(state["message"])
        return {
            "language": ex.language,
            "product_id": None,
            "status": ex.intent,
        }

    def policy_node(state: WorkflowState) -> dict[str, Any]:
        ex, _ = extract_request(state["message"])
        _hits = retrieve_policy_passages(app_db_path, state["message"], top_k=1)
        out = evaluate_policy(ex)
        status = "CLOSED_ADVISED" if out.policy_code in ("P1", "P3") else (
            "WAITING_CONFIRMATION" if out.policy_code == "P2" else "WAITING_CLARIFICATION"
        )
        now_iso = clk.now_iso()
        conn = connect_app_db(app_db_path)
        try:
            conn.execute(
                """
                UPDATE requests
                SET product_id = ?, status = ?, language = ?, updated_at = ?
                WHERE request_id = ?
                """,
                (out.recommended_product_id, status, ex.language, now_iso, state["request_id"]),
            )
        finally:
            conn.close()
        return {
            "policy_code": out.policy_code,
            "product_id": out.recommended_product_id,
            "status": status,
        }

    def prepare_approval_node(state: WorkflowState) -> dict[str, Any]:
        # Side effect runs STRICTLY in its own node BEFORE wait_approval's interrupt()
        conn = connect_app_db(app_db_path)
        try:
            emp = conn.execute(
                "SELECT manager_id FROM users WHERE user_id = ?",
                (state["employee_id"],),
            ).fetchone()
            mgr_id = str(emp["manager_id"]) if emp and emp["manager_id"] else "mgr_1"
            conn.execute(
                "UPDATE requests SET status = 'AWAITING_APPROVAL', updated_at = ? WHERE request_id = ?",
                (clk.now_iso(), state["request_id"]),
            )
        finally:
            conn.close()

        prepare_and_send_approval_email(
            app_db_path,
            request_id=state["request_id"],
            request_version=1,
            employee_id=state["employee_id"],
            manager_id=mgr_id,
            product_id=str(state["product_id"] or "prod_editor"),
            quantity=1,
            jwt_secret=jwt_secret,
            clock=clk,
        )
        return {"status": "AWAITING_APPROVAL"}

    def wait_approval_node(state: WorkflowState) -> dict[str, Any]:
        # Dedicated pause node — ZERO DB writes or email sends inside here!
        decision = interrupt({"request_id": state["request_id"], "status": "AWAITING_APPROVAL"})
        return {"status": str(decision.get("decision", "UNCLEAR")) if isinstance(decision, dict) else "UNCLEAR"}

    def gateway_node(state: WorkflowState) -> dict[str, Any]:
        if state.get("status") != "APPROVE":
            return {"status": "STOPPED", "provider_ref": None}
        rec_class = {
            "keyed": "IDEMPOTENT_KEYED",
            "lookup": "LOOKUP_RECONCILE",
            "manual": "MANUAL_RECOVERY",
        }.get(provider_mode, "IDEMPOTENT_KEYED")
        res = dispatch_allocation(
            app_db_path,
            operation_id=f"OP-{state['request_id']}-V1",
            request_id=state["request_id"],
            request_version=1,
            employee_id=state["employee_id"],
            product_id=str(state["product_id"] or "prod_editor"),
            quantity=1,
            recovery_class=rec_class,
            write_fn=lambda p: allocate_seat_atomic(
                provider_db_path,
                operation_id=str(p["operation_id"]),
                request_id=str(p["request_id"]),
                employee_id=str(p["employee_id"]),
                product_id=str(p["product_id"]),
                quantity=int(p["quantity"]),  # type: ignore[arg-type]
                payload_hash=str(p["payload_hash"]),
                mode=provider_mode,
                clock=clk,
            ),
            clock=clk,
        )
        return {
            "status": str(res.get("status", "UNKNOWN")),
            "provider_ref": str(res["provider_ref"]) if res.get("provider_ref") else None,
        }

    def route_after_policy(state: WorkflowState) -> str:
        return "prepare_approval" if state.get("policy_code") == "P2" else END

    g: StateGraph[WorkflowState] = StateGraph(WorkflowState)
    g.add_node("extract", extract_node)
    g.add_node("policy", policy_node)
    g.add_node("prepare_approval", prepare_approval_node)
    g.add_node("wait_approval", wait_approval_node)
    g.add_node("gateway", gateway_node)

    g.add_edge(START, "extract")
    g.add_edge("extract", "policy")
    g.add_conditional_edges(
        "policy",
        route_after_policy,
        {"prepare_approval": "prepare_approval", END: END},
    )
    g.add_edge("prepare_approval", "wait_approval")
    g.add_edge("wait_approval", "gateway")
    g.add_edge("gateway", END)
    return g.compile(checkpointer=checkpointer)


def seed_graph_request(app_db_path: Path, *, request_id: str, employee_id: str, clock: Clock) -> str:
    thread_id = f"THR-{request_id}"
    now_iso = clock.now_iso()
    conn = connect_app_db(app_db_path)
    try:
        conn.execute(
            """
            INSERT OR IGNORE INTO requests (
                request_id, thread_id, idempotency_key, employee_id,
                quantity, action, request_version, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 1, 'ALLOCATE', 1, 'NEW', ?, ?)
            """,
            (request_id, thread_id, f"IDEM-{uuid.uuid4().hex}", employee_id, now_iso, now_iso),
        )
    finally:
        conn.close()
    return thread_id


def resume_graph(graph: Any, *, thread_id: str, decision: str) -> dict[str, Any]:
    return graph.invoke(
        Command(resume={"decision": decision}),
        config={"configurable": {"thread_id": thread_id}},
    )

