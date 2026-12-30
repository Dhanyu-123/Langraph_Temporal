"""FastAPI Front Desk (built-in Swagger UI at /docs) calling shared/contract.py."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from api.chat_ui import CHAT_UI_HTML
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

    @app.get("/", response_class=HTMLResponse)
    def home() -> str:
        return CHAT_UI_HTML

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

    @app.post("/email/poll-imap")
    def poll_imap() -> dict[str, object]:
        from shared.db import connect_app_db
        from shared.email_jwt import fetch_unread_imap_replies

        replies = fetch_unread_imap_replies()
        processed: list[dict[str, object]] = []
        conn = connect_app_db(svc.app_db_path)
        try:
            for rep in replies:
                apr = conn.execute(
                    "SELECT thread_id FROM approval_emails WHERE message_id = ?",
                    (rep["in_reply_to"],),
                ).fetchone()
                if apr is None:
                    continue
                override_sender = os.getenv("MANAGER_OVERRIDE_EMAIL")
                sender = rep["sender_email"]
                if override_sender and sender.lower() == override_sender.lower():
                    mgr = conn.execute(
                        "SELECT u.email FROM approval_emails a JOIN users u ON u.user_id = a.manager_id WHERE a.message_id = ?",
                        (rep["in_reply_to"],),
                    ).fetchone()
                    if mgr is not None:
                        sender = str(mgr["email"])
                processed.append(
                    svc.handle_manager_reply_and_fulfil(
                        message_id=rep["message_id"],
                        sender_email=sender,
                        thread_id=str(apr["thread_id"]),
                        in_reply_to=rep["in_reply_to"],
                        body=rep["body"],
                    )
                )
        finally:
            conn.close()
        return {"fetched": len(replies), "processed": processed}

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

