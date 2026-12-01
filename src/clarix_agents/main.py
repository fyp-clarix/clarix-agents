"""The Clarix agents service: the copilot (called by the backend per turn) and the background orchestrator."""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

from fastapi import FastAPI

from .api.turns import router as turns_router
from .config import settings
from .data.db import close_pool, open_pool
from .orchestrator.dispatcher import listen

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    await open_pool()
    listener = asyncio.create_task(listen(settings().redis_url)) if settings().redis_url else None
    try:
        yield
    finally:
        if listener:
            listener.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await listener
        await close_pool()


app = FastAPI(title="Clarix agents", lifespan=lifespan, docs_url=None, redoc_url=None)
app.include_router(turns_router)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


def run() -> None:
    import uvicorn

    uvicorn.run("clarix_agents.main:app", host="127.0.0.1", port=settings().port)
