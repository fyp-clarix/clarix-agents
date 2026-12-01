"""Read-only access to the backend database's ``agent`` views.

The connection uses a role granted SELECT on the ``agent`` schema only, so emails, phones, password hashes and
wallet keys are out of reach even by mistake. Nothing here writes: outputs go through the backend API.
"""

from typing import Any
from uuid import UUID

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from ..config import settings

_pool: AsyncConnectionPool | None = None


async def open_pool() -> None:
    global _pool
    url = settings().agent_database_url
    if url is None or _pool is not None:
        return
    _pool = AsyncConnectionPool(
        url.get_secret_value(), min_size=1, max_size=5, open=False, kwargs={"row_factory": dict_row}
    )
    await _pool.open()


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


async def fetch(sql: str, *params: Any) -> list[dict[str, Any]]:
    """Rows from the agent views. Always pass values as parameters, never in the SQL string."""
    if _pool is None:
        raise RuntimeError("AGENT_DATABASE_URL is not set")
    async with _pool.connection() as conn, conn.cursor() as cur:
        await cur.execute(sql, params)
        # Ids as plain strings, the way the API takes them (psycopg returns uuid.UUID).
        return [{k: str(v) if isinstance(v, UUID) else v for k, v in row.items()} for row in await cur.fetchall()]


async def fetch_one(sql: str, *params: Any) -> dict[str, Any] | None:
    rows = await fetch(sql, *params)
    return rows[0] if rows else None
