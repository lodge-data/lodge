"""Per-project narrative report builder.

See :mod:`backend.modules.reports.service` for CRUD + asset-ref
validation. The API lives in :mod:`backend.api.reports`.
"""

from backend.modules.reports.export import (
    build_asset_label_lookup,
    render_docx,
    render_pdf,
)
from backend.modules.reports.service import (
    InvalidAssetRefError,
    ReportNotFoundError,
    ReportVersionConflictError,
    create_report,
    delete_report,
    get_report,
    list_reports,
    update_report,
    validate_asset_refs,
)

__all__ = [
    "InvalidAssetRefError",
    "ReportNotFoundError",
    "ReportVersionConflictError",
    "build_asset_label_lookup",
    "create_report",
    "delete_report",
    "get_report",
    "list_reports",
    "render_docx",
    "render_pdf",
    "update_report",
    "validate_asset_refs",
]
