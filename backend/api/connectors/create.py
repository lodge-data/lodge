"""Atomic connector creation and account binding shared by API entry points."""

import logging

import jsonschema
from fastapi import HTTPException
from sqlmodel import Session

from backend.api.connectors.schemas import GenericConnectorCreate
from backend.api.deps import (
    ProjectPolicyOperation,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.connectors.security.accounts import (
    enforce_resource_config,
    require_account_access,
)
from backend.core.connectors.security.crypto import decrypt_credentials
from backend.core.connectors.security.grants import bind_account, create_account
from backend.core.connectors.security.key_reuse import (
    require_access_within_project,
    reuse_saved_key,
)
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig

logger = logging.getLogger(__name__)


#: Resource keys a provider sign-in records itself; setup may not change them.
_SIGN_IN_RECORDED_KEYS: dict[str, tuple[str, ...]] = {"slack": ("workspace_id",)}


def create_connector_in_session(
    session: Session, body: GenericConnectorCreate, user: AuthUser
) -> ConnectorConfig:
    from backend.core.connectors.security.crypto import encrypt_credentials
    from backend.core.connectors.sources import SourceRegistry
    from backend.core.connectors.sources.registry import SourceRegistryError

    # Authorize against the target project FIRST so unauthenticated
    # operators can't use the validation error path to enumerate or
    # probe other projects' connector specs. Only after the project
    # check passes do we touch the source class.
    project = verify_project_access(session, body.project_id, user)
    verify_project_capability(
        session, body.project_id, user, "asset.write.content", detail="Project not found"
    )
    verify_project_irb_active(
        session,
        body.project_id,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )
    verify_project_export_controls(
        session,
        body.project_id,
        user,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )

    try:
        source_cls = SourceRegistry.get(body.connector_type)
    except SourceRegistryError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown connector_type: {body.connector_type}",
        ) from exc

    spec = source_cls.spec()
    validation_config = {
        key: field["default"]
        for key, field in spec.config_schema.get("properties", {}).items()
        if "default" in field
    } | body.config
    try:
        jsonschema.validate(validation_config, spec.config_schema)
    except jsonschema.ValidationError as exc:
        field = ".".join(str(part) for part in exc.absolute_path) or "selection"
        raise HTTPException(400, f"Invalid {field}: {exc.validator} constraint failed") from exc
    if body.connector_type in {"google_drive", "onedrive"}:
        from backend.core.connectors.security.resource_ids import FOLDER_ID_RE as _FOLDER_ID_RE

        for field in ("folder_id", "drive_id"):
            value = body.config.get(field)
            if value and (not isinstance(value, str) or not _FOLDER_ID_RE.fullmatch(value)):
                raise HTTPException(400, "Choose a valid folder or drive.")
        for field in ("folder_ids", "file_ids"):
            value = body.config.get(field)
            if value is not None and (
                not isinstance(value, list)
                or not all(
                    isinstance(item, str) and _FOLDER_ID_RE.fullmatch(item) for item in value
                )
            ):
                raise HTTPException(400, "Choose valid folders and files.")
    if spec.supports_oauth and body.account_id is None and not spec.api_key_alternative:
        # OAuth sources go through the dedicated handshake endpoints
        # so the redirect URI, state token, and code-exchange logic
        # don't have to be re-implemented here.
        raise HTTPException(
            status_code=400,
            detail=(
                f"Connector type {body.connector_type!r} requires the OAuth flow; "
                f"use GET /api/connectors/oauth/{body.connector_type}/authorize instead"
            ),
        )

    account = None
    # Lodge's own credential markers come only from Lodge (a provider sign-in),
    # never from what someone pastes.
    credentials = {
        key: value for key, value in body.credentials.items() if not key.startswith("__lodge_")
    }
    if body.account_id is not None:
        account = session.get(ConnectorAccount, body.account_id)
        if account is None or account.connector_type != body.connector_type:
            raise HTTPException(status_code=404, detail="Connection not found")
        if (
            account.status == "configuring"
            and str(account.owner_user_id) == user.user_id
            and account.tenant_id == project.tenant_id
        ):
            # OAuth access was reviewed before sign-in. Binding selected resources
            # must preserve it, even when an older setup client sends default access.
            if not spec.supports_oauth:
                from backend.core.connectors.security.grants import validate_access

                validate_access(session, project, user, body.connector_type, body.access)
                if not set(body.access.allowed_actions) <= set(account.allowed_actions):
                    raise HTTPException(
                        status_code=409, detail="Reconnect to authorize additional actions."
                    )
                account.audience = body.access.audience
                account.project_ids = [str(value) for value in body.access.project_ids]
                account.background_enabled = body.access.background_enabled
                account.allowed_actions = body.access.allowed_actions
            account.display_name = body.display_name
            # What the sign-in itself recorded (Slack's workspace) stays as recorded.
            for key in _SIGN_IN_RECORDED_KEYS.get(account.connector_type, ()):
                if account.resource_config.get(key):
                    if body.config.get(key) not in (None, "", account.resource_config[key]):
                        raise HTTPException(
                            status_code=400,
                            detail="This login was signed in to a different workspace.",
                        )
                    body.config[key] = account.resource_config[key]
            account.resource_config = body.config
            account.status = "active"
            session.add(account)
        require_account_access(
            session,
            account,
            tenant_id=project.tenant_id,
            project_id=project.id,
            actor_id=user.user_id,
        )
        enforce_resource_config(account, body.config)
        credentials = decrypt_credentials(account.credentials_encrypted)
    if body.reuse_credentials_from_connector_id is not None:
        credentials, account = reuse_saved_key(
            session,
            project=project,
            source_id=body.reuse_credentials_from_connector_id,
            connector_type=body.connector_type,
            user=user,
            config=body.config,
        )
        if account is None:
            # The key is copied into a new login. It stays in this project.
            require_access_within_project(project, body.access)

    # Construct the source for its side-effect: each source's
    # __init__ raises a typed config/auth error on bad input. We
    # discard the instance — the row is what we care about.
    try:
        source_cls.check_project_eligibility(session, project)
        source_cls(credentials=credentials, config=body.config)
    except ValueError as exc:
        # PostgresConfigError (and any future config-validation
        # subclasses) inherits from ValueError. Surface as 400 so
        # the admin form can render the message inline. Source
        # __init__ messages MUST NOT echo credential values — see
        # `test_create_does_not_leak_credentials_in_error`.
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    connector = ConnectorConfig(
        project_id=body.project_id,
        tenant_id=project.tenant_id,
        connector_type=body.connector_type,
        display_name=body.display_name,
        credentials_encrypted=encrypt_credentials(credentials),
        config_json=body.config,
        status="active",
    )
    if account is None and (credentials or body.connector_type == "azure_blob"):
        if body.connector_type == "azure_blob" and not credentials:
            from backend.api.auth.tenant_capabilities import has_tenant_capability

            if not has_tenant_capability(
                user, "tenant.integration.manage", tenant_id=project.tenant_id
            ):
                raise HTTPException(
                    status_code=403, detail="Choose an administrator-connected storage account."
                )
        account = create_account(
            session,
            project=project,
            user=user,
            connector_type=body.connector_type,
            display_name=body.display_name,
            credentials=credentials,
            config=body.config,
            access=body.access,
        )
    if account is not None:
        bind_account(connector, account)
    session.add(connector)
    session.flush()
    # Log the row id and connector_type only — never log
    # `body.config` or `body.credentials`. The credentials field
    # is the encryption boundary; nothing about its contents
    # should leak into stdout / journald / log shipping.
    logger.info(
        "Created %s connector %s for project %s",
        body.connector_type,
        connector.id,
        body.project_id,
    )
    return connector
