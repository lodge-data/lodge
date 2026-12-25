"""Archived-entity identifier claim cleanup tests."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
    EntityIdentifierClaim,
    IdentityNamespace,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identifier_claims.archive_cleanup import (
    archived_identifier_claim_health,
    revoke_archived_uncovered_identifier_claims_for_project,
)


def test_revoke_archived_uncovered_identifier_claims(
    db_session: Session,
    project: Project,
) -> None:
    namespace = _namespace(db_session, project)
    active = _entity(db_session, project, archived=False)
    archived = _entity(db_session, project, name="Archived Author", archived=True)
    _claim(db_session, project, namespace=namespace, entity=active)
    archived_claim = _claim(db_session, project, namespace=namespace, entity=archived)
    db_session.commit()

    before = archived_identifier_claim_health(db_session, project=project, limit=10)

    revoked = revoke_archived_uncovered_identifier_claims_for_project(
        db_session,
        project=project,
        actor_id=None,
    )
    db_session.commit()

    after = archived_identifier_claim_health(db_session, project=project, limit=10)
    refreshed = db_session.get(EntityIdentifierClaim, archived_claim.id)

    assert before["summary"]["archived_entity_claims"] == 1
    assert before["summary"]["revision_uncovered_claims"] == 1
    assert revoked == 1
    assert after["summary"]["archived_entity_claims"] == 0
    assert refreshed is not None
    assert refreshed.revoked_at is not None
    assert refreshed.metadata_json["revoked_reason"] == ("archived_entity_outside_active_revision")


def test_revoke_archived_identifier_claims_preserves_revision_members(
    db_session: Session,
    project: Project,
) -> None:
    namespace = _namespace(db_session, project)
    canonical = _entity(db_session, project, name="Canonical Author", archived=False)
    merged = _entity(db_session, project, name="Merged Author", archived=True)
    claim = _claim(db_session, project, namespace=namespace, entity=merged)
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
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
            member_entity_id=merged.id,
            membership_status="merged",
        )
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()

    before = archived_identifier_claim_health(db_session, project=project, limit=10)
    revoked = revoke_archived_uncovered_identifier_claims_for_project(
        db_session,
        project=project,
        actor_id=None,
    )
    db_session.commit()
    refreshed = db_session.get(EntityIdentifierClaim, claim.id)

    assert before["summary"]["archived_entity_claims"] == 1
    assert before["summary"]["revision_covered_claims"] == 1
    assert before["summary"]["revision_uncovered_claims"] == 0
    assert revoked == 0
    assert refreshed is not None
    assert refreshed.revoked_at is None


def test_revoke_archived_identifier_claims_ignores_inactive_revision_pointer(
    db_session: Session,
    project: Project,
) -> None:
    namespace = _namespace(db_session, project)
    canonical = _entity(db_session, project, name="Canonical Author", archived=False)
    merged = _entity(db_session, project, name="Merged Author", archived=True)
    claim = _claim(db_session, project, namespace=namespace, entity=merged)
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
            member_entity_id=merged.id,
            membership_status="merged",
        )
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()

    before = archived_identifier_claim_health(db_session, project=project, limit=10)
    revoked = revoke_archived_uncovered_identifier_claims_for_project(
        db_session,
        project=project,
        actor_id=None,
    )
    db_session.commit()
    refreshed = db_session.get(EntityIdentifierClaim, claim.id)

    assert before["summary"]["archived_entity_claims"] == 1
    assert before["summary"]["revision_covered_claims"] == 0
    assert before["summary"]["revision_uncovered_claims"] == 1
    assert revoked == 1
    assert refreshed is not None
    assert refreshed.revoked_at is not None


def _namespace(session: Session, project: Project) -> IdentityNamespace:
    namespace = session.exec(
        select(IdentityNamespace).where(
            IdentityNamespace.tenant_id == project.tenant_id,
            IdentityNamespace.name == "orcid",
        )
    ).one_or_none()
    if namespace is None:
        namespace = IdentityNamespace(
            tenant_id=project.tenant_id, name="orcid", display_name="ORCID"
        )
        session.add(namespace)
        session.flush()
    return namespace


def _entity(
    session: Session,
    project: Project,
    *,
    name: str = "Active Author",
    archived: bool,
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
        archived_at=datetime.now(timezone.utc) if archived else None,
    )
    session.add(entity)
    session.flush()
    return entity


def _claim(
    session: Session,
    project: Project,
    *,
    namespace: IdentityNamespace,
    entity: Entity,
) -> EntityIdentifierClaim:
    claim = EntityIdentifierClaim(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=entity.id,
        entity_type_name=entity.entity_type,
        namespace_id=namespace.id,
        namespace_name=namespace.name,
        raw_value="0000-0001-0000-0001",
        normalized_value="0000-0001-0000-0001",
        source_locator={"chunk_id": "chunk-1"},
        validation_status="valid",
    )
    session.add(claim)
    session.flush()
    return claim
