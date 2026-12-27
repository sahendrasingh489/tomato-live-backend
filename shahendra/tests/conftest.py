import asyncio
import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from typing import Any

import asyncpg
import httpx
import pytest
import uvicorn
from fastapi import FastAPI

from app.config import Settings
from app.main import create_app
from tests.helpers import Api

# Give parallel test runs different numbers: each run uses two Redis databases.
REDIS_DB = int(os.environ.get("TEST_REDIS_DB", "1"))
REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:56379")
ADMIN_URL = os.environ.get("TEST_ADMIN_URL", "postgresql://tomato:tomato@127.0.0.1:55432/tomato")
SETTINGS: dict[str, Any] = {
    "redis_url": f"{REDIS_URL}/{REDIS_DB}",
    "jwt_secret": "test-secret-test-secret-test-secret-00",
    "payment_webhook_secret": "whsec_aiopen_r2_test",
    "eval_hooks_enabled": True,
    "admin_email": "root@tomato.example",
    "admin_password": "admin-password",
    "log_level": "CRITICAL",
    # All tests share one address, so limits are on only in their own test.
    "rate_limits_enabled": False,
    # Tests never call the paid API, even if the developer has a key set.
    "anthropic_api_key": None,
}


async def _admin(statement: str) -> None:
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        await conn.execute(statement)
    finally:
        await conn.close()


@contextmanager
def temporary_database() -> Iterator[str]:
    """A new database, built by the real migrations."""
    name = f"tomato_test_{uuid.uuid4().hex[:8]}"
    url = f"{ADMIN_URL.rsplit('/', 1)[0]}/{name}"
    with asyncio.Runner() as runner:
        runner.run(_admin(f'CREATE DATABASE "{name}"'))
    env = os.environ | {k.upper(): str(v) for k, v in SETTINGS.items()} | {"DATABASE_URL": url}
    try:
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True)
        yield url
    finally:
        with asyncio.Runner() as runner:
            runner.run(_admin(f'DROP DATABASE "{name}" WITH (FORCE)'))


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    with temporary_database() as url:
        yield url


@pytest.fixture(scope="session")
async def app(database_url: str) -> AsyncIterator[FastAPI]:
    """No worker runs here, so each test decides exactly when jobs run."""
    app = create_app(Settings(_env_file=None, database_url=database_url, run_mode="api", **SETTINGS))
    await app.state.redis.flushdb()
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture(scope="session")
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
async def api(client: httpx.AsyncClient) -> Api:
    return Api(client, SETTINGS["payment_webhook_secret"])


@pytest.fixture
async def sql(database_url: str) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(database_url)
    yield conn
    await conn.close()


@pytest.fixture(scope="session")
def live_database_url() -> Iterator[str]:
    with temporary_database() as url:
        yield url


@asynccontextmanager
async def serve(app: FastAPI) -> AsyncIterator[str]:
    """A real server on a free port. The in-process client cannot read endless streams."""
    config = uvicorn.Config(app, port=0, log_config=None, access_log=False, timeout_graceful_shutdown=1)
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.02)
        assert not task.done(), "server failed to start"
    yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    server.should_exit = True
    await task


@pytest.fixture(scope="session")
async def live_app(live_database_url: str) -> AsyncIterator[FastAPI]:
    """Everything running, with short timers. Has its own database and Redis database."""
    settings = SETTINGS | {
        "redis_url": f"{REDIS_URL}/{REDIS_DB + 1}",
        "offer_timeout_seconds": 1,
        "reoffer_cooldown_seconds": 1,
        "reconcile_interval_seconds": 0.5,
        "heartbeat_seconds": 0.5,
    }
    app = create_app(Settings(_env_file=None, database_url=live_database_url, **settings))
    await app.state.redis.flushdb()
    yield app


@pytest.fixture(scope="session")
async def live(live_app: FastAPI) -> AsyncIterator[Api]:
    async with serve(live_app) as url, httpx.AsyncClient(base_url=url, timeout=15) as client:
        await asyncio.wait_for(live_app.state.hub.ready.wait(), 5)
        yield Api(client, SETTINGS["payment_webhook_secret"])
