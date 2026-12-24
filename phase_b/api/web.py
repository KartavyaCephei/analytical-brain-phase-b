"""BLD-5, BLD-9: the served UI. An outer app with the API at /api and the built files of the frontend at /.

    app = create_web_app(serve.build_app(engine=engine, llm=llm))

Routing in the browser is by hash, so there is no fallback route. Without `frontend/dist` only the API is served."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from phase_b import config

DIST = config.ROOT / "frontend" / "dist"
# scripts and styles only from the same origin; style attributes stay (charts place their tooltips with them)
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; style-src-attr 'unsafe-inline'; img-src 'self' data:; "
                               "object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def create_web_app(api_app: FastAPI, dist: Path = DIST) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers.update(HEADERS)
        return response

    app.mount("/api", api_app)
    if Path(dist).is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True))
    return app
