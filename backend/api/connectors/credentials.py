"""Owner-authorized credential rotation for non-OAuth connections."""

import asyncio
import logging
import uuid
from typing import Any

import jsonschema
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.connectors.schemas import (
    ConnectionTestRead,
    ConnectorCredentialsRotation,
    ConnectorCredentialsRotationRead,
)
from backend.api.connectors.update import (
    _graduate_configured_connector,
    _visible_connector_or_404,
    connector_source,
)
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.connectors.connection_test import (
    ConnectionTestOutcome,
    SecretNoun,
    field_title,
    record_connection_test,
    run_connection_test,
    secret_noun,
    settings_problem_outcome,
    timed_out_outcome,
    untested_outcome,
)
from backend.core.connectors.reads import connector_read
from backend.core.connectors.security.accounts import (
    StoredCredentialsUnreadable,
    require_connection_owner,
    require_credential_release,
    save_connector_credentials,
    stored_connector_credentials,
    with_runtime_identity,
)
from backend.core.connectors.security.sign_in import connection_signs_in_with_provider
from backend.core.connectors.sources.base import Source
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.db.session import get_session as session_factory
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.ops.audit_log import record_event
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.modules.assets import AssetKind
from backend.modules.project_branches.copy_on_write import ensure_working_copy

router = APIRouter()
logger = logging.getLogger(__name__)

# The source's own probe caps itself near 30s; this bounds a source that does not.
CONNECTION_TEST_TIMEOUT_SECONDS = 45.0


def authorize_credential_edit(session: Session, connector: ConnectorConfig, user: AuthUser) -> None:
    """Raise unless `user` may change this connection's sign-in.

    The same gates as every connection edit: the account owner for an
    account-bound connection, content-write on the project, and the project's
    IRB and export-control policies.
    """
    require_connection_owner(session, connector, user.user_id)
    verify_project_access(session, connector.project_id, user)
    verify_project_capability(
        session,
        connector.project_id,
        user,
        "asset.write.content",
        detail="Connector not found",
    )
    verify_project_irb_active(
        session,
        connector.project_id,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )
    verify_project_export_controls(
        session,
        connector.project_id,
        user,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )


def _require_filled(values: dict[str, Any], keys: list[str], schema: dict[str, Any]) -> None:
    for key in keys:
        value = values.get(key)
        if not (isinstance(value, str) and value.strip()):
            raise HTTPException(status_code=400, detail=f"Enter the {field_title(schema, key)}.")


def _updated_config(
    spec: ConfigSpec, config: dict[str, Any], auth_settings: dict[str, str | None] | None
) -> dict[str, Any]:
    """`config` with the sign-in settings applied, validated against the spec."""
    if not auth_settings:
        return config
    allowed = spec.auth.setting_keys() if spec.auth is not None else set()
    unknown = set(auth_settings) - allowed
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"auth_settings: not sign-in settings for this connector {sorted(unknown)}",
        )
    updated = dict(config)
    for key, value in auth_settings.items():
        if value is None or (isinstance(value, str) and not value.strip()):
            updated.pop(key, None)
        else:
            updated[key] = value
    # Validate only the sign-in keys: they are all this request changes, and a
    # legacy problem elsewhere in the config must not block fixing a key.
    properties = spec.config_schema.get("properties") or {}
    sign_in_schema = {
        "type": "object",
        "properties": {key: properties[key] for key in allowed if key in properties},
    }
    try:
        jsonschema.validate(
            {key: value for key, value in updated.items() if key in allowed}, sign_in_schema
        )
    except jsonschema.ValidationError as exc:
        # Sign-in settings are not secret, so the concise message is safe.
        raise HTTPException(status_code=400, detail=exc.message) from exc
    return updated


def _validated_credentials(
    session: Session,
    connector: ConnectorConfig,
    spec: ConfigSpec,
    body: ConnectorCredentialsRotation,
    config: dict[str, Any],
) -> dict[str, Any]:
    """The full credential set to store: what was sent, plus the stored values
    of the rest when `keep_existing`, checked against the spec."""
    cred_props = spec.credentials_schema.get("properties") or {}
    # Same defense-in-depth as the PATCH config_json validator: jsonschema
    # defaults additionalProperties to true and the source specs don't all
    # declare it, so reject unknowns explicitly to keep the encrypted blob
    # bounded by the spec.
    unknown = set(body.credentials.keys()) - set(cred_props.keys())
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"credentials: unknown keys {sorted(unknown)}",
        )
    credentials: dict[str, Any] = {}
    if body.keep_existing:
        try:
            stored = stored_connector_credentials(session, connector)
        except StoredCredentialsUnreadable:
            # The server key changed since they were saved. Nothing stored can
            # be kept, so the required-field check below asks for all of it.
            stored = {}
        credentials = {key: value for key, value in stored.items() if key in cred_props}
    credentials.update(body.credentials)

    try:
        jsonschema.validate(credentials, spec.credentials_schema)
    except jsonschema.ValidationError as exc:
        # Don't echo `exc.message` here. For type/pattern/format
        # failures jsonschema renders the rejected value via
        # `repr(instance)` — for credentials that's the literal
        # secret the operator just typed, which would land in
        # 4xx response bodies, nginx access logs, browser network
        # panels, and any error-tracking sink. Synthesize a
        # field-only message instead. `required` violations are
        # safe to forward verbatim because they only name the
        # missing key.
        if exc.validator == "required":
            raise HTTPException(status_code=400, detail=exc.message) from exc
        field = ".".join(str(p) for p in exc.absolute_path) or "<root>"
        raise HTTPException(
            status_code=400,
            detail=(f"credentials.{field}: {exc.validator} constraint failed"),
        ) from exc

    _require_filled(config, spec.required_auth_settings(config), spec.config_schema)
    _require_filled(credentials, spec.required_credentials(config), spec.credentials_schema)
    return credentials


def _build_source(
    source_cls: type[Source],
    connector: ConnectorConfig,
    credentials: dict[str, Any],
    config: dict[str, Any],
    user: AuthUser,
    *,
    settings_changed: bool,
) -> tuple[Source | None, Exception | None]:
    """Construct the source the way a sync would.

    Returns `(source, None)`, or `(None, error)` when the source refuses the
    connection's other settings: the credentials are still saved (a
    configure-later connection takes them before its settings), and the
    reason is reported. Sign-in settings changed in this same request that
    the source refuses are the caller's mistake and reject the request.
    """
    runtime_credentials = (
        with_runtime_identity(credentials, actor_id=user.user_id, background=False)
        if connector.account_id is not None
        else credentials
    )
    try:
        return source_cls(credentials=runtime_credentials, config=config), None
    except Exception as exc:
        # Sources signal refused settings with their own error types (config
        # errors subclass ValueError or RuntimeError), as the setup route also
        # assumes. Their messages MUST NOT echo credential values (the
        # contract the PATCH and create paths rely on).
        if settings_changed:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return None, exc


async def _test_connection(
    source: Source, credentials: dict[str, Any], noun: SecretNoun
) -> ConnectionTestOutcome:
    try:
        return await asyncio.wait_for(
            run_in_threadpool(run_connection_test, source, credentials=credentials, noun=noun),
            timeout=CONNECTION_TEST_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        return timed_out_outcome()


def _outcome_label(outcome: ConnectionTestOutcome) -> str:
    if not outcome.tested:
        return "not_tested"
    return "passed" if outcome.ok else outcome.kind or "failed"


@router.post(
    "/{connector_id}/credentials",
    response_model=ConnectorCredentialsRotationRead,
)
async def rotate_connector_credentials(
    connector_id: uuid.UUID,
    body: ConnectorCredentialsRotation,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> ConnectorCredentialsRotationRead:
    """Rotate the encrypted credentials of an existing connector, then test it.

    Lives on its own endpoint (rather than reusing PATCH) so the
    credential surface is explicit: PATCH never touches the encrypted
    blob, this is the only path that does. OAuth-gated sources reject
    here — they re-authorize via the existing OAuth handshake.

    The new credentials are validated against the source's
    `credentials_schema` (same jsonschema-plus-strict-keys pattern as
    the config_json PATCH validator) and against what the selected
    sign-in scheme requires, encrypted with the symmetric key from
    settings, and written to `credentials_encrypted` in a single commit.
    `auth_settings` changes the non-secret half of sign-in (a header
    name, a username) in the same commit, so switching schemes never
    leaves a connection with settings that do not match its secrets.

    The connection is then tested once with what was saved, and its
    status records the result: a pass returns an errored connection to
    service, a rejected key marks it as needing attention. An audit
    event is recorded on a fresh session afterwards so a rollback in
    record_event() can't detach the credential write.
    """

    with get_session() as session:
        connector = _visible_connector_or_404(session, connector_id)
        authorize_credential_edit(session, connector, user)
        source_cls, spec = connector_source(connector.connector_type)

        if connection_signs_in_with_provider(session, spec, connector):
            raise HTTPException(
                status_code=400, detail="Reconnect this account using provider sign-in."
            )
        if not spec.credentials_schema.get("properties"):
            raise HTTPException(
                status_code=400,
                detail=f"{connector.connector_type!r} has no credentials to rotate",
            )

        config = _updated_config(spec, connector.config_json or {}, body.auth_settings)
        credentials = _validated_credentials(session, connector, spec, body, config)
        source, source_error = _build_source(
            source_cls,
            connector,
            credentials,
            config,
            user,
            settings_changed=bool(body.auth_settings),
        )

        # Rotating credentials on a Main-owned connector from inside a branch
        # reached the flush guard. The copy carries the encrypted blob, which
        # is correct: it stays in the same tenant and the same project.
        connector = ensure_working_copy(
            session,
            connector,
            resource_kind=AssetKind.CONNECTOR.value,
            display_name=connector.display_name,
            actor_id=parse_actor(user),
        )
        save_connector_credentials(session, connector, credentials)
        if connector.account_id is None:
            # The key now belongs to whoever saved it; the pages show them.
            connector.credentials_saved_by = parse_actor(user)
        if body.auth_settings:
            connector.config_json = config
        # The person is fixing whatever broke, so the failure count starts
        # over. The last error stays until the connection test below says
        # the fix worked: a rotation that cannot be tested must not leave an
        # errored connection with no reason to show.
        connector.consecutive_failures = 0
        # Supplying credentials is what makes a configure-later credentialed
        # connector (e.g. S3) usable, so graduate it to active here.
        _graduate_configured_connector(connector, credentials=credentials)
        if connector.account_id and connector.status == "active":
            account = session.get(ConnectorAccount, connector.account_id)
            if account is not None and account.status == "configuring":
                from backend.core.connectors.security.grants import (
                    ConnectionAccess,
                    validate_access,
                )
                from backend.models.projects.projects import Project

                project = session.get(Project, connector.project_id)
                if project is None:
                    raise HTTPException(404, "Project not found")
                validate_access(
                    session,
                    project,
                    user,
                    connector.connector_type,
                    ConnectionAccess.model_validate(account.model_dump()),
                )
                account.resource_config = connector.config_json or {}
                account.status = "active"
                session.add(account)

        session.add(connector)
        session.commit()
        session.refresh(connector)
        saved_id = connector.id
        still_setting_up = connector.status == "configuration_required"
        # The test sends the secret to the provider, so it needs the same
        # release policy a sync does, not only the right to edit.
        release_denied: str | None = None
        try:
            require_credential_release(session, connector, actor_id=user.user_id, config=config)
        except HTTPException as exc:
            release_denied = str(exc.detail)
        if source is not None and not still_setting_up:
            source.bind_runtime(session_factory=session_factory, connector=connector)

    outcome: ConnectionTestOutcome
    if still_setting_up:
        # Still waiting on settings it cannot run without; testing now would
        # only record a failure the person has not caused yet.
        outcome = untested_outcome()
    elif release_denied is not None:
        outcome = untested_outcome(f"Saved, but Lodge could not test it: {release_denied}")
    elif source is None:
        assert source_error is not None
        outcome = settings_problem_outcome(source_error, credentials)
    else:
        outcome = await _test_connection(source, credentials, secret_noun(spec, config))
    with get_session() as session:
        tested = visible_scoped_row_or_none(session, ConnectorConfig, saved_id)
        if tested is None:
            raise HTTPException(404, "Connector not found")
        record_connection_test(session, tested, outcome)
        session.commit()
        session.refresh(tested)
        result = ConnectorCredentialsRotationRead(
            **connector_read(session, tested).model_dump(),
            connection_test=ConnectionTestRead.model_validate(outcome, from_attributes=True),
        )
    label = _outcome_label(outcome)

    # Audit on a fresh session so a rollback inside record_event() can't
    # detach the credential write above. NEVER include `body.credentials`
    # in `details` — credential values must not enter audit storage.
    with get_session() as audit_session:
        record_event(
            session=audit_session,
            event_type="connector.credentials.rotated",
            actor=user,
            target_type="connector",
            target_id=str(connector_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "connector_type": result.connector_type,
                "project_id": str(result.project_id),
                "auth_settings_changed": sorted(body.auth_settings or {}),
                "connection_test": label,
            },
        )

    logger.info(
        "User %s rotated credentials for %s connector %s (test %s)",
        user.user_id,
        result.connector_type,
        connector_id,
        label,
    )
    return result
