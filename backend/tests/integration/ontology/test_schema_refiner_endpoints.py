"""Endpoint integration tests for the schema-refinement API.

Exercises the propose -> review -> apply round trip through the HTTP layer
with the LLM seam mocked (never a real model call). The operator edits the
proposal before applying (drops the demotion and the consolidation), and the
apply must write only the approved subset.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.modules.ontology.schema_refiner.service as svc
from backend.api.admin_entity.schema_refinement import router as refiner_router
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import (
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.schema_refiner.validation import (
    entity_types_by_name,
    relationship_types_by_name,
)
from backend.tests.integration.ontology.entity_type_helpers import bind_session

pytestmark = pytest.mark.integration


class _Agent:
    api_key = "sk-test-sentinel-not-real"
    base_url = "https://api.example.com/v1"
    model = "test-model"
    provider = "openai"


_CANNED = {
    "entity_types": [
        {"name": "organization", "disposition": "world", "parent_type": None, "rationale": "root"},
        {"name": "person", "disposition": "world", "parent_type": None, "rationale": "root"},
        {
            "name": "parish",
            "disposition": "world",
            "parent_type": "organization",
            "rationale": "rigid org subtype",
        },
        {"name": "campaign", "disposition": "operational", "rationale": "private process"},
        {
            "name": "church_staff_member",
            "disposition": "demote_to_attribute",
            "attribute_on": "person",
            "attribute_name": "role_title",
            "implies_relationship": True,
            "rationale": "anti-rigid role",
        },
    ],
    "relationship_consolidations": [
        {
            "deprecate": "staff_member_of",
            "into": "employed_by",
            "as_alias": True,
            "rationale": "synonym",
        }
    ],
}


def _make_app(authed_user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(refiner_router, prefix="/api")
    from backend.api.auth import get_current_user, require_admin

    def _stub_admin() -> AuthUser:
        return AuthUser(
            user_id=str(authed_user.id),
            email=authed_user.email,
            display_name=authed_user.email,
            is_admin=True,
            principal_kind="user",
        )

    app.dependency_overrides[require_admin] = _stub_admin

    # Project-role gated now, so the same stub covers the

    # authenticated-user dependency these routes actually use.

    app.dependency_overrides[get_current_user] = _stub_admin
    return app


def _seed(session: Session, project: Project) -> None:
    for name in ("organization", "person", "parish", "campaign", "church_staff_member"):
        session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=name.title(),
            )
        )
    for name in ("employed_by", "staff_member_of"):
        session.add(
            RelationshipTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=name.title(),
                from_entity_type="person",
                to_entity_type="organization",
                cardinality="many_to_many",
            )
        )
    session.flush()


def _install_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(svc, "_get_agent", lambda _session: _Agent())

    async def _fake_complete(*, agent: Any, prompt: str) -> str:
        return json.dumps(_CANNED)

    monkeypatch.setattr(svc, "_complete", _fake_complete)


def test_propose_then_apply_edited_subset(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    admin_user: User,
    project: Project,
) -> None:
    _seed(db_session, project)
    _install_llm(monkeypatch)
    bind_session(db_session)
    client = TestClient(_make_app(admin_user))

    proposed = client.post(
        "/api/admin/entity-types/schema-refinement/propose",
        json={"project_id": str(project.id)},
    )
    assert proposed.status_code == 200, proposed.text
    body = proposed.json()
    assert body["fallback_reason"] is None
    names = {e["name"]: e["disposition"] for e in body["entity_types"]}
    assert names["parish"] == "world"
    assert names["church_staff_member"] == "demote_to_attribute"

    # Operator edits: approve only the stratum reclassifications, drop the
    # demotion and the relationship consolidation.
    approved_entity_types = [
        e for e in body["entity_types"] if e["disposition"] != "demote_to_attribute"
    ]
    apply_resp = client.post(
        "/api/admin/entity-types/schema-refinement/apply",
        json={
            "project_id": str(project.id),
            "entity_types": approved_entity_types,
            "relationship_consolidations": [],
        },
    )
    assert apply_resp.status_code == 200, apply_resp.text
    summary = apply_resp.json()
    assert summary["changed"] >= 1

    types = entity_types_by_name(db_session, project, include_deprecated=True)
    assert types["parish"].stratum == "world"
    assert types["parish"].parent_type == "organization"
    assert types["campaign"].stratum == "operational"
    # The dropped demotion was NOT applied.
    assert types["church_staff_member"].deprecated_at is None
    rels = relationship_types_by_name(db_session, project, include_deprecated=True)
    assert rels["staff_member_of"].deprecated_at is None


def test_apply_rejects_inconsistent_proposal_422(
    db_session: Session,
    admin_user: User,
    project: Project,
) -> None:
    _seed(db_session, project)
    bind_session(db_session)
    client = TestClient(_make_app(admin_user))

    resp = client.post(
        "/api/admin/entity-types/schema-refinement/apply",
        json={
            "project_id": str(project.id),
            "entity_types": [
                {
                    "name": "parish",
                    "disposition": "world",
                    "parent_type": "nonexistent_type",
                    "rationale": "bad parent",
                }
            ],
            "relationship_consolidations": [],
        },
    )
    assert resp.status_code == 422
    assert "nonexistent_type" in resp.text
