"""Provider sign-in and reconnection for governed connected accounts."""

from __future__ import annotations

import logging
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from backend.api.auth.browser_navigation import navigation_user, with_renewed_session
from backend.api.auth.dependencies import get_auth_provider
from backend.api.connectors.oauth_access import (
    _resolve_oauth_connector,
    callback_identity,
    provider_for_access,
    signin_owner,
)
from backend.api.connectors.oauth_account_state import (
    DECLINED_FLAGS,
    STATE_KEY,
    apply_google_grant,
    begin_account_signin,
    build_callback_credentials,
    check_account_signin,
    complete_resignin,
    ensure_signin_account,
    load_signin_account,
    requested_upgrade,
    signin_actions,
    validate_upgrade,
)
from backend.api.connectors.oauth_identity import (
    SWITCH_TO_KEY,
    apply_sign_in_identity,
    checked_login,
    judge_sign_in,
    mismatch_path,
)
from backend.api.connectors.oauth_pipeline import bind_connector_to_pipeline_node_if_requested
from backend.api.connectors.oauth_responses import (
    _connector_redirect_uri,
    _frontend_redirect_target,
    _is_safe_relative_path,
    _oauth_error,
    _sign_in_stopped,
)
from backend.api.connectors.oauth_session import (
    S_ACCOUNT_ID,
    S_CODE_VERIFIER,
    S_CONNECTOR_TYPE,
    S_NEXT,
    S_PIPELINE_DEFINITION_ID,
    S_PIPELINE_NODE_KEY,
    S_PROJECT_ID,
    S_SETUP_ONLY,
    S_STARTED_AT,
    S_STATE,
    S_USER_ID,
    cancelled_resignin,
    clear_signin,
    signed_in_again,
    upgrade_declined,
)
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthProvider, AuthUser
from backend.core.connectors.oauth import (
    OAuthConfigError,
    OAuthFlowError,
    build_authorize_url,
    exchange_code_for_credentials,
    generate_pkce_pair,
    generate_state,
)
from backend.core.connectors.oauth.providers import tenant_client_credentials
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/connectors/oauth", tags=["connectors"])


def start_oauth(
    *,
    connector_type: str,
    request: Request,
    project_id: uuid.UUID,
    user: AuthUser,
    next_path: str | None,
    pipeline_definition_id: uuid.UUID | None = None,
    pipeline_node_key: str | None = None,
    account_id: uuid.UUID | None = None,
    enable_gmail_send: bool = False,
    enable_sheets_update: bool = False,
    enable_directory_update: bool = False,
    switch_to: str | None = None,
    login_hint: str | None = None,
) -> Response:
    """Start the connector OAuth handshake.

    A reconnect asks the provider for the account its login already uses,
    or for ``switch_to`` when the owner chose to move the login to another
    account. A new login may suggest an account with ``login_hint``.
    """
    if user.granted_scopes is not None:
        raise HTTPException(
            status_code=403, detail="Sign in to Lodge to connect a provider account."
        )
    upgrade = requested_upgrade(
        connector_type,
        account_id,
        enable_gmail_send=enable_gmail_send,
        enable_sheets_update=enable_sheets_update,
        enable_directory_update=enable_directory_update,
    )
    _, provider_spec = _resolve_oauth_connector(connector_type)
    try:
        switch_to = checked_login(switch_to)
        login_hint = checked_login(login_hint)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if switch_to and account_id is None:
        raise HTTPException(status_code=400, detail="Choose the login to switch.")

    with get_session() as session:
        tenant_id = verify_project_access(session, project_id, user).tenant_id
        verify_project_capability(
            session, project_id, user, "asset.write.content", detail="Project not found"
        )
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )

    with get_session() as session:
        project = verify_project_access(session, project_id, user)
        account, account_id, login_hint = ensure_signin_account(
            session,
            project=project,
            user=user,
            connector_type=connector_type,
            provider_spec=provider_spec,
            account_id=account_id,
            tenant_id=tenant_id,
            switch_to=switch_to,
            login_hint=login_hint,
        )
        clear_signin(request)
        begin_account_signin(request, account, upgrade=upgrade)
        actions = signin_actions(request, account)
        if upgrade:
            validate_upgrade(session, project, user, account, actions)
        provider_spec = provider_for_access(provider_spec, actions)

    if next_path is not None and not _is_safe_relative_path(next_path):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid 'next' parameter",
        )

    redirect_uri = _connector_redirect_uri(
        request=request,
        connector_type=connector_type,
    )
    code_verifier, code_challenge = generate_pkce_pair()
    state = generate_state()

    try:
        authorize_url = build_authorize_url(
            provider_spec,
            redirect_uri,
            state,
            code_challenge,
            tenant_id=tenant_id,
            login_hint=login_hint,
        )
    except OAuthConfigError as exc:
        return _oauth_error(request, connector_type, provider_spec, exc)

    request.session[S_ACCOUNT_ID] = str(account_id)
    request.session[S_STARTED_AT] = time.time()
    request.session[S_STATE] = state
    request.session[S_CODE_VERIFIER] = code_verifier
    request.session[S_PROJECT_ID] = str(project_id)
    request.session[S_USER_ID] = str(user.user_id)
    request.session[S_CONNECTOR_TYPE] = connector_type
    if switch_to:
        request.session[SWITCH_TO_KEY] = switch_to
    if next_path:
        request.session[S_NEXT] = next_path
    if pipeline_definition_id is not None and pipeline_node_key:
        request.session[S_PIPELINE_DEFINITION_ID] = str(pipeline_definition_id)
        request.session[S_PIPELINE_NODE_KEY] = pipeline_node_key

    return RedirectResponse(url=authorize_url)


def complete_oauth(
    *,
    connector_type: str,
    request: Request,
    code: str | None,
    returned_state: str | None,
    provider_error: str | None,
) -> Response:
    """Complete the connector OAuth callback."""
    if (
        provider_error == "access_denied"
        and returned_state
        and returned_state == request.session.get(S_STATE)
        and connector_type == request.session.get(S_CONNECTOR_TYPE)
    ):
        if request.session.get(STATE_KEY, {}).get("upgrade") in DECLINED_FLAGS:
            return upgrade_declined(request)
        cancelled = cancelled_resignin(request)
        if cancelled is not None:
            return cancelled
    if provider_error:
        logger.warning("%s sign-in stopped by the provider: %s", connector_type, provider_error)
        if returned_state and returned_state == request.session.get(S_STATE):
            stopped = _sign_in_stopped(
                request,
                _resolve_oauth_connector(connector_type)[1],
                "Nothing was connected. You can try signing in again.",
                cancelled=provider_error == "access_denied",
            )
            if stopped is not None:
                return stopped
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"OAuth provider error: {provider_error}",
        )
    if not code or not returned_state:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing 'code' or 'state' in callback.",
        )

    session_state = request.session.get(S_STATE)
    if not session_state or session_state != returned_state:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid OAuth state (CSRF check failed). Please try again.",
        )

    started_at = request.session.get(S_STARTED_AT)
    if not isinstance(started_at, (int, float)) or not 0 <= time.time() - started_at <= 600:
        raise HTTPException(status_code=400, detail="Sign-in expired. Please reconnect.")

    stored_type = request.session.get(S_CONNECTOR_TYPE)
    if stored_type != connector_type:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Connector type mismatch between authorize and callback.",
        )

    project_id = request.session.get(S_PROJECT_ID)
    user_id = request.session.get(S_USER_ID)
    code_verifier = request.session.get(S_CODE_VERIFIER)

    if not (project_id and user_id and code_verifier):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OAuth session state missing. Please restart the connect flow.",
        )

    source_spec, provider_spec = _resolve_oauth_connector(connector_type)

    redirect_uri = _connector_redirect_uri(
        request=request,
        connector_type=connector_type,
    )

    project_uuid = uuid.UUID(project_id)
    actor_id = uuid.UUID(user_id)
    with callback_identity(project_uuid, actor_id) as tenant_id:
        from backend.core.connectors.oauth.quickbooks_callback import callback_realm

        quickbooks_realm = callback_realm(request) if provider_spec.key == "quickbooks" else None

        try:
            token_response = exchange_code_for_credentials(
                provider_spec,
                code,
                code_verifier,
                redirect_uri,
                tenant_id=tenant_id,
                state=returned_state,
            )
            tenant_client = tenant_client_credentials(provider_spec, tenant_id)
        except (OAuthConfigError, OAuthFlowError) as exc:
            return _oauth_error(request, connector_type, provider_spec, exc)

        try:
            credentials_data, scopes, provider_resources = build_callback_credentials(
                source_spec=source_spec,
                provider_spec=provider_spec,
                token_response=token_response,
                tenant_id=tenant_id,
                tenant_client=tenant_client,
                quickbooks_realm=quickbooks_realm,
            )
        except HTTPException as exc:
            stopped = _sign_in_stopped(request, provider_spec, str(exc.detail))
            if stopped is None:
                raise
            return stopped

        with get_session() as session:
            project_row = session.get(Project, project_uuid)
            if project_row is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Project no longer exists; please restart the connect flow.",
                )
            person = signin_owner(session, actor_id)
            verify_project_capability(
                session,
                project_uuid,
                person,
                "asset.write.content",
                detail="Project no longer accessible; please restart the connect flow.",
            )
            verify_project_irb_active(
                session, project_uuid, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
            )
            verify_project_export_controls(
                session,
                project_uuid,
                person,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            connector = ConnectorConfig(
                project_id=project_uuid,
                tenant_id=project_row.tenant_id,
                connector_type=connector_type,
                display_name=source_spec.display_name,
                credentials_encrypted=encrypt_credentials(credentials_data),
                status="active",
            )
            from backend.core.connectors.security.grants import bind_account

            raw_account_id = request.session.get(S_ACCOUNT_ID)
            account = load_signin_account(session, raw_account_id)
            if (
                account is None
                or account.owner_user_id != actor_id
                or account.tenant_id != project_row.tenant_id
                or account.connector_type != connector_type
            ):
                raise HTTPException(
                    status_code=400, detail="Connection setup expired. Please reconnect."
                )
            reconnect = check_account_signin(
                request, account, session=session, tenant_id=project_row.tenant_id
            )
            judged = judge_sign_in(
                request,
                session,
                account,
                provider_spec,
                reconnect=reconnect,
                token_response=token_response,
                credentials=credentials_data,
            )
            if judged.mismatch and not judged.confirmed_switch:
                # Nothing changes: the login keeps the account it had. What
                # was learned about that account is kept.
                session.commit()
                path = mismatch_path(request, project_id, account, judged)
                clear_signin(request)
                return RedirectResponse(_frontend_redirect_target(path), status_code=302)
            if not apply_google_grant(request, account, scopes, session, project_row):
                return upgrade_declined(request)
            completed_account_id = str(account.id)
            account.credentials_encrypted = encrypt_credentials(credentials_data)
            switched_from = judged.expected if apply_sign_in_identity(account, judged) else None
            if provider_resources:
                # What the sign-in itself chose (Slack's workspace) is part of
                # the account's reach, like a folder picked afterwards.
                account.resource_config = {**account.resource_config, **provider_resources}
            setup_only = request.session.get(S_SETUP_ONLY) is True
            account.status = (
                "configuring"
                if setup_only
                or (reconnect and request.session.get(STATE_KEY, {}).get("status") == "configuring")
                else "active"
            )
            session.add(account)
            if not setup_only and not reconnect:
                connector.config_json = dict(account.resource_config)
                bind_account(connector, account)
                session.add(connector)
                session.commit()
                session.refresh(connector)
                logger.info(
                    "Created %s connector %s for project %s",
                    connector_type,
                    connector.id,
                    project_id,
                )
                bind_connector_to_pipeline_node_if_requested(
                    session,
                    project=project_row,
                    connector=connector,
                    definition_id_raw=request.session.get(S_PIPELINE_DEFINITION_ID),
                    node_key_raw=request.session.get(S_PIPELINE_NODE_KEY),
                    actor_id=actor_id,
                )
                session.commit()
            started = (
                complete_resignin(
                    session, account, project_row, actor_id, switched_from=switched_from
                )
                if reconnect
                else {}
            )
            session.commit()

    next_path_raw = request.session.pop(S_NEXT, None)
    next_path = next_path_raw if (next_path_raw and _is_safe_relative_path(next_path_raw)) else "/"
    if reconnect and not setup_only:
        next_path = signed_in_again(next_path, started)

    clear_signin(request)

    if setup_only:
        from backend.api.connectors.oauth_popup import completed_popup

        return completed_popup(completed_account_id, _frontend_redirect_target(next_path))
    return RedirectResponse(
        url=_frontend_redirect_target(next_path),
        status_code=status.HTTP_302_FOUND,
    )


@router.get("/{connector_type}/authorize")
async def oauth_authorize(
    connector_type: str,
    request: Request,
    project_id: uuid.UUID = Query(...),
    next: str | None = Query(None),
    pipeline_definition_id: uuid.UUID | None = Query(None),
    pipeline_node_key: str | None = Query(None),
    account_id: uuid.UUID | None = Query(None),
    enable_gmail_send: bool = Query(False),
    enable_sheets_update: bool = Query(False),
    enable_directory_update: bool = Query(False),
    switch_to: str | None = Query(None, max_length=320),
    login_hint: str | None = Query(None, max_length=320),
    auth: AuthProvider = Depends(get_auth_provider),
) -> Response:
    """Start the OAuth flow for any registered provider.

    Opened as a page (a link or ``window.location``), so an expired session
    is renewed here and a signed-out person is sent to sign in and back.
    """
    signed_in = await navigation_user(request, auth)
    if isinstance(signed_in, Response):
        return signed_in
    user, renewed = signed_in
    # start_oauth reads the database, so it runs off the event loop.
    response = await run_in_threadpool(
        lambda: start_oauth(
            connector_type=connector_type,
            request=request,
            project_id=project_id,
            user=user,
            next_path=next,
            pipeline_definition_id=pipeline_definition_id,
            pipeline_node_key=pipeline_node_key,
            account_id=account_id,
            enable_gmail_send=enable_gmail_send,
            enable_sheets_update=enable_sheets_update,
            enable_directory_update=enable_directory_update,
            switch_to=switch_to,
            login_hint=login_hint,
        )
    )
    return with_renewed_session(response, renewed, request)


@router.get("/{connector_type}/callback", name="oauth_callback")
def oauth_callback(
    connector_type: str,
    request: Request,
    code: str | None = Query(None),
    state: str | None = Query(None),
    error: str | None = Query(None),
) -> Response:
    """Handle the OAuth provider's redirect back to us."""
    return complete_oauth(
        connector_type=connector_type,
        request=request,
        code=code,
        returned_state=state,
        provider_error=error,
    )
