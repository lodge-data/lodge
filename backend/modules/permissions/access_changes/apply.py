"""Apply an access change set through the same services the admin screens use.

One function serves three callers. Drafting runs it inside a savepoint that is
rolled back, so a draft is validated by exactly the rules an approval enforces.
Approval and revert run it for real, as the accountable person, in one
transaction. Every operation returns the operation that undoes it, and the
inverses are recorded in reverse order so the whole change reverts as a unit.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.permissions import role_definitions as roles
from backend.modules.permissions.access_changes import operations as ops
from backend.modules.permissions.access_changes.apply_context import (
    Applied,
    Approver,
    ChangeSetError,
    Context,
)
from backend.modules.permissions.access_changes.apply_inputs import (
    INPUT_HANDLERS,
    approve_changed_inputs,
)
from backend.modules.permissions.access_changes.apply_people import PEOPLE_HANDLERS
from backend.modules.permissions.access_changes.input_sources import relationship_sources
from backend.modules.permissions.data_access import rule_store, vocabulary


def apply_operations(
    session: Session,
    project: Project,
    operations: list[ops.Operation],
    approver: Approver,
    *,
    change_set_id: uuid.UUID | None = None,
) -> Applied:
    """Apply every operation, then approve the inputs the new rules read.

    Person links run first. Linking checks the records the approver can see,
    and while a rule saved in this transaction is unapplied the database hides
    the records it may restrict. Links never depend on rules, so checking them
    against today's records is both safe and what the approver saw. For the
    same reason the mappings whose revisions the approval also approves are
    read before any operation runs.
    """
    context = Context(session, project, approver, change_set_id, Applied())
    if not approver.validating:
        context.relationship_sources = relationship_sources(session, project.id)
    ordered = sorted(
        enumerate(operations), key=lambda pair: not isinstance(pair[1], ops.SetPersonLinks)
    )
    for index, operation in ordered:
        handler = _HANDLERS[type(operation)]
        try:
            inverse = handler(context, operation)
        except ChangeSetError as exc:
            raise ChangeSetError(index, str(exc), exc.status) from exc
        except Exception as exc:  # noqa: BLE001 - every failure names its operation
            raise _translate(index, exc) from exc
        context.applied.inverse.insert(0, inverse)
    try:
        approve_changed_inputs(context)
    except Exception as exc:  # noqa: BLE001 - reported against the whole change
        raise _translate(None, exc) from exc
    return context.applied


def _translate(index: int | None, exc: Exception) -> ChangeSetError:
    if isinstance(exc, DBAPIError):
        code = getattr(exc.orig, "pgcode", None)
        if code == "42501":
            return ChangeSetError(index, "This change is not permitted.", 403)
        if isinstance(exc, IntegrityError) or code in {"23514", "23505", "23503"}:
            return ChangeSetError(
                index, "It conflicts with the current setup. Refresh and draft again.", 409
            )
        raise exc
    if isinstance(exc, (rule_store.RuleConflict, vocabulary.VocabularyInUse, roles.RoleInUseError)):
        return ChangeSetError(index, str(exc), 409)
    if isinstance(exc, (rule_store.RuleNotFound, vocabulary.VocabularyNotFound)):
        return ChangeSetError(index, str(exc), 404)
    if isinstance(exc, PermissionError):
        return ChangeSetError(index, str(exc) or "This change is not permitted.", 403)
    if isinstance(exc, ValueError):
        return ChangeSetError(index, str(exc), 400)
    raise exc


def _delete_or_defer(c: Context, op: ops.Operation, delete: Callable[[], None]) -> bool:
    """Delete now, or, when this change removed rules that still hold it, later.

    Removing a rule takes effect when the worker reprocesses its records, so
    the key stays referenced until then. Returns whether it was deleted now.
    """
    try:
        delete()
        return True
    except vocabulary.VocabularyInUse:
        if not c.applied.changed_rule_ids:
            raise
    c.applied.deferred.append(op)
    return False


def _create_dimension(c: Context, op: ops.CreateDimension) -> ops.Operation:
    assert op.id is not None
    c.authorize("vocabulary", op.id)
    item = vocabulary.create_dimension(
        c.session, c.project_id, kind=op.kind, key=op.key, name=op.name, identifier=op.id
    )
    c.audit("access.dimension.created", "access_dimension", item.id, kind=item.kind, key=item.key)
    return ops.DeleteDimension(dimension_id=item.id)


def _rename_dimension(c: Context, op: ops.RenameDimension) -> ops.Operation:
    before = vocabulary.get_dimension(c.session, c.project_id, op.dimension_id)
    c.authorize("vocabulary", op.dimension_id)
    vocabulary.rename_dimension(c.session, c.project_id, op.dimension_id, name=op.name)
    c.audit("access.dimension.renamed", "access_dimension", op.dimension_id, name=op.name)
    return ops.RenameDimension(dimension_id=op.dimension_id, name=before.name)


def _delete_dimension(c: Context, op: ops.DeleteDimension) -> ops.Operation:
    before = vocabulary.get_dimension(c.session, c.project_id, op.dimension_id)
    c.authorize("vocabulary", op.dimension_id)
    if _delete_or_defer(
        c, op, lambda: vocabulary.delete_dimension(c.session, c.project_id, op.dimension_id)
    ):
        c.audit("access.dimension.deleted", "access_dimension", op.dimension_id)
    return ops.CreateDimension(id=before.id, kind=before.kind, key=before.key, name=before.name)


def _create_key(c: Context, op: ops.CreateKey) -> ops.Operation:
    assert op.id is not None
    c.authorize("vocabulary", op.dimension_id)
    key = vocabulary.create_key(
        c.session,
        c.project_id,
        op.dimension_id,
        value=op.value,
        name=op.name,
        sealed=op.sealed,
        identifier=op.id,
    )
    c.audit("access.key.created", "access_key", key.id, dimension_id=str(op.dimension_id))
    return ops.DeleteKey(dimension_id=op.dimension_id, key_id=key.id)


def _key(c: Context, dimension_id: uuid.UUID, key_id: uuid.UUID) -> vocabulary.Key:
    for key in vocabulary.list_keys(c.session, c.project_id, dimension_id):
        if key.id == key_id:
            return key
    raise vocabulary.VocabularyNotFound("key not found")


def _rename_key(c: Context, op: ops.RenameKey) -> ops.Operation:
    before = _key(c, op.dimension_id, op.key_id)
    c.authorize("vocabulary", op.dimension_id)
    vocabulary.rename_key(c.session, c.project_id, op.dimension_id, op.key_id, name=op.name)
    c.audit("access.key.renamed", "access_key", op.key_id, name=op.name)
    return ops.RenameKey(dimension_id=op.dimension_id, key_id=op.key_id, name=before.name)


def _delete_key(c: Context, op: ops.DeleteKey) -> ops.Operation:
    before = _key(c, op.dimension_id, op.key_id)
    c.authorize("vocabulary", op.dimension_id)
    if _delete_or_defer(
        c, op, lambda: vocabulary.delete_key(c.session, c.project_id, op.dimension_id, op.key_id)
    ):
        c.audit("access.key.deleted", "access_key", op.key_id, dimension_id=str(op.dimension_id))
    return ops.CreateKey(
        id=before.id,
        dimension_id=op.dimension_id,
        value=before.value,
        name=before.name,
        sealed=before.sealed,
    )


def _refuse_managed(stored: rule_store.StoredRule) -> None:
    if (stored.managed_for or "").startswith("direct:"):
        raise rule_store.RuleError("Change a person's own grants from the People page")


def _create_rule(c: Context, op: ops.CreateRule) -> ops.Operation:
    assert op.id is not None
    stored = rule_store.create_rule(
        c.session,
        c.project_id,
        c.approver.actor,
        name=op.name,
        rule=rule_store.parse_rule(op.definition),
        enabled=op.enabled,
        identifier=op.id,
    )
    c.applied.changed_rule_ids.add(stored.id)
    c.audit("access.rule.created", "access_rule", stored.id, kind=stored.kind, name=stored.name)
    return ops.DeleteRule(rule_id=stored.id)


def _update_rule(c: Context, op: ops.UpdateRule) -> ops.Operation:
    before = rule_store.get_rule(c.session, c.project_id, op.rule_id)
    _refuse_managed(before)
    stored = rule_store.update_rule(
        c.session,
        c.project_id,
        c.approver.actor,
        op.rule_id,
        expected_version=op.expected_version,
        name=op.name,
        enabled=op.enabled,
        rule=rule_store.parse_rule(op.definition) if op.definition is not None else None,
    )
    c.applied.changed_rule_ids.add(stored.id)
    c.audit("access.rule.updated", "access_rule", stored.id, version=stored.version)
    return ops.UpdateRule(
        rule_id=stored.id,
        expected_version=stored.version,
        name=before.name,
        enabled=before.enabled,
        definition=rule_store.definition_of(before.rule),
    )


def _delete_rule(c: Context, op: ops.DeleteRule) -> ops.Operation:
    before = rule_store.get_rule(c.session, c.project_id, op.rule_id)
    _refuse_managed(before)
    rule_store.delete_rule(c.session, c.project_id, c.approver.actor, op.rule_id)
    c.applied.changed_rule_ids.add(op.rule_id)
    c.audit("access.rule.deleted", "access_rule", op.rule_id)
    # A queued withdrawal still names the old id, so the restored rule gets a new one.
    return ops.CreateRule(
        id=uuid.uuid4(),
        name=before.name,
        enabled=before.enabled,
        definition=rule_store.definition_of(before.rule),
    )


_HANDLERS: dict[type, Callable[[Context, Any], ops.Operation]] = {
    ops.CreateDimension: _create_dimension,
    ops.RenameDimension: _rename_dimension,
    ops.DeleteDimension: _delete_dimension,
    ops.CreateKey: _create_key,
    ops.RenameKey: _rename_key,
    ops.DeleteKey: _delete_key,
    ops.CreateRule: _create_rule,
    ops.UpdateRule: _update_rule,
    ops.DeleteRule: _delete_rule,
    **PEOPLE_HANDLERS,
    **INPUT_HANDLERS,
}


__all__ = ["Applied", "Approver", "ChangeSetError", "apply_operations"]
