"""A GeoJSON feed could be ingested but never placed on a map.

A geo binding of kind "wkt" or "geojson" requires the property it names to be
geometry-typed. The mapping validator's accepted property types omitted
``geometry``, and the approval-time auto-create collapsed anything it did not
recognise to ``string`` -- which lands in ``value_text`` under an md5-hash
index and is structurally unqueryable. So a table column holding WKT or
GeoJSON had no route to a placeable property, even though the materializer
already knew how to write one.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import (
    PROPERTY_TYPE_GEOMETRY,
    PROPERTY_TYPES,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.tabular_mapping.approval.core import (
    _PROPERTY_TYPE_MAP_TO_DEFINITION,
)
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidationError,
    schema_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization.postprocessing import (
    _definition_value_type,
)
from backend.modules.ontology.tabular_mapping.validation.core import (
    validate_tabular_ontology_mapping,
)

pytestmark = pytest.mark.integration


def _table(db_session: Session, project: Project, columns: list[str]) -> DataTable:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="USGS earthquakes",
        pg_table_name=f"data_{uuid.uuid4().hex[:16]}",
        columns=[{"name": column, "type": "TEXT"} for column in columns],
        row_count=3,
        source_filename="usgs.json",
    )
    db_session.add(table)
    db_session.commit()
    db_session.refresh(table)
    return table


def _entity_type(db_session: Session, project: Project, name: str) -> None:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name.replace("_", " ").title(),
            properties=[],
        )
    )
    db_session.commit()


def _config(table: DataTable, property_type: str) -> dict:
    return {
        "entity_type": "natural_hazard",
        "display_name": "Natural Hazard",
        "aggregation": "row_per_entity",
        "identity_columns": ["id"],
        "name_column": "properties_place",
        "property_mappings": [
            {"property": "geometry", "column": "geometry", "type": property_type},
        ],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }


def test_geometry_is_a_valid_mapping_property_type(
    db_session: Session, project: Project
) -> None:
    _entity_type(db_session, project, "natural_hazard")
    table = _table(db_session, project, ["id", "properties_place", "geometry"])

    validation = validate_tabular_ontology_mapping(
        db_session,
        datatable=table,
        tenant_id=project.tenant_id,
        mapping_config=_config(table, "geometry"),
    )

    assert validation.property_mappings == [
        {"property": "geometry", "column": "geometry", "type": "geometry"}
    ]


def test_an_unknown_property_type_is_still_rejected(
    db_session: Session, project: Project
) -> None:
    """Widening the set must not turn it into a free-text field."""
    _entity_type(db_session, project, "natural_hazard")
    table = _table(db_session, project, ["id", "properties_place", "geometry"])

    with pytest.raises(MappingValidationError, match="type 'shape' is invalid"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=_config(table, "shape"),
        )


def test_geometry_survives_approval_auto_create_as_geometry() -> None:
    """Collapsing to 'string' here would leave the type declarable but unplaceable."""
    assert _PROPERTY_TYPE_MAP_TO_DEFINITION["geometry"] == PROPERTY_TYPE_GEOMETRY
    assert PROPERTY_TYPE_GEOMETRY in PROPERTY_TYPES


def test_geometry_survives_materialization_definition_typing() -> None:
    assert _definition_value_type("geometry") == PROPERTY_TYPE_GEOMETRY
