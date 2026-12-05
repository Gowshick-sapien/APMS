"""Shared FastAPI runtime state and SQLAlchemy session dependencies (D3.5)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, cast

from fastapi import Depends, Request
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from apms.api.sse import TelemetryStreamHub
from apms.config import Settings


@dataclass
class APMSRuntimeState:
    """Process-scoped runtime container bound to FastAPI `app.state.apms_runtime`."""

    engine: Engine
    session_factory: sessionmaker[Session]
    settings: Settings
    stream_hub: TelemetryStreamHub
    dataset_dir: Path
    report_dir: Path
    frontend_dist_dir: Path
    owns_engine: bool = True


def get_runtime(request: Request) -> APMSRuntimeState:
    """Retrieve APMSRuntimeState from app.state."""
    return cast(APMSRuntimeState, request.app.state.apms_runtime)


RuntimeDep = Annotated[APMSRuntimeState, Depends(get_runtime)]


def get_db(runtime: RuntimeDep) -> Iterator[Session]:
    """Yield a clean SQLAlchemy Session closed automatically after request handling."""
    db = runtime.session_factory()
    try:
        yield db
    finally:
        db.close()


DbDep = Annotated[Session, Depends(get_db)]

__all__ = ["APMSRuntimeState", "DbDep", "RuntimeDep", "get_db", "get_runtime"]
