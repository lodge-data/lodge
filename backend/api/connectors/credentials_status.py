"""What a connection's credentials editor shows, without any secret value."""

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException

from backend.api.auth import get_current_user
from backend.api.connectors.credentials import authorize_credential_edit
from backend.api.connectors.schemas import ConnectorCredentialsStatus
from backend.api.connectors.update import _visible_connector_or_404, connector_source
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.connectors.connection_test import plain_error_message, secret_noun
from backend.core.connectors.security.accounts import (
    StoredCredentialsUnreadable,
    stored_connector_credentials,
)
from backend.core.connectors.security.sign_in import connection_signs_in_with_provider

router = APIRouter()


@router.get(
    "/{connector_id}/credentials",
    response_model=ConnectorCredentialsStatus,
)
def get_connector_credentials_status(
    connector_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ConnectorCredentialsStatus:
    """Which sign-in a connection uses, which secrets are saved, and whether
    the caller may change them.

    Readers of the connection see its sign-in settings (already part of its
    config) and last problem. Only someone allowed to edit the credentials
    learns which secrets have a stored value, and never the values: they
    are decrypted here only to test for presence.
    """
    with get_session() as session:
        connector = _visible_connector_or_404(session, connector_id)
        verify_project_access(session, connector.project_id, user, capability="connector.read")
        verify_project_export_controls(
            session,
            connector.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        _, spec = connector_source(connector.connector_type)
        config = connector.config_json or {}

        edit_blocked_reason: str | None = None
        try:
            authorize_credential_edit(session, connector, user)
        except HTTPException as exc:
            edit_blocked_reason = str(exc.detail)

        sign_in: Literal["fields", "provider", "none"]
        if connection_signs_in_with_provider(session, spec, connector):
            sign_in = "provider"
        elif spec.credentials_schema.get("properties"):
            sign_in = "fields"
        else:
            sign_in = "none"

        saved: list[str] = []
        unreadable = False
        if sign_in == "fields" and edit_blocked_reason is None:
            try:
                stored = stored_connector_credentials(session, connector)
            except StoredCredentialsUnreadable:
                unreadable = True
            else:
                saved = sorted(key for key, value in stored.items() if value not in (None, ""))

        setting_keys = spec.auth.setting_keys() if spec.auth is not None else set()
        return ConnectorCredentialsStatus(
            connector_id=connector.id,
            connector_type=connector.connector_type,
            sign_in=sign_in,
            can_edit=edit_blocked_reason is None,
            edit_blocked_reason=edit_blocked_reason,
            saved=saved,
            unreadable=unreadable,
            auth_settings={key: config[key] for key in sorted(setting_keys) if key in config},
            last_problem=plain_error_message(connector.last_error_kind, secret_noun(spec, config)),
        )
