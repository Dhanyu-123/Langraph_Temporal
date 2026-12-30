"""Multilingual AI Extraction wrapper with Pydantic validation & max 1 repair attempt."""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from shared.models import ExtractionResult

RawLLMCallable = Callable[[str, str | None], str]


def _default_mock_llm(message: str, repair_error: str | None = None) -> str:
    """Offline multilingual mock extractor (treats user text strictly as DATA)."""
    del repair_error
    low = message.lower()
    if any(w in low for w in ("public converter", "online converter", "subir", "público", "upload")):
        return json.dumps({
            "language": "es" if ("subir" in low or "público" in low) else "en",
            "intent": "PUBLIC_UPLOAD",
            "product_name": None,
            "purpose": "convert contract online",
            "deadline": None,
            "missing_fields": [],
            "conflicting": False,
        })
    if any(w in low for w in ("read only", "just read", "view contract", "leer", "पढ़ने")):
        lang = "hi" if "पढ़ने" in message else ("es" if "leer" in low else "en")
        return json.dumps({
            "language": lang,
            "intent": "READ_ONLY",
            "product_name": "Free PDF Reader",
            "purpose": "read contracts",
            "deadline": None,
            "missing_fields": [],
            "conflicting": False,
        })
    if any(w in low for w in ("edit", "modify", "editar", "संपादित", "editor", "acrobat")):
        lang = "hi" if "संपादित" in message else ("es" if "editar" in low else "en")
        return json.dumps({
            "language": lang,
            "intent": "EDIT_CONTRACTS",
            "product_name": "Approved PDF Editor",
            "purpose": "edit contracts",
            "deadline": "urgent" if ("urgent" in low or "asap" in low or "friday" in low) else None,
            "missing_fields": [],
            "conflicting": False,
        })
    return json.dumps({
        "language": "en",
        "intent": "UNKNOWN",
        "product_name": None,
        "purpose": None,
        "deadline": None,
        "missing_fields": ["intent"],
        "conflicting": False,
    })


def extract_request(
    message: str,
    llm_fn: RawLLMCallable | None = None,
) -> tuple[ExtractionResult, int]:
    """Extract structured ExtractionResult with at most 1 repair attempt.

    Returns (result, repair_attempts_used). Never executes unvalidated raw text.
    """
    caller = llm_fn or _default_mock_llm
    last_error: str | None = None
    for attempt in range(2):  # attempt 0 = initial, attempt 1 = single repair
        raw = caller(message, last_error)
        try:
            data: Any = json.loads(raw)
            return ExtractionResult.model_validate(data), attempt
        except (json.JSONDecodeError, ValidationError, TypeError) as exc:
            last_error = str(exc)

    return (
        ExtractionResult(
            language="en",
            intent="UNKNOWN",
            missing_fields=["intent"],
            conflicting=False,
        ),
        1,
    )

