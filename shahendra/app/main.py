import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.config import Settings, load_settings
from app.db.session import create_engine, create_sessionmaker
from app.modules.auth.routes import router as auth_router
from app.modules.auth.routes import seed_admin
from app.modules.dispatch.queue import JobQueue
from app.modules.dispatch.routes import router as offers_router
from app.modules.dispatch.service import Dispatcher
from app.modules.dispatch.worker import worker_loops
from app.modules.evals.routes import router as evals_router
from app.modules.locations.routes import router as locations_router
from app.modules.menu.routes import router as menu_router
from app.modules.orders.routes import router as orders_router
from app.modules.payments.routes import router as payments_router
from app.modules.support.routes import router as support_router
from app.modules.tracking.hub import Hub
from app.modules.tracking.routes import router as tracking_router
from app.redis.client import create_redis
from app.shared.errors import install_error_handlers
from app.shared.logging import RequestLogMiddleware, setup_logging
from app.shared.rate_limit import RateLimitMiddleware
from app.web import install_web


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    setup_logging(settings.log_level)
    engine = create_engine(settings.sqlalchemy_url, settings.db_pool_size)
    redis = create_redis(settings.redis_url)
    sessionmaker = create_sessionmaker(engine)
    queue = JobQueue(redis)
    hub = Hub(redis)
    dispatcher = Dispatcher(sessionmaker, redis, queue, settings)
    assistant = None
    if settings.anthropic_api_key:
        # Imported only when used: the SDK is by far the slowest and largest import.
        from app.modules.support.assistant import create_assistant

        assistant = create_assistant(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if settings.admin_email and settings.admin_password:
            async with sessionmaker() as db:
                await seed_admin(db, settings.admin_email, settings.admin_password)
        loops = [hub.run()]
        if settings.run_mode == "all":
            loops += worker_loops(dispatcher)
        tasks = [asyncio.ensure_future(loop) for loop in loops]
        yield
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if assistant:
            await assistant.client.close()
        await redis.aclose()
        await engine.dispose()

    app = FastAPI(
        title="Tomato Live",
        version="0.1.0",
        description="Order dispatch and live tracking. Money is in integer paise.",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = sessionmaker
    app.state.redis = redis
    app.state.queue = queue
    app.state.hub = hub
    app.state.dispatcher = dispatcher
    app.state.assistant = assistant

    if settings.rate_limits_enabled:
        app.add_middleware(RateLimitMiddleware, redis=redis, settings=settings)
    app.add_middleware(RequestLogMiddleware)  # added last, so it runs first and covers refusals too
    install_error_handlers(app)
    for router in (
        auth_router,
        orders_router,
        tracking_router,
        menu_router,
        payments_router,
        locations_router,
        offers_router,
        support_router,
    ):
        app.include_router(router)
    if settings.eval_hooks_enabled:
        app.include_router(evals_router)

    install_web(app, demo=settings.eval_hooks_enabled)

    @app.get("/healthz", tags=["ops"])
    async def healthz() -> JSONResponse:
        async def check_postgres() -> None:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))

        async def check_redis() -> None:
            await redis.ping()

        async def state(check: Any) -> str:
            try:
                async with asyncio.timeout(3):
                    await check()
                return "ok"
            except Exception:
                return "down"

        postgres_state, redis_state = await asyncio.gather(state(check_postgres), state(check_redis))
        healthy = postgres_state == redis_state == "ok"
        return JSONResponse(
            {"status": "ok" if healthy else "down", "postgres": postgres_state, "redis": redis_state},
            status_code=200 if healthy else 503,
        )

    app.openapi = lambda: _openapi(app)  # type: ignore[method-assign]
    return app


def _openapi(app: FastAPI) -> dict[str, Any]:
    """FastAPI documents its own 422 body for invalid input. We return 400 in our error format."""
    if app.openapi_schema:
        return app.openapi_schema
    spec = get_openapi(title=app.title, version=app.version, description=app.description, routes=app.routes)
    ours = {
        "description": "Invalid request",
        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ErrorBody"}}},
    }
    for path in spec["paths"].values():
        for operation in path.values():
            responses = operation["responses"]
            if "HTTPValidationError" in str(responses.get("422")):
                del responses["422"]
            if "requestBody" in operation or "parameters" in operation:
                responses.setdefault("400", ours)
    for name in ("HTTPValidationError", "ValidationError"):
        spec["components"]["schemas"].pop(name, None)
    app.openapi_schema = spec
    return spec
