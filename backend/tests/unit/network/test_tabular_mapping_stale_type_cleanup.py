import uuid

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.predecessor_orphans import (
    archive_stale_orphan_entities,
)
from backend.modules.ontology.tabular_mapping.materialization.type_cleanup import (
    archive_stale_type_mismatched_entities,
)


def test_archives_entities_no_longer_produced_by_active_datatable_mapping(
    db_session: Session,
    project: Project,
) -> None:
    datatable = _datatable(project, "wikidata")
    other_datatable = _datatable(project, "other")
    mapping = _mapping(project, datatable, entity_type="wikidata_entity")
    wrong_type_entity = _source_entity(project, datatable, entity_type="publication")
    supported_entity = _source_entity(project, datatable, entity_type="wikidata_entity")
    externally_supported_entity = _source_entity(project, datatable, entity_type="institution")
    other_mapping = _mapping(project, other_datatable, entity_type="institution")
    other_run = _run(project, other_datatable, other_mapping)
    db_session.add_all(
        [
            datatable,
            other_datatable,
            mapping,
            wrong_type_entity,
            supported_entity,
            externally_supported_entity,
            other_mapping,
            other_run,
        ]
    )
    db_session.flush()
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=other_datatable.id,
            mapping_id=other_mapping.id,
            materialization_run_id=other_run.id,
            entity_id=externally_supported_entity.id,
            row_key="external-support",
        )
    )
    db_session.commit()

    archived = archive_stale_type_mismatched_entities(
        db_session,
        mapping=mapping,
        datatable=datatable,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    db_session.refresh(wrong_type_entity)
    db_session.refresh(supported_entity)
    db_session.refresh(externally_supported_entity)

    assert archived == 1
    assert wrong_type_entity.archived_at is not None
    assert supported_entity.archived_at is None
    assert externally_supported_entity.archived_at is None


def test_branch_type_cleanup_never_archives_main_entities(
    db_session: Session,
    project: Project,
) -> None:
    datatable = _datatable(project, "branch-source")
    main_mapping = _mapping(project, datatable, entity_type="main_type")
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="cleanup-branch",
        clock_at=utcnow(),
        status="active",
    )
    main_entity = _source_entity(project, datatable, entity_type="main_type")
    db_session.add_all([datatable, main_mapping, main_entity, branch])
    db_session.flush()
    db_session.commit()

    with project_branch_scope(branch.id):
        branch_mapping = _mapping(project, datatable, entity_type="branch_type")
        branch_mapping.project_branch_id = branch.id
        branch_entity = _source_entity(project, datatable, entity_type="main_type")
        branch_entity.project_branch_id = branch.id
        db_session.add_all([branch_mapping, branch_entity])
        db_session.commit()
        archived = archive_stale_type_mismatched_entities(
            db_session,
            mapping=branch_mapping,
            datatable=datatable,
            tenant_id=project.tenant_id,
        )
        db_session.commit()
        db_session.refresh(branch_entity)
        branch_archived_at = branch_entity.archived_at

    db_session.refresh(main_entity)
    assert archived == 1
    assert main_entity.archived_at is None
    assert branch_archived_at is not None


def test_branch_orphan_cleanup_never_archives_main_entities(
    db_session: Session,
    project: Project,
) -> None:
    datatable = _datatable(project, "branch-orphans")
    main_predecessor = _mapping(project, datatable, entity_type="account")
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="orphan-cleanup-branch",
        clock_at=utcnow(),
        status="active",
    )
    main_entity = _source_entity(project, datatable, entity_type="account")
    main_entity.source_mapping_id = main_predecessor.id
    main_entity.properties = {
        "_tabular": {
            "datatable_id": str(datatable.id),
            "mapping_id": str(main_predecessor.id),
        }
    }
    db_session.add_all([datatable, main_predecessor, main_entity, branch])
    db_session.commit()

    with project_branch_scope(branch.id):
        branch_predecessor = _mapping(project, datatable, entity_type="account")
        branch_predecessor.project_branch_id = branch.id
        current_mapping = _mapping(project, datatable, entity_type="account")
        current_mapping.project_branch_id = branch.id
        current_mapping.version = 2
        branch_entity = _source_entity(project, datatable, entity_type="account")
        branch_entity.project_branch_id = branch.id
        branch_entity.source_mapping_id = branch_predecessor.id
        branch_entity.properties = {
            "_tabular": {
                "datatable_id": str(datatable.id),
                "mapping_id": str(branch_predecessor.id),
            }
        }
        run = _run(project, datatable, current_mapping)
        run.project_branch_id = branch.id
        db_session.add_all([branch_predecessor, current_mapping, branch_entity, run])
        db_session.commit()

        archived = archive_stale_orphan_entities(
            db_session,
            mapping=current_mapping,
            datatable=datatable,
            validation=MappingValidation(
                entity_type="account",
                identity_columns=["id"],
                name_column="id",
                property_mappings=[],
                relationship_mappings=[],
                aggregation="row_per_entity",
            ),
            tenant_id=project.tenant_id,
            run=run,
            predecessor_mapping_ids=[main_predecessor.id, branch_predecessor.id],
        )
        db_session.commit()
        db_session.refresh(branch_entity)
        branch_archived_at = branch_entity.archived_at

    db_session.refresh(main_entity)
    # The inherited entity is archived as the branch's own copy; Main keeps its row.
    assert archived == 2
    assert main_entity.archived_at is None
    assert branch_archived_at is not None


def _datatable(project: Project, name: str) -> DataTable:
    return DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "id", "type": "TEXT"}],
        row_count=1,
        source_filename=f"{name}.csv",
    )


def _mapping(project: Project, datatable: DataTable, *, entity_type: str) -> TabularOntologyMapping:
    return TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        version=1,
        status="active",
        name=f"{entity_type} mapping",
        schema_fingerprint="test-schema",
        mapping_config={
            "entity_type": entity_type,
            "identity_columns": ["id"],
            "name_column": "id",
            "property_mappings": [],
            "relationship_mappings": [],
            "aggregation": "row_per_entity",
        },
    )


def _source_entity(project: Project, datatable: DataTable, *, entity_type: str) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=f"{entity_type} row",
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=datatable.id,
    )


def _run(
    project: Project,
    datatable: DataTable,
    mapping: TabularOntologyMapping,
) -> TabularOntologyMaterializationRun:
    return TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        mapping_id=mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )


@pytest.mark.parametrize("mapping_mode", ["active", "null_type", "retired"])
def test_type_gate_preserves_placeholders_documents_and_unknown_active_types(
    db_session: Session, project: Project, mapping_mode: str
) -> None:
    from backend.models.documents.documents import Document
    from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution

    table = _datatable(project, "type-filter")
    mapping = _mapping(project, table, entity_type="current")
    if mapping_mode == "null_type":
        mapping.mapping_config = {**mapping.mapping_config, "entity_type": None}
    elif mapping_mode == "retired":
        mapping.status = "retired"
    supported = _source_entity(project, table, entity_type="current")
    placeholder = _source_entity(project, table, entity_type="old_type")
    placeholder.properties = {"_tabular": {"unresolved_target": True}}
    string_placeholder = _source_entity(project, table, entity_type="old_type")
    string_placeholder.properties = {"_tabular": {"unresolved_target": "true"}}
    removed = _source_entity(project, table, entity_type="old_type")
    explicit_false = _source_entity(project, table, entity_type="old_type")
    explicit_false.properties = {"_tabular": {"unresolved_target": False}}
    documented = _source_entity(project, table, entity_type="old_type")
    document = Document(
        title="source",
        source_path="/test/source",
        mime_type="text/plain",
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.add_all(
        [
            table,
            mapping,
            supported,
            placeholder,
            string_placeholder,
            removed,
            explicit_false,
            documented,
            document,
        ]
    )
    db_session.flush()
    db_session.add(
        EntityDocumentContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=documented.id,
            document_id=document.id,
        )
    )
    db_session.commit()
    archived = archive_stale_type_mismatched_entities(
        db_session, mapping=mapping, datatable=table, tenant_id=project.tenant_id
    )
    db_session.commit()
    for entity in [supported, placeholder, string_placeholder, removed, explicit_false, documented]:
        db_session.refresh(entity)
    assert archived == (2 if mapping_mode == "active" else 0)
    assert all(
        entity.archived_at is None
        for entity in [supported, placeholder, string_placeholder, documented]
    )
    assert (removed.archived_at is not None) == (mapping_mode == "active")
    assert (explicit_false.archived_at is not None) == (mapping_mode == "active")


def test_type_cleanup_plan_does_not_read_json_before_allowed_type_rejection(
    db_session: Session, project: Project
) -> None:
    from sqlalchemy import event

    table = _datatable(project, "plan-source")
    mapping = _mapping(project, table, entity_type="current")
    entity = _source_entity(project, table, entity_type="current")
    db_session.add_all([table, mapping, entity])
    db_session.commit()
    captured = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if "WITH active_mapping_types AS" in statement:
            captured.append((statement, parameters))

    event.listen(db_session.get_bind(), "before_cursor_execute", capture)
    try:
        assert (
            archive_stale_type_mismatched_entities(
                db_session, mapping=mapping, datatable=table, tenant_id=project.tenant_id
            )
            == 0
        )
    finally:
        event.remove(db_session.get_bind(), "before_cursor_execute", capture)
    assert len(captured) == 1
    statement, parameters = captured[0]
    plan = (
        db_session.connection()
        .exec_driver_sql("EXPLAIN (FORMAT JSON) " + statement, parameters)
        .scalar_one()[0]["Plan"]
    )

    def nodes(node):
        yield node
        for child in node.get("Plans", []):
            yield from nodes(child)

    entity_scans = [
        node
        for node in nodes(plan)
        if node.get("Relation Name") == "entities" and "Scan" in node["Node Type"]
    ]
    assert entity_scans
    assert all("properties" not in node.get("Filter", "") for node in entity_scans)
