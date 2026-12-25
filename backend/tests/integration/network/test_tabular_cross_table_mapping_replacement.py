"""A model upgrade's mapping on a new output table refreshes the old entities in place."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping.materialization.rows as row_loop
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
)
from backend.modules.ontology.tabular_mapping.materialization.target_mapping_lookup import (
    lookup_target_mapping,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    MappingValidationError,
    _columns,
    _datatable,
    _patch_rows,
    _proposal,
    _seed_ontology,
    approve_tabular_ontology_proposal,
    materialize_tabular_ontology_mapping,
    schema_fingerprint,
)


def _possession_config(table: DataTable, **extra: Any) -> dict[str, Any]:
    return {
        "entity_type": "possession",
        "display_name": "Possessions",
        "identity_columns": ["possession_key"],
        "name_column": "label",
        "property_mappings": [
            {"property": "outcome", "column": "outcome", "type": "string"},
            {"property": "model_version", "column": "model_version", "type": "string"},
        ],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
        **extra,
    }


def _possession_table(session: Session, project: Project, name: str) -> DataTable:
    return _datatable(
        session,
        project,
        name=name,
        columns=_columns("possession_key", "label", "outcome", "model_version"),
        pk_columns=["possession_key"],
        row_count=3,
    )


def _row(key: str, outcome: str, version: str) -> dict[str, str]:
    return {
        "possession_key": key,
        "label": f"Possession {key}",
        "outcome": outcome,
        "model_version": version,
    }


def _approve(
    session: Session, project: Project, table: DataTable, config: dict[str, Any]
) -> TabularOntologyMapping:
    return approve_tabular_ontology_proposal(
        session,
        proposal=_proposal(session, table, config),
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )


def _materialize(
    session: Session, project: Project, mapping: TabularOntologyMapping, table: DataTable
) -> None:
    run = materialize_tabular_ontology_mapping(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert run.status == "completed", run.failures


def _possessions(session: Session, project: Project) -> dict[str, Entity]:
    session.expire_all()
    entities = session.scalars(
        select(Entity).where(
            col(Entity.project_id) == project.id, col(Entity.entity_type) == "possession"
        )
    ).all()
    by_key: dict[str, Entity] = {}
    for entity in entities:
        key = entity.properties["_tabular"]["identity"]["possession_key"]
        assert key not in by_key, f"duplicate entity for possession {key}"
        by_key[key] = entity
    return by_key


@pytest.mark.usefixtures("acting_admin")
@pytest.mark.parametrize("ledger_mode", ["compact", "bundled"])
def test_replacement_on_a_new_table_refreshes_the_same_entities(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    admin_client: TestClient,
    ledger_mode: str,
) -> None:
    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", ledger_mode)
    compiled_calls: list[int] = []
    compile_row = row_loop.compile_new_bundled_row

    def tracked_compile(**kwargs: Any) -> Any:
        compiled_calls.append(kwargs["row_index"])
        return compile_row(**kwargs)

    monkeypatch.setattr(row_loop, "compile_new_bundled_row", tracked_compile)
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["possession"]
    )
    v1_table = _possession_table(db_session, project, "Possessions v1 run")
    v2_table = _possession_table(db_session, project, "Possessions v2 run")
    # The compiled (bundled) path needs row-level provenance: the contribution
    # is the evidence. The ORM path also writes per-property provenance.
    provenance_mode = "row" if ledger_mode == "bundled" else "property"
    v1 = _approve(
        db_session,
        project,
        v1_table,
        _possession_config(v1_table, property_provenance_mode=provenance_mode),
    )
    _patch_rows(
        monkeypatch,
        {
            v1_table.id: [
                _row("p1", "make", "v1"),
                _row("p2", "miss", "v1"),
                _row("p3", "turnover", "v1"),
            ]
        },
    )
    _materialize(db_session, project, v1, v1_table)
    before = _possessions(db_session, project)
    _declare_review_note(db_session, project, "possession")
    reviewed = admin_client.patch(
        f"/api/ontology/entities/{before['p1'].id}/profile",
        json={
            "properties": {"review_note": "Verified on film", "outcome": "and-one"},
            "corrects": ["outcome"],
        },
    )
    assert reviewed.status_code == 200, reviewed.text

    v2 = _approve(
        db_session,
        project,
        v2_table,
        _possession_config(
            v2_table, property_provenance_mode=provenance_mode, replaces_mapping_id=str(v1.id)
        ),
    )
    db_session.refresh(v1)
    assert v1.status == "superseded"
    _patch_rows(
        monkeypatch,
        {
            v2_table.id: [
                _row("p1", "make", "v2"),
                _row("p2", "foul", "v2"),
                _row("p4", "make", "v2"),
            ]
        },
    )
    compiled_calls.clear()
    _materialize(db_session, project, v2, v2_table)

    after = _possessions(db_session, project)
    assert set(after) == {"p1", "p2", "p3", "p4"}
    assert after["p1"].id == before["p1"].id
    assert after["p2"].id == before["p2"].id
    # The upgrade dropped p3: soft-archived like any vanished row, not deleted.
    assert after["p3"].id == before["p3"].id and after["p3"].archived_at is not None
    assert all(after[key].archived_at is None for key in ("p1", "p2", "p4"))
    for key in ("p1", "p2", "p4"):
        assert after[key].source_mapping_id == v2.id
        assert after[key].properties["model_version"] == "v2"
        assert after[key].properties["_tabular"]["datatable_id"] == str(v2_table.id)
    assert after["p2"].properties["outcome"] == "foul"
    profile = admin_client.get(f"/api/ontology/entities/{after['p1'].id}")
    assert profile.status_code == 200, profile.text
    assert profile.json()["properties"]["review_note"] == "Verified on film"
    assert profile.json()["properties"]["outcome"] == "and-one"
    assert bool(compiled_calls) == (ledger_mode == "bundled")

    live_ids = [after[key].id for key in ("p1", "p2", "p4")]
    contributions = db_session.scalars(
        select(EntityTabularContribution).where(
            col(EntityTabularContribution.entity_id).in_(live_ids)
        )
    ).all()
    assert {(row.datatable_id, row.mapping_id) for row in contributions} == {(v2_table.id, v2.id)}
    provenance = db_session.scalars(
        select(OntologyPropertyProvenance).where(
            col(OntologyPropertyProvenance.entity_id).in_(live_ids)
        )
    ).all()
    mapped = [row for row in provenance if row.mapping_id is not None]
    if provenance_mode == "property":
        assert {row.property_name for row in mapped} >= {"outcome", "model_version"}
    # Every mapped value names the new run's table; none still cites the old one.
    assert {(row.mapping_id, row.source_id) for row in mapped} <= {(v2.id, v2_table.id)}
    assert not any(row.source_id == v1_table.id for row in provenance)


@pytest.mark.usefixtures("acting_admin")
def test_replacement_chain_reaches_entities_through_an_unmaterialized_version(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["possession"]
    )
    v1_table = _possession_table(db_session, project, "Possessions v1 run")
    v2_table = _possession_table(db_session, project, "Possessions v2 run")
    v3_table = _possession_table(db_session, project, "Possessions v3 run")
    v1 = _approve(db_session, project, v1_table, _possession_config(v1_table))
    _patch_rows(monkeypatch, {v1_table.id: [_row("p1", "make", "v1")]})
    _materialize(db_session, project, v1, v1_table)
    [original] = _possessions(db_session, project).values()

    v2 = _approve(
        db_session, project, v2_table, _possession_config(v2_table, replaces_mapping_id=str(v1.id))
    )
    v3 = _approve(
        db_session, project, v3_table, _possession_config(v3_table, replaces_mapping_id=str(v2.id))
    )
    _patch_rows(monkeypatch, {v3_table.id: [_row("p1", "miss", "v3")]})
    _materialize(db_session, project, v3, v3_table)

    [refreshed] = _possessions(db_session, project).values()
    assert refreshed.id == original.id
    assert refreshed.archived_at is None
    assert refreshed.source_mapping_id == v3.id
    assert refreshed.properties["model_version"] == "v3"


@pytest.mark.usefixtures("acting_admin")
def test_relationship_targets_on_the_replaced_table_follow_the_replacement(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["possession", "shot"],
        relationship_types=[("in_possession", "shot", "possession")],
    )
    v1_table = _possession_table(db_session, project, "Possessions v1 run")
    v2_table = _possession_table(db_session, project, "Possessions v2 run")
    shot_table = _datatable(
        db_session,
        project,
        name="Shots",
        columns=_columns("shot_id", "possession_key"),
        pk_columns=["shot_id"],
        row_count=2,
    )
    v1 = _approve(db_session, project, v1_table, _possession_config(v1_table))
    relationship = {
        "relationship_type": "in_possession",
        "source_columns": ["possession_key"],
        "target_datatable_id": str(v1_table.id),
        "target_identity_columns": ["possession_key"],
        "target_entity_type": "possession",
    }
    shots = _approve(
        db_session,
        project,
        shot_table,
        {
            "entity_type": "shot",
            "display_name": "Shots",
            "identity_columns": ["shot_id"],
            "name_column": "shot_id",
            "property_mappings": [],
            "relationship_mappings": [relationship],
            "schema_fingerprint": schema_fingerprint(shot_table),
        },
    )
    _patch_rows(
        monkeypatch,
        {
            v1_table.id: [_row("p1", "make", "v1")],
            shot_table.id: [{"shot_id": "s1", "possession_key": "p1"}],
        },
    )
    _materialize(db_session, project, v1, v1_table)
    _materialize(db_session, project, shots, shot_table)

    v2 = _approve(
        db_session, project, v2_table, _possession_config(v2_table, replaces_mapping_id=str(v1.id))
    )
    assert (
        lookup_target_mapping(
            db_session, project_id=project.id, tenant_id=project.tenant_id, rel=relationship
        ).id
        == v2.id
    )
    assert (
        lookup_target_mapping(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            rel={**relationship, "target_datatable_id": None, "target_mapping_id": str(v1.id)},
        ).id
        == v2.id
    )
    _patch_rows(
        monkeypatch,
        {
            v2_table.id: [_row("p1", "make", "v2"), _row("p2", "miss", "v2")],
            shot_table.id: [
                {"shot_id": "s1", "possession_key": "p1"},
                {"shot_id": "s2", "possession_key": "p2"},
            ],
        },
    )
    _materialize(db_session, project, v2, v2_table)
    _materialize(db_session, project, shots, shot_table)

    possessions = _possessions(db_session, project)
    edges = db_session.scalars(
        select(EntityRelationship).where(
            col(EntityRelationship.project_id) == project.id,
            col(EntityRelationship.relationship_type) == "in_possession",
        )
    ).all()
    assert sorted(str(edge.to_entity_id) for edge in edges) == sorted(
        [str(possessions["p1"].id), str(possessions["p2"].id)]
    )


@pytest.mark.usefixtures("acting_admin")
def test_replacement_approval_rejects_predecessors_that_identify_rows_differently(
    db_session: Session,
    project: Project,
) -> None:
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["possession"]
    )
    v1_table = _possession_table(db_session, project, "Possessions v1 run")
    v1 = _approve(db_session, project, v1_table, _possession_config(v1_table))
    v2_table = _possession_table(db_session, project, "Possessions v2 run")

    with pytest.raises(MappingValidationError, match="identity_columns"):
        _approve(
            db_session,
            project,
            v2_table,
            _possession_config(
                v2_table,
                identity_columns=["possession_key", "label"],
                replaces_mapping_id=str(v1.id),
            ),
        )
    with pytest.raises(MappingValidationError, match="row_filter"):
        _approve(
            db_session,
            project,
            v2_table,
            _possession_config(
                v2_table, row_filter={"outcome": "make"}, replaces_mapping_id=str(v1.id)
            ),
        )
    typed_table = _datatable(
        db_session,
        project,
        name="Possessions typed run",
        columns=[
            {"name": "possession_key", "type": "BIGINT"},
            *_columns("label", "outcome", "model_version"),
        ],
        pk_columns=["possession_key"],
        row_count=1,
    )
    with pytest.raises(MappingValidationError, match="same type"):
        _approve(
            db_session,
            project,
            typed_table,
            _possession_config(typed_table, replaces_mapping_id=str(v1.id)),
        )
    db_session.rollback()
    db_session.refresh(v1)
    assert v1.status == "active"

    v2 = _approve(
        db_session, project, v2_table, _possession_config(v2_table, replaces_mapping_id=str(v1.id))
    )
    v3_table = _possession_table(db_session, project, "Possessions v3 run")
    with pytest.raises(MappingValidationError, match=str(v2.id)):
        _approve(
            db_session,
            project,
            v3_table,
            _possession_config(v3_table, replaces_mapping_id=str(v1.id)),
        )


@pytest.mark.usefixtures("acting_admin")
def test_replacement_revokes_the_replaced_mappings_identifier_claims(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["possession"]
    )
    claims = {
        "identifier_claims": [
            {
                "namespace": "openalex_work_id",
                "column": "possession_key",
                "role": "entity_unique",
                "confidence": 1.0,
            }
        ]
    }
    v1_table = _possession_table(db_session, project, "Possessions v1 run")
    v2_table = _possession_table(db_session, project, "Possessions v2 run")
    v1 = _approve(
        db_session, project, v1_table, _possession_config(v1_table, identity_resolution=claims)
    )
    key = "https://openalex.org/W1"
    _patch_rows(monkeypatch, {v1_table.id: [_row(key, "make", "v1")]})
    _materialize(db_session, project, v1, v1_table)
    [original] = _possessions(db_session, project).values()

    v2 = _approve(
        db_session,
        project,
        v2_table,
        _possession_config(v2_table, identity_resolution=claims, replaces_mapping_id=str(v1.id)),
    )
    _patch_rows(monkeypatch, {v2_table.id: [_row(key, "miss", "v2")]})
    _materialize(db_session, project, v2, v2_table)

    [refreshed] = _possessions(db_session, project).values()
    assert refreshed.id == original.id
    rows = db_session.scalars(
        select(EntityIdentifierClaim).where(col(EntityIdentifierClaim.project_id) == project.id)
    ).all()
    live = {
        (claim.entity_id, claim.metadata_json.get("mapping_id"))
        for claim in rows
        if claim.revoked_at is None
    }
    assert live == {(original.id, str(v2.id))}
    assert all(
        claim.revoked_at is not None
        for claim in rows
        if claim.metadata_json.get("mapping_id") == str(v1.id)
    )


def _declare_review_note(session: Session, project: Project, entity_type: str) -> None:
    """The reviewer's own field is declared on the type, as every new property must be."""

    row = session.exec(
        select(EntityTypeDefinition)
        .where(EntityTypeDefinition.project_id == project.id)
        .where(EntityTypeDefinition.name == entity_type)
    ).one()
    row.properties = [
        *(row.properties or []),
        {"name": "review_note", "type": "string", "temporal": False},
    ]
    session.add(row)
    session.commit()
