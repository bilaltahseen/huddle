"""App factory and lifespan.

The job runner starts here and nowhere else — it needs the app's event loop, and
tying it to the lifespan is what guarantees interrupted jobs get recovered on
every start and that in-flight work is cancelled cleanly on shutdown.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.app import db
from api.app.config import get_settings
from api.app.errors import HuddleError
from api.app.jobs import JobRunner
from api.app.routes import health, jobs, meetings

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    await db.init_db()
    runner = JobRunner()
    await runner.start()
    app.state.jobs = runner
    try:
        yield
    finally:
        await runner.stop()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Huddle API",
        version="0.1.0",
        summary="Transcripts and recaps from meeting recordings.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(HuddleError)
    async def handle_huddle_error(_: Request, exc: HuddleError) -> JSONResponse:
        """Errors reach the user as a message they can act on.

        `detail` is for developers and is deliberately not shown to the user; it
        can contain provider internals.
        """
        if exc.detail:
            logging.getLogger(__name__).warning("%s | %s", exc.message, exc.detail)
        return JSONResponse(status_code=exc.status_code, content={"message": exc.message})

    for module in (health, meetings, jobs):
        app.include_router(module.router, prefix="/api")

    return app


app = create_app()
