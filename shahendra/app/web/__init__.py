"""The web page: plain files, no build step. The page uses only the public API."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.responses import Response
from starlette.types import Scope

FILES = Path(__file__).parent

# Map pictures are the only thing loaded from another site. No inline scripts can run, so text
# typed by one user cannot become code on another user's screen.
CSP = (
    "default-src 'self'; img-src 'self' data: https://tile.openstreetmap.org; "
    "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)


class _Files(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        # Browsers may keep a copy but must ask if it changed, so a deploy shows up at once.
        response.headers["Cache-Control"] = "no-cache"
        return response


def install_web(app: FastAPI, demo: bool) -> None:
    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        headers = {"Content-Security-Policy": CSP, "Cache-Control": "no-cache"}
        return FileResponse(FILES / "index.html", headers=headers)

    @app.get("/ui/config", include_in_schema=False)
    async def config() -> dict[str, bool]:
        return {"demo": demo}

    app.mount("/ui", _Files(directory=FILES), name="ui")
