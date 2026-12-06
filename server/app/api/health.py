import asyncio
import logging
from collections.abc import Awaitable
from typing import Literal

import aiosqlite
from chromadb.api import ClientAPI
from fastapi import APIRouter, Depends, HTTPException
from redis.asyncio import Redis

from app.api.dependencies import get_chroma, get_database, get_redis
from app.schemas.health import HealthResponse

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["health"])


async def run_health_check(
    name: str,
    check: Awaitable[object],
) -> Literal["ok", "unavailable"]:
    try:
        await check
    except Exception as error:
        logger.warning("Health check for %s failed (%s)", name, type(error).__name__)
        return "unavailable"
    return "ok"


async def check_sqlite(database: aiosqlite.Connection) -> None:
    async with database.execute("SELECT 1") as cursor:
        await cursor.fetchone()


@router.get("/health", response_model=HealthResponse)
async def health(
    redis: Redis = Depends(get_redis),
    database: aiosqlite.Connection = Depends(get_database),
    chroma: ClientAPI = Depends(get_chroma),
) -> HealthResponse:
    checks = await asyncio.gather(
        run_health_check("redis", redis.ping()),
        run_health_check("sqlite", check_sqlite(database)),
        run_health_check("chroma", asyncio.to_thread(chroma.list_collections)),
    )
    dependencies = dict(zip(("redis", "sqlite", "chroma"), checks, strict=True))

    if "unavailable" in dependencies.values():
        raise HTTPException(
            status_code=503,
            detail={"status": "unavailable", "dependencies": dependencies},
        )

    return HealthResponse(status="ok", dependencies=dependencies)
