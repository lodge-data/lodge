"""Sensitivity and index coverage for the graph signature counter state.

``network_graph_signature`` runs once at the start of every network graph
projection run, so every counter it reads has to be answerable from an index.
These tests pin both halves of that: the signature still moves for each input
that can change the projection, and each counter is served by the index built
for it rather than by a heap scan.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Index, text
from sqlmodel import Session, SQLModel

import backend.core.network.projections as projection_cache
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.tabular_relationship_assertions import TabularRelationshipAssertion
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets import AssetKind
from backend.tests.unit.network.network_graph_projection_helpers import _seed_graph

pytestmark = pytest.mark.unit

MAIN_BRANCH_SCOPE = uuid.UUID(int=0)


def _signature(db_session: Session, project: Project) -> str:
    return projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )


def _relationship_contribution(
    project: Project, *, relationship_id: uuid.UUID
) -> OntologyRelationshipContribution:
    return OntologyRelationshipContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=uuid.uuid4(),
        contribution_key=f"rel:{uuid.uuid4()}",
        relationship_type="works_at",
        relationship_properties={},
        relationship_id=relationship_id,
        projector_id="document_relationship_projector:test",
    )


def _tabular_source_row(db_session: Session, project: Project) -> EntityTabularContribution:
    """Create the datatable/mapping/run chain one tabular contribution needs."""

    datatable = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Roster",
        pg_table_name=f"data_{project.id.hex[:8]}_roster",
        row_count=1,
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        status="active",
        name="Roster mapping",
        schema_fingerprint="schema",
        mapping_config={"entity_type": "person"},
    )
    db_session.add_all([datatable, mapping])
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="completed",
        row_count=1,
        entity_count=1,
    )
    db_session.add(run)
    db_session.flush()
    source_row = EntityTabularContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        row_key="row-1",
        source_columns={},
        identity_values={"source_id": "row-1"},
    )
    db_session.add(source_row)
    db_session.flush()
    return source_row


def test_signature_tracks_relationship_contributions(db_session: Session, project: Project) -> None:
    _source, _target, relationship = _seed_graph(db_session, project)
    before = _signature(db_session, project)

    db_session.add(_relationship_contribution(project, relationship_id=relationship.id))
    db_session.commit()

    assert _signature(db_session, project) != before


def test_signature_tracks_tabular_relationship_assertions(
    db_session: Session, project: Project
) -> None:
    """A compact assertion changes an edge's evidence class, so it must count.

    ``evidence.py::MODEL_INFERRED_PREDICATE_SQL`` calls an edge model-inferred
    only when neither a relationship contribution nor a tabular assertion
    supports it, and that class is written onto every projection edge -- so an
    assertion appearing alone still changes the projection.
    """

    _source, _target, relationship = _seed_graph(db_session, project)
    source_row = _tabular_source_row(db_session, project)
    db_session.commit()
    before = _signature(db_session, project)

    db_session.add(
        TabularRelationshipAssertion(
            branch_scope_id=MAIN_BRANCH_SCOPE,
            assertion_id=uuid.uuid4(),
            evidence_id=uuid.uuid4(),
            contribution_key=f"assert:{uuid.uuid4()}",
            entity_tabular_contribution_id=source_row.id,
            relationship_id=relationship.id,
            source_columns=["team"],
        )
    )
    db_session.commit()

    assert _signature(db_session, project) != before


def test_signature_tracks_nodes_edges_and_claims(db_session: Session, project: Project) -> None:
    source, target, _relationship = _seed_graph(db_session, project)
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id,
        name="roster_id",
        display_name="Roster ID",
    )
    db_session.add(namespace)
    db_session.commit()

    seen = {_signature(db_session, project)}

    db_session.add(
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Grace",
            mention_count=1,
        )
    )
    db_session.commit()
    signature = _signature(db_session, project)
    assert signature not in seen
    seen.add(signature)

    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=target.id,
            to_entity_id=source.id,
            relationship_type="mentions",
            properties={},
        )
    )
    db_session.commit()
    signature = _signature(db_session, project)
    assert signature not in seen
    seen.add(signature)

    db_session.add(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=source.id,
            entity_type_name="person",
            namespace_id=namespace.id,
            namespace_name=namespace.name,
            raw_value="ADA-1",
            normalized_value="ada-1",
        )
    )
    db_session.commit()
    signature = _signature(db_session, project)
    assert signature not in seen


def test_signature_ignores_rows_in_another_project(db_session: Session, project: Project) -> None:
    _source, _target, relationship = _seed_graph(db_session, project)
    other = Project(
        tenant_id=project.tenant_id,
        name="Other project",
        description="unrelated",
        owner_id=project.owner_id,
    )
    db_session.add(other)
    db_session.commit()
    before = _signature(db_session, project)

    db_session.add(_relationship_contribution(other, relationship_id=relationship.id))
    db_session.commit()

    assert _signature(db_session, project) == before


# The scope of every contribution counter in ``_signature_counter_state_sql``,
# and the index that has to answer it.
COUNTER_INDEXES = (
    ("ontology_entity_contributions", "ix_oec_graph_signature_freshness", None),
    ("entity_document_contributions", "ix_edc_graph_signature_freshness", None),
    ("ontology_relationship_contributions", "ix_orc_graph_signature_freshness", None),
    (
        "entity_identifier_claims",
        "ix_eic_graph_signature_freshness",
        "revoked_at IS NULL",
    ),
)
_COUNTER_COLUMNS = ("project_id", "tenant_id", "updated_at")


def _model_index(table: str, index_name: str) -> Index:
    return next(
        candidate
        for candidate in SQLModel.metadata.tables[table].indexes
        if candidate.name == index_name
    )


@pytest.mark.parametrize(("table", "index_name", "predicate"), COUNTER_INDEXES)
def test_counter_index_covers_the_counter_scope(
    table: str, index_name: str, predicate: str | None
) -> None:
    """Each counter's index is its exact scope plus its aggregate column.

    ``count(*), max(updated_at)`` filtered by ``(project_id, tenant_id)`` can
    only be answered without touching the heap when the index keys all three,
    so a column dropped from one of these is a silent return to a heap visit
    per project row.
    """

    index = _model_index(table, index_name)

    assert tuple(column.name for column in index.columns) == _COUNTER_COLUMNS
    where = index.dialect_options["postgresql"].get("where")
    assert (str(where) if where is not None else None) == predicate


# Counter indexes the network source digest also reads, filtered to the
# owning branch: each must carry ``project_branch_id`` so the digest's count
# stays index-only (0863).
DIGEST_BRANCH_COVERS = (
    ("entity_identifier_claims", "ix_eic_graph_signature_freshness"),
    ("ontology_relationship_contributions", "ix_orc_graph_signature_freshness"),
    ("entity_relationships", "ix_entity_relationships_project_tenant_updated"),
)


@pytest.mark.parametrize(("table", "index_name"), DIGEST_BRANCH_COVERS)
def test_digest_counter_index_carries_the_branch_column(table: str, index_name: str) -> None:
    """The digest filters each count to the rows its branch owns.

    Without ``project_branch_id`` in the index that filter reads every project
    row from the heap; on a large project the planner scanned these
    tables instead.
    """

    index = _model_index(table, index_name)

    assert tuple(index.columns.keys()) == _COUNTER_COLUMNS
    assert tuple(index.dialect_options["postgresql"].get("include") or ()) == ("project_branch_id",)


def test_resolution_decisions_has_no_dedicated_signature_index() -> None:
    """The decision counter is already index-only, so it gets no new index.

    ``ix_entity_resolution_decision_recency`` (tenant_id, project_id,
    updated_at, id, INCLUDE project_branch_id since 0863) answers it without a
    heap visit. A fourth column widens
    the tree, but not enough to justify a seventeenth index on this table.
    """

    names = {
        index.name for index in SQLModel.metadata.tables["entity_resolution_decisions"].indexes
    }

    assert not {name for name in names if "graph_signature" in str(name)}


@pytest.mark.parametrize(("table", "index_name", "predicate"), COUNTER_INDEXES)
def test_counter_index_reaches_the_database(
    db_session: Session, table: str, index_name: str, predicate: str | None
) -> None:
    """The index the counter needs exists in a real database, keyed as declared.

    The plan the planner actually picks is not asserted here: this schema is
    built by ``create_all`` and never vacuumed, so its visibility map is empty
    and an index-only scan is never costed as cheaper than the alternatives --
    the choice flips with whatever statistics earlier tests left behind. The
    measured plans belong to the change that added these indexes; what a test
    can hold still is that the index is present and keys the counter's exact
    scope.
    """

    definition = db_session.execute(
        text("SELECT indexdef FROM pg_indexes WHERE tablename = :table AND indexname = :name"),
        {"table": table, "name": index_name},
    ).scalar_one()

    assert "(project_id, tenant_id, updated_at)" in definition
    assert "USING btree" in definition
    if predicate is None:
        assert " WHERE " not in definition
    else:
        assert definition.endswith(f"WHERE ({predicate})")


def test_superseded_project_updated_index_is_gone(db_session: Session) -> None:
    """0272's tenant-less freshness index is replaced, not kept alongside."""

    indexes = set(
        db_session.execute(
            text(
                "SELECT indexname FROM pg_indexes "
                "WHERE tablename = 'ontology_relationship_contributions'"
            )
        ).scalars()
    )
    assert "ix_orc_graph_signature_freshness" in indexes
    assert "ix_ontology_relationship_contrib_project_updated" not in indexes
