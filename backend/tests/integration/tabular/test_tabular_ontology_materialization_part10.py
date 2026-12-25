"""Tabular ontology materialization integration tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from sqlalchemy import text

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.assets.edges import EmitterEnvelope
from backend.models.project_branches import ProjectBranch
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.tabular_mapping.materialization.provenance import (
    write_tabular_entity_lineage_from_contributions,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403


def test_re_materializing_one_mapping_does_not_purge_sibling_mappings_contributions(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The lineage cleanup deletes "predecessor" contributions
    (other mappings on the same datatable). Without entity_type
    scoping it would also delete a sibling-entity_type mapping's
    contributions -- breaking multi-mapping coexistence. This test
    pins the entity_type-scoped cleanup."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["recruit", "college"],
    )
    table = _datatable(
        db_session,
        project,
        name="Recruits",
        columns=_columns("id", "first_name", "origin_name"),
        pk_columns=["id"],
        row_count=1,
    )
    recruit_config = {
        "entity_type": "recruit",
        "display_name": "Recruit",
        "identity_columns": ["id"],
        "name_column": "first_name",
        "property_mappings": [],
        "relationship_mappings": [],
        "allow_no_property_mappings": True,
        "schema_fingerprint": schema_fingerprint(table),
    }
    college_config = {
        "entity_type": "college",
        "display_name": "College",
        "identity_columns": ["id"],
        "name_column": "origin_name",
        "property_mappings": [],
        "relationship_mappings": [],
        "allow_no_property_mappings": True,
        "schema_fingerprint": schema_fingerprint(table),
    }
    recruit_proposal = _proposal(db_session, table, recruit_config)
    recruit_mapping = approve_tabular_ontology_proposal(
        db_session,
        proposal=recruit_proposal,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    college_proposal = _proposal(db_session, table, college_config)
    college_mapping = approve_tabular_ontology_proposal(
        db_session,
        proposal=college_proposal,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    _patch_rows(
        monkeypatch,
        {table.id: [{"id": "1", "first_name": "John", "origin_name": "Duke"}]},
    )
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=recruit_mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=college_mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    college_contribs_before = list(
        db_session.scalars(
            select(EntityTabularContribution).where(
                col(EntityTabularContribution.mapping_id) == college_mapping.id
            )
        ).all()
    )
    assert len(college_contribs_before) == 1

    # Re-materialize recruit. The lineage cleanup must NOT delete
    # the college mapping's contribution.
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=recruit_mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    college_contribs_after = list(
        db_session.scalars(
            select(EntityTabularContribution).where(
                col(EntityTabularContribution.mapping_id) == college_mapping.id
            )
        ).all()
    )
    assert len(college_contribs_after) == 1, (
        "Re-materializing the recruit mapping must NOT touch the "
        "college mapping's contributions -- lineage cleanup must "
        "be scoped by entity_type."
    )


def test_materialization_emits_datatable_to_entity_lineage_edges(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tabular materialization must emit a ``DATATABLE -> ENTITY``
    edge per materialized row (lineage redesign).

    Closes the longstanding gap where entities born from spreadsheets
    had no recorded ancestor: only document-extracted entities did.
    The locator carries the row's identity columns + derived row_key
    so a downstream UI can highlight the exact source row."""
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["account"]
    )
    table = _datatable(
        db_session,
        project,
        name="Accounts For Lineage",
        columns=[
            {"name": "account_id", "type": "TEXT"},
            {"name": "account_name", "type": "TEXT"},
        ],
        pk_columns=["account_id"],
        row_count=2,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
    )
    rows_by_table = {
        table.id: [
            {"account_id": "acct-1", "account_name": "Acme"},
            {"account_id": "acct-2", "account_name": "Beta"},
        ]
    }
    _patch_rows(monkeypatch, rows_by_table)

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert run.status == "completed"
    assert run.entity_count == 2

    edges = list(
        db_session.scalars(
            select(AssetEdge).where(
                col(AssetEdge.upstream_id) == table.id,
                col(AssetEdge.downstream_kind) == "entity",
            )
        ).all()
    )
    assert len(edges) == 2, "Expected one DATATABLE -> ENTITY edge per materialized row"
    for edge in edges:
        assert edge.upstream_kind == "datatable"
        assert edge.edge_type == "produces"
        assert edge.locator is not None
        assert "row_key" in edge.locator
        assert "identity" in edge.locator
        assert edge.locator["identity"]["account_id"] in {"acct-1", "acct-2"}
        assert edge.edge_metadata is not None
        assert edge.edge_metadata["mapping_id"] == str(mapping.id)
        assert edge.edge_metadata["materialization_run_id"] == str(run.id)
        assert edge.edge_metadata["entity_type"] == "account"
        # Default emitter on system-side calls.
        assert edge.emitter_kind == "system"


def test_materialization_lineage_is_idempotent_across_reruns(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Re-running the materializer for the same datatable + mapping
    must NOT duplicate the lineage edge for the same source locator. The
    complete scoped edge key makes the second run's emission a no-op."""
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["account"]
    )
    table = _datatable(
        db_session,
        project,
        name="Accounts For Idempotent Lineage",
        columns=[
            {"name": "account_id", "type": "TEXT"},
            {"name": "account_name", "type": "TEXT"},
        ],
        pk_columns=["account_id"],
        row_count=1,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
    )
    rows_by_table = {table.id: [{"account_id": "acct-1", "account_name": "Acme"}]}
    _patch_rows(monkeypatch, rows_by_table)

    materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    edges = list(
        db_session.scalars(
            select(AssetEdge).where(
                col(AssetEdge.upstream_id) == table.id,
                col(AssetEdge.downstream_kind) == "entity",
            )
        ).all()
    )
    assert len(edges) == 1, (
        "Re-materializing the same row must not create a duplicate "
        "DATATABLE -> ENTITY edge -- the dedup key catches it"
    )


def test_set_based_entity_lineage_preserves_locators_and_scope(
    db_session: Session,
    project: Project,
) -> None:
    """Lineage deduplication is scoped by the complete edge identity.

    Two source rows can produce the same entity, so endpoint-only existence
    checks are lossy. The database constraint and set-based writer must retain
    both locators, remain idempotent on a rerun, and ignore matching endpoints
    from another tenant or branch.
    """
    table = _datatable(
        db_session,
        project,
        name="Scoped lineage source",
        columns=[{"name": "account_id", "type": "TEXT"}],
        pk_columns=["account_id"],
        row_count=2,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column=None,
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Scoped lineage branch",
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        entity_type="account",
        canonical_name="Acme",
        properties={},
    )
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="scoped-lineage",
        status="completed",
    )
    db_session.add(branch)
    db_session.flush()
    branch_id = branch.id
    with project_branch_scope(branch.id):
        db_session.add_all([entity, run])
        db_session.flush()
        entity_id = entity.id
        table_id = table.id
        contributions = [
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                entity_id=entity.id,
                row_key="account-row-1",
                identity_values={"account_id": "acct-1"},
            ),
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                entity_id=entity.id,
                row_key="account-row-2",
                identity_values={"account_id": "acct-2"},
            ),
        ]
        db_session.add_all(contributions)
        db_session.flush()
    # These endpoint matches are deliberately outside the target scope. An
    # endpoint-only NOT EXISTS would incorrectly suppress the target rows.
    db_session.add_all(
        [
            AssetEdge(
                tenant_id=uuid.uuid4(),
                project_branch_id=None,
                upstream_kind="datatable",
                upstream_id=table.id,
                downstream_kind="entity",
                downstream_id=entity.id,
                edge_type="produces",
                locator={"row_key": "account-row-1", "identity": {"account_id": "acct-1"}},
            ),
            AssetEdge(
                tenant_id=project.tenant_id,
                project_branch_id=None,
                upstream_kind="datatable",
                upstream_id=table.id,
                downstream_kind="entity",
                downstream_id=entity.id,
                edge_type="produces",
                locator={"row_key": "account-row-1", "identity": {"account_id": "acct-1"}},
            ),
        ]
    )
    db_session.flush()

    assert (
        write_tabular_entity_lineage_from_contributions(
            db_session,
            run=run,
            entity_type="account",
            emitter=EmitterEnvelope(),
            contribution_ids=[row.id for row in contributions],
        )
        == 2
    )
    assert (
        write_tabular_entity_lineage_from_contributions(
            db_session,
            run=run,
            entity_type="account",
            emitter=EmitterEnvelope(),
            contribution_ids=[row.id for row in contributions],
        )
        == 0
    )

    row_keys = (
        db_session.execute(
            text(
                "SELECT locator->>'row_key' FROM asset_edges "
                "WHERE tenant_id = :tenant_id AND project_branch_id = :branch_id "
                "AND upstream_id = :upstream_id AND downstream_id = :entity_id "
                "ORDER BY locator->>'row_key'"
            ),
            {
                "tenant_id": project.tenant_id,
                "branch_id": branch_id,
                "upstream_id": table_id,
                "entity_id": entity_id,
            },
        )
        .scalars()
        .all()
    )
    assert set(row_keys) == {
        "account-row-1",
        "account-row-2",
    }
