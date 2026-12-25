"""Apache Iceberg storage engine for DataTables (foundation).

This package holds the building blocks for the Iceberg write/read path:

- :mod:`catalog` — the PyIceberg ``SqlCatalog`` on the existing Postgres.
- :mod:`fileio` — warehouse location + FileIO properties from object-storage
  settings.
- :mod:`identity` — the stable DataTable -> Iceberg ``(namespace, table)`` map.
- :mod:`schema_map` — Lodge <-> PyArrow <-> Iceberg type mapping.

It is dormant unless ``iceberg_enabled`` is set. Importing the package has no
side effects and does not import PyIceberg (the catalog imports it lazily on
first use).
"""

from backend.core.tables.iceberg.catalog import IcebergNotEnabledError, get_catalog
from backend.core.tables.iceberg.fileio import (
    IcebergStorageConfigError,
    build_catalog_properties,
    warehouse_location,
)
from backend.core.tables.iceberg.identity import (
    table_identifier,
    table_name,
    table_namespace,
)
from backend.core.tables.iceberg.schema_map import (
    arrow_schema_from_columns,
    arrow_type_for,
    dataframe_to_arrow,
)

__all__ = [
    "IcebergNotEnabledError",
    "IcebergStorageConfigError",
    "arrow_schema_from_columns",
    "arrow_type_for",
    "build_catalog_properties",
    "dataframe_to_arrow",
    "get_catalog",
    "table_identifier",
    "table_name",
    "table_namespace",
    "warehouse_location",
]
