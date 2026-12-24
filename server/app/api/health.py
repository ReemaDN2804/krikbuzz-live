from typing import Annotated

import asyncpg
from fastapi import APIRouter, HTTPException, Request, status
from redis.asyncio import Redis

router = APIRouter(prefix="/api/health", tags=["health"])


@router.get("")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(request: Request) -> dict[str, str]:
    if getattr(request.app.state, "settings", None) and request.app.state.settings.use_in_memory_db:
        return {"status": "ready"}
    pool: Annotated[asyncpg.Pool | None, "pool"] = getattr(request.app.state, "db_pool", None)
    redis: Redis | None = getattr(request.app.state, "redis", None)
    if pool is None or redis is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="not ready")
    try:
        async with pool.acquire() as connection:
            await connection.fetchval("SELECT 1")
        await redis.ping()
    except Exception as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="dependency check failed",
        ) from error
    return {"status": "ready"}
