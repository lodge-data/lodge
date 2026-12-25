"""People: each person's roles, record links, claims and keys, with the rule behind each."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlmodel import Session

from backend.api.admin_access.common import accountable_actor, audit, require_project, translate
from backend.api.admin_access.principals import named_principal
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.permissions.data_access import direct_grants, link_targets, person_links
from backend.modules.permissions.data_access.admin_writes import authorize_principal_claims_read
from backend.modules.permissions.data_access.principal_facts import user_groups, user_roles
from backend.modules.permissions.data_access.record_keys import record_keys
from backend.modules.permissions.data_access.rule_store import RuleError
from backend.modules.permissions.data_access.vocabulary import VocabularyError
from backend.workers.access_governance import kick_access_governance

router = APIRouter()
PrincipalKind = Literal["user", "service_account", "guest"]


class LinkedRecords(BaseModel):
    model_config = {"extra": "forbid"}

    entity_ids: list[uuid.UUID] = Field(max_length=50)


class DirectGrants(BaseModel):
    model_config = {"extra": "forbid"}

    key_ids: list[uuid.UUID] = Field(default_factory=list, max_length=2000)
    dimension_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    clearance_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)


@router.get("/projects/{project_id}/people", status_code=status.HTTP_200_OK)
def list_people(
    project_id: uuid.UUID,
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _user: AuthUser = Depends(
        require_tenant_capability("access.rules.read", read_tenant_records=True)
    ),
) -> dict[str, Any]:
    with get_session() as session:
        project = require_project(session, get_tenant_id(), project_id, _user)
        pattern = f"%{q.strip().casefold()}%" if q and q.strip() else None
        rows = (
            session.execute(
                text(
                    "SELECT 'user' AS kind, u.id::text AS id, u.display_name AS name, u.email, "
                    "(SELECT count(DISTINCT coalesce(g.key_id, g.dimension_id)) "
                    " FROM access_principal_grants g WHERE g.project_id = :project "
                    " AND g.principal_kind = 'user' AND g.principal_id = u.id::text) AS holds, "
                    "count(*) OVER () AS total FROM users u "
                    "WHERE u.is_active AND (u.tenant_id IS NOT DISTINCT FROM :tenant OR "
                    "(u.id=:actor AND u.tenant_id IS NULL AND u.is_admin)) "
                    "AND (CAST(:pattern AS text) IS NULL "
                    " OR lower(u.display_name) LIKE CAST(:pattern AS text) "
                    " OR lower(u.email) LIKE CAST(:pattern AS text)) "
                    "ORDER BY u.display_name LIMIT :limit OFFSET :offset"
                ),
                {
                    "project": project_id,
                    "actor": _user.user_id,
                    "tenant": project.tenant_id,
                    "pattern": pattern,
                    "limit": limit,
                    "offset": offset,
                },
            )
            .mappings()
            .all()
        )
        return {
            "people": [
                {k: row[k] for k in ("kind", "id", "name", "email", "holds")} for row in rows
            ],
            "total": rows[0]["total"] if rows else 0,
        }


@router.get(
    "/projects/{project_id}/people/{principal_kind}/{principal_id}", status_code=status.HTTP_200_OK
)
def get_person(
    project_id: uuid.UUID,
    principal_kind: PrincipalKind,
    principal_id: str,
    _user: AuthUser = Depends(
        require_tenant_capability("access.rules.read", read_tenant_records=True)
    ),
) -> dict[str, Any]:
    with get_session() as session:
        project = require_project(session, get_tenant_id(), project_id, _user)
        person = named_principal(
            session, project.tenant_id, principal_kind, principal_id, actor_id=_user.user_id
        )
        authorize_principal_claims_read(
            session, project_id, uuid.UUID(str(_user.user_id)), principal_kind, principal_id
        )
        roles: list[dict] = []
        groups: list[dict] = []
        if principal_kind == "user":
            role_ids = list(user_roles(session, project_id, person["id"]))
            group_ids = list(user_groups(session, project_id, person["id"]))
            roles = [
                {"id": r[0], "name": r[1]}
                for r in session.execute(
                    text(
                        "SELECT id, name FROM role_definitions WHERE id = ANY(:ids) ORDER BY name"
                    ),
                    {"ids": role_ids},
                )
            ]
            groups = [
                {"id": g[0], "name": g[1]}
                for g in session.execute(
                    text("SELECT id, name FROM groups WHERE id = ANY(:ids) ORDER BY name"),
                    {"ids": group_ids},
                )
            ]
        links = link_targets.described_links(
            session,
            project_id,
            person_links.linked_entity_ids(session, project_id, principal_kind, principal_id),
        )
        claims = {
            r[0]: r[1]
            for r in session.execute(
                text(
                    "SELECT issuer, claims FROM principal_verified_claims "
                    "WHERE tenant_id IS NOT DISTINCT FROM :tenant "
                    "AND principal_kind = :kind AND principal_id = :id"
                ),
                {"tenant": project.tenant_id, "kind": principal_kind, "id": principal_id},
            )
        }
        grants = [
            dict(r)
            for r in session.execute(
                text(
                    "SELECT g.source_kind, g.source_id, coalesce(g.key_id, g.dimension_id) AS "
                    "target_id, g.key_id, k.value AS key_value, k.name AS key_name, "
                    "g.dimension_id IS NOT NULL AS whole_dimension, "
                    "coalesce(k.name, d.name) AS name, "
                    "coalesce(kd.kind, d.kind) AS dimension_kind, coalesce(kd.name, d.name) AS "
                    "dimension, "
                    "rule.name AS rule_name, rule.managed_for = ('direct:' || :kind || ':' "
                    "|| :id) AS direct "
                    "FROM access_principal_grants g "
                    "LEFT JOIN access_keys k ON k.id = g.key_id "
                    "LEFT JOIN access_dimensions kd ON kd.id = k.dimension_id "
                    "LEFT JOIN access_dimensions d ON d.id = g.dimension_id "
                    "LEFT JOIN access_rules rule ON rule.id = g.source_id "
                    "WHERE (g.project_id = :project OR "
                    "lodge_access_dimension_in_project(coalesce(kd.id, d.id), :project)) "
                    "AND g.principal_kind = :kind "
                    "AND g.principal_id = :id ORDER BY dimension, name"
                ),
                {"project": project_id, "kind": principal_kind, "id": principal_id},
            ).mappings()
        ]
        _name_record_keys(session, project_id, grants)
        return {
            "principal": {
                "kind": principal_kind,
                "id": principal_id,
                "name": person["display_name"],
                "email": person["email"],
            },
            "roles": roles,
            "groups": groups,
            "links": links,
            "claims": claims,
            "grants": grants,
            "direct_configuration": direct_grants.configured_direct(
                session, project_id, principal_kind, principal_id
            ),
        }


def _name_record_keys(session: Session, project_id: uuid.UUID, grants: list[dict]) -> None:
    """Name each key made from a record id after its record, then sort by those names."""
    labels = record_keys(
        session,
        project_id,
        [(g["key_id"], g["key_value"], g["key_name"]) for g in grants if g["key_id"]],
    )
    for grant in grants:
        key_id = grant.pop("key_id")
        grant.pop("key_value")
        grant.pop("key_name")
        if key_id in labels:
            grant["name"] = labels[key_id].label
            grant["record"] = labels[key_id].as_json()
    grants.sort(key=lambda grant: (grant["dimension"] or "", (grant["name"] or "").casefold()))


@router.put(
    "/projects/{project_id}/people/{principal_kind}/{principal_id}/links",
    status_code=status.HTTP_200_OK,
)
def set_links(
    project_id: uuid.UUID,
    principal_kind: PrincipalKind,
    principal_id: str,
    body: LinkedRecords,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    actor = accountable_actor(user)
    with get_session() as session:
        project = require_project(session, get_tenant_id(), project_id, user)
        named_principal(
            session, project.tenant_id, principal_kind, principal_id, actor_id=user.user_id
        )
        ids = sorted(set(body.entity_ids), key=str)
        try:
            person_links.replace_links(
                session, project_id, actor, principal_kind, principal_id, ids
            )
        except person_links.LinkError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except PermissionError as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.person.linked",
            "access_person",
            actor.user_id,
            {
                "project_id": str(project_id),
                "principal_kind": principal_kind,
                "principal_id": principal_id,
                "records": [str(i) for i in ids],
            },
        )
        session.commit()
    kick_access_governance()
    return {"linked": len(ids)}


@router.put(
    "/projects/{project_id}/people/{principal_kind}/{principal_id}/direct",
    status_code=status.HTTP_200_OK,
)
def set_direct_grants(
    project_id: uuid.UUID,
    principal_kind: PrincipalKind,
    principal_id: str,
    body: DirectGrants,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    actor = accountable_actor(user)
    with get_session() as session:
        project = require_project(session, get_tenant_id(), project_id, user)
        person = named_principal(
            session, project.tenant_id, principal_kind, principal_id, actor_id=user.user_id
        )
        label = person["display_name"]
        try:
            rule = direct_grants.set_direct_grants(
                session,
                project_id,
                actor,
                principal_kind,
                principal_id,
                key_ids=frozenset(body.key_ids),
                dimension_ids=frozenset(body.dimension_ids),
                clearance_ids=frozenset(body.clearance_ids),
                label=label,
            )
        except (RuleError, VocabularyError, PermissionError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.person.direct_grants",
            "access_person",
            actor.user_id,
            {
                "project_id": str(project_id),
                "principal_kind": principal_kind,
                "principal_id": principal_id,
                "keys": len(body.key_ids),
                "dimensions": len(body.dimension_ids),
                "clearances": len(body.clearance_ids),
            },
        )
        session.commit()
    kick_access_governance()
    return {"rule_id": rule.id if rule else None}
