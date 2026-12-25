"""One source row, many edges: the json_array relationship source format.

The motivating failure is a NOAA weather alert. It names the zones it covers
in a single ``affectedZones`` column holding a JSON array, and 296 of 306
active alerts carry no geometry at all, so that array is the only statement
the alert makes about where it applies. A scalar mapping matches the whole
array text against one zone identity and resolves nothing, which reads as a
feed with no targets rather than as a shape the product could not express.

These tests drive real materializations end to end and assert on the edges
that land, not on the helpers that computed them.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping as tabular_mapping
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import (
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.tests.support.row_stream_helpers import fake_open_row_stream

pytestmark = [
    pytest.mark.unit,
    pytest.mark.usefixtures("native_scratch_for_small_tests", "acting_admin"),
]

_ZONES = [
    {"zone_id": "WYZ110", "zone_name": "Teton County"},
    {"zone_id": "WYZ111", "zone_name": "Sublette County"},
    {"zone_id": "WYZ112", "zone_name": "Lincoln County"},
]


def _declare_types(session: Session, project: Project) -> None:
    for name in ("weather_alert", "weather_zone"):
        session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=name.replace("_", " ").title(),
                properties=[],
            )
        )
    session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="affects_zone",
            display_name="Affects Zone",
            from_entity_type="weather_alert",
            to_entity_type="weather_zone",
            cardinality="many_to_many",
        )
    )
    session.commit()


def _datatable(session: Session, project: Project, *, name: str, columns: list[str]) -> DataTable:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"test_{name.lower()}",
        source_path=f"test://{name.lower()}",
        source_filename=f"{name.lower()}.csv",
        columns=[{"name": column, "type": "TEXT"} for column in columns],
        row_count=1,
    )
    session.add(table)
    session.commit()
    return table


def _mapping(session: Session, table: DataTable, config: dict[str, Any]) -> TabularOntologyMapping:
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=str(config["display_name"]),
        schema_fingerprint=schema_fingerprint(table),
        mapping_config=config,
    )
    session.add(mapping)
    session.commit()
    return mapping


def _materialize(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    table: DataTable,
    rows: list[dict[str, Any]],
) -> Any:
    original = tabular_mapping.open_row_stream
    tabular_mapping.open_row_stream = fake_open_row_stream(rows)
    try:
        run = tabular_mapping.materialize_tabular_ontology_mapping(
            session,
            mapping=mapping,
            datatable=table,
            tenant_id=table.tenant_id,
            actor_id=session.get(Project, table.project_id).owner_id,
            allow_stale_schema=True,
        )
    finally:
        tabular_mapping.open_row_stream = original
    session.commit()
    return run


def _zone_mapping(session: Session, project: Project) -> TabularOntologyMapping:
    table = _datatable(session, project, name="Zones", columns=["zone_id", "zone_name"])
    mapping = _mapping(
        session,
        table,
        {
            "entity_type": "weather_zone",
            "display_name": "Weather Zone",
            "identity_columns": ["zone_id"],
            "name_column": "zone_name",
            "property_mappings": [],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(table),
            "aggregation": "row_per_entity",
        },
    )
    _materialize(session, mapping=mapping, table=table, rows=list(_ZONES))
    return mapping


def _alert_config(
    zone_mapping: TabularOntologyMapping,
    table: DataTable,
    *,
    source_value_format: str | None = "json_array",
    source_columns: list[str] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    relationship: dict[str, Any] = {
        "relationship_type": "affects_zone",
        "source_columns": source_columns or ["affected_zones"],
        "target_identity_columns": ["zone_id"],
        "target_mapping_id": str(zone_mapping.id),
        **(extra or {}),
    }
    if source_value_format is not None:
        relationship["source_value_format"] = source_value_format
    return {
        "entity_type": "weather_alert",
        "display_name": "Weather Alert",
        "identity_columns": ["alert_id"],
        "name_column": "event",
        "property_mappings": [],
        "relationship_mappings": [relationship],
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": "row_per_entity",
    }


def _alerts(
    session: Session,
    project: Project,
    *,
    rows: list[dict[str, Any]],
    source_value_format: str | None = "json_array",
) -> Any:
    zone_mapping = _zone_mapping(session, project)
    table = _datatable(
        session, project, name="Alerts", columns=["alert_id", "event", "affected_zones"]
    )
    mapping = _mapping(
        session,
        table,
        _alert_config(zone_mapping, table, source_value_format=source_value_format),
    )
    return _materialize(session, mapping=mapping, table=table, rows=rows)


def _edges(session: Session, project: Project) -> set[tuple[str, str]]:
    """Every affects_zone edge as (alert name, zone name)."""

    names = {
        entity.id: entity.canonical_name
        for entity in session.exec(select(Entity).where(col(Entity.project_id) == project.id)).all()
    }
    return {
        (names[edge.from_entity_id], names[edge.to_entity_id])
        for edge in session.exec(
            select(EntityRelationship).where(
                col(EntityRelationship.relationship_type) == "affects_zone"
            )
        ).all()
        if edge.from_entity_id in names and edge.to_entity_id in names
    }


def test_one_alert_naming_three_zones_becomes_three_edges(
    db_session: Session, project: Project
) -> None:
    _declare_types(db_session, project)
    run = _alerts(
        db_session,
        project,
        rows=[
            {
                "alert_id": "a1",
                "event": "High Wind Warning",
                "affected_zones": '["WYZ110","WYZ111","WYZ112"]',
            }
        ],
    )
    assert run.status == "completed", run.failures
    assert _edges(db_session, project) == {
        ("High Wind Warning", "Teton County"),
        ("High Wind Warning", "Sublette County"),
        ("High Wind Warning", "Lincoln County"),
    }


def test_a_scalar_mapping_over_the_same_column_resolves_nothing(
    db_session: Session, project: Project
) -> None:
    # The state of the world before this feature, pinned so the fan-out is
    # demonstrably what changed rather than some incidental fix.
    _declare_types(db_session, project)
    run = _alerts(
        db_session,
        project,
        rows=[
            {
                "alert_id": "a1",
                "event": "High Wind Warning",
                "affected_zones": '["WYZ110","WYZ111","WYZ112"]',
            }
        ],
        source_value_format=None,
    )
    assert run.status == "completed", run.failures
    assert _edges(db_session, project) == set()


def test_empty_null_and_absent_arrays_produce_no_edges_and_no_failures(
    db_session: Session, project: Project
) -> None:
    _declare_types(db_session, project)
    run = _alerts(
        db_session,
        project,
        rows=[
            {"alert_id": "a1", "event": "Empty", "affected_zones": "[]"},
            {"alert_id": "a2", "event": "Null", "affected_zones": None},
            {"alert_id": "a3", "event": "Blank", "affected_zones": "   "},
            {"alert_id": "a4", "event": "JsonNull", "affected_zones": "null"},
        ],
    )
    assert run.status == "completed", run.failures
    assert run.failed_row_count == 0
    assert _edges(db_session, project) == set()


def test_a_repeated_zone_in_one_array_is_one_edge(db_session: Session, project: Project) -> None:
    _declare_types(db_session, project)
    run = _alerts(
        db_session,
        project,
        rows=[
            {
                "alert_id": "a1",
                "event": "Flood Warning",
                "affected_zones": '["WYZ110","WYZ110","WYZ111"]',
            }
        ],
    )
    assert run.status == "completed", run.failures
    assert _edges(db_session, project) == {
        ("Flood Warning", "Teton County"),
        ("Flood Warning", "Sublette County"),
    }


def test_unknown_zones_are_skipped_while_known_ones_still_land(
    db_session: Session, project: Project
) -> None:
    _declare_types(db_session, project)
    run = _alerts(
        db_session,
        project,
        rows=[
            {
                "alert_id": "a1",
                "event": "Gale Warning",
                "affected_zones": '["WYZ110","PKZ772","WYZ112"]',
            }
        ],
    )
    assert run.status == "completed", run.failures
    assert _edges(db_session, project) == {
        ("Gale Warning", "Teton County"),
        ("Gale Warning", "Lincoln County"),
    }


def test_an_unreadable_array_is_a_counted_row_failure_not_a_dead_run(
    db_session: Session, project: Project
) -> None:
    _declare_types(db_session, project)
    run = _alerts(
        db_session,
        project,
        rows=[
            {"alert_id": "a1", "event": "Good", "affected_zones": '["WYZ110"]'},
            {"alert_id": "a2", "event": "Object", "affected_zones": '{"UGC":["WYZ111"]}'},
            {"alert_id": "a3", "event": "Garbage", "affected_zones": "WYZ112"},
            {"alert_id": "a4", "event": "AlsoGood", "affected_zones": '["WYZ112"]'},
        ],
    )
    # Bad rows are reported, not fatal: the run reaches a terminal state that
    # says some rows failed rather than losing the whole materialization.
    assert run.status == "completed_with_errors", run.failures
    assert run.failed_row_count == 2
    reported = " ".join(str(failure) for failure in run.failures)
    assert "affected_zones" in reported
    assert "json_array" in reported
    # The rows are named by index and shape, never by their contents.
    assert "WYZ111" not in reported
    assert "WYZ112" not in reported
    # The readable rows on either side of the bad ones still produced edges.
    assert _edges(db_session, project) == {
        ("Good", "Teton County"),
        ("AlsoGood", "Lincoln County"),
    }


def test_several_alerts_fan_independently(db_session: Session, project: Project) -> None:
    _declare_types(db_session, project)
    run = _alerts(
        db_session,
        project,
        rows=[
            {"alert_id": "a1", "event": "One", "affected_zones": '["WYZ110","WYZ111"]'},
            {"alert_id": "a2", "event": "Two", "affected_zones": '["WYZ112"]'},
            {"alert_id": "a3", "event": "Three", "affected_zones": "[]"},
        ],
    )
    assert run.status == "completed", run.failures
    assert _edges(db_session, project) == {
        ("One", "Teton County"),
        ("One", "Sublette County"),
        ("Two", "Lincoln County"),
    }


def test_rematerializing_the_same_rows_does_not_multiply_edges(
    db_session: Session, project: Project
) -> None:
    _declare_types(db_session, project)
    zone_mapping = _zone_mapping(db_session, project)
    table = _datatable(
        db_session, project, name="Alerts", columns=["alert_id", "event", "affected_zones"]
    )
    mapping = _mapping(db_session, table, _alert_config(zone_mapping, table))
    rows = [{"alert_id": "a1", "event": "Wind", "affected_zones": '["WYZ110","WYZ111"]'}]
    first = _materialize(db_session, mapping=mapping, table=table, rows=rows)
    assert first.status == "completed", first.failures
    second = _materialize(db_session, mapping=mapping, table=table, rows=rows)
    assert second.status == "completed", second.failures
    assert _edges(db_session, project) == {
        ("Wind", "Teton County"),
        ("Wind", "Sublette County"),
    }


def test_shrinking_an_array_removes_the_edge_it_no_longer_names(
    db_session: Session, project: Project
) -> None:
    _declare_types(db_session, project)
    zone_mapping = _zone_mapping(db_session, project)
    table = _datatable(
        db_session, project, name="Alerts", columns=["alert_id", "event", "affected_zones"]
    )
    mapping = _mapping(db_session, table, _alert_config(zone_mapping, table))
    _materialize(
        db_session,
        mapping=mapping,
        table=table,
        rows=[{"alert_id": "a1", "event": "Wind", "affected_zones": '["WYZ110","WYZ111"]'}],
    )
    assert len(_edges(db_session, project)) == 2
    _materialize(
        db_session,
        mapping=mapping,
        table=table,
        rows=[{"alert_id": "a1", "event": "Wind", "affected_zones": '["WYZ110"]'}],
    )
    assert _edges(db_session, project) == {("Wind", "Teton County")}


# --- validation -------------------------------------------------------------


def _validate(session: Session, project: Project, **kwargs: Any) -> None:
    zone_mapping = _zone_mapping(session, project)
    table = _datatable(
        session,
        project,
        name="Alerts",
        columns=["alert_id", "event", "affected_zones", "state"],
    )
    tabular_mapping.validate_tabular_ontology_mapping(
        session,
        datatable=table,
        tenant_id=table.tenant_id,
        mapping_config=_alert_config(zone_mapping, table, **kwargs),
        allow_stale_schema=True,
    )


def test_a_composite_source_cannot_fan_out(db_session: Session, project: Project) -> None:
    _declare_types(db_session, project)
    with pytest.raises(MappingValidationError, match="exactly one source column"):
        _validate(
            db_session,
            project,
            source_columns=["affected_zones", "state"],
        )


def test_a_typo_in_the_format_is_rejected_rather_than_read_as_scalar(
    db_session: Session, project: Project
) -> None:
    _declare_types(db_session, project)
    with pytest.raises(MappingValidationError, match="must be one of"):
        _validate(db_session, project, source_value_format="jsonarray")


def test_the_join_table_form_cannot_also_fan_out(db_session: Session, project: Project) -> None:
    _declare_types(db_session, project)
    join_table = _datatable(db_session, project, name="Membership", columns=["alert_id", "zone_id"])
    with pytest.raises(MappingValidationError, match="join-table form"):
        _validate(
            db_session,
            project,
            extra={
                "join_table_id": str(join_table.id),
                "join_source_columns": ["alert_id"],
                "join_target_columns": ["zone_id"],
            },
        )
