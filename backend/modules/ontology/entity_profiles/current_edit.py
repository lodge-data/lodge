"""Same-transaction authority and selected-field persistence for current edits."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.asset_capability import verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.authz.memo import authz_memo_scope
from backend.core.middleware.principal_context import get_access_principal
from backend.models.access.service_accounts import ServiceAccount
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_profiles.hand_edits import PersonDecision
from backend.modules.ontology.entity_profiles.override_patch import apply_entity_patch
from backend.modules.ontology.entity_profiles.service import (
    get_entity_profile,
    materialize_entity_profile,
)
from backend.modules.ontology.property_values.service import sync_entity_property_values
from backend.modules.permissions.data_access.operation_requirements import admitted_tuple_evidence


def _utc_naive(value: str | None) -> datetime | None:
    if value is None:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _live_principal(
    session: Session, original: AuthUser, key_facts: dict[str, Any] | None = None
) -> AuthUser:
    """The caller's principal as it stands now, from rows read in this transaction.

    ``key_facts`` is the credential row as the database receiver read it: the
    key table is tenant-policed, so this session cannot always see it.
    """
    identifier = uuid.UUID(original.user_id)
    actor = session.get(User, identifier) if original.principal_kind == "user" else None
    account = (
        session.get(ServiceAccount, identifier)
        if original.principal_kind == "service_account"
        else None
    )
    if actor is not None:
        if not actor.is_active or actor.tenant_id != original.tenant_id:
            raise HTTPException(404, "Entity not found")
    elif (
        account is None
        or account.deactivated_at is not None
        or account.tenant_id != original.tenant_id
    ):
        raise HTTPException(404, "Entity not found")
    scopes, projects = original.granted_scopes, original.granted_project_ids
    if original.api_key_id is not None:
        if key_facts is None:
            raise HTTPException(404, "Entity not found")
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        owner = key_facts["user_id"] if actor is not None else key_facts["service_account_id"]
        key_tenant = key_facts["tenant_id"]
        limit = key_facts["rate_limit_per_minute"]
        if (
            key_facts["revoked_at"] is not None
            or any(
                value is not None and value <= now
                for value in (
                    _utc_naive(key_facts["expires_at"]),
                    _utc_naive(key_facts["rotation_grace_until"]),
                )
            )
            or (limit is not None and limit <= 0)
            or (key_tenant is not None and uuid.UUID(key_tenant) != original.tenant_id)
            or owner is None
            or uuid.UUID(owner) != identifier
        ):
            raise HTTPException(404, "Entity not found")
        scopes = sorted(set(scopes or []) & set(key_facts["scopes"]))
        if account is not None:
            scopes = sorted(set(scopes) & set(account.scopes))
        if key_facts["project_ids"] is not None:
            granted = {uuid.UUID(str(value)) for value in key_facts["project_ids"]}
            projects = list(granted if projects is None else set(projects) & granted)
    elif account is not None:
        raise HTTPException(404, "Entity not found")
    live = original.model_copy(
        update={
            "is_admin": bool(actor and actor.is_admin and original.is_admin and projects is None),
            "key_owner_is_admin": bool(actor and actor.is_admin and original.key_owner_is_admin),
            "granted_scopes": scopes,
            "granted_project_ids": projects,
        }
    )
    if live.granted_scopes is not None and "write:entities" not in live.granted_scopes:
        raise HTTPException(404, "Entity not found")
    return live


def write_current_profile_patch(
    session: Session,
    entity: Entity,
    user: AuthUser,
    patch: dict[str, Any],
    *,
    actor_id: uuid.UUID | None,
    action: bool = False,
    operation_run_id: uuid.UUID | None = None,
    person_decisions: Mapping[str, PersonDecision] | None = None,
):
    """Patch hidden cache overrides without reading or replacing their siblings.

    A separate identity map and authorization memo use this exact connection;
    closing it cannot commit or roll back the caller's transaction. The signed
    command fences those fresh authority facts against changes before its use.
    ``person_decisions`` travel in it too: an action's value replaces a hand
    edit made no later than the person's decision behind it.
    An empty patch (a request of dated values only, say) has nothing to write
    and returns None: the profile store refuses a patch with no editor stamp.
    """
    if not patch:
        return None
    names = list(patch.get("properties", {})) + [
        name for name in ("display_name", "summary", "aliases") if name in patch
    ]
    from backend.modules.permissions.data_access.operation_gate import require_operation

    require_operation(
        session,
        entity.project_id,
        AssetKind.ENTITY,
        entity.id,
        "write",
        properties=None if "summary" in patch else names,
    )
    session.flush()
    claim = dict(
        session.scalar(
            text("SELECT lodge_current_profile_edit_context(:p,:e,:k)"),
            {"p": entity.project_id, "e": entity.id, "k": user.api_key_id},
        )
    )
    with (
        Session(session.connection(), join_transaction_mode="rollback_only") as current,
        authz_memo_scope(),
    ):
        live = _live_principal(current, user, claim.get("key_facts"))
        verify_project_capability(
            current,
            entity.project_id,
            live,
            "operation.run.execute" if action and operation_run_id else "ontology.data.write",
        )
    encoded = json.dumps(patch, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    payload, signature = sign_auth_assertion(
        "lodge-db:current-profile-edit",
        {
            **claim,
            "edit_actor": str(actor_id) if actor_id else None,
            "profile_layer": "action" if action else "overrides",
            "operation_run": str(operation_run_id) if operation_run_id else None,
            "person_decisions": {
                name: {"person_id": str(decision.person_id), "at": decision.at.isoformat()}
                for name, decision in (person_decisions or {}).items()
            },
            "patch_sha256": hashlib.sha256(encoded.encode()).hexdigest(),
        },
    )
    try:
        result = session.scalar(
            text("SELECT lodge_patch_current_profile(:payload,:signature,:patch)"),
            {"payload": payload, "signature": signature, "patch": encoded},
        )
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) != "42501":
            raise
        raise HTTPException(404, "Entity not found") from exc
    if action:
        session.refresh(entity)
        return result
    apply_entity_patch(entity, patch)
    session.add(entity)
    session.flush()
    sync_entity_property_values(session, entity)
    # Full-cache materialization remains a full-content read. A current edit
    # whose sibling fields are hidden returns only governed current values.
    try:
        with session.begin_nested():
            admitted_tuple_evidence(session, entity.project_id, AssetKind.ENTITY, entity.id, "read")
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) != "42501":
            raise
        return None
    profile = get_entity_profile(session, entity.id)
    if profile is None:
        return None
    session.expire(profile)
    return materialize_entity_profile(session, entity, actor_id=actor_id)


def current_principal_user(session: Session) -> AuthUser:
    """Build the current human authorizer for an internal operation write."""
    principal = get_access_principal()
    actor = (
        session.get(User, uuid.UUID(principal.principal_id))
        if principal and principal.kind == "user"
        else None
    )
    if actor is None or not actor.is_active:
        raise HTTPException(404, "Entity not found")
    return AuthUser(
        user_id=str(actor.id),
        email=actor.email,
        display_name=actor.display_name,
        tenant_id=actor.tenant_id,
        is_admin=bool(actor.is_admin),
    )
