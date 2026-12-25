"""Apply one recipient decision with bounded progress and publication fences."""

import uuid
from collections.abc import Callable
from typing import Any, cast

from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.principal_context import AccessPrincipal, PrincipalKind
from backend.models.access.users import User, belongs_to
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.evaluation import PrincipalFacts
from backend.modules.permissions.data_access.governance_records import principals_for
from backend.modules.permissions.data_access.grants import desired_grants, existing_grants
from backend.modules.permissions.data_access.key_resolver import KeyResolver
from backend.modules.permissions.data_access.principal_facts import (
    authority_facts,
    principal_is_active,
    project_authority,
    user_groups,
    user_roles,
)
from backend.modules.permissions.data_access.rule_store import RuleConflict, list_rules
from backend.modules.permissions.data_access.rules import GrantRule
from backend.modules.permissions.data_access.store import replace_principal_grant_sources
from backend.workers.access_context import require_system_access

PAGE = 25


def _current(session: Session, item: work.WorkItem) -> None:
    assert item.project_id is not None
    # A worker reuses its session across a batch. Authority must come from the
    # current database rows, including any project row pinned by the resolver.
    session.expire_all()
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:p AS text),1963))"),
        {"p": item.project_id},
    )
    revision = session.scalar(
        text("SELECT lodge_private.sharing_revision(:p,:kind,:asset)"),
        {
            "p": item.project_id,
            "kind": item.payload["asset_kind"],
            "asset": uuid.UUID(item.payload["asset_id"]),
        },
    )
    source = session.scalar(
        text("SELECT source_id FROM lodge_private.sharing_source(:p,:kind,:asset)"),
        {
            "p": item.project_id,
            "kind": item.payload["asset_kind"],
            "asset": uuid.UUID(item.payload["asset_id"]),
        },
    )
    present = session.scalar(
        text("SELECT project_id=:p FROM lodge_private.history_source_state(:kind,:asset)"),
        {
            "p": item.project_id,
            "kind": item.payload["asset_kind"],
            "asset": uuid.UUID(item.payload["asset_id"]),
        },
    )
    user = session.get(User, item.requested_by)
    if (
        user is None
        or not user.is_active
        or (
            not (user.is_admin and user.tenant_id is None)
            and not belongs_to(session, user, item.tenant_id)
        )
        or not present
        or str(source) != item.payload["sharing_source"]
        or revision != item.payload["sharing_revision"]
    ):
        raise RuleConflict("Sharing or its initiating person changed; save a current decision")
    actor = AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        tenant_id=item.tenant_id,
        is_admin=user.is_admin and user.tenant_id in (None, item.tenant_id),
    )
    authorization = resolve_project_authz(session, item.project_id, actor)
    owner = session.scalar(
        text("SELECT lodge_library_item_owner(:p,:kind,:asset)"),
        {
            "p": item.project_id,
            "kind": item.payload["asset_kind"],
            "asset": uuid.UUID(item.payload["asset_id"]),
        },
    )
    if authorization is None or not (authorization.can("asset.share.override") or owner == user.id):
        raise PermissionError("The sharing initiator no longer manages this project")


def apply_sharing(
    session: Session, item: work.WorkItem, open_session: Callable[[], Session]
) -> dict[str, Any]:
    require_system_access()
    assert item.project_id is not None and item.requested_by is not None
    _current(session, item)
    source = item.payload["sharing_source"]
    rules = [
        stored
        for stored in list_rules(session, item.project_id)
        if stored.enabled
        and isinstance(stored.rule, GrantRule)
        and stored.managed_for
        and stored.managed_for.startswith(f"sharing:{source}:")
    ]
    managed = {stored.id for stored in rules}
    definitions = [cast(GrantRule, stored.rule) for stored in rules]
    targets: list[tuple[str, str]] = []
    if all(rule.selector.source == "direct" for rule in definitions):
        for rule in definitions:
            selector = rule.selector
            assert selector.principal_kind is not None and selector.principal_id is not None
            targets.append((selector.principal_kind, selector.principal_id))
        targets = sorted(set(targets))
    else:
        targets = principals_for(session, item.project_id, rules)
    needs_roles = any(rule.selector.source == "role" for rule in definitions)
    needs_groups = any(rule.selector.source == "group" for rule in definitions)
    # An opened item's rule reaches everyone holding a project capability.
    needs_authority = any(rule.selector.required_capability is not None for rule in definitions)
    resolver = KeyResolver(session, item.project_id)
    processed = 0
    for kind, identifier in targets:
        if processed % PAGE == 0:
            _current(session, item)
        with open_session() as control:
            active = control.scalar(
                text(
                    "SELECT status='running' AND attempts=:attempt "
                    "AND lease_until>statement_timestamp() FROM access_work WHERE id=:id"
                ),
                {"id": item.id, "attempt": item.attempts},
            )
        if not active:
            session.rollback()
            return {"cancelled": True, "people": processed}
        project_roles, capabilities = authority_facts(
            project_authority(session, item.project_id, uuid.UUID(identifier))
            if kind == "user" and needs_authority
            else None
        )
        wanted = (
            desired_grants(
                session,
                item.project_id,
                PrincipalFacts(
                    kind,
                    identifier,
                    roles=user_roles(session, item.project_id, uuid.UUID(identifier))
                    if kind == "user" and needs_roles
                    else frozenset(),
                    groups=user_groups(session, item.project_id, uuid.UUID(identifier))
                    if kind == "user" and needs_groups
                    else frozenset(),
                    project_roles=project_roles,
                    capabilities=capabilities,
                ),
                rules,
                resolver,
            )
            if principal_is_active(session, item.project_id, kind, identifier)
            else {}
        )
        previous = {
            key: value
            for key, value in existing_grants(session, item.project_id, kind, identifier).items()
            if key[1] in managed
        }
        replace_principal_grant_sources(
            session,
            item.project_id,
            AccessPrincipal(cast(PrincipalKind, kind), identifier),
            {
                grant_source: wanted.get(grant_source, (frozenset(), frozenset()))
                for grant_source in set(previous) | set(wanted)
                if previous.get(grant_source) != wanted.get(grant_source)
            },
        )
        processed += 1
        if processed % PAGE == 0:
            if not work.publication_fence(session, item):
                session.rollback()
                return {"cancelled": True, "people": processed - PAGE}
            session.commit()
            with open_session() as control:
                accepted = work.heartbeat(
                    control, item, processed=processed, cursor="Updating recipients"
                )
                control.commit()
            if not accepted:
                return {"cancelled": True, "people": processed}
    _current(session, item)
    if not work.publication_fence(session, item):
        session.rollback()
        return {"cancelled": True, "people": processed - processed % PAGE}
    session.execute(
        text(
            "UPDATE access_rules SET applied_version=version WHERE project_id=:p AND id=ANY(:ids)"
        ),
        {"p": item.project_id, "ids": list(managed)},
    )
    session.execute(
        text("UPDATE access_work SET processed=:n,total=:n WHERE id=:id"),
        {"n": processed, "id": item.id},
    )
    return {"people": processed, "recipients": len(rules)}
