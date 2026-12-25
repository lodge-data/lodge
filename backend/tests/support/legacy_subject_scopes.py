"""Raw legacy subject-scope rows, written with plain SQL at an old revision."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

OPERATIONS = ("read", "write", "export", "embed", "agent", "aggregate")
NOW = datetime(2026, 1, 1, tzinfo=UTC)


def insert(connection: Connection, table: str, **values: Any) -> uuid.UUID:
    identifier = values.setdefault("id", uuid.uuid4())
    for column in ("created_at", "updated_at"):
        values.setdefault(column, NOW)
    columns = ",".join(values)
    placeholders = ",".join(
        f"CAST(:{name} AS jsonb)" if isinstance(value, (dict, list)) else f":{name}"
        for name, value in values.items()
    )
    params = {
        name: json.dumps(value) if isinstance(value, (dict, list)) else value
        for name, value in values.items()
    }
    connection.execute(text(f"INSERT INTO {table}({columns}) VALUES ({placeholders})"), params)
    return identifier


def user(connection: Connection, tenant: uuid.UUID | None, name: str, **extra: Any) -> uuid.UUID:
    return insert(
        connection,
        "users",
        email=f"{name}-{uuid.uuid4().hex}@example.test",
        display_name=name,
        tenant_id=tenant,
        force_password_change=False,
        **extra,
    )


def role(
    connection: Connection, tenant: uuid.UUID | None, project: uuid.UUID | None, name: str, caps
) -> uuid.UUID:
    return insert(
        connection,
        "role_definitions",
        tenant_id=tenant,
        project_id=project,
        scope="project",
        key=f"{name}_{uuid.uuid4().hex[:8]}",
        name=name,
        capabilities=list(caps),
        grants_project_read="project.read" in caps,
    )


def entity(
    connection: Connection,
    project: uuid.UUID,
    tenant: uuid.UUID | None,
    entity_type: str,
    name: str,
    properties: dict[str, Any],
    **extra: Any,
) -> uuid.UUID:
    identifier = extra.pop("id", uuid.uuid4())
    connection.execute(
        text(
            "INSERT INTO entities(id,project_id,tenant_id,entity_type,canonical_name,properties,"
            "created_at,updated_at,project_branch_id) VALUES (:id,:p,:t,:type,:name,"
            "CAST(:props AS json),:now,:now,:branch)"
        ),
        {
            "id": identifier,
            "p": project,
            "t": tenant,
            "type": entity_type,
            "name": name,
            "props": json.dumps(properties),
            "now": NOW,
            "branch": extra.pop("branch", None),
        },
    )
    assert not extra, extra
    return identifier


def policy(
    connection: Connection,
    project: uuid.UUID,
    tenant: uuid.UUID | None,
    role_id: uuid.UUID,
    entity_type: str,
    namespace: tuple[uuid.UUID, str],
    blocks: Iterable[str],
    created_by: uuid.UUID,
    *,
    active: bool = True,
) -> uuid.UUID:
    blocked = set(blocks)
    return insert(
        connection,
        "subject_scope_policies",
        tenant_id=tenant,
        project_id=project,
        role_id=role_id,
        entity_type=entity_type,
        namespace_id=namespace[0],
        namespace_name=namespace[1],
        active=active,
        created_by=created_by,
        **{f"blocks_{name}": name in blocked for name in OPERATIONS},
    )


def assignment(
    connection: Connection,
    project: uuid.UUID,
    tenant: uuid.UUID | None,
    target: uuid.UUID,
    namespace: tuple[uuid.UUID, str],
    value: str,
    origin: str,
    **extra: Any,
) -> uuid.UUID:
    return insert(
        connection,
        "subject_assignments",
        tenant_id=tenant,
        project_id=project,
        target_kind="entity",
        target_id=target,
        namespace_id=namespace[0],
        namespace_name=namespace[1],
        normalized_value=value,
        origin=origin,
        **extra,
    )


def binding(
    connection: Connection,
    tenant: uuid.UUID | None,
    user_id: uuid.UUID,
    namespace: tuple[uuid.UUID, str],
    value: str,
    verified_by: uuid.UUID,
    *,
    active: bool = True,
) -> uuid.UUID:
    return insert(
        connection,
        "principal_subject_bindings",
        tenant_id=tenant,
        user_id=user_id,
        namespace_id=namespace[0],
        namespace_name=namespace[1],
        normalized_value=value,
        verified_by=verified_by,
        active=active,
    )


__all__ = [
    "OPERATIONS",
    "assignment",
    "binding",
    "entity",
    "insert",
    "policy",
    "role",
    "user",
]
