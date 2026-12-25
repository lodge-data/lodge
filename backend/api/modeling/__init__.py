"""Customer-facing model lifecycle API."""

from backend.api.modeling.capacity_routes import router as capacity_router
from backend.api.modeling.card_routes import router as card_router
from backend.api.modeling.compute_admin_routes import admin_router
from backend.api.modeling.publication_routes import router as publication_router
from backend.api.modeling.qualification_routes import router as qualification_router
from backend.api.modeling.routes import router
from backend.api.modeling.run_log_routes import router as run_log_router
from backend.api.modeling.runner_admin_routes import router as runner_admin_router
from backend.api.modeling.runner_install_routes import router as runner_install_router
from backend.api.modeling.runner_routes import router as runner_router
from backend.api.modeling.runtime_routes import admin_router as runtime_admin_router
from backend.api.modeling.runtime_routes import router as runtime_router
from backend.api.modeling.serving_admin_routes import router as serving_admin_router
from backend.api.modeling.serving_routes import router as serving_router
from backend.api.modeling.source_routes import router as source_router
from backend.api.modeling.studio_routes import router as studio_router
from backend.api.modeling.tracking_routes import router as tracking_router
from backend.api.modeling.version_routes import router as version_router

__all__ = [
    "admin_router",
    "capacity_router",
    "card_router",
    "router",
    "publication_router",
    "qualification_router",
    "run_log_router",
    "runner_admin_router",
    "runner_install_router",
    "runner_router",
    "version_router",
    "runtime_admin_router",
    "runtime_router",
    "serving_admin_router",
    "serving_router",
    "source_router",
    "studio_router",
    "tracking_router",
]
