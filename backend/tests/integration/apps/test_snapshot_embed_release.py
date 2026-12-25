"""Embeds serve a publication to the public, so its ``embed`` rules apply.

Publishing requires only ``export``. A publication can therefore hold records
whose ``embed`` rules refuse public release; a snapshot token must neither be
issued for it nor serve it, and an interactive token must not ship the frozen
snapshot at all (its live graph applies the rules record by record).
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.embeds import public_router
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import _current_tenant_id, tenant_scope
from backend.core.network.projections import materialize_network_graph_projection
from backend.core.publishing.network import NetworkPublishAdapter
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.models.workspaces.network import NetworkWorkspace
from backend.modules.embeds import InvalidEmbedTokenError, issue_embed_token
from backend.modules.permissions.data_access.store import intern_requirements
from backend.tests.integration.apps.asset_embeds_helpers import _bind_session, _make_app
from backend.tests.support.guest_access import (
    _requirement,
    define_dimension,
    owner_role,
    restrict_operation,
)

pytestmark = pytest.mark.integration


def _public_client(db_session: Session) -> TestClient:
    _bind_session(db_session)
    app = FastAPI()
    app.include_router(public_router, prefix="/api")
    return TestClient(app)


def _entity_publication(
    db_session: Session, project: Project, admin_user: User
) -> tuple[PublishedDataset, Entity]:
    """A real frozen entity-network snapshot, published under ``export``."""
    plant = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="facility",
        canonical_name="Green Bay Plant",
        mention_count=8,
    )
    supplier = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Confidential Supplier",
        mention_count=5,
    )
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=plant.id,
        to_entity_id=supplier.id,
        relationship_type="supplied_by",
        properties={},
    )
    workspace = NetworkWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Supply network",
        source_type="entities",
    )
    db_session.add_all([plant, supplier, relationship, workspace])
    db_session.commit()
    materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        payload, name = NetworkPublishAdapter().build_snapshot(
            db_session, workspace.id, project_id=project.id
        )
    publication = PublishedDataset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_type="network",
        source_id=workspace.id,
        source_name_at_publish=name,
        published_by=admin_user.id,
        visibility="org",
        label="Supply network",
        payload=payload,
    )
    db_session.add(publication)
    db_session.commit()
    db_session.refresh(publication)
    return publication, supplier


def _issue(db_session: Session, publication: PublishedDataset, content_mode: str) -> str:
    issued = issue_embed_token(
        db_session,
        asset_kind="published_dataset",
        asset_id=publication.id,
        tenant_id=publication.tenant_id,
        content_mode=content_mode,
    )
    db_session.commit()
    return issued.plaintext


def test_snapshot_embed_withholds_a_publication_holding_an_embed_restricted_record(
    db_session: Session, project: Project, admin_user: User
) -> None:
    publication, supplier = _entity_publication(db_session, project, admin_user)
    plaintext = _issue(db_session, publication, "snapshot")
    served = _public_client(db_session).get(f"/api/embeds/{plaintext}")
    assert served.status_code == 200, served.text
    assert "Confidential Supplier" in served.text

    defined = define_dimension(db_session, project, "release", ["public"])
    restrict_operation(db_session, defined, "entity", supplier.id, "embed", "public")
    db_session.commit()

    # Export is still allowed, so the publication keeps the record...
    db_session.refresh(publication)
    assert "Confidential Supplier" in str(publication.payload)
    # ...but no embed may release it: neither an existing token...
    withheld = _public_client(db_session).get(f"/api/embeds/{plaintext}")
    assert withheld.status_code == 404, withheld.text
    assert "Confidential Supplier" not in withheld.text
    # ...nor a new one.
    with pytest.raises(InvalidEmbedTokenError, match="not released for public embedding"):
        _issue(db_session, publication, "snapshot")


def test_interactive_embed_never_ships_the_frozen_snapshot(
    db_session: Session, project: Project, admin_user: User
) -> None:
    publication, supplier = _entity_publication(db_session, project, admin_user)
    defined = define_dimension(db_session, project, "release", ["public"])
    restrict_operation(db_session, defined, "entity", supplier.id, "embed", "public")
    db_session.commit()
    plaintext = _issue(db_session, publication, "interactive_network")

    served = _public_client(db_session).get(f"/api/embeds/{plaintext}")

    assert served.status_code == 200, served.text
    body = served.json()
    assert body["content_mode"] == "interactive_network"
    assert body["payload"]["source_kind"] == "entities"
    assert body["payload"]["nodes"] == []
    assert body["payload"]["edges"] == []
    assert "Confidential Supplier" not in served.text
    assert "Green Bay Plant" not in served.text


def test_embed_requires_embed_on_the_publication_itself(
    db_session: Session, project: Project, admin_user: User
) -> None:
    publication, _supplier = _entity_publication(db_session, project, admin_user)
    plaintext = _issue(db_session, publication, "snapshot")
    defined = define_dimension(db_session, project, "release", ["public"])
    restrict_operation(db_session, defined, "published_dataset", publication.id, "embed", "public")
    db_session.commit()

    assert _public_client(db_session).get(f"/api/embeds/{plaintext}").status_code == 404

    token = _current_tenant_id.set(project.tenant_id)
    try:
        _bind_session(db_session)
        refused = TestClient(_make_app(admin_user)).post(
            "/api/embeds",
            json={"asset_kind": "published_dataset", "asset_id": str(publication.id)},
        )
    finally:
        _current_tenant_id.reset(token)
    assert refused.status_code == 403, refused.text


def _mapping_publication(
    db_session: Session, project: Project, admin_user: User, evidence: dict | None
) -> PublishedDataset:
    payload: dict = {
        "schema_version": 1,
        "source_kind": "mapping",
        "nodes": [{"id": 1, "label": "Row one", "salary": 125000}],
        "edges": [],
        "stats": {"node_count": 1, "edge_count": 0},
    }
    if evidence is not None:
        payload["release_evidence"] = evidence
    publication = PublishedDataset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_type="network",
        source_id=uuid.uuid4(),
        source_name_at_publish="Payroll network",
        published_by=admin_user.id,
        visibility="org",
        label="Payroll network",
        payload=payload,
    )
    db_session.add(publication)
    db_session.commit()
    db_session.refresh(publication)
    return publication


def test_mapping_snapshot_embed_requires_its_rows_to_be_releasable(
    db_session: Session, project: Project, admin_user: User
) -> None:
    open_rows = _mapping_publication(db_session, project, admin_user, {"read": [], "embed": []})
    served = _public_client(db_session).get(
        f"/api/embeds/{_issue(db_session, open_rows, 'snapshot')}"
    )
    assert served.status_code == 200, served.text
    assert "125000" in served.text

    defined = define_dimension(db_session, project, "release", ["public"])
    with owner_role(db_session):
        restricted = intern_requirements(db_session, project.id, _requirement(defined, ("public",)))
    db_session.commit()
    embed_restricted = _mapping_publication(
        db_session, project, admin_user, {"read": [], "embed": [str(restricted)]}
    )
    with pytest.raises(InvalidEmbedTokenError, match="not released for public embedding"):
        _issue(db_session, embed_restricted, "snapshot")

    # A mapping snapshot published before row requirements were recorded has
    # nothing proving its rows may be released.
    unproven = _mapping_publication(db_session, project, admin_user, None)
    with pytest.raises(InvalidEmbedTokenError, match="not released for public embedding"):
        _issue(db_session, unproven, "snapshot")
