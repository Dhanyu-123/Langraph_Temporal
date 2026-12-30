"""Environment-driven configuration and injectable UTC Clock."""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path


class Clock:
    """Injectable UTC clock (avoids raw datetime.now() calls in business logic)."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    def now_iso(self) -> str:
        return self.now().isoformat()


class FakeClock(Clock):
    """Deterministic controllable UTC clock for A06 timer and expiry tests."""

    def __init__(self, start: datetime | None = None) -> None:
        self._current = start or datetime(2027, 1, 1, 9, 0, 0, tzinfo=timezone.utc)

    def now(self) -> datetime:
        return self._current

    def advance(self, seconds: float) -> datetime:
        self._current = self._current + timedelta(seconds=seconds)
        return self._current


@dataclass(frozen=True)
class Settings:
    app_db_path: Path
    checkpoints_db_path: Path
    provider_db_path: Path
    api_host: str
    api_port: int
    provider_host: str
    provider_port: int
    provider_base_url: str
    provider_write_mode: str
    llm_mode: str
    llm_model: str
    approval_reminder_seconds: int
    approval_escalation_seconds: int
    approval_expiry_seconds: int


def _load_dotenv_if_present(env_path: Path = Path(".env")) -> None:
    """Minimal .env loader (never prints values; does not override existing env vars)."""
    if not env_path.is_file():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        key = k.strip()
        val = v.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def load_settings() -> Settings:
    _load_dotenv_if_present()
    return Settings(
        app_db_path=Path(os.getenv("APP_DB_PATH", "data/app.db")),
        checkpoints_db_path=Path(os.getenv("CHECKPOINTS_DB_PATH", "data/checkpoints.db")),
        provider_db_path=Path(os.getenv("PROVIDER_DB_PATH", "data/provider.db")),
        api_host=os.getenv("API_HOST", "127.0.0.1"),
        api_port=int(os.getenv("API_PORT", "8000")),
        provider_host=os.getenv("PROVIDER_HOST", "127.0.0.1"),
        provider_port=int(os.getenv("PROVIDER_PORT", "8001")),
        provider_base_url=os.getenv("PROVIDER_BASE_URL", "http://127.0.0.1:8001"),
        provider_write_mode=os.getenv("PROVIDER_WRITE_MODE", "keyed"),
        llm_mode=os.getenv("LLM_MODE", "mock"),
        llm_model=os.getenv("LLM_MODEL", "pinned-model-name"),
        approval_reminder_seconds=int(os.getenv("APPROVAL_REMINDER_SECONDS", "3600")),
        approval_escalation_seconds=int(os.getenv("APPROVAL_ESCALATION_SECONDS", "14400")),
        approval_expiry_seconds=int(os.getenv("APPROVAL_EXPIRY_SECONDS", "86400")),
    )

