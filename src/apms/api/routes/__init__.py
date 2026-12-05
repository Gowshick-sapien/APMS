"""Versioned REST API route modules for APMS Gateway."""

from apms.api.routes.clients import router as clients_router
from apms.api.routes.deliberations import router as deliberations_router
from apms.api.routes.evaluation import router as evaluation_router
from apms.api.routes.governance import router as governance_router
from apms.api.routes.system import router as system_router

__all__ = [
    "clients_router",
    "deliberations_router",
    "evaluation_router",
    "governance_router",
    "system_router",
]
