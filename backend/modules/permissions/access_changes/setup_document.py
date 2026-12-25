"""A project's whole access setup as one document an agent can read and change.

Every identifier in the document is one a change-set operation accepts, so a
draft can reference what it read. Each rule carries the same English sentence
an approver sees, so the reader does not need to decode rule definitions,
and whether a person has approved what it reads: a data-reading rule gives
nobody access until then.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.authz.capabilities import CAPABILITY_CATALOG
from backend.models.projects.projects import Project
from backend.modules.permissions.access_changes.input_sources import input_state
from backend.modules.permissions.access_changes.language import (
    describe_rule,
    load_names,
    outline_rule,
)
from backend.modules.permissions.data_access import rule_store, vocabulary
from backend.modules.permissions.data_access.record_keys import RecordKey, record_keys
from backend.modules.permissions.role_definitions import assignable_roles, resolved_capabilities


def setup_document(session: Session, project: Project) -> dict[str, Any]:
    names = load_names(session, project.id)
    return {
        "project": {"id": str(project.id), "name": project.name},
        "dimensions": _dimensions(session, project.id),
        "rules": [
            {
                "id": str(stored.id),
                "kind": stored.kind,
                "name": stored.name,
                "enabled": stored.enabled,
                "version": stored.version,
                "applied": stored.applied_version == stored.version,
                "managed_for": stored.managed_for,
                "description": describe_rule(stored.rule, names),
                "outline": outline_rule(stored.rule, names),
                "definition": rule_store.definition_of(stored.rule),
                "input_approval": input_state(session, stored),
            }
            for stored in rule_store.list_rules(session, project.id)
        ],
        "roles": [
            {
                "id": str(role.id),
                "key": role.key,
                "name": role.name,
                "description": role.description,
                "builtin": role.builtin,
                "project_role": role.project_id == project.id,
                "capabilities": sorted(resolved_capabilities(role)),
            }
            for role in assignable_roles(
                session, tenant_id=project.tenant_id, project_id=project.id
            )
        ],
        "members": _members(session, project),
        "person_links": _links(session, project.id),
        "capabilities": [
            {"key": str(spec.name.value), "description": spec.description}
            for spec in CAPABILITY_CATALOG
            if spec.scope == "project"
        ],
    }


def _dimensions(session: Session, project_id: uuid.UUID) -> list[dict[str, Any]]:
    dimensions = [
        (dimension, vocabulary.list_keys(session, project_id, dimension.id))
        for dimension in vocabulary.list_dimensions(session, project_id)
    ]
    records = record_keys(
        session,
        project_id,
        ((key.id, key.value, key.name) for _, keys in dimensions for key in keys),
    )
    return [
        {
            "id": str(dimension.id),
            "kind": dimension.kind,
            "key": dimension.key,
            "name": dimension.name,
            "case_sensitive": dimension.case_sensitive,
            "keys": [_key(key, records) for key in keys],
        }
        for dimension, keys in dimensions
    ]


def _key(key: Any, records: dict[uuid.UUID, RecordKey]) -> dict[str, Any]:
    record = records.get(key.id)
    return {
        "id": str(key.id),
        "value": key.value,
        "name": record.label if record else key.name,
        "sealed": key.sealed,
        "record": record.as_json() if record else None,
    }


def _members(session: Session, project: Project) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            "SELECT u.id::text AS user_id, u.display_name AS name, u.email, "
            "r.id::text AS role_id, r.key AS role_key, r.name AS role_name "
            "FROM project_members m JOIN users u ON u.id = m.user_id "
            "JOIN role_definitions r ON r.id = m.role_id "
            "WHERE m.project_id = :project "
            "UNION ALL SELECT u.id::text, u.display_name, u.email, NULL, NULL, NULL "
            "FROM users u WHERE u.id = :owner AND NOT EXISTS (SELECT 1 FROM project_members m "
            "WHERE m.project_id = :project AND m.user_id = :owner) ORDER BY 2, 3"
        ),
        {"project": project.id, "owner": project.owner_id},
    ).mappings()
    owner = str(project.owner_id)
    return [{**dict(row), "owner": row["user_id"] == owner} for row in rows]


def _links(session: Session, project_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            "SELECT l.principal_kind, l.principal_id, "
            "array_agg(l.entity_id::text ORDER BY l.entity_id) AS entity_ids "
            "FROM access_principal_links l WHERE l.project_id = :project "
            "GROUP BY l.principal_kind, l.principal_id ORDER BY l.principal_kind, l.principal_id"
        ),
        {"project": project_id},
    ).mappings()
    return [dict(row) for row in rows]
