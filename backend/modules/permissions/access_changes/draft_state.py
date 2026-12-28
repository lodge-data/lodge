"""The project as it would be after a drafted change, read without keeping the change.

The change is applied inside a transaction with the same function an approval
uses, the facts a preview needs are copied out, and the transaction is rolled
back. The project lock that rule writes take is held only for that short
window, never for the record scan that follows.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.permissions.access_changes import operations as ops
from backend.modules.permissions.access_changes.apply import Approver, apply_operations
from backend.modules.permissions.access_changes.language import Names, load_names
from backend.modules.permissions.data_access.dimension_names import (
    dimension_named_by,
    key_in_project,
)
from backend.modules.permissions.data_access.evaluation import PrincipalFacts
from backend.modules.permissions.data_access.impact import LookupResolver
from backend.modules.permissions.data_access.principal_facts import (
    candidate_principals,
    principal_facts,
    principal_is_active,
)
from backend.modules.permissions.data_access.rule_store import StoredRule, list_rules
from backend.modules.permissions.data_access.rules import GrantRule, Scalar
from backend.modules.permissions.data_access.vocabulary import normalize_value


@dataclass(frozen=True)
class DraftState:
    rules: list[StoredRule]
    changed_rule_ids: frozenset[uuid.UUID]
    links_changed: bool
    # Rules whose inputs the change approves, and the approvals it withdraws.
    inputs_approved: frozenset[uuid.UUID]
    inputs_revoked: dict[uuid.UUID, frozenset[uuid.UUID]]
    # Principals whose roles, links or role capabilities the change touches,
    # with their facts as they would be. None when they would be inactive.
    facts: Mapping[tuple[str, str], PrincipalFacts | None]
    case_sensitive: Mapping[uuid.UUID, bool]
    keys: Mapping[tuple[uuid.UUID, str], uuid.UUID]
    vocabulary_dimensions: frozenset[uuid.UUID]
    names: Names
    named_principals: frozenset[tuple[str, str]]


def _affected(operations: list[ops.Operation]) -> tuple[set[tuple[str, str]], bool]:
    """People whose facts change, and whether a role's capabilities change for everyone."""
    people: set[tuple[str, str]] = set()
    every_role_holder = False
    for operation in operations:
        if isinstance(operation, (ops.SetMemberRole, ops.RemoveMember)):
            people.add(("user", str(operation.user_id)))
        elif isinstance(operation, ops.SetPersonLinks):
            people.add((operation.principal_kind, operation.principal_id))
        elif isinstance(operation, (ops.UpdateRole, ops.DeleteRole)):
            every_role_holder = True
    return people, every_role_holder


def _named_by_rules(rules: list[StoredRule], changed: Iterable[uuid.UUID]) -> set[tuple[str, str]]:
    """The people the changed grant rules give keys to by name."""
    changed = set(changed)
    return {
        (stored.rule.selector.principal_kind, stored.rule.selector.principal_id)
        for stored in rules
        if stored.id in changed
        and stored.enabled
        and isinstance(stored.rule, GrantRule)
        and stored.rule.selector.source == "direct"
        and stored.rule.selector.principal_kind
        and stored.rule.selector.principal_id
    }


def capture(
    session: Session, project: Project, operations: list[ops.Operation], drafter: uuid.UUID
) -> DraftState:
    """Apply the change in a transaction, copy what a preview needs, and roll it back."""
    named, every_role_holder = _affected(operations)
    try:
        applied = apply_operations(
            session, project, operations, Approver.for_validation(None, drafter)
        )
        rules = list_rules(session, project.id)
        # Someone a drafted rule names may hold nothing here yet, so nothing else lists them.
        named |= _named_by_rules(rules, applied.changed_rule_ids)
        affected = set(named)
        if every_role_holder:
            affected |= set(candidate_principals(session, project.id))
        needs_authority = any(
            isinstance(stored.rule, GrantRule)
            and (
                stored.rule.selector.required_capability is not None
                or stored.rule.selector.role_scope == "project"
            )
            for stored in rules
        )
        facts = {
            who: (
                principal_facts(
                    session, project.id, *who, include_project_authority=needs_authority
                )
                if principal_is_active(session, project.id, *who)
                else None
            )
            for who in sorted(affected)
        }
        vocabulary_dimensions = {
            operation.dimension_id
            for operation in operations
            if isinstance(operation, (ops.CreateKey, ops.RenameKey, ops.DeleteKey))
        } | {
            operation.id
            for operation in operations
            if isinstance(operation, ops.CreateDimension) and operation.id is not None
        }
        case_sensitive = {
            identifier: sensitive
            for identifier, sensitive in session.execute(
                text(
                    "SELECT id, case_sensitive FROM access_dimensions WHERE "
                    f"{dimension_named_by('id', ':p')}"
                ),
                {"p": project.id},
            ).all()
        }
        keys = {
            (dimension, value): key
            for key, dimension, value in session.execute(
                text(
                    "SELECT id, dimension_id, value FROM access_keys "
                    f"WHERE {key_in_project('id', ':p')} AND dimension_id = ANY(:dims)"
                ),
                {"p": project.id, "dims": list(vocabulary_dimensions)},
            ).all()
        }
        # Read inside the drafted state, so a key the change creates is named too.
        names = load_names(session, project.id)
        return DraftState(
            rules=rules,
            changed_rule_ids=frozenset(applied.changed_rule_ids),
            links_changed=applied.links_changed,
            inputs_approved=frozenset(applied.inputs_approved),
            inputs_revoked=dict(applied.inputs_revoked),
            facts=facts,
            case_sensitive=case_sensitive,
            keys=keys,
            vocabulary_dimensions=frozenset(vocabulary_dimensions),
            names=names,
            named_principals=frozenset(named),
        )
    finally:
        session.rollback()


class DraftKeys(LookupResolver):
    """Resolves values to keys as they would exist after the change.

    Dimensions the change creates or whose keys it edits are answered from the
    captured state; every other dimension from the live vocabulary. A value with
    no key yet gets the same stable stand-in on the record and the person side.
    """

    def __init__(self, session: Session, project_id: uuid.UUID, state: DraftState) -> None:
        super().__init__(session, project_id)
        self._state = state

    def __call__(
        self, wanted: Mapping[uuid.UUID, tuple[Scalar, ...]]
    ) -> Mapping[uuid.UUID, frozenset[uuid.UUID]]:
        live = {
            dimension: values
            for dimension, values in wanted.items()
            if dimension not in self._state.vocabulary_dimensions
        }
        resolved = dict(super().__call__(live)) if live else {}
        for dimension, values in wanted.items():
            if dimension in live:
                continue
            keys: set[uuid.UUID] = set()
            for value in values:
                if not str(value).strip():
                    continue
                normalized = normalize_value(
                    value, case_sensitive=self._state.case_sensitive.get(dimension, False)
                )
                found = self._state.keys.get((dimension, normalized))
                if found is None:
                    found = self.placeholder(dimension, normalized, str(value))
                keys.add(found)
            resolved[dimension] = frozenset(keys)
        return resolved
