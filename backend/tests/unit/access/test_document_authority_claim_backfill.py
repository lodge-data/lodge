from __future__ import annotations

from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    IDENTIFIER_CLAIM_VALID,
    EntityIdentifierClaim,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.document_authority.claims import (
    _authority_source_exists_sql,
    _proposal_cte,
)


def test_document_authority_claim_backfill_copies_single_non_person_authority_claim(
    db_session: Session,
    project: Project,
) -> None:
    namespace = _namespace(db_session, project, "ror_id")
    contract = _contract(project, entity_type="institution", namespace="ror_id")
    document = _document(db_session, project)
    authority = _entity(db_session, project, "institution", "University of Chicago")
    target = _entity(
        db_session,
        project,
        "institution",
        " University   of Chicago ",
        source_asset_id=document.id,
    )
    claim = EntityIdentifierClaim(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=authority.id,
        entity_type_name="institution",
        namespace_id=namespace.id,
        namespace_name=namespace.name,
        raw_value="https://ror.org/024mw5h28",
        normalized_value="024mw5h28",
        validation_status=IDENTIFIER_CLAIM_VALID,
    )
    db_session.add_all([contract, claim])
    db_session.commit()

    dry_run = ir.backfill_document_authority_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="institution",
        dry_run=True,
    )

    assert dry_run["status"] == "dry_run"
    assert dry_run["total_proposals"] == 1
    assert dry_run["affected_claims"] == 1
    assert _claims_for_entity(db_session, target.id) == []

    result = ir.backfill_document_authority_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="institution",
    )
    db_session.commit()

    assert result["status"] == "completed"
    assert result["entity_unique_namespaces"] == ["ror_id"]
    assert result["total_proposals"] == 1
    assert result["affected_claims"] == 1
    copied = _claims_for_entity(db_session, target.id)
    assert len(copied) == 1
    assert copied[0].namespace_name == "ror_id"
    assert copied[0].normalized_value == "024mw5h28"
    assert copied[0].metadata_json["source"] == (
        "document_authority.local_authority_claim_copy"
    )
    assert copied[0].metadata_json["contract_id"] == str(contract.id)


def test_identity_accuracy_backfill_runs_document_authority_claim_copy(
    db_session: Session,
    project: Project,
) -> None:
    namespace = _namespace(db_session, project, "ror_id")
    contract = _contract(project, entity_type="institution", namespace="ror_id")
    document = _document(db_session, project)
    authority = _entity(db_session, project, "institution", "University of Chicago")
    target = _entity(
        db_session,
        project,
        "institution",
        "University of Chicago",
        source_asset_id=document.id,
    )
    db_session.add_all(
        [
            contract,
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=authority.id,
                entity_type_name="institution",
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value="https://ror.org/024mw5h28",
                normalized_value="024mw5h28",
                validation_status=IDENTIFIER_CLAIM_VALID,
            ),
        ]
    )
    db_session.commit()

    payload = ir.collect_identity_resolution_accuracy_audit(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["institution"],
        backfill_source_claims=True,
    )

    assert payload["options"]["source_defined_claims_inserted"] == 1
    copied = _claims_for_entity(db_session, target.id)
    assert len(copied) == 1
    assert copied[0].metadata_json["source"] == (
        "document_authority.local_authority_claim_copy"
    )


def test_document_authority_claim_backfill_skips_person_like_types(
    db_session: Session,
    project: Project,
) -> None:
    _namespace(db_session, project, "openalex_author_id")
    db_session.add(_contract(project, entity_type="author", namespace="openalex_author_id"))
    db_session.commit()

    result = ir.backfill_document_authority_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
    )

    assert result["status"] == "skipped"
    assert result["reason"] == "person_like_entity_type"


def test_document_authority_claim_backfill_requires_single_authority_candidate(
    db_session: Session,
    project: Project,
) -> None:
    namespace = _namespace(db_session, project, "ror_id")
    document = _document(db_session, project)
    authorities = [
        _entity(db_session, project, "institution", "Ambiguous Lab"),
        _entity(db_session, project, "institution", "Ambiguous Lab"),
    ]
    _entity(
        db_session,
        project,
        "institution",
        "Ambiguous Lab",
        source_asset_id=document.id,
    )
    db_session.add(_contract(project, entity_type="institution", namespace="ror_id"))
    db_session.flush()
    for index, authority in enumerate(authorities, start=1):
        db_session.add(
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=authority.id,
                entity_type_name="institution",
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value=f"ror-{index}",
                normalized_value=f"ror-{index}",
                validation_status=IDENTIFIER_CLAIM_VALID,
            )
        )
    db_session.commit()

    result = ir.backfill_document_authority_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="institution",
    )

    assert result["status"] == "completed"
    assert result["total_proposals"] == 0
    assert result["affected_claims"] == 0


def test_document_authority_claim_backfill_ignores_document_sourced_claims(
    db_session: Session,
    project: Project,
) -> None:
    namespace = _namespace(db_session, project, "ror_id")
    first_document = _document(db_session, project)
    second_document = _document(db_session, project)
    document_source = _entity(
        db_session,
        project,
        "institution",
        "Document Only Lab",
        source_asset_id=first_document.id,
    )
    target = _entity(
        db_session,
        project,
        "institution",
        "Document Only Lab",
        source_asset_id=second_document.id,
    )
    db_session.add_all(
        [
            _contract(project, entity_type="institution", namespace="ror_id"),
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=document_source.id,
                entity_type_name="institution",
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value="https://ror.org/01document",
                normalized_value="01document",
                validation_status=IDENTIFIER_CLAIM_VALID,
            ),
        ]
    )
    db_session.commit()

    result = ir.backfill_document_authority_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="institution",
    )

    assert result["status"] == "completed"
    assert result["total_proposals"] == 0
    assert result["affected_claims"] == 0
    assert _claims_for_entity(db_session, target.id) == []


def test_document_authority_backfill_bounds_authority_scan_to_target_names() -> None:
    sql = _proposal_cte()

    assert "target_entities AS MATERIALIZED" in sql
    assert "target_names AS MATERIALIZED" in sql
    assert "authority_entities AS MATERIALIZED" in sql
    assert "JOIN target_names target_name" in sql
    assert "AND e.source_asset_kind IS DISTINCT FROM :document_kind" in sql
    assert sql.index("target_names AS MATERIALIZED") < sql.index(
        "authority_entities AS MATERIALIZED"
    )
    assert sql.count("AND existing.namespace_name = claim.namespace_name") == 1
    assert sql.index("AND existing.namespace_name = claim.namespace_name") > sql.index(
        "proposal_rows AS"
    )


def test_document_authority_backfill_checks_authority_sources_before_repair_cte() -> None:
    sql = _authority_source_exists_sql()

    assert "LIMIT 1" in sql
    assert sql.index("FROM entities e") < sql.index("JOIN entity_identifier_claims claim")
    assert "AND e.source_asset_kind IS DISTINCT FROM :document_kind" in sql
    assert "AND claim.namespace_name = ANY(:namespaces)" in sql


def _namespace(db_session: Session, project: Project, name: str):
    return next(
        namespace
        for namespace in ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
        if namespace.name == name
    )


def _contract(
    project: Project,
    *,
    entity_type: str,
    namespace: str,
) -> EntityResolutionContract:
    return EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        version=1,
        enabled=True,
        strategy="deterministic_only",
        identifier_role_config={
            "namespaces": [{"namespace": namespace, "role": "entity_unique"}],
        },
    )


def _document(db_session: Session, project: Project) -> Document:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Document",
        source_path="source:openalex_works:W123.txt",
    )
    db_session.add(document)
    db_session.flush()
    return document


def _entity(
    db_session: Session,
    project: Project,
    entity_type: str,
    name: str,
    *,
    source_asset_id=None,
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind=AssetKind.DOCUMENT.value if source_asset_id else None,
        source_asset_id=source_asset_id,
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def _claims_for_entity(db_session: Session, entity_id):
    return list(
        db_session.exec(
            select(EntityIdentifierClaim)
            .where(col(EntityIdentifierClaim.entity_id) == entity_id)
            .order_by(col(EntityIdentifierClaim.namespace_name))
        )
    )
