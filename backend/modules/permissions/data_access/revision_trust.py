"""Keep a sheet confirmed when someone who could confirm it replaces its mapping.

A confirmation (a mapping approval) admits every later sync of the mapping
while what the mapping writes is as confirmed (``lodge_mapping_input``). A new
version of the mapping is a new row, so its confirmations carry forward only
through the person making the change, as that person's own approval, when they
hold the authority to confirm the rule. Otherwise the sheet is listed as
waiting for someone who does.
"""

from __future__ import annotations

import uuid
from functools import partial

from sqlmodel import Session

from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.grant_inputs import may_change_access
from backend.modules.permissions.data_access.input_approvals import (
    approve_mapping_inputs,
    confirmed_mapping_rules,
)
from backend.modules.permissions.data_access.rule_store import RuleError, get_rule
from backend.modules.permissions.data_access.source_trust import (
    latest_revision,
    may_confirm,
    request_in_savepoint,
)

_NOTHING = {"carried": 0, "waiting": 0}


def carry_trust_forward(
    session: Session,
    project_id: uuid.UUID,
    actor: Actor,
    mapping_id: uuid.UUID,
    replaced: list[uuid.UUID],
) -> dict[str, int]:
    """Keep a changed sheet confirmed when the person changing it could confirm it.

    Every enabled rule whose current version was confirmed for a mapping this
    one replaces is confirmed again for this one, as ``actor``, when ``actor``
    holds the authority to confirm it. The rest wait for someone who does,
    and the sheet shows as waiting until then. Returns the counts of each.
    """
    if not replaced or not may_change_access(session, project_id, actor):
        return dict(_NOTHING)
    from backend.modules.permissions.data_access.admin_writes import authorize_admin_read

    authorize_admin_read(session, project_id, actor.user_id)
    rules = sorted(
        {rule for _, rule in confirmed_mapping_rules(session, project_id, replaced)}, key=str
    )
    if not rules:
        return dict(_NOTHING)
    revision = latest_revision(session, project_id, mapping_id)
    carried = waiting = 0
    for rule_id in rules:
        try:
            stored = get_rule(session, project_id, rule_id)
        except RuleError:
            continue
        requested = (
            revision is not None
            and may_confirm(session, actor, stored)
            and request_in_savepoint(
                session,
                partial(
                    approve_mapping_inputs, session, project_id, actor, stored, mapping_id, revision
                ),
            )
            is None
        )
        carried += requested
        waiting += not requested
    return {"carried": carried, "waiting": waiting}


__all__ = ["carry_trust_forward"]
