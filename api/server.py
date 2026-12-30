"""FastAPI Front Desk (built-in Swagger UI at /docs) calling shared/contract.py."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from pydantic import BaseModel, Field

from shared.config import load_settings
from shared.contract import RequestService


class SubmitBody(BaseModel):
    employee_id: str = Field(min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=2000)
    idempotency_key: str = Field(min_length=1, max_length=128)


class ReplyBody(BaseModel):
    message_id: str
    sender_email: str
    thread_id: str
    in_reply_to: str
    body: str
    token: str | None = None


class ReviewBody(BaseModel):
    reviewer_id: str
    resolution: str
    evidence: str


def create_api_app(service: RequestService | None = None) -> FastAPI:
    app = FastAPI(title="Software Request Agent — Front Desk", version="0.1.0")
    settings = load_settings()
    svc = service or RequestService(
        app_db_path=Path(settings.app_db_path),
        provider_db_path=Path(settings.provider_db_path),
        jwt_secret=os.getenv("JWT_SECRET", "local-dev-secret-replace-in-env"),
        provider_mode=settings.provider_write_mode,
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/requests")
    def submit(body: SubmitBody) -> dict[str, object]:
        return svc.submit(
            employee_id=body.employee_id,
            message=body.message,
            idempotency_key=body.idempotency_key,
        )

    @app.post("/requests/{request_id}/confirm")
    def confirm(request_id: str) -> dict[str, object]:
        return svc.confirm_and_send_approval(request_id=request_id)

    @app.post("/requests/{request_id}/cancel")
    def cancel(request_id: str) -> dict[str, object]:
        return svc.cancel(request_id)

    @app.get("/requests/{request_id}")
    def status(request_id: str) -> dict[str, object]:
        return svc.get_status(request_id)

    @app.post("/email/inbound")
    def inbound(body: ReplyBody) -> dict[str, object]:
        return svc.handle_manager_reply_and_fulfil(
            message_id=body.message_id,
            sender_email=body.sender_email,
            thread_id=body.thread_id,
            in_reply_to=body.in_reply_to,
            body=body.body,
            token=body.token,
        )

    @app.post("/review/{review_id}/resolve")
    def resolve(review_id: str, body: ReviewBody) -> dict[str, object]:
        return svc.resolve_review(
            review_id=review_id,
            reviewer_id=body.reviewer_id,
            resolution=body.resolution,
            evidence=body.evidence,
        )

    return app


app = create_api_app()

