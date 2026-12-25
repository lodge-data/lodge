"""Approve, and withdraw approval of, what data-reading rules read.

A rule that reads record content counts only content a person approved. An
approval of a change approves the inputs of every data-reading rule it creates
or changes, and of every linked-record grant when it changes who is linked to
what: the records as they are today, and the current revision of each mapping
that produces a relationship a linked-record grant follows. The preview counts
those inputs as approved, so this is what makes the previewed effect the
applied one. An existing rule saved without approval is approved explicitly
with ``approve_rule_inputs``, and its inverse withdraws exactly those approvals.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from backend.modules.permissions.access_changes import operations as ops
from backend.modules.permissions.access_changes.apply_context import Context
from backend.modules.permissions.access_changes.input_sources import sources_for
from backend.modules.permissions.data_access import rule_store
from backend.modules.permissions.data_access.input_approvals import (
    approve_existing_inputs,
    approve_mapping_inputs,
    input_review_required,
    revoke_input_approval,
)
from backend.modules.permissions.data_access.rule_store import StoredRule
from backend.modules.permissions.data_access.rules import GrantRule


def _approve_rule_inputs(c: Context, op: ops.ApproveRuleInputs) -> ops.Operation:
    stored = rule_store.get_rule(c.session, c.project_id, op.rule_id)
    if not stored.enabled:
        raise ValueError(f"Turn on the rule “{stored.name}” before approving what it reads.")
    if not input_review_required(stored.rule):
        raise ValueError(f"The rule “{stored.name}” reads no record content to approve.")
    c.applied.changed_rule_ids.add(stored.id)
    approvals = tuple(uuid.UUID(approval) for approval in _approve(c, stored))
    c.applied.inputs_approved.add(stored.id)
    # A draft check approves nothing, so its inverse names nothing. It is never applied.
    return ops.RevokeRuleInputs(rule_id=stored.id, approval_ids=approvals)


def _revoke_rule_inputs(c: Context, op: ops.RevokeRuleInputs) -> ops.Operation:
    if not op.approval_ids:
        raise ValueError("Name the input approvals to withdraw.")
    stored = rule_store.get_rule(c.session, c.project_id, op.rule_id)
    if c.approver.validating and not isinstance(stored.rule, GrantRule):
        # A preview cannot yet show which records a classification rule stops
        # classifying, so a person withdraws that from the rule's own page.
        raise ValueError(
            f"Withdraw what “{stored.name}” reads from its Inputs panel on the Rules page."
        )
    c.applied.changed_rule_ids.add(stored.id)
    c.applied.inputs_revoked[stored.id] = frozenset(op.approval_ids)
    if not c.approver.validating:
        for approval in op.approval_ids:
            if revoke_input_approval(c.session, c.project_id, c.approver.actor, stored, approval):
                c.audit(
                    "access.inputs.approval_revoked",
                    "access_rule",
                    stored.id,
                    approval_id=str(approval),
                )
    return ops.ApproveRuleInputs(rule_id=stored.id)


def approve_changed_inputs(c: Context) -> None:
    """Approve what the changed rules read, so the previewed effect is the applied one.

    A draft check approves nothing: the preview already counts these inputs as
    approved, and the approver's own approval happens when they approve.
    """
    if c.approver.validating:
        return
    for stored in rule_store.list_rules(c.session, c.project_id):
        if not stored.enabled or not input_review_required(stored.rule):
            continue
        if stored.id in c.applied.inputs_approved or stored.id in c.applied.inputs_revoked:
            continue
        relinked = c.applied.links_changed and isinstance(stored.rule, GrantRule)
        if stored.id in c.applied.changed_rule_ids or relinked:
            _approve(c, stored)


def _approve(c: Context, stored: StoredRule) -> list[str]:
    """Approve the rule's inputs today and from each mapping that links them. Returns ids."""
    if c.approver.validating:
        return []
    existing = approve_existing_inputs(c.session, c.project_id, c.approver.actor, stored)
    made = [_record(c, stored, existing, "existing")]
    if isinstance(stored.rule, GrantRule):
        for source in sources_for(stored.rule, c.relationship_sources):
            if source.materialization_id is None:
                continue
            approval = approve_mapping_inputs(
                c.session,
                c.project_id,
                c.approver.actor,
                stored,
                source.mapping_id,
                source.materialization_id,
            )
            made.append(_record(c, stored, approval, "mapping", mapping_id=str(source.mapping_id)))
    return made


def _record(c: Context, stored: StoredRule, approval: uuid.UUID, kind: str, **details: Any) -> str:
    c.applied.input_approvals.append(str(approval))
    c.audit(
        "access.inputs.approval_requested",
        "access_rule",
        stored.id,
        approval_id=str(approval),
        version=stored.version,
        source_kind=kind,
        **details,
    )
    return str(approval)


INPUT_HANDLERS: dict[type, Callable[[Context, Any], ops.Operation]] = {
    ops.ApproveRuleInputs: _approve_rule_inputs,
    ops.RevokeRuleInputs: _revoke_rule_inputs,
}
