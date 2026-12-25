"""Identifier-claim coverage checks for ontology E2E audits."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.models.assets.edges import AssetEdge
from backend.models.base import utcnow
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
    EntityIdentifierClaim,
    IdentityNamespace,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.projection import entity_projection_payload
from backend.modules.ontology.e2e_path_audit.projection.entities import (
    add_entity_projection_findings,
)

_DEFAULT_SOURCE_LOCATOR = object()


def _orcid_namespace(session: Session, project: Project) -> IdentityNamespace:
    return session.exec(
        select(IdentityNamespace)
        .where(col(IdentityNamespace.tenant_id) == project.tenant_id)
        .where(col(IdentityNamespace.name) == "orcid")
    ).one()


def test_identifier_claim_summary_excludes_archived_entities_from_active_counts(
    db_session: Session,
    project: Project,
) -> None:
    namespace = _orcid_namespace(db_session, project)
    active = _entity(db_session, project, name="Active Author")
    archived = _entity(db_session, project, name="Archived Author", archived=True)
    db_session.flush()
    _claim(db_session, project, namespace=namespace, entity=active)
    _claim(db_session, project, namespace=namespace, entity=archived)
    db_session.commit()

    payload = entity_projection_payload(db_session, project, limit=10)

    claim_row = payload["identifier_claims_by_namespace"][0]
    assert claim_row["entity_type"] == "author"
    assert claim_row["namespace"] == "orcid"
    assert claim_row["active_claims"] == 1
    assert claim_row["claimed_entities"] == 1
    assert claim_row["source_located"] == 1
    assert payload["archived_entity_identifier_claims"] == {
        "archived_entity_claims": 1,
        "archived_entities": 1,
        "revision_covered_claims": 0,
        "revision_covered_entities": 0,
        "revision_uncovered_claims": 1,
        "revision_uncovered_entities": 1,
    }
    archived_top = payload["archived_entity_identifier_claims_top"]
    assert archived_top == [
        {
            "entity_type": "author",
            "namespace": "orcid",
            "archived_entity_claims": 1,
            "archived_entities": 1,
            "revision_covered_claims": 0,
            "revision_uncovered_claims": 1,
        }
    ]
    assert payload["unbound_identifier_claims_top"] == []
    assert set(payload["stage_timings_sec"]) >= {
        "entities_by_type",
        "source_entity_contributions",
        "tabular_contributions",
        "tabular_entity_lineage",
        "identifier_claims_by_namespace",
        "archived_entity_identifier_claims",
        "missing_identifier_claim_source_locators",
        "unbound_identifier_claims",
    }
    assert all(value >= 0 for value in payload["stage_timings_sec"].values())

    findings: list[dict] = []
    add_entity_projection_findings(findings, payload)

    assert findings == [
        {
            "severity": "warning",
            "code": "archived_entity_identifier_claims_uncovered",
            "message": (
                "Unrevoked identifier claims remain attached to archived entities "
                "outside the active graph revision chain. They are excluded from "
                "active read-model claim coverage and should be revoked or covered "
                "by revision membership."
            ),
            "count": 1,
            "summary": payload["archived_entity_identifier_claims"],
            "details": archived_top,
        }
    ]


def test_identifier_claim_summary_ignores_inactive_revision_pointer(
    db_session: Session,
    project: Project,
) -> None:
    namespace = _orcid_namespace(db_session, project)
    canonical = _entity(db_session, project, name="Canonical Author")
    archived = _entity(db_session, project, name="Archived Author", archived=True)
    _claim(db_session, project, namespace=namespace, entity=archived)
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_INACTIVE,
        source_kind="test",
    )
    db_session.add(revision)
    db_session.flush()
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=archived.id,
            membership_status="merged",
        )
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()

    payload = entity_projection_payload(db_session, project, limit=10)

    assert payload["archived_entity_identifier_claims"] == {
        "archived_entity_claims": 1,
        "archived_entities": 1,
        "revision_covered_claims": 0,
        "revision_covered_entities": 0,
        "revision_uncovered_claims": 1,
        "revision_uncovered_entities": 1,
    }
    assert payload["archived_entity_identifier_claims_top"] == [
        {
            "entity_type": "author",
            "namespace": "orcid",
            "archived_entity_claims": 1,
            "archived_entities": 1,
            "revision_covered_claims": 0,
            "revision_uncovered_claims": 1,
        }
    ]


def test_identifier_claim_summary_flags_unbound_claims(
    db_session: Session,
    project: Project,
) -> None:
    namespace = _orcid_namespace(db_session, project)
    db_session.flush()
    _claim(db_session, project, namespace=namespace, entity=None)
    db_session.commit()

    payload = entity_projection_payload(db_session, project, limit=10)

    assert payload["identifier_claims_by_namespace"] == []
    assert payload["archived_entity_identifier_claims"] == {
        "archived_entity_claims": 0,
        "archived_entities": 0,
        "revision_covered_claims": 0,
        "revision_covered_entities": 0,
        "revision_uncovered_claims": 0,
        "revision_uncovered_entities": 0,
    }
    assert payload["archived_entity_identifier_claims_top"] == []
    assert payload["unbound_identifier_claims_top"] == [
        {
            "entity_type": "author",
            "namespace": "orcid",
            "unbound_claims": 1,
            "missing_entity_rows": 0,
            "null_entity_references": 1,
        }
    ]

    findings: list[dict] = []
    add_entity_projection_findings(findings, payload)

    assert findings == [
        {
            "severity": "error",
            "code": "unbound_identifier_claims",
            "message": (
                "Unrevoked identifier claims are not bound to live or archived entity "
                "rows. Resolution evidence must stay attached to an entity or be "
                "revoked."
            ),
            "details": payload["unbound_identifier_claims_top"],
        }
    ]


def test_identifier_claim_summary_flags_missing_source_locators(
    db_session: Session,
    project: Project,
) -> None:
    namespace = _orcid_namespace(db_session, project)
    db_session.flush()
    entity = _entity(db_session, project, name="Active Author")
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Author record",
        source_path="author.txt",
        source_type="upload",
        filename="author.txt",
        content_type="text/plain",
        checksum=uuid.uuid4().hex,
    )
    db_session.add(document)
    db_session.flush()
    source_asset_id = document.id
    _claim(
        db_session,
        project,
        namespace=namespace,
        entity=entity,
        source_asset_kind="document",
        source_asset_id=source_asset_id,
        source_locator=None,
    )
    db_session.add(
        AssetEdge(
            tenant_id=project.tenant_id,
            upstream_kind="document",
            upstream_id=source_asset_id,
            downstream_kind="entity",
            downstream_id=entity.id,
            edge_type="produces",
            locator={"chunk_id": "chunk-1"},
        )
    )
    db_session.commit()

    payload = entity_projection_payload(db_session, project, limit=10)

    assert payload["missing_identifier_claim_source_locators"] == {
        "missing_source_locator_claims": 1,
        "edge_repairable_claims": 1,
        "unrepairable_claims": 0,
    }
    assert payload["missing_identifier_claim_source_locators_top"] == [
        {
            "entity_type": "author",
            "namespace": "orcid",
            "missing_source_locator_claims": 1,
            "edge_repairable_claims": 1,
        }
    ]

    findings: list[dict] = []
    add_entity_projection_findings(findings, payload)

    assert findings == [
        {
            "severity": "warning",
            "code": "identifier_claim_source_locators_missing",
            "message": (
                "Active identifier claims are missing source locators. Resolution "
                "can still use the identifier value, but claim-level evidence should "
                "be repaired from source lineage or regenerated from source-defined "
                "projection contracts."
            ),
            "count": 1,
            "summary": payload["missing_identifier_claim_source_locators"],
            "details": payload["missing_identifier_claim_source_locators_top"],
        }
    ]


def test_identifier_claim_summary_treats_empty_source_locator_as_missing(
    db_session: Session,
    project: Project,
) -> None:
    namespace = _orcid_namespace(db_session, project)
    db_session.flush()
    entity = _entity(db_session, project, name="Active Author")
    _claim(db_session, project, namespace=namespace, entity=entity, source_locator={})
    db_session.commit()

    payload = entity_projection_payload(db_session, project, limit=10)

    assert payload["identifier_claims_by_namespace"] == [
        {
            "entity_type": "author",
            "namespace": "orcid",
            "active_claims": 1,
            "claimed_entities": 1,
            "source_located": 0,
        }
    ]
    assert payload["missing_identifier_claim_source_locators"] == {
        "missing_source_locator_claims": 1,
        "edge_repairable_claims": 0,
        "unrepairable_claims": 1,
    }


def _entity(
    session: Session,
    project: Project,
    *,
    name: str,
    archived: bool = False,
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
        archived_at=utcnow() if archived else None,
    )
    session.add(entity)
    session.flush()
    return entity


def _claim(
    session: Session,
    project: Project,
    *,
    namespace: IdentityNamespace,
    entity: Entity | None,
    source_asset_kind: str | None = None,
    source_asset_id: uuid.UUID | None = None,
    source_locator: dict | None | object = _DEFAULT_SOURCE_LOCATOR,
) -> EntityIdentifierClaim:
    resolved_source_locator = (
        {"chunk_id": "chunk-1"} if source_locator is _DEFAULT_SOURCE_LOCATOR else source_locator
    )
    claim = EntityIdentifierClaim(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=entity.id if entity is not None else None,
        entity_type_name=entity.entity_type if entity is not None else "author",
        namespace_id=namespace.id,
        namespace_name=namespace.name,
        raw_value="0000-0001-0000-0001",
        normalized_value="0000-0001-0000-0001",
        source_asset_kind=source_asset_kind,
        source_asset_id=source_asset_id,
        source_locator=resolved_source_locator,
        validation_status="valid",
    )
    session.add(claim)
    session.flush()
    return claim
