"""Schema choices for access editors; never scan record values."""

import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.modules.permissions.data_access.record_source import live_filter


def field_options(session: Session, project_id: uuid.UUID) -> dict[str, list[dict[str, Any]]]:
    properties: dict[str, dict[str, Any]] = {}
    types: list[dict[str, Any]] = []
    relationships: list[dict[str, Any]] = []

    def add(item: Mapping[str, Any]) -> None:
        name = item.get("name")
        if not isinstance(name, str) or not name:
            return
        entry = properties.setdefault(
            name, {"id": name, "name": item.get("display_name") or name, "values": []}
        )
        for value in item.get("enum_values") or []:
            if isinstance(value, (str, int, float, bool)) and value not in entry["values"]:
                entry["values"].append(value)

    for row in session.execute(
        text(
            "SELECT columns FROM data_tables t WHERE project_id=:p"
            + live_filter(session, "data_tables")
        ),
        {"p": project_id},
    ):
        for column in row.columns or []:
            if isinstance(column, dict) and not is_internal_column(str(column.get("name", ""))):
                add(column)
    for table, choices in [
        ("entity_type_definitions", types),
        ("relationship_type_definitions", relationships),
    ]:
        for row in session.execute(
            text(
                f"SELECT name,display_name,properties FROM {table} t WHERE project_id=:p "
                f"AND deprecated_at IS NULL AND {main_owned_sql('t', table=table)}"
            ),
            {"p": project_id},
        ):
            choices.append({"id": row.name, "name": row.display_name or row.name})
            for prop in row.properties or []:
                if isinstance(prop, dict):
                    add(prop)
    property_scope = main_owned_sql("t", table="ontology_property_definitions")
    for definition in session.execute(
        text(
            "SELECT name,display_name,enum_values FROM ontology_property_definitions t "
            f"WHERE project_id=:p AND deprecated_at IS NULL AND {property_scope}"
        ),
        {"p": project_id},
    ).mappings():
        add(dict(definition))
    return {
        "properties": sorted(properties.values(), key=lambda item: item["id"]),
        "record_types": types + relationships,
        "relationships": relationships,
    }
