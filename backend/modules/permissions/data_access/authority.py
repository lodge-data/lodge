"""Who may classify, declassify and clear people for a dimension or key.

Authority is held per dimension, or narrowed to one key, by a user, a group or
a role, and is separate from every tenant capability: holding the capability to
edit rules does not let anyone grant a key. An administrator is exempt for scope
dimensions. Markings have no exemption, so a sealed marking stays under the
people appointed to it, and nobody can give a clearance they do not hold
authority to give.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.dimension_names import (
    dimension_in_project,
    key_in_project,
)
from backend.modules.permissions.data_access.principal_facts import user_groups, user_roles
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    ConstantValues,
    GrantRule,
)
from backend.modules.permissions.data_access.vocabulary import ValueNormalizer


class Action(StrEnum):
    GRANT = "grant"
    ASSIGN = "assign"
    REMOVE = "remove"


@dataclass(frozen=True)
class Need:
    action: Action
    dimension_id: uuid.UUID
    key_id: uuid.UUID | None = None


@dataclass(frozen=True)
class Actor:
    user_id: uuid.UUID
    administrator: bool = False


class AuthorityRequired(PermissionError):
    """The caller lacks authority over a dimension or key a rule touches."""

    def __init__(self, needs: Iterable[tuple[Need, str]]) -> None:
        self.missing = tuple(needs)
        names = ", ".join(
            sorted({f"{need.action.value} on {label}" for need, label in self.missing})
        )
        super().__init__(f"You do not have the authority to {names}.")


def require(session: Session, project_id: uuid.UUID, actor: Actor, needs: Iterable[Need]) -> None:
    """Check all requested actions with one vocabulary and one authority query."""
    wanted = set(needs)
    if not wanted:
        return
    kinds = {
        identifier: (kind, name)
        for identifier, kind, name in session.execute(
            text(
                "SELECT id,kind,name FROM access_dimensions WHERE "
                f"{dimension_in_project('id', ':p')} AND id=ANY(:ids)"
            ),
            {"p": project_id, "ids": list({need.dimension_id for need in wanted})},
        )
    }
    checks = {
        need
        for need in wanted
        if not (actor.administrator and kinds.get(need.dimension_id, (None,))[0] == "scope")
    }
    allowed = set()
    if checks:
        rows = session.execute(
            text(
                "SELECT dimension_id,key_id,may_grant,may_assign,may_remove FROM "
                "access_key_authorities "
                "WHERE project_id=:p AND dimension_id=ANY(:dims) AND ("
                "(holder_kind='user' AND holder_id=:u) OR (holder_kind='group' AND "
                "holder_id=ANY(:groups)) "
                "OR (holder_kind='role' AND holder_id=ANY(:roles)))"
            ),
            {
                "p": project_id,
                "u": actor.user_id,
                "dims": list({need.dimension_id for need in checks}),
                "groups": list(user_groups(session, project_id, actor.user_id)),
                "roles": list(user_roles(session, project_id, actor.user_id)),
            },
        )
        for dimension, key, grant, assign, remove in rows:
            for action, enabled in (
                (Action.GRANT, grant),
                (Action.ASSIGN, assign),
                (Action.REMOVE, remove),
            ):
                if enabled:
                    allowed.add((action, dimension, key))
    missing = [
        (need, kinds.get(need.dimension_id, (None, "unknown dimension"))[1])
        for need in checks
        if need.dimension_id not in kinds
        or (
            (need.action, need.dimension_id, None) not in allowed
            and (need.action, need.dimension_id, need.key_id) not in allowed
        )
    ]
    if missing:
        raise AuthorityRequired(missing)


def _key_for_value(
    session: Session,
    project_id: uuid.UUID,
    dimension_id: uuid.UUID,
    value: object,
    normalize: ValueNormalizer,
) -> uuid.UUID | None:
    return session.execute(
        text("SELECT id FROM access_keys WHERE dimension_id = :dimension AND value = :value"),
        {"dimension": dimension_id, "value": normalize(dimension_id, value)},
    ).scalar()


def _marking_dimensions(
    session: Session, project_id: uuid.UUID, key_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    rows = session.execute(
        text(
            "SELECT id, dimension_id FROM access_keys WHERE "
            f"{key_in_project('id', ':project')} AND id = ANY(:ids)"
        ),
        {"project": project_id, "ids": list(key_ids)},
    )
    return {key: dimension for key, dimension in rows}


def needs_of(
    session: Session, project_id: uuid.UUID, rule: ClassificationRule | GrantRule
) -> set[Need]:
    """What making this rule take effect requires authority over."""
    action = Action.ASSIGN if isinstance(rule, ClassificationRule) else Action.GRANT
    needs: set[Need] = set()
    normalize = ValueNormalizer(session, project_id)
    for scope in rule.scopes:
        values = getattr(scope, "values", None)
        if isinstance(values, ConstantValues):
            for value in values.values:
                key = _key_for_value(session, project_id, scope.dimension_id, value, normalize)
                needs.add(Need(action, scope.dimension_id, key))
        else:
            needs.add(Need(action, scope.dimension_id))
    markings = rule.markings if isinstance(rule, ClassificationRule) else rule.clearances
    dimensions = _marking_dimensions(session, project_id, markings)
    for key in markings:
        if key in dimensions:
            needs.add(Need(action, dimensions[key], key))
    return needs


def removal_needs(
    session: Session,
    project_id: uuid.UUID,
    old: ClassificationRule | None,
    new: ClassificationRule | None,
) -> set[Need]:
    """Changing a rule must authorize withdrawal of every old requirement."""
    if old is None or new == old:
        return set()
    return {
        Need(Action.REMOVE, need.dimension_id, need.key_id)
        for need in needs_of(session, project_id, old)
    }


def require_holder_authority(
    session: Session,
    *,
    holder_kind: str,
    holder_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    actor_is_admin: bool = False,
) -> None:
    """Enforce sealed-marking authority before seating a member in a group or granting a role.

    Administrators have no exemption for sealed markings: if the target group or
    role holds ``access_key_authorities`` on any marking dimension, or is targeted
    by an enabled ``grant`` rule that bestows marking clearances, the actor must
    hold authority over those markings before conferring that group/role.
    """
    needs_by_project: dict[uuid.UUID, set[Need]] = {}

    authority_rows = session.execute(
        text(
            "SELECT a.project_id, a.dimension_id, a.key_id, "
            "a.may_grant, a.may_assign, a.may_remove "
            "FROM access_key_authorities a "
            "JOIN access_dimensions d ON d.id = a.dimension_id "
            "WHERE a.holder_kind = :hk AND a.holder_id = :hid AND d.kind = 'marking'"
        ),
        {"hk": holder_kind, "hid": holder_id},
    ).all()
    for project_id, dimension_id, key_id, may_grant, may_assign, may_remove in authority_rows:
        bucket = needs_by_project.setdefault(project_id, set())
        for action, enabled in (
            (Action.GRANT, may_grant),
            (Action.ASSIGN, may_assign),
            (Action.REMOVE, may_remove),
        ):
            if enabled:
                bucket.add(Need(action, dimension_id, key_id))

    rule_rows = session.execute(
        text(
            "SELECT project_id, definition->'clearances' "
            "FROM access_rules "
            "WHERE kind = 'grant' AND enabled = TRUE "
            "AND definition->'selector'->>'source' = :hk "
            "AND definition->'selector'->>'selector_id' = :hid"
        ),
        {"hk": holder_kind, "hid": str(holder_id)},
    ).all()
    for project_id, raw_clearances in rule_rows:
        if not raw_clearances:
            continue
        key_ids: list[uuid.UUID] = []
        for raw_id in raw_clearances:
            try:
                key_ids.append(uuid.UUID(str(raw_id)))
            except (ValueError, TypeError):
                continue
        if not key_ids:
            continue
        dimensions = _marking_dimensions(session, project_id, key_ids)
        bucket = needs_by_project.setdefault(project_id, set())
        for key_id in key_ids:
            if key_id in dimensions:
                bucket.add(Need(Action.GRANT, dimensions[key_id], key_id))

    if not needs_by_project:
        return
    if actor_user_id is None:
        all_needs = [
            (need, "sealed marking") for needs in needs_by_project.values() for need in needs
        ]
        raise AuthorityRequired(all_needs)
    actor = Actor(user_id=actor_user_id, administrator=actor_is_admin)
    for project_id, needs in needs_by_project.items():
        require(session, project_id, actor, needs)
