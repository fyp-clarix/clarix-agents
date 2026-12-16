"""The Clarix agents service: the copilot (turns and nudges, called by the backend) and the background orchestrator."""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

from fastapi import FastAPI

from .api.nudges import router as nudges_router
from .api.turns import router as turns_router
from .config import settings
from .data.db import close_pool, open_pool
from .orchestrator import agents
from .orchestrator.dispatcher import dispatcher, listen

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("clarix")


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    await open_pool()
    tasks: list[asyncio.Task] = []
    # The background agents read the agent views and hear the backend on Redis; without either they stay off and
    # the copilot still works.
    if settings().redis_url and settings().agent_database_url:
        agents.register(dispatcher)
        tasks = [asyncio.create_task(listen(settings().redis_url)), asyncio.create_task(agents.follow_up_timer())]
    else:
        log.info("Background agents off: they need REDIS_URL and AGENT_DATABASE_URL")
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await close_pool()


app = FastAPI(title="Clarix agents", lifespan=lifespan, docs_url=None, redoc_url=None)
app.include_router(turns_router)
app.include_router(nudges_router)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


def run() -> None:
    import uvicorn

    uvicorn.run("clarix_agents.main:app", host="127.0.0.1", port=settings().port)
