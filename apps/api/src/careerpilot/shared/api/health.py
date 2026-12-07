from typing import cast

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from careerpilot.shared.infrastructure.db import Database

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready", response_model=None)
async def ready(request: Request) -> dict[str, str] | JSONResponse:
    db = cast(Database, request.app.state.db)
    try:
        await db.ping()
    except Exception:
        return JSONResponse({"status": "unavailable", "database": "down"}, status_code=503)
    return {"status": "ok", "database": "up"}
