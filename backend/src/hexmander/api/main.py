import math
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from arq import create_pool
from arq.connections import RedisSettings
from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

from hexmander.api import ws
from hexmander.api.routes import compare, plans, runs, scenarios, states
from hexmander.config import get_settings
from hexmander.db import make_pool


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    pool = make_pool()
    pool.open(wait=True)
    app.state.pool = pool
    app.state.arq = await create_pool(RedisSettings.from_dsn(get_settings().redis_url))
    yield
    await app.state.arq.aclose()
    pool.close()


app = FastAPI(title="Hexmander", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.include_router(states.router)
app.include_router(scenarios.router)
app.include_router(plans.router)
app.include_router(runs.router)
app.include_router(compare.router)
app.include_router(ws.router)


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    """FastAPI's 422, except that a NaN or Infinity echoed back as `input` is sent as text (JSON cannot carry it)."""
    errors = [
        {**e, "input": str(e["input"])} if isinstance(e.get("input"), float) and not math.isfinite(e["input"]) else e
        for e in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(errors)})


@app.get("/health")
def health() -> dict[str, str]:
    try:
        with app.state.pool.connection() as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        raise HTTPException(status_code=503, detail="database unavailable") from exc
    return {"status": "ok"}
