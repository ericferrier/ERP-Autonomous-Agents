from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite


@asynccontextmanager
async def connect_database(path: Path) -> AsyncIterator[aiosqlite.Connection]:
    async with aiosqlite.connect(path, timeout=30) as database:
        database.row_factory = aiosqlite.Row
        await database.execute("PRAGMA foreign_keys = ON")
        yield database
