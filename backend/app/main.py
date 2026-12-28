from __future__ import annotations

import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api.global_discovery_routes import discovery_router
from app.api.routes import router
from app.api.v2_routes import v1_router
from app.core.config import get_settings
from app.core.database import SessionLocal, init_db
from app.services.durable_workflow import graceful_shutdown_workflows, recover_interrupted_workflows
from app.services.monitoring import record_error_event, record_request_latency
from app.services.seed import seed_defaults


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        init_db()
        with SessionLocal() as db:
            seed_defaults(db)
            recover_interrupted_workflows(db)
    except Exception as exc:
        print(f"[startup] DB initialization warning: {exc}")
    yield
    try:
        with SessionLocal() as db:
            graceful_shutdown_workflows(db)
    except Exception as exc:
        print(f"[shutdown] Graceful shutdown warning: {exc}")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, version=settings.app_version, lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def perf_and_error_middleware(request: Request, call_next):
        start = time.perf_counter()
        try:
            response = await call_next(request)
            if response.status_code >= 500:
                record_error_event()
            return response
        except Exception:
            record_error_event()
            raise
        finally:
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            record_request_latency(elapsed_ms)

    app.include_router(router)
    app.include_router(v1_router)
    app.include_router(discovery_router)

    frontend_dir = Path(__file__).resolve().parents[2] / "frontend"
    if frontend_dir.exists() and (frontend_dir / "index.html").exists():
        app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")
    else:
        @app.get("/")
        def root_status():
            return {
                "service": settings.app_name,
                "version": settings.app_version,
                "environment": settings.environment,
                "status": "ok",
                "health": "/api/ops/health",
                "docs": "/docs",
            }

    return app


app = create_app()
