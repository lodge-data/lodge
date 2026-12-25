"""Exact warehouse-file deletion using durable allocation and catalog ownership."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.tables.iceberg import table_identifier


def delete_allocated_warehouse_object(session: Session, obj: Mapping[str, Any]) -> bool:
    """False retains a competing publication and every byte it may reference."""
    from pyiceberg.io import load_file_io

    from backend.core.tables.iceberg import get_catalog
    from backend.workers.access_context import require_system_access

    require_system_access()
    from backend.modules.permissions.data_access.table_storage_cleanup import (
        references_complete,
    )

    # Missing references would make a live catalog's file look orphaned.
    if not references_complete(session):
        return False
    project = uuid.UUID(str(obj["project_id"]))
    target = uuid.UUID(str(obj.get("producer_table_id", obj.get("id"))))
    tenant = uuid.UUID(str(obj["tenant_id"])) if obj["tenant_id"] else None
    key = str(obj.get("object_key", obj.get("key")))
    registered = (
        session.execute(
            text(
                "SELECT * FROM lodge_private.table_storage_objects "
                "WHERE project_id=:p AND object_key=:key"
            ),
            {"p": project, "key": key},
        )
        .mappings()
        .one()
    )
    if registered["allocation_id"] is None or registered["storage_kind"] != "iceberg_file":
        raise PermissionError("Exact allocated warehouse object required")
    if session.scalar(
        text(
            "SELECT EXISTS(SELECT 1 FROM lodge_private.table_storage_objects o "
            "JOIN lodge_private.table_storage_references r USING(project_id,object_key) "
            "WHERE o.project_id=:p AND o.producer_table_id=:t AND o.storage_kind='iceberg_catalog')"
        ),
        {"p": project, "t": target},
    ):
        return False
    catalog = get_catalog()
    namespace, name = table_identifier(project, target, tenant_id=tenant)
    with catalog.engine.begin() as connection:
        params = {"catalog": catalog.name, "namespace": namespace, "table": name}
        current = connection.scalar(
            text(
                "SELECT metadata_location FROM iceberg_tables "
                "WHERE catalog_name=:catalog AND table_namespace=:namespace "
                "AND table_name=:table FOR UPDATE NOWAIT"
            ),
            params,
        )
        if current is not None:
            owned = session.scalar(
                text(
                    "SELECT EXISTS(SELECT 1 FROM lodge_private.table_storage_objects "
                    "WHERE allocation_id=:allocation AND object_key=:location "
                    "AND storage_kind='iceberg_file')"
                ),
                {"allocation": registered["allocation_id"], "location": current},
            )
            if not owned:
                return False
            removed = connection.scalar(
                text(
                    "DELETE FROM iceberg_tables WHERE catalog_name=:catalog "
                    "AND table_namespace=:namespace AND table_name=:table "
                    "AND metadata_location=:owned "
                    "RETURNING metadata_location"
                ),
                {**params, "owned": current},
            )
            if removed != current:
                raise RuntimeError("Allocated catalog ownership changed")
        io = load_file_io(properties=catalog.properties, location=key)
        try:
            io.delete(key)
        except FileNotFoundError:
            pass
    return True
