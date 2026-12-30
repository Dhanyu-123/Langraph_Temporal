"""Phase 2 tests: multilingual extraction, 1-repair cap, cosine retrieval, P1–P3, read allowlist."""
from __future__ import annotations

from pathlib import Path

import pytest

from provider.db import reset_provider_db
from shared.llm import extract_request
from shared.policy import evaluate_policy
from shared.retrieval import index_policy_embeddings, retrieve_policy_passages
from shared.seed import reset_app_db
from shared.tools import ToolNotAllowedError, run_read_tool


def test_multilingual_extraction_and_p1_p2_p3() -> None:
    ex_hi, r1 = extract_request("मुझे अनुबंध पढ़ने के लिए सॉफ्टवेयर चाहिए")
    assert r1 == 0 and ex_hi.language == "hi" and ex_hi.intent == "READ_ONLY"
    assert evaluate_policy(ex_hi).policy_code == "P1"

    ex_es, r2 = extract_request("Necesito subir un contrato a un converter público")
    assert r2 == 0 and ex_es.language == "es" and ex_es.intent == "PUBLIC_UPLOAD"
    assert evaluate_policy(ex_es).policy_code == "P3"

    ex_urg, r3 = extract_request("URGENT! Need to edit contract by Friday ASAP!")
    assert r3 == 0 and ex_urg.intent == "EDIT_CONTRACTS"
    p2 = evaluate_policy(ex_urg)
    assert p2.policy_code == "P2"
    assert p2.requires_confirmation is True
    assert p2.requires_manager_approval is True


def test_llm_single_repair_loop_succeeds_and_caps_at_one() -> None:
    calls = {"n": 0}

    def flaky_once(msg: str, err: str | None) -> str:
        del msg
        calls["n"] += 1
        if calls["n"] == 1:
            return "{not valid json"
        assert err is not None
        return '{"language":"en","intent":"READ_ONLY","missing_fields":[],"conflicting":false}'

    res, repairs = extract_request("read only", llm_fn=flaky_once)
    assert repairs == 1 and calls["n"] == 2 and res.intent == "READ_ONLY"

    calls["n"] = 0

    def always_bad(msg: str, err: str | None) -> str:
        del msg, err
        calls["n"] += 1
        return "{broken"

    res2, repairs2 = extract_request("read only", llm_fn=always_bad)
    assert repairs2 == 1 and calls["n"] == 2 and res2.intent == "UNKNOWN"


def test_local_policy_embeddings_cosine_retrieval(tmp_path: Path) -> None:
    adb = tmp_path / "app.db"
    reset_app_db(adb)
    assert index_policy_embeddings(adb) == 3

    hits = retrieve_policy_passages(adb, "upload contract to public online converter", top_k=1)
    assert len(hits) == 1 and hits[0]["policy_id"] == "P3"

    hits2 = retrieve_policy_passages(adb, "edit contract editor", top_k=1)
    assert hits2[0]["policy_id"] == "P2"


def test_read_only_tool_allowlist(tmp_path: Path) -> None:
    adb = tmp_path / "app.db"
    pdb = tmp_path / "provider.db"
    reset_app_db(adb)
    reset_provider_db(pdb, editor_seats=1)

    cat = run_read_tool("lookup_product_catalogue", app_db_path=adb, provider_db_path=pdb)
    assert len(cat["products"]) == 3  # type: ignore[arg-type]

    inv = run_read_tool("check_seat_inventory", app_db_path=adb, provider_db_path=pdb, product_id="prod_editor")
    assert inv["seats_available"] == 1

    with pytest.raises(ToolNotAllowedError):
        run_read_tool("allocate_seat", app_db_path=adb, provider_db_path=pdb)

