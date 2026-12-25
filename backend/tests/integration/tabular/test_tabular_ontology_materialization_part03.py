"""Tabular ontology materialization integration tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403


def test_materialization_upserts_reruns_and_archives_deleted_rows(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["account"]
    )
    table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=[
            {"name": "account_id", "type": "TEXT"},
            {"name": "account_name", "type": "TEXT"},
            {"name": "region", "type": "TEXT"},
            {"name": "renewal_date", "type": "DATE"},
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
        property_mappings=[
            {"property": "region", "column": "region", "type": "string"},
            {"property": "renewal_date", "column": "renewal_date", "type": "date"},
        ],
    )
    rows_by_table = {
        table.id: [
            {
                "account_id": "acct-1",
                "account_name": "Acme",
                "region": "NA",
                "renewal_date": date(2026, 9, 30),
            },
            {
                "account_id": "acct-2",
                "account_name": "Beta",
                "region": "EU",
                "renewal_date": date(2026, 11, 15),
            },
        ]
    }
    _patch_rows(monkeypatch, rows_by_table)

    first = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert first.status == "completed"
    assert first.entity_count == 2
    assert {entity.canonical_name for entity in _entities(db_session, project)} == {
        "Acme",
        "Beta",
    }

    rows_by_table[table.id] = [
        {
            "account_id": "acct-1",
            "account_name": "Acme Renewed",
            "region": "EMEA",
            "renewal_date": date(2027, 1, 31),
        },
        {
            "account_id": "acct-3",
            "account_name": "Gamma",
            "region": "APAC",
            "renewal_date": date(2027, 3, 31),
        },
    ]
    table.row_count = 2
    db_session.add(table)
    db_session.commit()

    second = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert second.status == "completed"
    entities = _entities(db_session, project)
    assert len(entities) == 3
    active_names = {entity.canonical_name for entity in entities if entity.archived_at is None}
    assert active_names == {"Acme Renewed", "Gamma"}
    renewed = next(entity for entity in entities if entity.canonical_name == "Acme Renewed")
    assert renewed.mention_count == 1
    assert renewed.properties["region"] == "EMEA"
    assert renewed.properties["renewal_date"] == "2027-01-31"
    archived = next(entity for entity in entities if entity.canonical_name == "Beta")
    assert archived.archived_at is not None
    archived_id = archived.id

    contributions = list(
        db_session.scalars(
            select(EntityTabularContribution).where(
                col(EntityTabularContribution.mapping_id) == mapping.id,
                col(EntityTabularContribution.entity_id).is_not(None),
            )
        ).all()
    )
    assert {row.identity_values["account_id"] for row in contributions} == {
        "acct-1",
        "acct-3",
    }
    assert {row.source_columns["renewal_date"] for row in contributions} == {
        "2027-01-31",
        "2027-03-31",
    }
    renewed_provenance = list(
        db_session.scalars(
            select(OntologyPropertyProvenance).where(
                col(OntologyPropertyProvenance.entity_id) == renewed.id
            )
        ).all()
    )
    assert {row.property_name for row in renewed_provenance} == {
        "canonical_name",
        "_identity.account_id",
        "region",
        "renewal_date",
    }
    region_provenance = next(row for row in renewed_provenance if row.property_name == "region")
    assert region_provenance.mapping_id == mapping.id
    assert region_provenance.materialization_run_id == second.id
    assert region_provenance.source_kind == "datatable"
    assert region_provenance.source_locator["row_key"]
    assert region_provenance.source_columns == ["region"]
    assert region_provenance.output_locator == {"property": "region"}

    materializations = list(
        db_session.scalars(
            select(AssetMaterialization).where(col(AssetMaterialization.asset_id) == mapping.id)
        ).all()
    )
    assert len(materializations) == 2

    rows_by_table[table.id].append(
        {
            "account_id": "acct-2",
            "account_name": "Beta Restored",
            "region": "EU",
            "renewal_date": date(2027, 6, 30),
        }
    )
    table.row_count = 3
    db_session.add(table)
    db_session.commit()

    restored_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert restored_run.status == "completed"
    restored = next(
        entity
        for entity in _entities(db_session, project)
        if entity.source_identity_key == archived.source_identity_key and entity.archived_at is None
    )
    assert restored.id == archived_id
    assert restored.canonical_name == "Beta Restored"


def test_branch_materialization_revives_the_same_branch_entity_identity(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["branch_account"],
    )
    table = _datatable(
        db_session,
        project,
        name="Branch accounts",
        columns=[
            {"name": "account_id", "type": "TEXT"},
            {"name": "account_name", "type": "TEXT"},
        ],
        pk_columns=["account_id"],
        row_count=2,
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Identity recovery branch",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    rows_by_table = {
        table.id: [
            {"account_id": "keep", "account_name": "Keep"},
            {"account_id": "return", "account_name": "Return"},
        ]
    }
    _patch_rows(monkeypatch, rows_by_table)

    with project_branch_scope(branch.id):
        mapping = _mapping(
            db_session,
            table,
            entity_type="branch_account",
            identity_columns=["account_id"],
            name_column="account_name",
        )
        materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
        )
        db_session.commit()
        returning = next(
            entity for entity in _entities(db_session, project) if entity.canonical_name == "Return"
        )
        returning_id = returning.id

        rows_by_table[table.id] = [{"account_id": "keep", "account_name": "Keep"}]
        materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
        )
        db_session.commit()
        db_session.expire_all()
        assert db_session.get(Entity, returning_id).archived_at is not None

        rows_by_table[table.id].append({"account_id": "return", "account_name": "Return renamed"})
        materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
        )
        db_session.commit()
        restored = next(
            entity
            for entity in _entities(db_session, project)
            if entity.canonical_name == "Return renamed"
        )

    assert restored.id == returning_id
    assert restored.project_branch_id == branch.id
    assert restored.archived_at is None


def test_materialization_rejects_ambiguous_archived_source_identity(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["account"]
    )
    table = _datatable(
        db_session,
        project,
        name="Ambiguous accounts",
        columns=_columns("account_id", "account_name"),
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
    rows_by_table = {table.id: [{"account_id": "acct-1", "account_name": "Original"}]}
    _patch_rows(monkeypatch, rows_by_table)
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    rows_by_table[table.id] = []
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    archived = _entities(db_session, project)[0]
    db_session.add(
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type=archived.entity_type,
            canonical_name="Conflicting archived identity",
            source_asset_kind=archived.source_asset_kind,
            source_asset_id=archived.source_asset_id,
            source_mapping_id=archived.source_mapping_id,
            source_identity_key=archived.source_identity_key,
            archived_at=utcnow(),
        )
    )
    db_session.commit()
    rows_by_table[table.id] = [{"account_id": "acct-1", "account_name": "Returned"}]

    with pytest.raises(RuntimeError, match="multiple archived entities share one source identity"):
        materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
        )


def test_pipeline_context_flows_to_tabular_lineage_and_property_provenance(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["account"]
    )
    table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name", "region"),
        pk_columns=["account_id"],
        row_count=1,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
        property_mappings=[{"property": "region", "column": "region", "type": "string"}],
    )
    _patch_rows(
        monkeypatch,
        {table.id: [{"account_id": "acct-1", "account_name": "Acme", "region": "NA"}]},
    )
    pipeline_run_id = uuid.uuid4()
    pipeline_run_node_id = uuid.uuid4()

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=admin_user.id,
        materialization_context={
            "producer_kind": "managed_pipeline",
            "managed_pipeline_run_id": str(pipeline_run_id),
            "managed_pipeline_run_node_id": str(pipeline_run_node_id),
            "managed_pipeline_definition_id": str(uuid.uuid4()),
            "managed_pipeline_node_key": "publish_accounts",
            "managed_pipeline_node_type": "transform_run",
            "project_id": str(project.id),
            "trigger_actor_id": str(admin_user.id),
        },
    )
    db_session.commit()

    assert run.status == "completed"
    entity = _entities(db_session, project)[0]
    edge = db_session.scalar(
        select(AssetEdge).where(
            col(AssetEdge.upstream_kind) == "datatable",
            col(AssetEdge.upstream_id) == table.id,
            col(AssetEdge.downstream_kind) == "entity",
            col(AssetEdge.downstream_id) == entity.id,
        )
    )
    assert edge is not None
    assert edge.created_by == admin_user.id
    assert edge.edge_metadata["emitter_run_id"] == str(pipeline_run_id)
    assert edge.edge_metadata["managed_pipeline_run_node_id"] == str(pipeline_run_node_id)
    assert "provenance_envelope" not in edge.edge_metadata
    assert edge.locator["identity"] == {"account_id": "acct-1"}
    assert edge.locator["row_key"]
    assert edge.emitter_kind == "system"

    region_provenance = db_session.scalar(
        select(OntologyPropertyProvenance)
        .where(col(OntologyPropertyProvenance.entity_id) == entity.id)
        .where(col(OntologyPropertyProvenance.property_name) == "region")
    )
    assert region_provenance is not None
    assert region_provenance.emitter["tool_name"] == "tabular_ontology.materialize"
    assert region_provenance.emitter["managed_pipeline_run_id"] == str(pipeline_run_id)
    assert region_provenance.emitter["managed_pipeline_run_node_id"] == str(pipeline_run_node_id)

    materialization = db_session.scalar(
        select(AssetMaterialization)
        .where(col(AssetMaterialization.asset_id) == mapping.id)
        .order_by(col(AssetMaterialization.emitted_at).desc())
    )
    assert materialization is not None
    assert materialization.metadata_json["materialization_context"][
        "managed_pipeline_run_id"
    ] == str(pipeline_run_id)


def test_materialization_records_row_level_identity_failures(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["account"]
    )
    table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name"),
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
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {"account_id": "acct-1", "account_name": "Acme"},
                {"account_id": None, "account_name": "No Key LLC"},
            ]
        },
    )

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert run.status == "completed_with_errors"
    assert run.entity_count == 1
    assert run.failed_row_count == 1
    assert run.failures[0]["row_index"] == 1
    assert "identity columns" in run.failures[0]["error"]
