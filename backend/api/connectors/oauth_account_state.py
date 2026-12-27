"""Bind a sign-in callback to the reviewed version of its connected account."""

import hashlib
import json

from fastapi import HTTPException

from backend.api.connectors.oauth_access import signin_owner
from backend.core.connectors.oauth.google import (
    DIRECTORY_USER_SCOPE,
    GMAIL_SEND_ACTION,
)

SHEETS_UPDATE = "google_drive.Row.update"
DIRECTORY_UPDATE = "google_directory.User.update"
#: Upgrades a sign-in can decline in Google: the query flag Connections reads back.
DECLINED_FLAGS = {SHEETS_UPDATE: "sheets_consent", DIRECTORY_UPDATE: "directory_consent"}
STATE_KEY = "oauth_account_state"
GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
GMAIL_READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
#: What editing Google Sheets rows takes: reading Drive and writing Sheets.
SHEETS_UPDATE_SCOPES = frozenset(
    {
        "https://www.googleapis.com/auth/drive.readonly",
        "https://www.googleapis.com/auth/spreadsheets",
    }
)


CALENDAR_UPDATE = "google_calendar.Event.update"
CALENDAR_EVENTS_SCOPE = "https://www.googleapis.com/auth/calendar.events"
#: The Google scopes that already let a login take each write action. A login
#: whose stored grant holds them gains the action without signing in again:
#: the person consented to exactly this at Google.
ACTION_SCOPES: dict[str, frozenset[str]] = {
    SHEETS_UPDATE: SHEETS_UPDATE_SCOPES,
    DIRECTORY_UPDATE: frozenset({DIRECTORY_USER_SCOPE}),
    CALENDAR_UPDATE: frozenset({CALENDAR_EVENTS_SCOPE}),
    GMAIL_SEND_ACTION: frozenset({GMAIL_READ_SCOPE, GMAIL_SEND_SCOPE}),
}


def granted_covers(granted_scopes, actions) -> bool:
    """Whether a login's stored Google grant already permits every one of ``actions``."""
    granted = set(granted_scopes or [])
    return all(action in ACTION_SCOPES and ACTION_SCOPES[action] <= granted for action in actions)


def account_state(account):
    values = account.model_dump(exclude={"created_at", "updated_at"})
    return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()


def requested_upgrade(
    connector_type,
    account_id,
    *,
    enable_gmail_send,
    enable_sheets_update,
    enable_directory_update=False,
):
    asked = [
        (flag, kind, action, detail)
        for flag, kind, action, detail in (
            (enable_gmail_send, "gmail", GMAIL_SEND_ACTION, "Gmail connection to enable sending"),
            (
                enable_sheets_update,
                "google_drive",
                SHEETS_UPDATE,
                "Google Drive connection to edit rows",
            ),
            (
                enable_directory_update,
                "google_directory",
                DIRECTORY_UPDATE,
                "Google Workspace directory connection to edit staff",
            ),
        )
        if flag
    ]
    if len(asked) > 1:
        raise HTTPException(400, "Select one login to reconnect.")
    if not asked:
        return None
    _, kind, action, detail = asked[0]
    if connector_type != kind or not account_id:
        raise HTTPException(400, f"Choose an existing {detail}.")
    return action


def begin_account_signin(request, account, *, upgrade=None):
    if account.status not in {"pending", "active", "configuring", "revoked"}:
        raise HTTPException(404, "Connection not found")
    if upgrade and account.status == "pending":
        raise HTTPException(400, "Finish connecting this login before changing permissions.")
    request.session[STATE_KEY] = {
        "version": account_state(account),
        "reconnect": account.status != "pending",
        "status": account.status,
        "upgrade": upgrade,
    }


def signin_actions(request, account):
    actions = account.allowed_actions
    action = request.session.get(STATE_KEY, {}).get("upgrade")
    if action and action not in actions:
        return [*actions, action]
    return actions


def validate_upgrade(session, project, user, account, actions):
    from backend.core.connectors.security.grants import ConnectionAccess, validate_access

    access = ConnectionAccess.model_validate(account, from_attributes=True)
    access.allowed_actions = actions
    validate_access(session, project, user, account.connector_type, access)


def apply_google_grant(request, account, scopes, session, project):
    action = request.session.get(STATE_KEY, {}).get("upgrade")
    if not action:
        return True
    if action == SHEETS_UPDATE:
        if not SHEETS_UPDATE_SCOPES.issubset(scopes):
            return False
    elif action == DIRECTORY_UPDATE:
        if DIRECTORY_USER_SCOPE not in scopes:
            return False
    elif action == GMAIL_SEND_ACTION:
        if not {GMAIL_READ_SCOPE, GMAIL_SEND_SCOPE}.issubset(scopes):
            raise HTTPException(400, "Allow Gmail to read and send mail in Google, then try again.")
    else:
        raise HTTPException(400, "Restart provider sign-in.")
    actions = signin_actions(request, account)
    validate_upgrade(
        session, project, signin_owner(session, account.owner_user_id), account, actions
    )
    account.allowed_actions = actions
    return True


def check_account_signin(request, account, *, session=None, tenant_id=None):
    if session is not None:
        from backend.core.connectors.security.policy import enforce_tenant_connector_policy

        enforce_tenant_connector_policy(
            session,
            tenant_id,
            audience=account.audience,
            actions=signin_actions(request, account),
            background=account.background_enabled,
        )
    expected = request.session.get(STATE_KEY)
    if not expected:
        # Sessions started before this release can finish their pending setup.
        if account.status != "pending":
            raise HTTPException(400, "Connection changed. Restart provider sign-in.")
        return False
    if account_state(account) != expected["version"]:
        raise HTTPException(409, "Connection changed. Restart provider sign-in.")
    return expected["reconnect"] is True


def complete_resignin(session, account, project, actor_id, *, switched_from=None):
    """Finish signing an existing login in again: restart what the sign-in
    repairs, start the pipelines that sync its connections here, and audit it.

    Returns the started runs, each with the connections it syncs.
    """
    from backend.core.connectors.connection_test import resume_login_connections
    from backend.modules.managed_pipelines.connector_pipelines.login_resync import (
        resync_login_connections,
    )

    resumed = resume_login_connections(session, account.id)
    started = resync_login_connections(
        session, account_id=account.id, project=project, actor_id=actor_id
    )
    record_account_reconnection(
        session,
        account,
        project.id,
        actor_id,
        switched_from=switched_from,
        resumed_connections=resumed,
        started_runs=[str(run_id) for run_id in started],
    )
    return started


def record_account_reconnection(
    session,
    account,
    project_id,
    actor_id,
    *,
    switched_from=None,
    resumed_connections=(),
    started_runs=(),
):
    """Audit a reconnect, naming both accounts when its owner switched the login to another."""
    from backend.core.ops.audit_log import record_event

    details = {
        "project_id": str(project_id),
        "connector_type": account.connector_type,
        "allowed_actions": account.allowed_actions,
        "provider_login": account.provider_login,
        "resumed_connections": list(resumed_connections),
        "started_runs": list(started_runs),
    }
    if switched_from is not None:
        details["switched_from_provider_login"] = switched_from.login
    record_event(
        session=session,
        event_type=(
            "connector.account.login_switched"
            if switched_from is not None
            else "connector.account.reconnected"
        ),
        actor=signin_owner(session, actor_id),
        target_type="connector_account",
        target_id=str(account.id),
        details=details,
        required=True,
    )


def load_signin_account(session, raw_id):
    import uuid

    from sqlmodel import select

    from backend.models.connectors.accounts import ConnectorAccount

    if not raw_id:
        return None
    return session.exec(
        select(ConnectorAccount)
        .where(
            ConnectorAccount.id == uuid.UUID(raw_id),
        )
        .with_for_update()
    ).one_or_none()


def build_callback_credentials(
    *,
    source_spec,
    provider_spec,
    token_response: dict,
    tenant_id,
    tenant_client,
    quickbooks_realm: str | None,
):
    """Assemble credentials, granted scopes, and provider resources from a token response."""
    from fastapi import HTTPException, status

    from backend.core.connectors.oauth import (
        TENANT_CLIENT_CREDENTIAL_KEY,
        OAuthTokenResponseError,
        credentials_from_token_response,
    )
    from backend.core.connectors.oauth.providers import (
        GRANTED_SCOPES_CREDENTIAL_KEY,
        PROVIDER_SIGN_IN_CREDENTIAL_KEY,
        granted_scopes,
    )

    try:
        credentials_data: dict[str, object] = dict(
            credentials_from_token_response(provider_spec, token_response)
        )
    except OAuthTokenResponseError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if provider_spec.persist_rotating_tokens:
        from backend.core.connectors.oauth.account_tokens import rotating_credentials

        credentials_data = rotating_credentials(provider_spec, token_response)
    scopes = granted_scopes(token_response)
    if scopes:
        credentials_data[GRANTED_SCOPES_CREDENTIAL_KEY] = scopes
    if tenant_client is not None:
        # The token is bound to the tenant's client; every refresh must use it.
        credentials_data[TENANT_CLIENT_CREDENTIAL_KEY] = str(tenant_id)
    if quickbooks_realm is not None:
        from backend.core.connectors.oauth.quickbooks_callback import (
            callback_credentials,
            quickbooks_environment,
        )

        credentials_data.update(
            callback_credentials(
                quickbooks_realm,
                token_response,
                environment=quickbooks_environment(
                    tenant_id, has_tenant_client=tenant_client is not None
                ),
            )
        )
    if provider_spec.key == "docusign":
        from backend.core.connectors.oauth.docusign_callback import callback_account

        credentials_data.update(callback_account(token_response))
    provider_resources: dict = {}
    if provider_spec.key == "slack":
        from backend.core.connectors.oauth.slack_callback import callback_workspace

        provider_resources = callback_workspace(token_response)
    if provider_spec.key == "jira":
        from backend.core.connectors.oauth.jira_callback import callback_sites

        credentials_data.update(callback_sites(token_response))
    if source_spec.api_key_alternative:
        credentials_data[PROVIDER_SIGN_IN_CREDENTIAL_KEY] = True
    return credentials_data, scopes, provider_resources


def ensure_signin_account(
    session,
    *,
    project,
    user,
    connector_type: str,
    provider_spec,
    account_id,
    tenant_id,
    switch_to: str | None,
    login_hint: str | None,
):
    """Create a pending account for a new sign-in or load and verify an existing login."""
    from fastapi import HTTPException

    from backend.core.connectors.security.grants import ConnectionAccess, create_account
    from backend.models.connectors.accounts import ConnectorAccount

    if account_id is None:
        account = create_account(
            session,
            project=project,
            user=user,
            connector_type=connector_type,
            display_name=provider_spec.display_name,
            credentials={},
            config={},
            access=ConnectionAccess(),
        )
        account.status = "pending"
        session.add(account)
        session.commit()
        return account, account.id, login_hint
    account = session.get(ConnectorAccount, account_id)
    if (
        account is None
        or str(account.owner_user_id) != user.user_id
        or account.tenant_id != tenant_id
        or account.connector_type != connector_type
    ):
        raise HTTPException(status_code=404, detail="Connection not found")
    return account, account_id, switch_to or account.provider_login or login_hint
