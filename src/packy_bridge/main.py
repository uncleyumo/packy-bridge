from __future__ import annotations

import argparse
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .admin import add_session_middleware
from .admin import router as admin_router
from .config import ConfigStore, config_path_from_env
from .gateway import router as gateway_router
from .litellm_runtime import LiteLLMRuntime
from .testing import TestRunner

BASE_DIR = Path(__file__).resolve().parent


def create_app(config_path: str | Path | None = None) -> FastAPI:
    store = ConfigStore(config_path or config_path_from_env())
    config = store.load_sync()
    config.validate_ready()
    runtime = LiteLLMRuntime(config, store.path.parent)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.config = config
        app.state.config_store = store
        app.state.runtime = runtime
        app.state.http_client = httpx.AsyncClient(timeout=config.server.request_timeout_seconds)
        app.state.templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
        app.state.test_runner = TestRunner(app)
        await runtime.start()
        try:
            yield
        finally:
            await app.state.http_client.aclose()
            await runtime.stop()

    app = FastAPI(title="Packy Bridge", version="0.1.0", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=str(BASE_DIR.parents[1] / "static")), name="static")
    add_session_middleware(app, config.admin.session_secret)
    app.include_router(gateway_router)
    app.include_router(admin_router)

    @app.get("/", include_in_schema=False)
    async def root():
        from fastapi.responses import RedirectResponse
        return RedirectResponse("/admin", status_code=307)

    return app


def run() -> None:
    parser = argparse.ArgumentParser(description="Packy Bridge")
    parser.add_argument("--config", default=None, help="Path to config.yaml")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args()
    selected = create_app(args.config or config_path_from_env())
    loaded = ConfigStore(args.config or config_path_from_env()).load_sync()
    uvicorn.run(selected, host=args.host or loaded.server.host, port=args.port or loaded.server.port)
