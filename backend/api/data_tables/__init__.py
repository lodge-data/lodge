"""DataTable branch and checkout route package."""

from backend.api.data_tables.branches import router as branches_router
from backend.api.data_tables.checkouts import router as checkouts_router

__all__ = ["branches_router", "checkouts_router"]
