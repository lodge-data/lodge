"""Request schemas and shared validation constants for connector routes."""

from __future__ import annotations

import uuid
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.core.connectors.security.grants import ConnectionAccess
from backend.models.connectors.configs import ConnectorConfigRead

_PATCH_ALLOWED_FIELDS = {
    "display_name",
    "config_json",
}


class GenericConnectorCreate(BaseModel):
    """Request body for `POST /api/connectors`.

    OAuth connectors bind a signed-in account; other connectors may provide
    credentials or reuse an existing authorized account.
    """

    project_id: uuid.UUID
    connector_type: str
    display_name: str
    config: dict[str, Any] = {}
    credentials: dict[str, Any] = {}
    reuse_credentials_from_connector_id: Optional[uuid.UUID] = None
    account_id: Optional[uuid.UUID] = None
    access: ConnectionAccess = ConnectionAccess()

    @model_validator(mode="after")
    def one_account_source(self):
        if self.account_id is not None and self.reuse_credentials_from_connector_id is not None:
            raise ValueError("Choose one connected account.")
        return self


class ConnectorUpdate(BaseModel):
    """A connection's name and settings. When it runs is decided by pipelines."""

    model_config = ConfigDict(extra="forbid")

    display_name: Optional[str] = None
    config_json: Optional[dict] = None


class ConnectorCredentialsRotation(BaseModel):
    """Request body for `POST /api/connectors/{id}/credentials`."""

    credentials: dict[str, Any] = Field(
        repr=False,
        description="New secret values. Never echoed back, logged, or audited.",
    )
    keep_existing: bool = Field(
        default=False,
        description=(
            "Keep the stored value of every credential not sent, so one secret can "
            "be replaced without re-entering the others. False replaces them all."
        ),
    )
    auth_settings: Optional[dict[str, Optional[str]]] = Field(
        default=None,
        description=(
            "Non-secret sign-in settings to change with the credentials, such as the "
            "header an API key is sent in. Only the connector type's sign-in keys "
            "(`auth` in its spec) are accepted; null or an empty string clears one."
        ),
    )


class ConnectionTestRead(BaseModel):
    """What the connection test after saving credentials found."""

    ok: bool
    tested: bool = Field(
        default=True,
        description="False when the connection's other settings are incomplete, so nothing ran.",
    )
    kind: Optional[str] = Field(
        default=None, description="Error kind from the connector error taxonomy."
    )
    message: Optional[str] = Field(default=None, description="Plain-language explanation.")
    detail: Optional[str] = Field(
        default=None, description="The provider's own wording, with secrets removed."
    )


class ConnectorCredentialsRotationRead(ConnectorConfigRead):
    """The saved connection, plus whether it works with the new credentials."""

    connection_test: ConnectionTestRead


class ConnectorCredentialsStatus(BaseModel):
    """What the credentials editor needs. Never carries a secret value."""

    connector_id: uuid.UUID
    connector_type: str
    sign_in: Literal["fields", "provider", "none"] = Field(
        description=(
            "`fields`: keys or passwords typed into Lodge; `provider`: the provider's "
            "own sign-in (OAuth); `none`: the source needs no sign-in."
        )
    )
    can_edit: bool
    edit_blocked_reason: Optional[str] = None
    saved: list[str] = Field(
        default_factory=list,
        description="Credential keys that have a stored value. Shown only to editors.",
    )
    unreadable: bool = Field(
        default=False,
        description="The stored credentials can no longer be decrypted and must be re-entered.",
    )
    auth_settings: dict[str, Any] = Field(
        default_factory=dict, description="Current non-secret sign-in settings."
    )
    last_problem: Optional[str] = Field(
        default=None, description="Plain-language reason the connection last failed."
    )


class ConnectorPurgeDataRequest(BaseModel):
    """Purge options. Reloading the data afterwards is a run of a pipeline that uses it."""

    model_config = ConfigDict(extra="forbid")

    dry_run: bool = False
