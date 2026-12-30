"""FastAPI isolated mock licence provider supporting keyed | lookup | manual modes."""
from __future__ import annotations

from fastapi import FastAPI, HTTPException

from provider.db import allocate_seat_atomic, get_inventory, lookup_allocation, reset_provider_db
from shared.config import load_settings
from shared.models import AllocationRequest


def create_provider_app() -> FastAPI:
    app = FastAPI(title="Mock Licence Provider", version="0.1.0")
    settings = load_settings()

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "mode": settings.provider_write_mode}

    @app.post("/reset")
    def reset() -> dict[str, object]:
        reset_provider_db(settings.provider_db_path, editor_seats=1)
        return {"status": "reset", "prod_editor": 1}

    @app.get("/inventory/{product_id}")
    def inventory(product_id: str) -> dict[str, object]:
        seats = get_inventory(settings.provider_db_path, product_id)
        if seats is None:
            raise HTTPException(status_code=404, detail="Unknown product_id")
        return {"product_id": product_id, "seats_available": seats}

    @app.get("/allocations/{operation_id}")
    def get_allocation(operation_id: str) -> dict[str, object]:
        row = lookup_allocation(settings.provider_db_path, operation_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Allocation not found")
        return row

    @app.post("/allocations")
    def create_allocation(req: AllocationRequest) -> dict[str, object]:
        result = allocate_seat_atomic(
            settings.provider_db_path,
            operation_id=req.operation_id,
            request_id=req.request_id,
            employee_id=req.employee_id,
            product_id=req.product_id,
            quantity=req.quantity,
            payload_hash=req.payload_hash,
            mode=settings.provider_write_mode,
        )
        if result["status"] == "CONFLICT":
            raise HTTPException(status_code=409, detail=str(result["detail"]))
        return result

    return app


app = create_provider_app()

