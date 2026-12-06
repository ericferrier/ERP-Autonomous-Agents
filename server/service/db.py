from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import aiosqlite


@asynccontextmanager
async def transaction(database: aiosqlite.Connection) -> AsyncIterator[None]:
    """Run a write transaction that holds SQLite's writer lock from the first read.

    BEGIN IMMEDIATE serializes concurrent writers, so check-then-write rules
    (status transitions, over-receipt, invoice reservations) cannot race.
    """
    await database.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        await database.rollback()
        raise
    else:
        await database.commit()


def utc_timestamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
