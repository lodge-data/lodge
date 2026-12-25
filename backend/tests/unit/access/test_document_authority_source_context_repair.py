from __future__ import annotations

from sqlmodel import Session, col, select

import backend.modules.ontology.document_authority.source_context_repair as repair_module
from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import EntityTabularContribution, TabularOntologyMapping
from backend.modules.assets import AssetKind
from backend.modules.ontology.document_authority.source_context_repair import (
    SOURCE_CONTEXT_REPAIR_METADATA_KEY,
    repair_document_authority_source_context_mappings,
)
from backend.tests.unit.ontology.test_document_context_identifier_claims import (
    _datatable,
    _mapping,
    _openalex_authorship_mappings,
    _run,
)


def test_source_context_repair_reactivates_only_guarded_mapping_targets(
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    authorship_mapping, author_mapping, _publication_mapping = _openalex_authorship_mappings(
        db_session,
        project,
    )
    eligible_table = _datatable(project, "source-author-context")
    eligible_mapping = _mapping(
        project,
        eligible_table,
        entity_type="source_author_context",
        identity_columns=["work_id", "author_id"],
        name_column="author_name",
        identity_resolution={},
    )
    eligible_mapping.status = "superseded"
    author_table = db_session.get(DataTable, author_mapping.datatable_id)
    assert author_table is not None
    blocked_mapping = _mapping(
        project,
        author_table,
        entity_type="author",
        identity_columns=["work_id", "author_id"],
        name_column="author_name",
        identity_resolution={},
    )
    blocked_mapping.status = "superseded"
    blocked_mapping.version = 2
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Work W999",
        source_path="source:openalex_works:W999.txt",
    )
    document_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Katherine Johnson",
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=document.id,
    )
    db_session.add_all([eligible_table, eligible_mapping, blocked_mapping, document])
    db_session.flush()
    eligible_run = _run(project, eligible_mapping)
    blocked_run = _run(project, blocked_mapping)
    db_session.add_all([document_entity, eligible_run, blocked_run])
    db_session.flush()
    db_session.add_all(
        [
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=eligible_mapping.datatable_id,
                mapping_id=eligible_mapping.id,
                materialization_run_id=eligible_run.id,
                entity_id=None,
                row_key="eligible",
                identity_values={"work_id": "W999", "author_id": "A999"},
                source_columns={"author_name": "Katherine Johnson"},
                source_asset_kind=AssetKind.DATATABLE.value,
                source_asset_id=eligible_mapping.datatable_id,
            ),
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=blocked_mapping.datatable_id,
                mapping_id=blocked_mapping.id,
                materialization_run_id=blocked_run.id,
                entity_id=None,
                row_key="blocked",
                identity_values={"work_id": "W999", "author_id": "A999"},
                source_columns={"author_name": "Katherine Johnson"},
                source_asset_kind=AssetKind.DATATABLE.value,
                source_asset_id=blocked_mapping.datatable_id,
            ),
        ]
    )
    db_session.commit()
    monkeypatch.setattr(
        repair_module,
        "datatable_source_health",
        lambda _session, *, datatable: {
            "status": "readable",
            "source_tier": "test",
            "reason": None,
            "issues": [],
        },
    )

    dry_run = repair_document_authority_source_context_mappings(
        db_session,
        project=project,
        entity_type_name="author",
        namespaces=["openalex_author_id"],
        actor_id=None,
        apply=False,
    )

    db_session.refresh(eligible_mapping)
    db_session.refresh(blocked_mapping)
    assert dry_run["target_mapping_count"] == 1
    assert dry_run["eligible_mapping_count"] == 1
    assert dry_run["activated_mapping_count"] == 0
    assert dry_run["projection_invalidated"] is False
    assert dry_run["source_context_repair_plan"][
        "inactive_mapping_ids_with_active_replacement"
    ] == [str(blocked_mapping.id)]
    assert dry_run["source_context_repair_plan"][
        "inactive_mapping_ids_without_active_replacement"
    ] == [str(eligible_mapping.id)]
    assert dry_run["details"][0]["mapping_id"] == str(eligible_mapping.id)
    assert dry_run["skipped"] == []
    assert eligible_mapping.status == "superseded"
    assert blocked_mapping.status == "superseded"

    applied = repair_document_authority_source_context_mappings(
        db_session,
        project=project,
        entity_type_name="author",
        namespaces=["openalex_author_id"],
        actor_id=None,
        apply=True,
    )

    db_session.refresh(eligible_mapping)
    db_session.refresh(blocked_mapping)
    assert applied["activated_mapping_count"] == 1
    assert applied["projection_invalidated"] is True
    assert eligible_mapping.status == "active"
    assert blocked_mapping.status == "superseded"
    assert eligible_mapping.mapping_config[SOURCE_CONTEXT_REPAIR_METADATA_KEY][
        "previous_status"
    ] == "superseded"
    event = db_session.exec(
        select(DomainEvent).where(col(DomainEvent.asset_id) == eligible_mapping.id)
    ).one()
    assert (
        event.verb
        == "ontology.document_authority.source_context_mapping_reactivated"
    )
    assert event.payload["previous_status"] == "superseded"
    assert event.payload["document_entity_type"] == "author"


def test_source_context_repair_skips_unreadable_source_mapping(
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    missing_source_mapping = _source_context_repair_candidate(
        db_session,
        project,
        datatable_name="missing-source-authorships",
        work_id="W404",
        author_id="A404",
        author_name="Missing Source",
    )
    _stub_source_health(
        monkeypatch,
        status="unreadable",
        reason="missing object-storage blob",
        issues=["missing object-storage blob"],
    )

    payload = repair_document_authority_source_context_mappings(
        db_session,
        project=project,
        entity_type_name="author",
        namespaces=["openalex_author_id"],
        actor_id=None,
        apply=True,
    )

    db_session.refresh(missing_source_mapping)
    assert payload["target_mapping_count"] == 1
    assert payload["eligible_mapping_count"] == 0
    assert payload["activated_mapping_count"] == 0
    assert payload["skipped_mapping_count"] == 1
    assert payload["skipped"][0]["reason"] == "source_unreadable"
    assert payload["skipped"][0]["source_health_status"] == "unreadable"
    assert payload["projection_invalidated"] is False
    assert missing_source_mapping.status == "superseded"


def test_source_context_repair_skips_unknown_source_health(
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    source_mapping = _source_context_repair_candidate(
        db_session,
        project,
        datatable_name="unknown-source-authorships",
        work_id="W405",
        author_id="A405",
        author_name="Unknown Health",
    )
    _stub_source_health(
        monkeypatch,
        status="unknown",
        reason="object-storage existence check failed",
        issues=["object-storage existence check failed"],
    )

    payload = repair_document_authority_source_context_mappings(
        db_session,
        project=project,
        entity_type_name="author",
        namespaces=["openalex_author_id"],
        actor_id=None,
        apply=True,
    )

    db_session.refresh(source_mapping)
    assert payload["target_mapping_count"] == 1
    assert payload["eligible_mapping_count"] == 0
    assert payload["activated_mapping_count"] == 0
    assert payload["skipped_mapping_count"] == 1
    assert payload["skipped"][0]["reason"] == "source_health_unknown"
    assert payload["skipped"][0]["source_health_status"] == "unknown"
    assert payload["projection_invalidated"] is False
    assert source_mapping.status == "superseded"


def test_source_context_repair_noops_without_source_context_targets(
    db_session: Session,
    project: Project,
) -> None:
    _authorship_mapping, _author_mapping, _publication_mapping = (
        _openalex_authorship_mappings(db_session, project)
    )
    db_session.commit()

    payload = repair_document_authority_source_context_mappings(
        db_session,
        project=project,
        entity_type_name="author",
        namespaces=["openalex_author_id"],
        actor_id=None,
        apply=True,
    )

    assert payload["target_mapping_count"] == 0
    assert payload["activated_mapping_count"] == 0
    assert payload["projection_invalidated"] is False


def _source_context_repair_candidate(
    db_session: Session,
    project: Project,
    *,
    datatable_name: str,
    work_id: str,
    author_id: str,
    author_name: str,
) -> TabularOntologyMapping:
    _authorship_mapping, _author_mapping, _publication_mapping = (
        _openalex_authorship_mappings(db_session, project)
    )
    source_table = _datatable(project, datatable_name)
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title=f"Work {work_id}",
        source_path=f"source:openalex_works:{work_id}.txt",
    )
    source_mapping = _mapping(
        project,
        source_table,
        entity_type="source_author_context",
        identity_columns=["work_id", "author_id"],
        name_column="author_name",
        identity_resolution={},
    )
    source_mapping.status = "superseded"
    db_session.add_all([document, source_table, source_mapping])
    db_session.flush()
    run = _run(project, source_mapping)
    document_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name=author_name,
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=document.id,
    )
    db_session.add_all([document_entity, run])
    db_session.flush()
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=source_mapping.datatable_id,
            mapping_id=source_mapping.id,
            materialization_run_id=run.id,
            entity_id=None,
            row_key=f"{work_id}:{author_id}",
            identity_values={"work_id": work_id, "author_id": author_id},
            source_columns={"author_name": author_name},
            source_asset_kind=AssetKind.DATATABLE.value,
            source_asset_id=source_mapping.datatable_id,
        )
    )
    db_session.commit()
    return source_mapping


def _stub_source_health(
    monkeypatch,
    *,
    status: str,
    reason: str | None,
    issues: list[str],
) -> None:
    monkeypatch.setattr(
        repair_module,
        "datatable_source_health",
        lambda _session, *, datatable: {
            "status": status,
            "source_tier": "test" if status == "readable" else None,
            "reason": reason,
            "issues": issues,
        },
    )
