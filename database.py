"""Single shared aiosqlite connection plus small query helpers."""
import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, AsyncIterator, Iterable, Optional

import aiosqlite

from config import DATE_FMT, DB_NAME, TZ
from schema import SCHEMA_SQL, SCHEMA_VERSION

logger = logging.getLogger(__name__)

# Internal prayer key -> cumulative counter column in users.
PRAYER_FIELD_MAP = {
    'Bomdod': 'fajr',
    'Peshin': 'dhuhr',
    'Asr': 'asr_prayer',
    'Shom': 'maghrib',
    'Xufton': 'isha',
}

_conn: Optional[aiosqlite.Connection] = None
# One connection is shared by all coroutines, so write transactions must not interleave.
_write_lock = asyncio.Lock()


class DatabaseNotReady(RuntimeError):
    pass


def _conn_or_fail() -> aiosqlite.Connection:
    if _conn is None:
        raise DatabaseNotReady("Database is not open; call open_db() first")
    return _conn


async def open_db() -> None:
    """Open the DB; on first run create the file and schema, otherwise verify the version."""
    global _conn
    if _conn is not None:
        return
    fresh = not os.path.exists(DB_NAME)
    conn = await aiosqlite.connect(DB_NAME)
    try:
        await conn.execute("PRAGMA foreign_keys = ON")
        await conn.execute("PRAGMA busy_timeout = 5000")
        await conn.executescript(SCHEMA_SQL)
        today = datetime.now(TZ).strftime(DATE_FMT)
        async with conn.execute("SELECT value FROM meta WHERE key='schema_version'") as cur:
            row = await cur.fetchone()
        if row is None:
            # First run: no streak days to check before today.
            await conn.executemany(
                "INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)",
                [("schema_version", str(SCHEMA_VERSION)), ("streak_checked_through", today)],
            )
            await conn.commit()
        elif int(row[0]) != SCHEMA_VERSION:
            raise DatabaseNotReady(f"Unsupported schema version {row[0]} (expected {SCHEMA_VERSION})")
    except Exception:
        await conn.close()
        raise
    _conn = conn
    if fresh:
        logger.info("Created new database %s", os.path.basename(DB_NAME))


async def close_db() -> None:
    global _conn
    if _conn is not None:
        await _conn.close()
        _conn = None


async def fetch_one(sql: str, params: Iterable[Any] = ()) -> Optional[tuple]:
    async with _conn_or_fail().execute(sql, tuple(params)) as cur:
        return await cur.fetchone()


async def fetch_all(sql: str, params: Iterable[Any] = ()) -> list:
    async with _conn_or_fail().execute(sql, tuple(params)) as cur:
        return list(await cur.fetchall())


async def fetch_value(sql: str, params: Iterable[Any] = (), default: Any = None) -> Any:
    row = await fetch_one(sql, params)
    return row[0] if row else default


@asynccontextmanager
async def transaction() -> AsyncIterator[aiosqlite.Connection]:
    """Serialized write transaction: commit on success, rollback on error."""
    conn = _conn_or_fail()
    async with _write_lock:
        try:
            yield conn
            await conn.commit()
        except BaseException:
            await conn.rollback()
            raise


async def execute(sql: str, params: Iterable[Any] = ()) -> int:
    """Run one write statement in its own transaction; returns affected row count."""
    async with transaction() as conn:
        cur = await conn.execute(sql, tuple(params))
        count = cur.rowcount
        await cur.close()
        return count


async def get_meta(key: str) -> Optional[str]:
    return await fetch_value("SELECT value FROM meta WHERE key=?", (key,))


async def set_meta(key: str, value: str) -> None:
    await execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
