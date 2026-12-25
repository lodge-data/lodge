"""Set-based stale-property purge keeps the ORM path's exact semantics.

The purge in ``property_purge.purge_stale_entity_properties`` was rewritten from a
per-entity ORM loop into two SQL statements. These tests pin the behaviors the
old loop guaranteed: only sole-contributor entities are purged, action-owned
keys survive per entity (never via a sibling), ownership precedence is
re-asserted source -> action writeback -> human override, and raw SQL sees the
same branch scoping the ORM hook injected (entity_profiles and
entity_document_contributions are EXACT-scoped).
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping as tabular_mapping
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.modules.ontology.timeseries.native_shadow import SHADOW_MARKER
from backend.tests.support.row_stream_helpers import fake_open_row_stream

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


def test_stale_keys_are_purged_while_declared_and_tabular_survive(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _player_table_and_mapping(db_session, project, ["jersey", "height"])
    _materialize(
        db_session,
        mapping=mapping,
        table=table,
        rows=[{"player_id": "P1", "player_name": "Alpha", "jersey": "9", "height": "180"}],
    )
    entity = _the_player(db_session, project)
    assert entity.properties is not None
    assert entity.properties.get("height") == "180"

    _redeclare_properties(db_session, mapping, table, ["jersey"])
    _materialize(
        db_session,
        mapping=mapping,
        table=table,
        rows=[{"player_id": "P1", "player_name": "Alpha", "jersey": "9", "height": "180"}],
    )

    db_session.expire_all()
    entity = _the_player(db_session, project)
    assert entity.properties is not None
    assert "height" not in entity.properties
    assert entity.properties.get("jersey") == "9"
    assert "_tabular" in entity.properties


def test_action_owned_keys_survive_only_on_their_own_entity(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _player_table_and_mapping(db_session, project, ["jersey", "review_status"])
    rows = [
        {"player_id": "P1", "player_name": "Owned", "jersey": "1", "review_status": "stale"},
        {"player_id": "P2", "player_name": "Sibling", "jersey": "2", "review_status": "stale"},
    ]
    _materialize(db_session, mapping=mapping, table=table, rows=rows)
    owned = _player_named(db_session, project, "Owned")
    _add_profile(
        db_session,
        project,
        owned,
        action_writeback={"properties": {"review_status": "approved"}},
    )

    _redeclare_properties(db_session, mapping, table, ["jersey"])
    _materialize(db_session, mapping=mapping, table=table, rows=rows)

    db_session.expire_all()
    owned = _player_named(db_session, project, "Owned")
    sibling = _player_named(db_session, project, "Sibling")
    # The owned key survives the purge AND carries the action's value (the
    # overlay re-asserts it over whatever the source last wrote).
    assert (owned.properties or {}).get("review_status") == "approved"
    # One entity's owned key must not keep the sibling's stale key alive.
    assert "review_status" not in (sibling.properties or {})


def test_ownership_precedence_is_source_then_action_then_human(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _player_table_and_mapping(db_session, project, ["jersey", "position"])
    rows = [
        {"player_id": "P1", "player_name": "Alpha", "jersey": "9", "position": "guard"},
    ]
    _materialize(db_session, mapping=mapping, table=table, rows=rows)
    entity = _the_player(db_session, project)
    _add_profile(
        db_session,
        project,
        entity,
        action_writeback={"properties": {"jersey": "10", "position": "forward"}},
        user_overrides={"properties": {"position": "center"}},
    )

    # Re-running merges the source values over properties again; the overlay
    # must then win them back in precedence order.
    _materialize(db_session, mapping=mapping, table=table, rows=rows)

    db_session.expire_all()
    entity = _the_player(db_session, project)
    properties = entity.properties or {}
    assert properties.get("jersey") == "10"  # action beats source
    assert properties.get("position") == "center"  # human beats action


def test_a_value_shown_from_dated_history_outlives_an_older_layer_value(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _player_table_and_mapping(db_session, project, ["jersey"])
    rows = [{"player_id": "P1", "player_name": "Alpha", "jersey": "9"}]
    _materialize(db_session, mapping=mapping, table=table, rows=rows)
    entity = _the_player(db_session, project)
    entity.properties = {**entity.properties, "rate": 12, SHADOW_MARKER: ["rate"]}
    db_session.add(entity)
    _add_profile(
        db_session,
        project,
        entity,
        action_writeback={"properties": {"rate": 10}},
        user_overrides={"properties": {"rate": 11}},
    )

    _materialize(db_session, mapping=mapping, table=table, rows=rows)

    db_session.expire_all()
    assert _the_player(db_session, project).properties["rate"] == 12


def test_entities_with_other_contributions_are_left_alone(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _player_table_and_mapping(db_session, project, ["jersey", "height"])
    rows = [
        {"player_id": "P1", "player_name": "Documented", "jersey": "1", "height": "180"},
        {"player_id": "P2", "player_name": "Sole", "jersey": "2", "height": "185"},
    ]
    _materialize(db_session, mapping=mapping, table=table, rows=rows)
    documented = _player_named(db_session, project, "Documented")
    doc = Document(
        title="scouting-report",
        source_path="/probe/scouting-report",
        mime_type="text/plain",
        project_id=project.id,
        chunk_count=0,
        processing_status="complete",
    )
    db_session.add(doc)
    db_session.flush()
    db_session.add(
        EntityDocumentContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            document_id=doc.id,
            entity_id=documented.id,
            mention_count=1,
        )
    )
    db_session.commit()

    _redeclare_properties(db_session, mapping, table, ["jersey"])
    _materialize(db_session, mapping=mapping, table=table, rows=rows)

    db_session.expire_all()
    documented = _player_named(db_session, project, "Documented")
    sole = _player_named(db_session, project, "Sole")
    # A document also contributed to this entity, so the tabular purge must
    # not decide which of its keys are stale.
    assert (documented.properties or {}).get("height") == "180"
    assert "height" not in (sole.properties or {})


def test_branch_run_does_not_see_main_scoped_profiles(
    db_session: Session,
    project: Project,
) -> None:
    """entity_profiles is EXACT-scoped: a Main profile is invisible in-branch.

    The old ORM reads got that filter from the select hook; the raw SQL must
    restate it, or a Main profile's action-owned key would survive a branch
    purge the ORM path would have applied.
    """
    table, mapping = _player_table_and_mapping(db_session, project, ["jersey", "review_status"])
    rows = [
        {"player_id": "P1", "player_name": "Alpha", "jersey": "9", "review_status": "pending"},
    ]
    _materialize(db_session, mapping=mapping, table=table, rows=rows)
    main_entity = _the_player(db_session, project)
    _add_profile(
        db_session,
        project,
        main_entity,
        action_writeback={"properties": {"review_status": "approved"}},
    )

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Purge scope branch",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()

    _redeclare_properties(db_session, mapping, table, ["jersey"])
    with project_branch_scope(branch.id):
        _materialize(db_session, mapping=mapping, table=table, rows=rows)
        working = _the_player(db_session, project)
        working_properties = dict(working.properties or {})

    # In-branch, the Main profile does not exist, so the key is stale there.
    assert "review_status" not in working_properties
    # The Main row keeps both its value and its (Main-scoped) profile claim.
    db_session.expire_all()
    untouched = db_session.scalars(
        select(Entity)
        .where(col(Entity.id) == main_entity.id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert (untouched.properties or {}).get("review_status") == "pending"


def _the_player(session: Session, project: Project) -> Entity:
    return session.scalars(
        select(Entity).where(
            col(Entity.project_id) == project.id,
            col(Entity.entity_type) == "player",
        )
    ).one()


def _player_named(session: Session, project: Project, name: str) -> Entity:
    return session.scalars(
        select(Entity).where(
            col(Entity.project_id) == project.id,
            col(Entity.entity_type) == "player",
            col(Entity.canonical_name) == name,
        )
    ).one()


def _add_profile(
    session: Session,
    project: Project,
    entity: Entity,
    *,
    action_writeback: dict[str, Any] | None = None,
    user_overrides: dict[str, Any] | None = None,
) -> None:
    # Materialization already created this entity's profile; the test writes
    # the governed-operation and human claims onto that existing row.
    profile = session.scalars(
        select(EntityProfile).where(col(EntityProfile.entity_id) == entity.id)
    ).one_or_none()
    if profile is None:
        profile = EntityProfile(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            display_name=entity.canonical_name,
            source_fingerprint=uuid.uuid4().hex,
        )
    profile.action_writeback = action_writeback or {}
    profile.user_overrides = user_overrides or {}
    session.add(profile)
    session.commit()


def _property_columns(properties: list[str]) -> list[dict[str, str]]:
    return [{"name": name, "type": "TEXT"} for name in properties]


def _player_table_and_mapping(
    session: Session,
    project: Project,
    properties: list[str],
) -> tuple[DataTable, TabularOntologyMapping]:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="player",
            display_name="Player",
            properties=[],
        )
    )
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Players",
        pg_table_name="test_purge_players",
        source_path="test://purge/players",
        source_filename="players.csv",
        columns=[
            {"name": "player_id", "type": "TEXT"},
            {"name": "player_name", "type": "TEXT"},
            *_property_columns(properties),
        ],
        row_count=1,
    )
    session.add(table)
    session.commit()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Player",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={
            "entity_type": "player",
            "display_name": "Player",
            "identity_columns": ["player_id"],
            "name_column": "player_name",
            "property_mappings": [{"property": name, "column": name} for name in properties],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(table),
            "aggregation": "row_per_entity",
        },
    )
    session.add(mapping)
    session.commit()
    return table, mapping


def _redeclare_properties(
    session: Session,
    mapping: TabularOntologyMapping,
    table: DataTable,
    properties: list[str],
) -> None:
    mapping.mapping_config = {
        **mapping.mapping_config,
        "property_mappings": [{"property": name, "column": name} for name in properties],
        "schema_fingerprint": schema_fingerprint(table),
    }
    session.add(mapping)
    session.commit()


def _materialize(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    table: DataTable,
    rows: list[dict[str, Any]],
) -> None:

    original_read_rows = tabular_mapping.open_row_stream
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
        tabular_mapping.open_row_stream = original_read_rows
    session.commit()
    assert run.status == "completed", run.failures


def test_properties_the_type_declares_survive_a_mapping_that_never_wrote_them(
    db_session: Session,
    project: Project,
) -> None:
    """A country's instability score comes from a model, not the countries
    feed; refreshing the feed must not erase it. Only keys neither the
    mapping nor the type declares are stale."""
    table, mapping = _player_table_and_mapping(db_session, project, ["jersey"])
    definition = db_session.exec(
        select(EntityTypeDefinition).where(col(EntityTypeDefinition.name) == "player")
    ).one()
    definition.properties = [
        {"name": "jersey", "type": "string"},
        {"name": "form_score", "type": "number"},
    ]
    db_session.add(definition)
    db_session.commit()
    _materialize(
        db_session,
        mapping=mapping,
        table=table,
        rows=[{"player_id": "P1", "player_name": "Alpha", "jersey": "9"}],
    )
    entity = _the_player(db_session, project)
    entity.properties = {**(entity.properties or {}), "form_score": 0.71, "scratch": "x"}
    db_session.add(entity)
    db_session.commit()

    _materialize(
        db_session,
        mapping=mapping,
        table=table,
        rows=[{"player_id": "P1", "player_name": "Alpha", "jersey": "10"}],
    )

    db_session.expire_all()
    entity = _the_player(db_session, project)
    assert entity.properties is not None
    assert entity.properties.get("jersey") == "10"
    assert entity.properties.get("form_score") == 0.71
    assert "scratch" not in entity.properties


def _writeback_provenance(
    session: Session, project: Project, entity: Entity, name: str, *, status: str = "active"
) -> None:
    session.add(
        OntologyPropertyProvenance(
            tenant_id=project.tenant_id,
            project_id=project.id,
            target_kind="entity_property",
            entity_id=entity.id,
            property_name=name,
            value_fingerprint=uuid.uuid4().hex,
            value_type="number",
            source_kind="workflow_automation",
            source_id=uuid.uuid4(),
            projector_id=f"property_writeback:wb_{name}",
            status=status,
        )
    )
    session.commit()


def test_a_value_another_writer_sourced_survives_a_mapping_rerun(
    db_session: Session,
    project: Project,
) -> None:
    """A pipeline's property writeback declares its property on the project,
    not the type, and records its own provenance. A rerun of the feed must
    not erase it. A key whose source was retired is stale again."""
    table, mapping = _player_table_and_mapping(db_session, project, ["jersey"])
    _materialize(
        db_session,
        mapping=mapping,
        table=table,
        rows=[{"player_id": "P1", "player_name": "Alpha", "jersey": "9"}],
    )
    entity = _the_player(db_session, project)
    entity.properties = {
        **(entity.properties or {}),
        "load_mw": 12.5,
        "retired_score": 3,
        "scratch": "x",
    }
    db_session.add(entity)
    db_session.commit()
    _writeback_provenance(db_session, project, entity, "load_mw")
    _writeback_provenance(db_session, project, entity, "retired_score", status="superseded")

    _materialize(
        db_session,
        mapping=mapping,
        table=table,
        rows=[{"player_id": "P1", "player_name": "Alpha", "jersey": "10"}],
    )

    db_session.expire_all()
    entity = _the_player(db_session, project)
    assert entity.properties is not None
    assert entity.properties.get("jersey") == "10"
    assert entity.properties.get("load_mw") == 12.5
    assert "retired_score" not in entity.properties
    assert "scratch" not in entity.properties
