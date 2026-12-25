"""Project only canonical authority needs for narrow protected-input admission."""

from __future__ import annotations

import json
import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.modules.permissions.data_access import authority
from backend.modules.permissions.data_access.rules import ClassificationRule, GrantRule


def publish_input_policy(
    session: Session,
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    rule: ClassificationRule | GrantRule,
) -> None:
    """Persist the server-derived needs bound to the exact saved definition."""
    row = session.execute(
        text(
            "SELECT version,encode(digest(definition::text,'sha256'),'hex') AS digest "
            "FROM access_rules WHERE id=:r AND project_id=:p"
        ),
        {"p": project_id, "r": rule_id},
    ).one()
    needs = authority.needs_of(session, project_id, rule)
    if isinstance(rule, ClassificationRule):
        needs |= authority.removal_needs(session, project_id, rule, None)
    encoded = sorted(
        (
            {
                "action": need.action.value,
                "dimension": str(need.dimension_id),
                "key": str(need.key_id) if need.key_id else None,
            }
            for need in needs
        ),
        key=lambda need: json.dumps(need, sort_keys=True),
    )
    payload, signature = sign_auth_assertion(
        "lodge-db:access-input-policy",
        {
            "project": str(project_id),
            "rule": str(rule_id),
            "version": row.version,
            "definition_digest": row.digest,
            "needs": encoded,
        },
    )
    session.execute(
        text("SELECT lodge_publish_access_input_policy(:payload,:signature)"),
        {"payload": payload, "signature": signature},
    )


def allowed_input_purposes(session: Session, project_id: uuid.UUID, kind: str) -> list[str]:
    """Return only the authenticated person's current permitted input purposes."""
    return list(
        session.execute(
            text("SELECT operation FROM lodge_access_input_purposes(:p,:kind)"),
            {"p": project_id, "kind": kind},
        ).scalars()
    )
