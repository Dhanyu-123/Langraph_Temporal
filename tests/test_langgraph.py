"""Live LangGraph StateGraph + SqliteSaver (checkpoints.db) verification tests."""
from __future__ import annotations

from pathlib import Path

from langgraph_app.graph import build_langgraph, resume_graph, seed_graph_request
from provider.db import get_inventory, reset_provider_db
from shared.config import FakeClock
from shared.db import connect_app_db
from shared.seed import reset_app_db


def test_langgraph_p1_and_p2_interrupt_resume(tmp_path: Path) -> None:
    adb = tmp_path / "app.db"
    pdb = tmp_path / "provider.db"
    cdb = tmp_path / "checkpoints.db"
    clock = FakeClock()
    reset_app_db(adb)
    reset_provider_db(pdb, editor_seats=1)

    graph = build_langgraph(
        app_db_path=adb,
        provider_db_path=pdb,
        checkpoints_db_path=cdb,
        jwt_secret="langgraph-unit-test-secret-32b",
        clock=clock,
        provider_mode="keyed",
    )

    # P1 closes immediately (0 seats)
    t1 = seed_graph_request(adb, request_id="REQ-LG-P1", employee_id="emp_1", clock=clock)
    out1 = graph.invoke(
        {"request_id": "REQ-LG-P1", "thread_id": t1, "employee_id": "emp_1", "message": "just read contracts"},
        config={"configurable": {"thread_id": t1}},
    )
    assert out1["policy_code"] == "P1" and out1["status"] == "CLOSED_ADVISED"
    assert get_inventory(pdb, "prod_editor") == 1

    # P2 runs prepare_approval, pauses at interrupt() in wait_approval, saves to checkpoints.db
    t2 = seed_graph_request(adb, request_id="REQ-LG-P2", employee_id="emp_1", clock=clock)
    out2 = graph.invoke(
        {"request_id": "REQ-LG-P2", "thread_id": t2, "employee_id": "emp_1", "message": "edit contracts"},
        config={"configurable": {"thread_id": t2}},
    )
    assert cdb.exists()
    assert out2["status"] == "AWAITING_APPROVAL"
    assert get_inventory(pdb, "prod_editor") == 1

    # Mark approval_emails APPROVED (as done after valid manager email reply)
    conn = connect_app_db(adb)
    try:
        conn.execute("UPDATE approval_emails SET status = 'APPROVED' WHERE request_id = 'REQ-LG-P2'")
    finally:
        conn.close()

    # Resume with Command(resume=...) -> gateway allocates 1 seat!
    resumed = resume_graph(graph, thread_id=t2, decision="APPROVE")
    assert resumed["status"] == "SUCCEEDED" and resumed["provider_ref"] is not None
    assert get_inventory(pdb, "prod_editor") == 0

