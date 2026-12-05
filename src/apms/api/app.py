"""FastAPI application factory, lifespan resource management, and static UI serving (D3.5)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Engine

from apms.api.dependencies import APMSRuntimeState
from apms.api.routes import (
    clients_router,
    deliberations_router,
    evaluation_router,
    governance_router,
    system_router,
)
from apms.api.sse import TelemetryStreamHub, sse_router
from apms.config import Settings, get_settings
from apms.db.models import Base
from apms.db.session import create_db_engine, create_session_factory


def create_app(
    *,
    database_url: str | None = None,
    settings: Settings | None = None,
    engine: Engine | None = None,
    dataset_dir: Path = Path("datasets"),
    report_dir: Path = Path("reports"),
    frontend_dist_dir: Path = Path("src/frontend/dist"),
) -> FastAPI:
    """Construct the APMS FastAPI observability & telemetry gateway application."""
    cfg = get_settings() if settings is None else settings
    if database_url is not None and cfg.database_url != database_url:
        cfg = cfg.model_copy(update={"database_url": database_url})

    owns_engine = engine is None
    active_engine = create_db_engine(cfg.database_url) if engine is None else engine
    Base.metadata.create_all(active_engine)
    sf = create_session_factory(active_engine)

    runtime = APMSRuntimeState(
        engine=active_engine,
        session_factory=sf,
        settings=cfg,
        stream_hub=TelemetryStreamHub(),
        dataset_dir=dataset_dir,
        report_dir=report_dir,
        frontend_dist_dir=frontend_dist_dir,
        owns_engine=owns_engine,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if runtime.owns_engine:
                runtime.engine.dispose()

    app = FastAPI(
        title="APMS Observability & Telemetry Gateway",
        version="1.0.0",
        description=(
            "Read/telemetry REST and SSE API for the Autonomous Portfolio Management System. "
            "Exposes zero manual order submission or trade override endpoints."
        ),
        lifespan=lifespan,
    )
    app.state.apms_runtime = runtime

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    app.include_router(system_router)
    app.include_router(clients_router)
    app.include_router(deliberations_router)
    app.include_router(governance_router)
    app.include_router(evaluation_router)
    app.include_router(sse_router)

    # Serve compiled static React UI bundle when built (port 8000 single-container deployment).
    index_html = frontend_dist_dir / "index.html"
    if frontend_dist_dir.exists() and index_html.exists():
        assets_dir = frontend_dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa_index(full_path: str) -> FileResponse:
            if full_path.startswith("api/") or full_path == "api":
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API endpoint not found.")
            candidate = (frontend_dist_dir / full_path).resolve()
            root_resolved = frontend_dist_dir.resolve()
            if full_path and candidate.is_file() and root_resolved in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(index_html)

    return app


__all__ = ["create_app"]
