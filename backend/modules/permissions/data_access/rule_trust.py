"""Keep what a rule reads confirmed when an edit does not change what it reads.

Confirmations belong to one version of a rule, and every save makes a new
version, so changing who a rule lets in, or turning it off and on, used to ask
for every sheet to be confirmed again. Saving is the accountable act: when the new
version reads the same content as the last one anybody confirmed, and the
person saving it may confirm it, its confirmations become theirs in the same
transaction.

An edit that only adds a property read from the records the rule selects keeps the
sheets that write other record types: none of them can set it. It asks
again for the sheets that write the selected types, and for the records.

An edit that only leaves out more record types carries everything: it reads
part of what was confirmed.

An edit that reads anything else (another link, another record type, or a
different choice of records) carries nothing and asks.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import replace

from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.modules.permissions.data_access.authority import Actor, require
from backend.modules.permissions.data_access.grant_inputs import persisted_actor
from backend.modules.permissions.data_access.input_approvals import (
    input_needs,
    input_review_required,
)
from backend.modules.permissions.data_access.rule_store import (
    RuleError,
    StoredRule,
    _expressions,
    parse_rule,
)
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    FieldValues,
    GrantRule,
    IdentifierValues,
    RelatedValues,
)

# Selecting by one of these picks which records the rule reads, not a value on them.
_RECORD_CHOICE = {"entity_type", "relationship_type", "project_branch_id"}


def reads_of(rule: ClassificationRule | GrantRule) -> frozenset[str]:
    """What record content the rule reads: equal sets read the same content.

    The values a field is compared with, the keys given and the operations
    covered are the rule's decision, which saving already requires authority
    for. They are not content anybody confirmed.
    """
    reads = {
        expression.model_dump_json()
        for expression in _expressions(rule)
        if isinstance(expression, (FieldValues, IdentifierValues, RelatedValues))
    }
    if isinstance(rule, GrantRule):
        reads.add(f"people:{rule.selector.source}")
        return frozenset(reads)
    selector = rule.selector
    reads.add(f"kinds:{sorted(kind.value for kind in selector.asset_kinds)}")
    reads.add(f"types:{sorted(selector.entity_types)}")
    for condition in selector.conditions:
        reads.add(
            f"chosen by:{condition.model_dump_json()}"
            if condition.path[0] in _RECORD_CHOICE
            else f"condition:{json.dumps(condition.path)}"
        )
    return frozenset(reads)


def _adds_only_own_fields(
    before: ClassificationRule | GrantRule, after: ClassificationRule | GrantRule
) -> bool:
    """Whether ``after`` reads all ``before`` did plus only properties of the records it selects.

    The selected types must be named, or any sheet could write the new property.
    """
    if not isinstance(before, ClassificationRule) or not isinstance(after, ClassificationRule):
        return False
    if not after.selector.entity_types or not reads_of(before) < reads_of(after):
        return False
    fields = {
        expression.model_dump_json()
        for expression in _expressions(after)
        if isinstance(expression, FieldValues) and expression.path[0] == "properties"
    }
    return reads_of(after) - reads_of(before) <= fields


def _left_out(rule: ClassificationRule) -> list[int]:
    """Where the rule's conditions leave out record types by name."""
    return [
        index
        for index, condition in enumerate(rule.selector.conditions)
        if list(condition.path) == ["entity_type"] and condition.operator == "not_in"
    ]


def _leaves_out_more_types(
    before: ClassificationRule | GrantRule, after: ClassificationRule | GrantRule
) -> bool:
    """Whether ``after`` reads what ``before`` did, for fewer record types."""
    if not isinstance(before, ClassificationRule) or not isinstance(after, ClassificationRule):
        return False
    was, now = _left_out(before), _left_out(after)
    if len(was) != 1 or len(now) != 1:
        return False
    earlier = before.selector.conditions[was[0]]
    if not set(earlier.values) <= set(after.selector.conditions[now[0]].values):
        return False
    conditions = list(after.selector.conditions)
    conditions[now[0]] = earlier
    selector = after.selector.model_copy(update={"conditions": conditions})
    return reads_of(after.model_copy(update={"selector": selector})) == reads_of(before)


def _counted_before(session: Session, stored: StoredRule) -> list[uuid.UUID]:
    """The last confirmed version's approvals that still counted and cover this version.

    Withdrawn approvals are not carried, and a version whose approvals were all
    withdrawn is not skipped for an older one: withdrawing is a decision. An
    approver who has since lost the authority stops counting here as elsewhere.
    """
    rows = (
        session.execute(
            text(
                "SELECT a.id,a.actor_id,a.rule_definition,a.completed_at,a.revoked_at,"
                "m.mapping_config->>'entity_type' AS writes "
                "FROM access_input_approvals a LEFT JOIN tabular_ontology_mappings m "
                "ON a.source_kind='mapping' AND m.id=a.mapping_id AND m.project_id=a.project_id "
                "WHERE a.project_id=:p AND a.rule_id=:r "
                "AND a.rule_version=(SELECT max(rule_version) FROM access_input_approvals "
                "WHERE project_id=:p AND rule_id=:r AND rule_version<:v)"
            ),
            {"p": stored.project_id, "r": stored.id, "v": stored.version},
        )
        .mappings()
        .all()
    )
    if not rows:
        return []
    try:
        earlier = replace(stored, rule=parse_rule(rows[0]["rule_definition"]))
    except RuleError:
        return []
    if reads_of(earlier.rule) != reads_of(stored.rule) and not _leaves_out_more_types(
        earlier.rule, stored.rule
    ):
        if not _adds_only_own_fields(earlier.rule, stored.rule):
            return []
        # An unknown type, and the records confirmed as they were, may hold the new property.
        selected = stored.rule.selector.entity_types
        rows = [row for row in rows if row["writes"] and row["writes"] not in selected]
    needs = input_needs(session, earlier)
    authorized: dict[uuid.UUID | None, bool] = {None: True}
    counted = []
    for row in rows:
        if row["completed_at"] is None or row["revoked_at"] is not None:
            continue
        approver = row["actor_id"]
        if approver not in authorized:
            try:
                require(
                    session,
                    stored.project_id,
                    persisted_actor(session, stored.project_id, approver),
                    needs,
                )
                authorized[approver] = True
            except PermissionError:
                authorized[approver] = False
        if authorized[approver]:
            counted.append(row["id"])
    return counted


def carry_confirmations(session: Session, actor: Actor, stored: StoredRule) -> int:
    """Confirm a just-saved rule's unchanged inputs as the person who saved it.

    Returns how many confirmations were carried. The caller holds the rule's
    administration receipt and commits. A worker or migration session, which
    acts for no signed-in person, carries nothing.
    """
    if (
        not stored.enabled
        or not input_review_required(stored.rule)
        or (isinstance(stored.rule, ClassificationRule) and stored.rule.target != "record")
        or not session.scalar(text("SELECT row_security_active('access_rules'::regclass)"))
    ):
        return 0
    try:
        require(session, stored.project_id, actor, input_needs(session, stored))
    except PermissionError:
        return 0
    from backend.modules.permissions.data_access.admin_writes import authorize_admin_read

    # Confirmations are access metadata, which the request role reads only
    # once this person's administration read is authorized.
    authorize_admin_read(session, stored.project_id, actor.user_id)
    counted = _counted_before(session, stored)
    if not counted:
        return 0
    carried = session.execute(
        text("SELECT * FROM lodge_carry_access_input_approvals(:p,:r,:v,:ids)"),
        {"p": stored.project_id, "r": stored.id, "v": stored.version, "ids": counted},
    ).all()
    user = _audit_user(session, actor)
    for row in carried:
        record_event(
            session=session,
            event_type="access.inputs.approval_carried",
            actor=user,
            target_type="access_rule",
            target_id=str(stored.id),
            details={
                "project_id": str(stored.project_id),
                "approval_id": str(row.approval_id),
                "replaces_approval_ids": [str(item) for item in row.replaces],
                "source_kind": row.source_kind,
                "mapping_id": str(row.mapping_id) if row.mapping_id else None,
                "version": stored.version,
                "reason": "rule_edit_keeps_what_was_confirmed",
            },
            required=True,
            defer_commit=True,
        )
    return len(carried)


def _audit_user(session: Session, actor: Actor) -> AuthUser:
    row = session.execute(
        text("SELECT email,coalesce(display_name,email) AS name,tenant_id FROM users WHERE id=:u"),
        {"u": actor.user_id},
    ).one()
    return AuthUser(
        user_id=str(actor.user_id),
        email=row.email,
        display_name=row.name,
        is_admin=actor.administrator,
        tenant_id=row.tenant_id,
    )


__all__ = ["carry_confirmations", "reads_of"]
