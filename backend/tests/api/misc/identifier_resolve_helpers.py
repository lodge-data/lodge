"""Seed and request helpers shared by the identifier-resolution API tests."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
    EntityIdentifierClaim,
    IdentityNamespace,
)
from backend.models.knowledge.identity_resolution_constants import IDENTIFIER_CLAIM_VALID
from backend.models.projects.projects import Project

NAMESPACE = "court_metrics_team_id"
URL = "/api/ontology/identifiers/resolve"


def _namespace(session: Session, project: Project, name: str = NAMESPACE) -> IdentityNamespace:
    row = IdentityNamespace(tenant_id=project.tenant_id, name=name, display_name=name)
    session.add(row)
    session.flush()
    return row


def _team(session: Session, project: Project, name: str, **fields: object) -> Entity:
    now = datetime.now(UTC)
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=str(fields.pop("entity_type", "team")),
        canonical_name=name,
        aliases=[],
        properties=fields.pop("properties", {}),
        mention_count=1,
        source_documents=[],
        created_at=now,
        updated_at=now,
    )
    session.add(entity)
    session.flush()
    return entity


def _claim(
    session: Session,
    project: Project,
    entity: Entity,
    value: str,
    *,
    revoked: bool = False,
    copies: int = 1,
    namespace: IdentityNamespace | None = None,
    branch_id: uuid.UUID | None = None,
) -> None:
    namespace = namespace or _namespace_named(session, project, NAMESPACE)
    for _ in range(copies):
        session.add(
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch_id,
                entity_id=entity.id,
                entity_type_name=entity.entity_type,
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value=value,
                normalized_value=value,
                validation_status=IDENTIFIER_CLAIM_VALID,
                revoked_at=datetime.now(UTC) if revoked else None,
            )
        )
    session.flush()


def _namespace_named(session: Session, project: Project, name: str) -> IdentityNamespace:
    from sqlmodel import select

    existing = session.exec(
        select(IdentityNamespace).where(
            IdentityNamespace.name == name, IdentityNamespace.tenant_id == project.tenant_id
        )
    ).first()
    return existing or _namespace(session, project, name)


def _merge(session: Session, project: Project, pairs: list[tuple[Entity, Entity]]) -> None:
    """Activate a revision merging each ``(survivor, member)``; (x, x) is a self row."""

    baseline = ir.ensure_baseline_entity_graph_revision(
        session, tenant_id=project.tenant_id, project_id=project.id
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=baseline.revision_number + 1,
        status=GRAPH_REVISION_INACTIVE,
        parent_revision_id=baseline.id,
        source_kind="test",
        metadata_json={},
    )
    session.add(revision)
    session.flush()
    session.add_all(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=survivor.id,
            member_entity_id=member.id,
            membership_status="merged",
        )
        for survivor, member in pairs
    )
    session.commit()
    ir.activate_entity_graph_revision(session, revision_id=revision.id, tenant_id=project.tenant_id)
    session.commit()


def _resolve(
    client: TestClient,
    project: Project,
    values: list,
    *,
    namespace: str = NAMESPACE,
    headers: dict[str, str] | None = None,
    **body: object,
):
    return client.post(
        URL,
        params={"project_id": str(project.id)},
        json={"namespace": namespace, "values": values, **body},
        headers=headers or {},
    )


def _items(response) -> dict[str, dict]:
    assert response.status_code == 200, response.text
    return {item["value"]: item for item in response.json()["items"]}


def _bob_jones(session: Session, project: Project) -> tuple[Entity, Entity, Entity]:
    """Survivor carrying 103360 with two members that carried 103361, merged into it."""

    survivor = _team(session, project, "Bob Jones University men basketball")
    first = _team(session, project, "Bob Jones Bruins")
    second = _team(session, project, "BJU men basketball")
    _claim(session, project, survivor, "103360", copies=3)
    _claim(session, project, first, "103361", copies=2)
    _claim(session, project, second, "103361")
    _merge(session, project, [(survivor, first), (survivor, second)])
    return survivor, first, second
