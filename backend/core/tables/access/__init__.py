"""Row and column access for data table reads.

Every viewer read of data-table rows resolves one :class:`TableAccessScope` from
the ambient principal and applies it beneath the read APIs in
``backend.core.tables``. See ``docs/auth/data-access.md`` (Data stored outside
Postgres).
"""

from backend.core.tables.access.files import (
    FileAccess,
    declare_access_column,
    file_access,
    summarize_frame,
    summarize_tuple_column,
)
from backend.core.tables.access.resolve import current_scope, system_scope
from backend.core.tables.access.scope import (
    ACCESS_TUPLE_COLUMN,
    FileDisposition,
    TableAccessScope,
    column_requirements,
)

__all__ = [
    "ACCESS_TUPLE_COLUMN",
    "FileAccess",
    "FileDisposition",
    "TableAccessScope",
    "column_requirements",
    "declare_access_column",
    "current_scope",
    "file_access",
    "summarize_frame",
    "summarize_tuple_column",
    "system_scope",
]
