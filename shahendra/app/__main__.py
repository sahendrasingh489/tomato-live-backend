import logging
import sys

import uvicorn

from app.config import load_settings

if __name__ == "__main__":
    settings = load_settings()
    workers = settings.web_concurrency
    if sys.platform == "win32" and workers > 1:
        # On Windows, uvicorn processes that share a port leave about 1 in 20 new connections
        # without an answer, even with an empty app. Linux does not have this problem.
        logging.warning("Running 1 process: WEB_CONCURRENCY above 1 is not reliable on Windows")
        workers = 1
    # Our own middleware logs requests, without query strings.
    # Live streams never finish on their own, so shutdown must not wait for them.
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        workers=workers,
        host="0.0.0.0",
        port=settings.port,
        access_log=False,
        log_config=None,
        timeout_graceful_shutdown=5,
        # Must outlast the 5 seconds between rider pings (the default is exactly 5) and the
        # 60 seconds a proxy keeps idle connections. Otherwise we hang up just as a request arrives.
        timeout_keep_alive=75,
    )
