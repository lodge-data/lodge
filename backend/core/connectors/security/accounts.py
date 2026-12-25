"""Account ownership and grants enforced before credentials leave storage."""

from __future__ import annotations

import uuid
from typing import Any

from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from sqlmodel import Session

from backend.core.connectors.security.crypto import decrypt_credentials, encrypt_credentials
from backend.core.connectors.service_state import connection_in_service
from backend.models.access.users import User
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig

# These settings affect execution cost/output, never the remote resource selected.
_EXECUTION_SETTINGS = frozenset(
    {
        "display_name",
        # Names shown for chosen folders, channels and projects; never an access grant.
        "resource_labels",
        "request_timeout_seconds",
        "request_retry_max_attempts",
        "request_retry_base_delay_seconds",
        "request_retry_max_delay_seconds",
        "max_concurrency",
        "max_concurrency_per_host",
        "output_table_name",
        "output_table_prefix",
        "output_prefix",
        "materialize_tables",
        "materialize_table",
        "create_tables",
        "estimated_pdf_bytes",
        "materialization_batch_rows",
    }
)


def denied(message: str = "Connection unavailable or access not granted.") -> HTTPException:
    return HTTPException(status_code=403, detail=message)


#: Per connector: the keys that limit what a login reaches, and those among
#: them a source may fill with a list when the login reaches everything.
_UNRESTRICTED_NARROWING: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "google_drive": (
        frozenset({"folder_id", "drive_id", "folder_ids", "file_ids"}),
        frozenset({"folder_ids", "file_ids"}),
    ),
    "gmail": (frozenset({"label_ids"}), frozenset({"label_ids"})),
    "google_calendar": (frozenset({"calendar_ids"}), frozenset({"calendar_ids"})),
    "airtable": (frozenset({"base_ids"}), frozenset({"base_ids"})),
}


#: Per connector: settings that only choose among the items a login reaches.
#: Drive's folder and shared-drive pick where to look, and its ingest settings
#: pick which of the files found are read and how (a per-file override names a
#: file by id). None of them reaches past a login limited to nothing: no scope
#: and no ingest choices of its own. A login whose owner turned file kinds off
#: or picked sheets keeps that as its limit, so these must then match it.
_WITHIN_UNRESTRICTED_REACH: dict[str, frozenset[str]] = {
    "google_drive": frozenset({"folder_id", "drive_id", "ingest", "ingest_overrides"}),
}


def _narrows_unrestricted(
    connector_type: str, authorized: dict[str, Any], key: str, actual: Any
) -> bool:
    """A login whose owner chose "everything" may feed a source that picks
    specific items, since any item it can see is inside that reach. Only for
    the provider's selection keys, and only while no other scope is set."""
    rule = _UNRESTRICTED_NARROWING.get(connector_type)
    if rule is None:
        return False
    scope_keys, list_keys = rule
    if any(authorized.get(scope) for scope in scope_keys):
        return False
    within_reach = _WITHIN_UNRESTRICTED_REACH.get(connector_type, frozenset())
    if key in within_reach:
        return not any(authorized.get(limit) for limit in within_reach)
    return (
        key in list_keys
        and isinstance(actual, list)
        and bool(actual)
        and all(isinstance(item, str) and item for item in actual)
    )


def enforce_resource_config(account: ConnectorAccount, config: dict[str, Any]) -> None:
    """No configuration path may broaden the account owner's selected resources."""
    require_within_selection(account.connector_type, account.resource_config, config)


def require_within_selection(
    connector_type: str, authorized: dict[str, Any], config: dict[str, Any]
) -> None:
    """Refuse `config` if it reaches past what `authorized` selected.

    Arrays may be narrowed to a nonempty subset. Other resource selectors must
    match exactly: arbitrary search expressions cannot safely be compared for
    containment. Empty arrays frequently mean 'all' to providers.

    The address of a key-only connector (HTTP Dataset's dataset URL, an API
    base URL) is scoped by host instead: the key may serve any path on the
    host it was saved for, and no other host. Every other setting, including
    how the key is attached to the request, still has to match.
    """
    from backend.core.connectors.security.key_reuse import host_scoped_fields, require_same_hosts

    host_scoped = host_scoped_fields(connector_type)
    require_same_hosts(connector_type, authorized, config)
    for key in (set(authorized) | set(config)) - _EXECUTION_SETTINGS - set(host_scoped):
        expected, actual = authorized.get(key), config.get(key)
        if actual == expected:
            continue
        if _narrows_unrestricted(connector_type, authorized, key, actual):
            continue
        if expected in (None, "", []) and actual in (None, "", []):
            # Unset and empty both mean "no limit here". False and 0 are real
            # limits and are never treated as absent.
            continue
        if (
            connector_type == "gmail"
            and key == "sync_scope"
            and expected in (None, "", "mailbox")
            and actual in (None, "", "mailbox", "outbox_threads")
        ):
            # A mailbox-scoped Gmail connection may narrow to project outbox
            # replies; an outbox_threads connection may never widen to mailbox.
            continue
        if (
            isinstance(expected, list)
            and isinstance(actual, list)
            and expected
            and actual
            and all(item in expected for item in actual)
        ):
            continue
        raise denied(
            "Resource selection exceeds this connection's access. Ask its owner to update access."
        )


def require_account_access(
    session: Session,
    account: ConnectorAccount,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    actor_id: uuid.UUID | str | None,
    action: str = "read",
    background: bool = False,
) -> None:
    """Raise unless policy and the account's grant let ``actor_id`` use it.

    ``project_id=None`` is an owner's own use outside any project (a personal
    email account sending through the login): only the owner is admitted and
    no project access is checked.
    """
    from backend.core.connectors.security.policy import enforce_tenant_connector_policy

    background = background or actor_id is None
    enforce_tenant_connector_policy(
        session, tenant_id, audience=account.audience, actions=[action], background=background
    )
    if account.tenant_id != tenant_id or account.status != "active":
        raise denied()
    owner = session.get(User, account.owner_user_id) if account.owner_user_id else None
    if owner is None or not owner.is_active:
        raise denied("The connection owner is unavailable. Reconnect with an active account.")
    require_account_scope(
        account,
        tenant_id=tenant_id,
        project_id=project_id,
        actor_id=actor_id,
        action=action,
        background=background,
    )
    if project_id is None:
        return
    from backend.core.auth.project_access import stored_user_principal, verify_project_access

    # Neither the owner nor the actor is the request principal, so each resolves
    # from their user row: real admin flag, home tenant and active state. The
    # owner row is already loaded and checked active above.
    verify_project_access(session, project_id, owner, capability="connector.read")
    if actor_id is not None and str(actor_id) != str(owner.id):
        actor_principal = stored_user_principal(session, actor_id)
        verify_project_access(session, project_id, actor_principal, capability="connector.read")


def _audience_admits(
    account: ConnectorAccount,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    actor_id: uuid.UUID | str | None,
) -> bool:
    """Whether the login is shared with this actor in this project, whatever its
    state. Without a project only the owner is admitted, whatever the audience."""
    if account.tenant_id != tenant_id:
        return False
    if account.audience == "personal" or project_id is None:
        return actor_id is not None and str(actor_id) == str(account.owner_user_id)
    if account.audience == "projects":
        return str(project_id) in account.project_ids
    return account.audience == "tenant" and tenant_id is not None


def require_account_scope(
    account: ConnectorAccount,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    actor_id: uuid.UUID | str | None,
    action: str = "read",
    background: bool = False,
) -> None:
    """Pure grant check. Credential release additionally requires live user/project policy."""
    if account.status != "active" or not _audience_admits(
        account, tenant_id=tenant_id, project_id=project_id, actor_id=actor_id
    ):
        raise denied()
    if action not in account.allowed_actions:
        raise denied("This connection does not allow that action. Ask its owner to update access.")
    if (background or actor_id is None) and not runs_unattended_for(account, actor_id):
        raise denied("Background use is disabled for this connection.")


def runs_unattended_for(account: ConnectorAccount, actor_id: uuid.UUID | str | None) -> bool:
    """Whether work acting as ``actor_id`` may use the login with nobody watching.

    A shared login needs its owner's switch for that. A personal login is its
    owner's own: work acting as them, such as a pipeline they own running on a
    schedule, uses it like they would. Nobody else ever reaches it, unattended
    or not (``_audience_admits``).
    """
    if account.background_enabled:
        return True
    return (
        account.audience == "personal"
        and actor_id is not None
        and str(actor_id) == str(account.owner_user_id)
    )


def _require_account_grant(
    session: Session,
    connector: ConnectorConfig,
    *,
    actor_id: uuid.UUID | str | None,
    action: str = "read",
    background: bool = False,
    config: dict[str, Any] | None = None,
) -> ConnectorAccount:
    """The account an account-bound connection uses, once its grant admits the actor."""
    account = session.get(ConnectorAccount, connector.account_id)
    if account is None or account.connector_type != connector.connector_type:
        raise denied()
    require_account_access(
        session,
        account,
        tenant_id=connector.tenant_id,
        project_id=connector.project_id,
        actor_id=actor_id,
        action=action,
        background=background,
    )
    enforce_resource_config(
        account, config if config is not None else (connector.config_json or {})
    )
    return account


def require_connection_visible(
    session: Session, connector: ConnectorConfig, *, actor_id: uuid.UUID | str
) -> None:
    """Raise unless `actor_id` may see this connection: the login is shared with
    them in the connection's project. Nothing is decrypted and the connection
    need not be usable. A connection that failed must stay listed, since that is
    when someone has to open it and fix it."""
    if connector.account_id is None:
        return
    # Who may see it, never whether the login still works: a revoked or expired
    # login, or one whose owner left, must not hide the connections that need fixing.
    account = session.get(ConnectorAccount, connector.account_id)
    if (
        account is None
        or account.connector_type != connector.connector_type
        or not _audience_admits(
            account,
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            actor_id=actor_id,
        )
    ):
        raise denied()


def require_credential_release(
    session: Session,
    connector: ConnectorConfig,
    *,
    actor_id: uuid.UUID | str | None,
    action: str = "read",
    background: bool = False,
    config: dict[str, Any] | None = None,
) -> ConnectorAccount | None:
    """Raise unless policy lets this connection's credentials be sent to its
    provider for `actor_id`: the tenant's connector policy for a connection
    that holds its own secret, the live account grant for an account-bound
    one. Returns the account, if any. Does not check the connection status."""
    if connector.account_id is None:
        from backend.core.connectors.security.policy import enforce_tenant_connector_policy

        enforce_tenant_connector_policy(
            session,
            connector.tenant_id,
            audience="projects",
            actions=[action],
            background=background or actor_id is None,
        )
        return None
    return _require_account_grant(
        session,
        connector,
        actor_id=actor_id,
        action=action,
        background=background or actor_id is None,
        config=config,
    )


def with_runtime_identity(
    credentials: dict[str, Any], *, actor_id: uuid.UUID | str | None, background: bool
) -> dict[str, Any]:
    """Account-bound credentials as a source receives them: tagged with who is
    acting and whether it runs in the background."""
    return {
        **credentials,
        "__lodge_actor_id": str(actor_id) if actor_id else None,
        "__lodge_background": background,
    }


def load_connector_credentials(
    session: Session,
    connector: ConnectorConfig,
    *,
    actor_id: uuid.UUID | str | None = None,
    action: str = "read",
    background: bool = False,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    background = background or actor_id is None
    if not connection_in_service(connector.status, connector.last_error_kind):
        raise denied("Connection is not active. Reconnect before using it.")
    account = require_credential_release(
        session,
        connector,
        actor_id=actor_id,
        action=action,
        background=background,
        config=config,
    )
    if account is None:
        return decrypt_credentials(connector.credentials_encrypted)
    return with_runtime_identity(
        decrypt_credentials(account.credentials_encrypted),
        actor_id=actor_id,
        background=background,
    )


def save_connector_credentials(
    session: Session,
    connector: ConnectorConfig,
    credentials: dict[str, Any],
    *,
    allow_identity_change: bool = False,
) -> None:
    """Persist credentials on their one canonical account, never a copied token.

    Credentials that belong to a different account than the ones they replace
    are refused with a 409 unless ``allow_identity_change`` (see
    ``login_identity``); the refusal holds them for their author to confirm.
    """
    target = (
        session.get(ConnectorAccount, connector.account_id) if connector.account_id else connector
    )
    if target is None:
        raise denied()
    config = {
        **(getattr(target, "resource_config", None) or {}),
        **(connector.config_json or {}),
    }
    store_credentials(
        session,
        target,
        connector.connector_type,
        config,
        credentials,
        allow_identity_change=allow_identity_change,
    )


def store_credentials(
    session: Session,
    target: ConnectorAccount | ConnectorConfig,
    connector_type: str,
    config: dict[str, Any],
    credentials: dict[str, Any],
    *,
    allow_identity_change: bool = False,
) -> None:
    """Encrypt ``credentials`` onto a login or a connection that holds its own key.

    Refuses (409) credentials that belong to a different account than the
    ones they replace unless ``allow_identity_change``, and records the
    account they belong to.
    """
    replacement = {
        key: value for key, value in credentials.items() if not key.startswith("__lodge_")
    }
    _guard_identity_change(
        session, target, connector_type, config, replacement, allow=allow_identity_change
    )
    target.credentials_encrypted = encrypt_credentials(replacement)
    session.add(target)


def _guard_identity_change(
    session: Session,
    target: ConnectorAccount | ConnectorConfig,
    connector_type: str,
    config: dict[str, Any],
    replacement: dict[str, Any],
    *,
    allow: bool,
) -> None:
    from backend.core.connectors.login_identity import guard_identity_change

    current: dict[str, Any] = {}
    if target.credentials_encrypted:
        try:
            current = decrypt_credentials(target.credentials_encrypted)
        except (InvalidToken, ValueError):
            # Unreadable credentials name no account; replacing them is the fix.
            current = {}
    guard_identity_change(
        session,
        target,
        connector_type,
        config,
        current,
        replacement,
        target_kind="account" if isinstance(target, ConnectorAccount) else "connector",
        allow=allow,
    )


class StoredCredentialsUnreadable(Exception):
    """The stored blob exists but cannot be decrypted (the server key changed)."""


def stored_connector_credentials(session: Session, connector: ConnectorConfig) -> dict[str, Any]:
    """The values `save_connector_credentials` last wrote, for merging a partial
    replacement on the server. Callers must have passed `require_connection_owner`;
    the values never leave the server."""
    source = (
        session.get(ConnectorAccount, connector.account_id) if connector.account_id else connector
    )
    if source is None:
        raise denied()
    if not source.credentials_encrypted:
        return {}
    try:
        values = decrypt_credentials(source.credentials_encrypted)
    except (InvalidToken, ValueError) as exc:
        raise StoredCredentialsUnreadable from exc
    return {key: value for key, value in values.items() if not key.startswith("__lodge_")}


def require_connection_owner(session: Session, connector: ConnectorConfig, actor_id: str) -> None:
    if connector.account_id is None:
        return
    account = session.get(ConnectorAccount, connector.account_id)
    if account is None or str(account.owner_user_id) != str(actor_id):
        raise denied("Only the connection owner can change its credentials or access.")
