"""Protect one property of a record the way a property classification rule does.

``set_rule_properties`` records the rule's property requirement and moves the
current value into ``entity_restricted_properties``; the governance worker then
applies the record hold that move creates. Both run as the schema owner on the
test's own connection, exactly as the system role does in production, so the
runtime-role reader under test sees the result in its own transaction.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.guest_access import AthleteKeys, owner_role


def protect_property(
    session: Session,
    defined: AthleteKeys,
    target_id: uuid.UUID,
    name: str,
    *values: str,
    kind: AssetKind = AssetKind.ENTITY,
) -> uuid.UUID:
    """Require ``values`` (keys of ``defined``) to read ``name``; returns the rule id."""

    rule_id = uuid.uuid4()
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset(defined.keys[v] for v in values))})
    )
    with owner_role(session):
        set_rule_properties(
            session, defined.project_id, kind, target_id, rule_id, {name: requirement}
        )

    @contextmanager
    def system_session() -> Iterator[Session]:
        with owner_role(session):
            yield session

    drain(system_session)  # type: ignore[arg-type]
    return rule_id


__all__ = ["protect_property"]
