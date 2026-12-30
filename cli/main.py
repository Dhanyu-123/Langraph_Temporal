"""Minimal CLI calling the exact same shared/contract.py service as FastAPI."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from shared.config import load_settings
from shared.contract import RequestService


def main() -> None:
    parser = argparse.ArgumentParser(description="Software Request Agent CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_sub = sub.add_parser("submit")
    p_sub.add_argument("--employee", required=True)
    p_sub.add_argument("--message", required=True)
    p_sub.add_argument("--key", required=True)

    p_st = sub.add_parser("status")
    p_st.add_argument("--request-id", required=True)

    args = parser.parse_args()
    settings = load_settings()
    svc = RequestService(
        app_db_path=Path(settings.app_db_path),
        provider_db_path=Path(settings.provider_db_path),
        jwt_secret=os.getenv("JWT_SECRET", "local-dev-secret-replace-in-env"),
        provider_mode=settings.provider_write_mode,
    )
    if args.cmd == "submit":
        out = svc.submit(employee_id=args.employee, message=args.message, idempotency_key=args.key)
    else:
        out = svc.get_status(args.request_id)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()

