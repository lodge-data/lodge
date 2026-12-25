"""Focused semantic fact-lift coverage for the ontology E2E audit."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.e2e_path_audit import collect_ontology_e2e_path_audit
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    semantic_fact_lift_projector_id,
    tabular_relationship_projector_id,
)


def test_flags_configured_semantic_lifts_without_outputs(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project)
    table = _table(db_session, project)
    mapping = _mapping(db_session, project=project, table=table)
    run = _materialization_run(db_session, project=project, table=table, mapping=mapping)
    fact = _entity(db_session, project, entity_type="authorship", name="Authorship row")
    author = _entity(db_session, project, entity_type="author", name="Ada Lovelace")
    publication = _entity(db_session, project, entity_type="publication", name="Compiler Notes")
    _relationship(
        db_session,
        project,
        mapping=mapping,
        from_entity=fact,
        to_entity=author,
        relationship_type="authorship_author",
    )
    _relationship(
        db_session,
        project,
        mapping=mapping,
        from_entity=fact,
        to_entity=publication,
        relationship_type="authorship_publication",
    )
    _fact_contribution(
        db_session,
        project=project,
        table=table,
        mapping=mapping,
        run=run,
        fact=fact,
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    missing = payload["semantic_relationship_projection"][
        "configured_semantic_fact_lifts_without_outputs"
    ]
    assert missing[0]["fact_entity_type"] == "authorship"
    assert missing[0]["liftable_fact_rows"] == 1
    assert any(item["code"] == "semantic_fact_lift_outputs_missing" for item in payload["findings"])


def test_allows_configured_semantic_lifts_without_active_liftable_facts(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project)
    table = _table(db_session, project)
    mapping = _mapping(db_session, project=project, table=table)
    run = _materialization_run(db_session, project=project, table=table, mapping=mapping)
    fact = _entity(db_session, project, entity_type="authorship", name="Archived endpoints")
    archived_author = _entity(db_session, project, entity_type="author", name="Archived Author")
    archived_publication = _entity(
        db_session,
        project,
        entity_type="publication",
        name="Archived Publication",
    )
    archived_author.archived_at = utcnow()
    archived_publication.archived_at = utcnow()
    _relationship(
        db_session,
        project,
        mapping=mapping,
        from_entity=fact,
        to_entity=archived_author,
        relationship_type="authorship_author",
    )
    _relationship(
        db_session,
        project,
        mapping=mapping,
        from_entity=fact,
        to_entity=archived_publication,
        relationship_type="authorship_publication",
    )
    _fact_contribution(
        db_session,
        project=project,
        table=table,
        mapping=mapping,
        run=run,
        fact=fact,
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    assert (
        payload["semantic_relationship_projection"][
            "configured_semantic_fact_lifts_without_outputs"
        ]
        == []
    )
    assert not any(
        item["code"] == "semantic_fact_lift_outputs_missing" for item in payload["findings"]
    )


def test_flags_only_missing_semantic_lift_key_outputs(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project)
    table = _table(db_session, project)
    mapping = _mapping(db_session, project=project, table=table)
    mapping.mapping_config = {
        **mapping.mapping_config,
        "semantic_fact_lifts": [
            {
                "key": "authored_publication",
                "endpoint_roles": {
                    "author": {"relationship_type": "authorship_author"},
                    "publication": {"relationship_type": "authorship_publication"},
                },
                "relationships": [
                    {
                        "relationship_type": "authored",
                        "from_role": "author",
                        "to_role": "publication",
                    }
                ],
            },
            {
                "key": "reviewed_publication",
                "endpoint_roles": {
                    "author": {"relationship_type": "authorship_author"},
                    "publication": {"relationship_type": "authorship_publication"},
                },
                "relationships": [
                    {
                        "relationship_type": "reviewed",
                        "from_role": "author",
                        "to_role": "publication",
                    }
                ],
            },
        ],
    }
    run = _materialization_run(db_session, project=project, table=table, mapping=mapping)
    fact = _entity(db_session, project, entity_type="authorship", name="Authorship row")
    author = _entity(db_session, project, entity_type="author", name="Ada Lovelace")
    publication = _entity(db_session, project, entity_type="publication", name="Compiler Notes")
    _relationship(
        db_session,
        project,
        mapping=mapping,
        from_entity=fact,
        to_entity=author,
        relationship_type="authorship_author",
    )
    _relationship(
        db_session,
        project,
        mapping=mapping,
        from_entity=fact,
        to_entity=publication,
        relationship_type="authorship_publication",
    )
    semantic_edge = _relationship(
        db_session,
        project,
        mapping=mapping,
        from_entity=author,
        to_entity=publication,
        relationship_type="authored",
    )
    _fact_contribution(
        db_session,
        project=project,
        table=table,
        mapping=mapping,
        run=run,
        fact=fact,
    )
    _semantic_contribution(
        db_session,
        project=project,
        table=table,
        mapping=mapping,
        relationship=semantic_edge,
        lift_key="authored_publication",
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    missing = payload["semantic_relationship_projection"][
        "configured_semantic_fact_lifts_without_outputs"
    ]
    assert missing == [
        {
            "active_mappings": 1,
            "configured_lifts": 1,
            "fact_entity_type": "authorship",
            "latest_materialized_rows": 1,
            "liftable_fact_rows": 1,
            "semantic_lift_contributions": 0,
            "semantic_lift_key": "reviewed_publication",
        }
    ]
    finding = next(
        item for item in payload["findings"] if item["code"] == "semantic_fact_lift_outputs_missing"
    )
    assert finding["fact_entity_types"][0]["semantic_lift_key"] == "reviewed_publication"


def _active_revision(session: Session, project: Project) -> EntityGraphRevision:
    revision = EntityGraphRevision(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="active",
        source_kind="test",
        metadata_json={"membership_count": 1},
    )
    project.active_entity_graph_revision_id = revision.id
    session.add(project)
    session.add(revision)
    session.flush()
    return revision


def _table(session: Session, project: Project) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Authorships",
        pg_table_name=f"data_{project.id.hex[:8]}_semantic_lifts_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "author_id"}, {"name": "publication_id"}],
        row_count=1,
        live_transaction_id=None,
    )
    session.add(table)
    session.flush()
    return table


def _mapping(
    session: Session,
    *,
    project: Project,
    table: DataTable,
) -> TabularOntologyMapping:
    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        status="active",
        name="authorship mapping",
        schema_fingerprint="fixture-schema",
        mapping_config={
            "entity_type": "authorship",
            "relationship_mappings": [
                {"relationship_type": "authorship_author"},
                {"relationship_type": "authorship_publication"},
            ],
            "semantic_fact_lifts": [
                {
                    "key": "authored_publication",
                    "endpoint_roles": {
                        "author": {"relationship_type": "authorship_author"},
                        "publication": {"relationship_type": "authorship_publication"},
                    },
                    "relationships": [
                        {
                            "relationship_type": "authored",
                            "from_role": "author",
                            "to_role": "publication",
                        }
                    ],
                }
            ],
        },
    )
    session.add(mapping)
    session.flush()
    return mapping


def _materialization_run(
    session: Session,
    *,
    project: Project,
    table: DataTable,
    mapping: TabularOntologyMapping,
) -> TabularOntologyMaterializationRun:
    run = TabularOntologyMaterializationRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="completed",
        row_count=1,
        entity_count=1,
        relationship_count=2,
        failed_row_count=0,
    )
    session.add(run)
    session.flush()
    return run


def _entity(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    name: str,
) -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
    )
    session.add(entity)
    session.flush()
    return entity


def _relationship(
    session: Session,
    project: Project,
    *,
    mapping: TabularOntologyMapping,
    from_entity: Entity,
    to_entity: Entity,
    relationship_type: str,
) -> EntityRelationship:
    relationship = EntityRelationship(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=from_entity.id,
        to_entity_id=to_entity.id,
        relationship_type=relationship_type,
        projector_id=tabular_relationship_projector_id(mapping.id),
    )
    session.add(relationship)
    session.flush()
    return relationship


def _fact_contribution(
    session: Session,
    *,
    project: Project,
    table: DataTable,
    mapping: TabularOntologyMapping,
    run: TabularOntologyMaterializationRun,
    fact: Entity,
) -> EntityTabularContribution:
    contribution = EntityTabularContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        entity_id=fact.id,
        row_key="row-1",
        source_columns={},
        identity_values={"author_id": "A1", "publication_id": "P1"},
    )
    session.add(contribution)
    session.flush()
    return contribution


def _semantic_contribution(
    session: Session,
    *,
    project: Project,
    table: DataTable,
    mapping: TabularOntologyMapping,
    relationship: EntityRelationship,
    lift_key: str,
) -> OntologyRelationshipContribution:
    projector_id = semantic_fact_lift_projector_id(mapping.id, lift_key)
    contribution = OntologyRelationshipContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="datatable",
        source_asset_id=table.id,
        contribution_key=f"{lift_key}-row-1",
        relationship_type=relationship.relationship_type,
        from_entity_id=relationship.from_entity_id,
        to_entity_id=relationship.to_entity_id,
        relationship_id=relationship.id,
        status="active",
        projector_id=projector_id,
        write_scope=projector_id,
        evidence_locator={"row_key": "row-1"},
    )
    session.add(contribution)
    session.flush()
    return contribution
