"""FastAPI REST and Server-Sent Events (SSE) telemetry gateway for APMS (D3.5)."""

from apms.api.app import create_app

__all__ = ["create_app"]
