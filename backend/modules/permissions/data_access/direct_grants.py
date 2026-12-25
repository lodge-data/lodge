"""Keys and clearances a steward gives one person by hand.

Stored as one managed grant rule per person, so a hand-given key is explained
and revoked the same way every other grant is.
"""

from __future__ import annotations

import json
import uuid
from collections import defaultdict

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.dimension_names import key_in_project
from backend.modules.permissions.data_access.rule_store import (
    RuleError,
    StoredRule,
    create_rule,
    delete_rule,
    get_rule,
    update_rule,
)
from backend.modules.permissions.data_access.rules import (
    ConstantValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
)


def managed_key(principal_kind: str, principal_id: str) -> str:
    return f"direct:{principal_kind}:{principal_id}"


def current_direct(
    session: Session, project_id: uuid.UUID, principal_kind: str, principal_id: str
) -> StoredRule | None:
    identifier = session.scalar(
        text("SELECT id FROM access_rules WHERE project_id=:p AND managed_for=:key"),
        {"p": project_id, "key": managed_key(principal_kind, principal_id)},
    )
    return get_rule(session, project_id, identifier) if identifier else None


def configured_direct(
    session: Session, project_id: uuid.UUID, principal_kind: str, principal_id: str
) -> dict:
    """Return saved intent even while its worker application is still queued."""
    stored = current_direct(session, project_id, principal_kind, principal_id)
    if stored is None:
        return {
            "key_ids": [],
            "dimension_ids": [],
            "clearance_ids": [],
            "enabled": True,
            "pending": False,
        }
    assert isinstance(stored.rule, GrantRule)
    from backend.modules.permissions.data_access.vocabulary import ValueNormalizer

    normalize = ValueNormalizer(session, project_id)

    wanted = [
        {"dimension": str(scope.dimension_id), "value": normalize(scope.dimension_id, value)}
        for scope in stored.rule.scopes
        if isinstance(scope.values, ConstantValues)
        for value in scope.values.values
    ]
    keys = (
        list(
            session.scalars(
                text(
                    "SELECT k.id FROM access_keys k JOIN "
                    "jsonb_to_recordset(CAST(:values AS jsonb)) "
                    "AS w(dimension uuid,value text) ON w.dimension=k.dimension_id "
                    f"AND w.value=k.value WHERE {key_in_project('k.id', ':p')}"
                ),
                {"p": project_id, "values": json.dumps(wanted)},
            )
        )
        if wanted
        else []
    )
    return {
        "key_ids": keys,
        "dimension_ids": [
            scope.dimension_id for scope in stored.rule.scopes if scope.whole_dimension
        ],
        "clearance_ids": list(stored.rule.clearances),
        "enabled": stored.enabled,
        "pending": stored.applied_version != stored.version,
    }


def set_direct_grants(
    session: Session,
    project_id: uuid.UUID,
    actor: Actor,
    principal_kind: str,
    principal_id: str,
    *,
    key_ids: frozenset[uuid.UUID],
    dimension_ids: frozenset[uuid.UUID],
    clearance_ids: frozenset[uuid.UUID],
    label: str,
) -> StoredRule | None:
    """Make these the person's complete hand-given grants; none removes the rule."""
    existing = current_direct(session, project_id, principal_kind, principal_id)
    if not (key_ids or dimension_ids or clearance_ids):
        if existing is not None:
            delete_rule(session, project_id, actor, existing.id)
        return None
    rows = session.execute(
        text(
            "SELECT k.id, k.dimension_id, k.value, d.kind FROM access_keys k "
            "JOIN access_dimensions d ON d.id = k.dimension_id "
            f"WHERE {key_in_project('k.id', ':project')} AND k.id = ANY(:ids)"
        ),
        {"project": project_id, "ids": list(key_ids | clearance_ids)},
    ).all()
    by_id = {row[0]: row for row in rows}
    if set(by_id) != set(key_ids | clearance_ids):
        raise RuleError("A key does not exist in this project")
    values: dict[uuid.UUID, list[str]] = defaultdict(list)
    for key in key_ids:
        _, dimension_id, value, kind = by_id[key]
        if kind != "scope":
            raise RuleError("Markings are given as clearances")
        if dimension_id not in dimension_ids:
            values[dimension_id].append(value)
    if any(by_id[key][3] != "marking" for key in clearance_ids):
        raise RuleError("A clearance must be a marking")
    scopes = tuple(
        GrantScope(dimension_id=dimension, values=ConstantValues(values=tuple(sorted(found))))
        for dimension, found in sorted(values.items(), key=lambda item: str(item[0]))
    ) + tuple(
        GrantScope(dimension_id=dimension, whole_dimension=True)
        for dimension in sorted(dimension_ids, key=str)
    )
    rule = GrantRule(
        selector=PrincipalSelector(
            source="direct",
            principal_kind=principal_kind,  # type: ignore[arg-type]
            principal_id=principal_id,  # type: ignore[arg-type]
        ),
        scopes=scopes,
        clearances=clearance_ids,
    )
    name = f"Given directly to {label}"
    if existing is None:
        return create_rule(
            session,
            project_id,
            actor,
            name=name,
            rule=rule,
            managed_for=managed_key(principal_kind, principal_id),
        )
    return update_rule(
        session,
        project_id,
        actor,
        existing.id,
        expected_version=existing.version,
        name=name,
        rule=rule,
        enabled=True,
    )
