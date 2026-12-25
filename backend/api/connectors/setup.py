"""Provider-side setup that remains after a connection is saved.

Some providers must be told about Lodge (where to send replies, callbacks).
The connection's source lists those items with plain instructions, reports
whether each is already done, and can finish the ones the provider's API
allows, so a first-time user never has to hunt through the provider's pages.
"""

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_access, verify_project_capability
from backend.api.response_models import SparseResponse
from backend.core.auth.base import AuthUser
from backend.core.connectors.security.accounts import load_connector_credentials
from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.registry import SourceRegistryError
from backend.core.db.session import get_session as session_factory
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.ops.audit_log import record_event
from backend.models.connectors.configs import ConnectorConfig

router = APIRouter()


class ApplySetup(BaseModel):
    key: str
    # A value the provider shows once, pasted by the user. Never logged or audited.
    value: str | None = Field(default=None, max_length=512, repr=False)


class ConnectionSetupInput(SparseResponse):
    """A value only the provider can show, for the user to paste."""

    secret: bool
    placeholder: str | None = None


class ConnectionSetupItem(SparseResponse):
    """One thing the provider still needs from Lodge, or already has."""

    key: str
    label: str
    value: str | None = Field(description="What to give the provider, such as a callback URL.")
    instructions: str
    status: Literal["done", "todo", "unavailable"]
    can_apply: bool = Field(description="Whether Lodge can finish this item itself.")
    input: ConnectionSetupInput | None = None
    problem: str | None = Field(
        default=None, description="Why the provider's current state could not be read."
    )


class ConnectionSetup(BaseModel):
    items: list[ConnectionSetupItem]


def _source(session, connector_id: uuid.UUID, user: AuthUser, *, write: bool):
    connector = visible_scoped_row_or_none(session, ConnectorConfig, connector_id)
    if connector is None:
        raise HTTPException(404, "Connection not found")
    verify_project_access(session, connector.project_id, user, capability="connector.read")
    if write:
        verify_project_capability(
            session,
            connector.project_id,
            user,
            "asset.write.content",
            detail="Connection not found",
        )
    try:
        source_cls = SourceRegistry.get(connector.connector_type)
    except SourceRegistryError as exc:
        raise HTTPException(404, "Connection not found") from exc
    if not source_cls.has_connection_setup():
        return connector, None
    credentials = load_connector_credentials(session, connector, actor_id=user.user_id)
    try:
        source = source_cls(credentials=credentials, config=connector.config_json or {})
        source.bind_runtime(session_factory=session_factory, connector=connector)
    except Exception as exc:
        raise HTTPException(409, f"Finish connecting first: {exc}") from exc
    return connector, source


def _items(source, connector) -> dict:
    if source is None:
        return {"items": []}
    try:
        return {"items": source.connection_setup(connector)}
    except Exception as exc:
        raise HTTPException(502, f"Could not check the provider's setup: {exc}") from exc


@router.get("/{connector_id}/setup", response_model=ConnectionSetup)
def get_connection_setup(
    connector_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> dict:
    with get_session() as session:
        connector, source = _source(session, connector_id, user, write=False)
        return _items(source, connector)


@router.post("/{connector_id}/setup", response_model=ConnectionSetup)
def apply_connection_setup(
    connector_id: uuid.UUID, body: ApplySetup, user: AuthUser = Depends(get_current_user)
) -> dict:
    with get_session() as session:
        connector, source = _source(session, connector_id, user, write=True)
        if source is None:
            raise HTTPException(404, "This connection has no remaining setup")
        try:
            source.apply_connection_setup(connector, body.key, body.value)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, f"The provider refused the change: {exc}") from exc
        record_event(
            session=session,
            event_type="connector.setup.applied",
            actor=user,
            target_type="connector_config",
            target_id=str(connector.id),
            required=True,
            details={"key": body.key, "connector_type": connector.connector_type},
        )
        session.commit()
        return _items(source, connector)
