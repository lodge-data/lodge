"""Save, change and remove classification and grant rules.

A saved rule is validated against the project's vocabulary, checked against the
saver's authority, and queued for the governance worker, which applies it to
existing records and people. Saving changes no access by itself.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access import authority
from backend.modules.permissions.data_access.authority import Actor, Need
from backend.modules.permissions.data_access.configuration_writes import (
    authorize_configuration_write,
)
from backend.modules.permissions.data_access.dimension_names import (
    dimension_in_project,
    key_in_project,
    local_key_sql,
)
from backend.modules.permissions.data_access.field_paths import field_path_problem
from backend.modules.permissions.data_access.grant_inputs import wait_for_open_saves
from backend.modules.permissions.data_access.rules import (
    AccessRule,
    ClassificationRule,
    GrantRule,
    IdentifierValues,
    RelatedValues,
    RelationshipStep,
)
from backend.modules.permissions.data_access.vocabulary import RESERVED_DIMENSION_KEY
from backend.modules.permissions.data_access.work import enqueue_rule_change

MAX_RELATIONSHIP_HOPS = 4
_ADAPTER: TypeAdapter[ClassificationRule | GrantRule] = TypeAdapter(AccessRule)
_SORTED_LISTS = {
    "asset_kinds",
    "entity_types",
    "properties",
    "markings",
    "clearances",
    "operations",
}


class RuleError(ValueError):
    """The rule cannot be saved as written."""


class RuleNotFound(RuleError):
    pass


class RuleConflict(RuleError):
    pass


@dataclass(frozen=True)
class StoredRule:
    id: uuid.UUID
    project_id: uuid.UUID
    kind: str
    name: str
    enabled: bool
    rule: ClassificationRule | GrantRule
    managed_for: str | None
    version: int
    created_by: uuid.UUID | None
    updated_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    applied_version: int = 0


def parse_rule(data: Any) -> ClassificationRule | GrantRule:
    try:
        return _ADAPTER.validate_python(data)
    except ValidationError as exc:
        raise RuleError(_first_error(exc)) from exc


def _first_error(exc: ValidationError) -> str:
    error = exc.errors()[0]
    where = ".".join(str(part) for part in error["loc"] if not isinstance(part, int))
    return f"{where}: {error['msg']}" if where else str(error["msg"])


def _canonical(value: Any, field: str = "") -> Any:
    if isinstance(value, dict):
        return {key: _canonical(item, key) for key, item in value.items()}
    if isinstance(value, list):
        items = [_canonical(item, field) for item in value]
        return sorted(items, key=str) if field in _SORTED_LISTS else items
    return value


def definition_of(rule: ClassificationRule | GrantRule) -> dict:
    return _canonical(rule.model_dump(mode="json"))


def _expressions(rule: ClassificationRule | GrantRule) -> list[Any]:
    if isinstance(rule, ClassificationRule):
        from backend.modules.permissions.data_access.rules import AlternativeValues

        return [
            expression
            for scope in rule.scopes
            for expression in (
                [item for option in scope.values.any_of for item in option.all_of]
                if isinstance(scope.values, AlternativeValues)
                else [scope.values]
            )
        ]
    return [scope.values for scope in rule.scopes if scope.values is not None]


def related_paths(
    rules: Iterable[ClassificationRule | GrantRule],
) -> list[tuple[RelationshipStep, ...]]:
    """Every relationship path the rules follow, so a page can load them at once."""
    return [
        expression.path
        for rule in rules
        for expression in _expressions(rule)
        if isinstance(expression, RelatedValues)
    ]


def watch_kinds(rule: ClassificationRule | GrantRule) -> list[str]:
    """Asset kinds whose changes can change what this rule decides."""
    kinds: set[str] = set()
    if isinstance(rule, ClassificationRule):
        kinds.update(kind.value for kind in rule.selector.asset_kinds)
    if isinstance(rule, GrantRule) and rule.selector.source == "linked_entity":
        kinds.add(AssetKind.ENTITY.value)
    for expression in _expressions(rule):
        if isinstance(expression, RelatedValues):
            kinds.add(AssetKind.ENTITY.value)
            kinds.add(AssetKind.RELATIONSHIP.value)
    if reads_lineage(rule):
        kinds.update(kind.value for kind in AssetKind)
    return sorted(kinds)


def reads_lineage(rule: ClassificationRule | GrantRule) -> bool:
    """Whether the rule follows a source-or-output (lineage) step anywhere."""
    return any(
        isinstance(expression, RelatedValues)
        and any(step.domain == "lineage" for step in expression.path)
        for expression in _expressions(rule)
    )


def validate_rule(
    session: Session, project_id: uuid.UUID, rule: ClassificationRule | GrantRule
) -> None:
    if (
        isinstance(rule, ClassificationRule)
        and rule.target == "table_rows"
        and not session.scalar(
            text(
                "SELECT d.id FROM data_tables d WHERE d.id=:id AND d.project_id=:p AND "
                f"{main_owned_sql('d', table='data_tables')}"
            ),
            {"id": rule.table_id, "p": project_id},
        )
    ):
        raise RuleError("The selected table is unavailable in this project")
    if isinstance(rule, ClassificationRule) and {
        AssetKind.MODEL_STUDIO,
        AssetKind.ONTOLOGY_STUDIO,
    }.intersection(rule.selector.asset_kinds):
        raise RuleError(
            "Project tools use project permissions; apply data rules to their records instead"
        )
    dimensions = {
        identifier: (kind, key)
        for identifier, kind, key in session.execute(
            text(
                f"SELECT id, kind, {local_key_sql('key')} FROM access_dimensions WHERE "
                f"{dimension_in_project('id', ':project')} "
                f"AND {local_key_sql('key')} <> :reserved AND id = ANY(:ids)"
            ),
            {
                "project": project_id,
                "reserved": RESERVED_DIMENSION_KEY,
                "ids": [scope.dimension_id for scope in rule.scopes],
            },
        )
    }
    for scope in rule.scopes:
        kind, key = dimensions.get(scope.dimension_id, (None, ""))
        if kind != "scope":
            raise RuleError(
                "A scope names a dimension that is not a scope dimension of this project"
            )
        if isinstance(rule, GrantRule) and key.startswith("sharing_"):
            raise RuleError("Sharing recipients are managed from the item's Share dialog")
    marking_ids = rule.markings if isinstance(rule, ClassificationRule) else rule.clearances
    if marking_ids:
        found = {
            identifier
            for (identifier,) in session.execute(
                text(
                    "SELECT k.id FROM access_keys k JOIN access_dimensions d ON d.id = "
                    "k.dimension_id "
                    f"WHERE {key_in_project('k.id', ':project')} AND d.kind = 'marking' "
                    f"AND {local_key_sql('d.key')} <> :reserved AND k.id = ANY(:ids)"
                ),
                {
                    "project": project_id,
                    "ids": list(marking_ids),
                    "reserved": RESERVED_DIMENSION_KEY,
                },
            )
        }
        if found != set(marking_ids):
            raise RuleError("A marking is not a marking key of this project")
    for expression in _expressions(rule):
        if isinstance(expression, IdentifierValues) and (
            not isinstance(rule, ClassificationRule)
            or rule.selector.asset_kinds != {AssetKind.ENTITY}
        ):
            raise RuleError("Identity evidence requires an entity classification rule")
        if isinstance(expression, IdentifierValues) and not session.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM identity_namespaces n JOIN projects p ON p.id=:p "
                # Lodge's built-in namespaces have no tenant and serve every organization.
                "WHERE n.id=:n AND n.active "
                "AND (n.tenant_id IS NULL OR n.tenant_id = p.tenant_id))"
            ),
            {"p": project_id, "n": expression.namespace_id},
        ):
            raise RuleError("An identity namespace is not active in this project's organization")
        if isinstance(expression, RelatedValues) and len(expression.path) > MAX_RELATIONSHIP_HOPS:
            raise RuleError(f"A relationship path can follow at most {MAX_RELATIONSHIP_HOPS} links")
    problem = field_path_problem(session, rule)
    if problem is not None:
        raise RuleError(problem)
    if isinstance(rule, GrantRule):
        _validate_selector(session, project_id, rule)


def _validate_selector(session: Session, project_id: uuid.UUID, rule: GrantRule) -> None:
    selector = rule.selector
    if selector.source == "role":
        found = session.execute(
            text(
                "SELECT 1 FROM role_definitions r JOIN projects p ON p.id = :project "
                "WHERE r.id = :id AND (r.tenant_id IS NOT DISTINCT FROM p.tenant_id "
                "OR r.tenant_id IS NULL) AND (r.project_id IS NULL OR r.project_id=:project)"
            ),
            {"project": project_id, "id": selector.selector_id},
        ).scalar()
    elif selector.source == "group":
        found = session.execute(
            text(
                "SELECT 1 FROM groups g JOIN projects p ON p.id = :project "
                "WHERE g.id = :id AND g.tenant_id IS NOT DISTINCT FROM p.tenant_id"
            ),
            {"project": project_id, "id": selector.selector_id},
        ).scalar()
    elif selector.source == "direct":
        from backend.modules.permissions.data_access.principal_facts import principal_is_active

        found = principal_is_active(
            session, project_id, selector.principal_kind or "", selector.principal_id or ""
        )
    else:
        found = True
    if not found:
        raise RuleError(f"The {selector.source} named by this rule does not exist")


def _row(row: Any) -> StoredRule:
    return StoredRule(
        id=row.id,
        project_id=row.project_id,
        kind=row.kind,
        name=row.name,
        enabled=row.enabled,
        rule=parse_rule(row.definition),
        managed_for=row.managed_for,
        version=row.version,
        created_by=row.created_by,
        updated_by=row.updated_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
        applied_version=row.applied_version,
    )


_COLUMNS = (
    "id, project_id, kind, name, enabled, definition, managed_for, version, "
    "created_by, updated_by, created_at, updated_at, applied_version"
)


def list_rules(session: Session, project_id: uuid.UUID) -> list[StoredRule]:
    rows = session.execute(
        text(
            f"SELECT {_COLUMNS} FROM access_rules WHERE project_id = :project ORDER BY kind, name"
        ),
        {"project": project_id},
    )
    return [_row(row) for row in rows]


def get_rule(session: Session, project_id: uuid.UUID, rule_id: uuid.UUID) -> StoredRule:
    row = session.execute(
        text(f"SELECT {_COLUMNS} FROM access_rules WHERE id = :id AND project_id = :project"),
        {"id": rule_id, "project": project_id},
    ).one_or_none()
    if row is None:
        raise RuleNotFound("rule not found")
    return _row(row)


def create_rule(
    session: Session,
    project_id: uuid.UUID,
    actor: Actor,
    *,
    name: str,
    rule: ClassificationRule | GrantRule,
    enabled: bool = True,
    managed_for: str | None = None,
    identifier: uuid.UUID | None = None,
) -> StoredRule:
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:project AS text), 1963))"),
        {"project": project_id},
    )
    name = name.strip()
    if not name:
        raise RuleError("A rule needs a name")
    validate_rule(session, project_id, rule)
    authority.require(session, project_id, actor, authority.needs_of(session, project_id, rule))
    rule_id = identifier or uuid.uuid4()
    authorize_configuration_write(
        session, project_id, actor.user_id, operation="rules", targets=[str(rule_id)]
    )
    try:
        with session.begin_nested():
            rule_id = session.execute(
                text(
                    "INSERT INTO access_rules(id, tenant_id, project_id, kind, name, enabled, "
                    "definition, watch_kinds, managed_for, created_by, updated_by) "
                    "SELECT :rule_id, tenant_id, id, :kind, :name, :enabled, "
                    "CAST(:definition AS jsonb), "
                    ":watch, :managed, :actor, :actor FROM projects WHERE id = :project "
                    "RETURNING id"
                ),
                {
                    "rule_id": rule_id,
                    "kind": rule.kind,
                    "name": name,
                    "enabled": enabled,
                    "definition": json.dumps(definition_of(rule)),
                    "watch": watch_kinds(rule),
                    "managed": managed_for,
                    "actor": actor.user_id,
                    "project": project_id,
                },
            ).scalar_one()
    except IntegrityError as exc:
        raise RuleConflict(f"A rule named {name} already exists") from exc
    from backend.modules.permissions.data_access.input_policy import publish_input_policy

    publish_input_policy(session, project_id, rule_id, rule)
    if enabled:
        enqueue_rule_change(session, project_id, rule_id, "rule_apply", actor.user_id, rule.kind)
    return get_rule(session, project_id, rule_id)


def update_rule(
    session: Session,
    project_id: uuid.UUID,
    actor: Actor,
    rule_id: uuid.UUID,
    *,
    expected_version: int,
    name: str | None = None,
    rule: ClassificationRule | GrantRule | None = None,
    enabled: bool | None = None,
) -> StoredRule:
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:project AS text), 1963))"),
        {"project": project_id},
    )
    session.execute(
        text("SELECT id FROM access_rules WHERE id=:id AND project_id=:project FOR NO KEY UPDATE"),
        {"id": rule_id, "project": project_id},
    )
    current = get_rule(session, project_id, rule_id)
    if current.managed_for and current.managed_for.startswith(
        ("sharing:", "audience:", "marking-clearance:")
    ):
        raise RuleError("Manage this rule from its sharing or marking controls")
    if current.version != expected_version:
        raise RuleConflict("This rule changed since you opened it. Reload and try again.")
    new_rule = rule if rule is not None else current.rule
    if (
        isinstance(current.rule, ClassificationRule)
        and isinstance(new_rule, ClassificationRule)
        and (current.rule.target, current.rule.table_id) != (new_rule.target, new_rule.table_id)
    ):
        raise RuleError("Create a new rule to change its table or record target")
    if new_rule.kind != current.kind:
        raise RuleError("A rule cannot change between classification and grant")
    new_enabled = current.enabled if enabled is None else enabled
    validate_rule(session, project_id, new_rule)
    needs: set[Need] = set()
    if new_enabled:
        needs |= authority.needs_of(session, project_id, new_rule)
    if isinstance(current.rule, ClassificationRule):
        keep = new_rule if new_enabled and isinstance(new_rule, ClassificationRule) else None
        needs |= authority.removal_needs(session, project_id, current.rule, keep)
    authority.require(session, project_id, actor, needs)
    authorize_configuration_write(
        session, project_id, actor.user_id, operation="rules", targets=[str(rule_id)]
    )
    new_name = (name if name is not None else current.name).strip()
    if not new_name:
        raise RuleError("A rule needs a name")
    if new_name != current.name:
        wait_for_open_saves(session, project_id)
    # A name decides nothing: the version, and all that is confirmed for it, stays.
    decides = new_enabled != current.enabled or new_rule != current.rule
    try:
        with session.begin_nested():
            session.execute(
                text(
                    "UPDATE access_rules SET name = :name, enabled = :enabled, "
                    "definition = CASE WHEN :decides THEN CAST(:definition AS jsonb) "
                    "ELSE definition END, watch_kinds = :watch, "
                    "version = version + CASE WHEN :decides THEN 1 ELSE 0 END, "
                    "updated_by = :actor, updated_at = now() "
                    "WHERE id = :id"
                ),
                {
                    "decides": decides,
                    "name": new_name,
                    "enabled": new_enabled,
                    "definition": json.dumps(definition_of(new_rule)),
                    "watch": watch_kinds(new_rule),
                    "actor": actor.user_id,
                    "id": rule_id,
                },
            )
    except IntegrityError as exc:
        raise RuleConflict(f"A rule named {new_name} already exists") from exc
    saved = get_rule(session, project_id, rule_id)
    if not decides:
        return saved
    from backend.modules.permissions.data_access.input_policy import publish_input_policy

    publish_input_policy(session, project_id, rule_id, new_rule)
    from backend.modules.permissions.data_access.rule_trust import carry_confirmations

    carry_confirmations(session, actor, saved)
    enqueue_rule_change(
        session,
        project_id,
        rule_id,
        "rule_apply" if new_enabled else "rule_remove",
        actor.user_id,
        current.kind,
    )
    return saved


def delete_rule(session: Session, project_id: uuid.UUID, actor: Actor, rule_id: uuid.UUID) -> None:
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:project AS text), 1963))"),
        {"project": project_id},
    )
    current = get_rule(session, project_id, rule_id)
    if current.managed_for and current.managed_for.startswith(
        ("sharing:", "audience:", "marking-clearance:")
    ):
        raise RuleError("Manage this rule from its sharing or marking controls")
    if isinstance(current.rule, ClassificationRule):
        authority.require(
            session,
            project_id,
            actor,
            authority.removal_needs(session, project_id, current.rule, None),
        )
    authorize_configuration_write(
        session, project_id, actor.user_id, operation="rules", targets=[str(rule_id)]
    )
    wait_for_open_saves(session, project_id)
    session.execute(text("DELETE FROM access_rules WHERE id = :id"), {"id": rule_id})
    enqueue_rule_change(session, project_id, rule_id, "rule_remove", actor.user_id, current.kind)
