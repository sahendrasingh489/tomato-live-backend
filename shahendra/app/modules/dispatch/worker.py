"""Background loops. Each one survives any error, because Postgres still holds the work."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

from app.modules.dispatch.service import Dispatcher
from app.modules.locations.service import sweep_offline

log = logging.getLogger("app.worker")

IDLE_SECONDS = 0.1
SWEEP_SECONDS = 10


async def _every(seconds: float, action: Callable[[], Awaitable[object]], name: str) -> None:
    while True:
        try:
            await action()
        except Exception:
            log.exception("%s failed", name)
        await asyncio.sleep(seconds)


async def _run_jobs(dispatcher: Dispatcher) -> None:
    limit = dispatcher.settings.worker_concurrency
    running: set[asyncio.Task[None]] = set()

    async def run(job: str) -> None:
        try:
            await dispatcher.run_job(job)
        except Exception:
            log.exception("job failed", extra={"fields": {"job": job}})

    try:
        while True:
            jobs: list[str] = []
            try:
                jobs = await dispatcher.queue.take(limit - len(running))
            except Exception:
                log.exception("queue unavailable")
                await asyncio.sleep(1)
            for job in jobs:
                task = asyncio.create_task(run(job))
                running.add(task)
                task.add_done_callback(running.discard)
            if len(running) >= limit:
                await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
            elif not jobs:
                await asyncio.sleep(IDLE_SECONDS)
    finally:
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)


def worker_loops(dispatcher: Dispatcher) -> list[Coroutine[Any, Any, None]]:
    settings = dispatcher.settings
    return [
        _run_jobs(dispatcher),
        _every(settings.reconcile_interval_seconds, dispatcher.reconcile_in_turn, "reconciler"),
        _every(
            SWEEP_SECONDS,
            lambda: sweep_offline(dispatcher.redis, settings.offline_after_seconds),
            "offline sweep",
        ),
    ]
