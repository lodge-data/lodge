"""Load valid identity evidence once for the classification batch that needs it."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.evaluation import Record
from backend.modules.permissions.data_access.rule_store import _expressions
from backend.modules.permissions.data_access.rules import ClassificationRule, IdentifierValues


def with_identifier_facts(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    records: Sequence[Record],
    rules: Iterable[ClassificationRule],
) -> Sequence[Record]:
    namespaces = {
        expression.namespace_id
        for rule in rules
        for expression in _expressions(rule)
        if isinstance(expression, IdentifierValues)
    }
    if kind != AssetKind.ENTITY or not namespaces or not records:
        return records
    result = [{**record, "_access_identifiers": {}} for record in records]
    groups: dict[tuple[bool, uuid.UUID | None], list[Record]] = {}
    for record in result:
        scope = record.get("_access_scope_id")
        key = ("_access_scope_id" in record, uuid.UUID(str(scope)) if scope else None)
        groups.setdefault(key, []).append(record)
    for (override, branch), group in groups.items():
        by_id = {uuid.UUID(str(record["id"])): record["_access_identifiers"] for record in group}
        identifiers = list(by_id)
        for start in range(0, len(identifiers), 2000):
            rows = session.execute(
                text(
                    "SELECT DISTINCT c.entity_id,c.namespace_id,c.normalized_value "
                    "FROM lodge_private.access_identifier_values(:p,CAST(:ids AS uuid[]),"
                    "ARRAY[]::uuid[],'[]'::jsonb,CAST(:branch AS uuid),:override) c "
                    "WHERE c.namespace_id=ANY(:namespaces) "
                    "ORDER BY c.entity_id,c.namespace_id,c.normalized_value"
                ),
                {
                    "p": project_id,
                    "ids": identifiers[start : start + 2000],
                    "namespaces": list(namespaces),
                    "branch": branch,
                    "override": override,
                },
            )
            for entity, namespace, value in rows:
                by_id[entity].setdefault(str(namespace), []).append(value)
    return result
