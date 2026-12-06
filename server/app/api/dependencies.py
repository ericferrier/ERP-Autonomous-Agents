from collections.abc import AsyncIterator

import aiosqlite
from chromadb.api import ClientAPI
from fastapi import Request
from redis.asyncio import Redis

from app.config import Settings
from app.db.database import connect_database


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_redis(request: Request) -> Redis:
    return request.app.state.redis


def get_chroma(request: Request) -> ClientAPI:
    return request.app.state.chroma


async def get_database(request: Request) -> AsyncIterator[aiosqlite.Connection]:
    async with connect_database(request.app.state.settings.sqlite_path) as database:
        yield database
