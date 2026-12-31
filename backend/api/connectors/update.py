"""Connector update and credential rotation routes."""

from __future__ import annotations

import logging
import uuid
from typing import Any

import jsonschema
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlmodel import Session, select

from backend.api.auth import get_current_user
from backend.api.connectors.schemas import (
    _PATCH_ALLOWED_FIELDS,
    ConnectorUpdate,
)
from backend.api.deps import (
    ProjectPolicyOperation,
    apply_patch,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.connectors.connection_test import resume_connector
from backend.core.connectors.reads import connector_read
from backend.core.connectors.security.accounts import (
    enforce_resource_config,
    require_connection_owner,
    require_within_selection,
)
from backend.core.connectors.security.crypto import decrypt_credentials
from backend.core.connectors.security.owner_changes import owner_reach
from backend.core.connectors.security.resource_ids import FOLDER_ID_RE as _FOLDER_ID_RE
from backend.core.connectors.sources.base import Source
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.ops.audit_log import record_event
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig, ConnectorConfigRead
from backend.modules.assets import AssetKind
from backend.modules.project_branches.copy_on_write import ensure_working_copy

router = APIRouter()
logger = logging.getLogger(__name__)


def _visible_connector_or_404(session: Session, connector_id: uuid.UUID) -> ConnectorConfig:
    """Resolve a connector id through the checked-out branch's overlay.

    A branch working copy carries a new id, so the logical id the operator
    holds only resolves through the branch-change link.
    """

    connector = visible_scoped_row_or_none(session, ConnectorConfig, connector_id)
    if connector is None:
        raise HTTPException(status_code=404, detail="Connector not found")
    return connector


def _apply_owner_choice(
    session: Session, connector: ConnectorConfig, config: dict[str, Any], user: AuthUser
) -> None:
    """Let a login's owner, signed in themselves, change what they chose at setup.

    An API key, an agent or a teammate still cannot reach past the owner's choice.
    """
    if connector.account_id is None or not user.user_id:
        return
    if user.granted_scopes is not None or user.principal_kind != "user":
        return
    account = session.exec(
        select(ConnectorAccount)
        .where(ConnectorAccount.id == connector.account_id)
        .with_for_update()
    ).one_or_none()
    if (
        account is None
        or account.status != "active"
        or account.tenant_id != connector.tenant_id
        or str(account.owner_user_id) != user.user_id
    ):
        return
    try:
        enforce_resource_config(account, config)
        return
    except HTTPException:
        reach = owner_reach(account, config)
    _keep_other_connections(session, account, reach, connector)
    previous, account.resource_config = account.resource_config, reach
    session.add(account)
    record_event(
        session=session,
        event_type="connector.account.reach.update",
        actor=user,
        target_type="connector_account",
        target_id=str(account.id),
        details={
            "connector_id": str(connector.id),
            "previous_resource_config": previous,
            "resource_config": reach,
        },
        required=True,
    )


def _keep_other_connections(
    session: Session, account: ConnectorAccount, reach: dict[str, Any], changing: ConnectorConfig
) -> None:
    """Refuse a change that would stop another connection on the same login from syncing."""
    others = session.exec(
        select(ConnectorConfig).where(
            ConnectorConfig.account_id == account.id, ConnectorConfig.id != changing.id
        )
    ).all()
    for other in others:
        config = dict(other.config_json or {})
        try:
            require_within_selection(account.connector_type, account.resource_config, config)
        except HTTPException:
            continue  # It could not sync before this change either.
        try:
            require_within_selection(account.connector_type, reach, config)
        except HTTPException as exc:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Another connection uses this login with the current setting, and this "
                    "change would stop it. Connect a separate login for this one."
                ),
            ) from exc


def connector_source(connector_type: str) -> tuple[type[Source], ConfigSpec]:
    """The registered source class for `connector_type` and its spec, or a 400."""
    try:
        source_cls = SourceRegistry.get(connector_type)
    except KeyError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown connector type {connector_type!r}",
        ) from exc
    try:
        return source_cls, source_cls.spec()
    except NotImplementedError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Connector type {connector_type!r} has no editable spec",
        ) from exc


def _graduate_configured_connector(
    connector: ConnectorConfig,
    *,
    credentials: dict[str, Any] | None = None,
) -> None:
    """Flip a configure-later connector to ``active`` once the operator supplies
    what the connector itself requires.

    A ``configuration_required`` connector is a placeholder the agent creates so
    an automation can be wired before its settings/credentials exist. It becomes
    usable once its required configuration and credentials are present. An
    account grant must capture the selected resources before a binding can run.
    No-ops for other statuses, so active/error/disconnected rows stay unchanged.
    """
    # Reuse the same connector-spec readiness helpers the agent uses to decide
    # whether a connector still needs config/credentials, so "is it configured?"
    # is answered identically at creation and graduation.
    from backend.core.agent.workflow_automation.connector_controls import (
        _missing_required_fields,
        _spec_requires_credentials,
    )

    if connector.status != "configuration_required":
        return
    try:
        spec = SourceRegistry.get(connector.connector_type).spec()
    except (KeyError, NotImplementedError):
        return
    if _spec_requires_credentials(spec):
        if credentials is None:
            try:
                credentials = decrypt_credentials(connector.credentials_encrypted)
            except (InvalidToken, ValueError):
                return
        ready = bool(credentials) and not _missing_required_fields(
            spec.config_schema or {}, connector.config_json or {}
        )
    else:
        ready = not _missing_required_fields(spec.config_schema or {}, connector.config_json or {})
    if ready:
        connector.status = "active"


@router.patch("/{connector_id}", response_model=ConnectorConfigRead)
def update_connector(
    connector_id: uuid.UUID,
    body: ConnectorUpdate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> ConnectorConfigRead:
    """Update a connection's display name or config_json.

    Admins bypass project ownership via verify_project_access.
    """
    data = body.model_dump(exclude_unset=True)

    if "config_json" in data and data["config_json"] is not None:
        cfg = data["config_json"]
        if not isinstance(cfg, dict):
            raise HTTPException(status_code=400, detail="config_json must be an object")
        # File-source identifiers are stored as raw strings interpolated
        # into provider URLs, so we keep the byte-level pattern check
        # outside the source class. Source __init__ validates *shape*;
        # this defends against URL/path injection regardless of source.
        for key in ("folder_id", "drive_id"):
            value = cfg.get(key)
            if value is not None and not (isinstance(value, str) and _FOLDER_ID_RE.match(value)):
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"config_json.{key} is not a valid folder/drive identifier "
                        "(expected alphanumeric, '_', '-', or '!' up to 256 chars)"
                    ),
                )
        # The file-source `ingest` map encodes per-category modes that
        # the worker dispatches on at sync time. Source __init__ doesn't
        # validate this (it's a worker-side concept), so we check here
        # whenever the key is present. Non-file sources omit `ingest`
        # entirely; this branch is skipped for them.
        if "ingest" in cfg and cfg["ingest"] is not None:
            from backend.core.ingestion.categories import validate_ingest_config

            try:
                validate_ingest_config(cfg["ingest"])
            except ValueError as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"config_json.{exc}",
                ) from exc
        if "ingest_overrides" in cfg and cfg["ingest_overrides"] is not None:
            from backend.core.ingestion.categories import validate_ingest_overrides_config

            try:
                validate_ingest_overrides_config(cfg["ingest_overrides"])
            except ValueError as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"config_json.{exc}",
                ) from exc

    with get_session() as session:
        connector = _visible_connector_or_404(session, connector_id)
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

        validated_credentials = None
        # Schema-driven config validation. Validate the new config_json
        # directly against the source's documented config_schema. This
        # replaces the old hardcoded {folder_id, drive_id, ingest}
        # keyset that only accepted file-source patches, and avoids the
        # POST path's decrypt-and-instantiate trick (PATCH has no fresh
        # credentials to validate against, so trying to construct the
        # source here would couple credential health to config edits).
        if "config_json" in data and data["config_json"] is not None:
            source_cls, spec = connector_source(connector.connector_type)
            schema = spec.config_schema
            if connector.account_id is not None:
                # The picker stores display names with the selected resource IDs.
                # Names are metadata. The existing grant check still bounds the IDs.
                schema = {
                    **schema,
                    "properties": {
                        **schema.get("properties", {}),
                        "resource_labels": {
                            "type": "object",
                            "additionalProperties": {"type": "string"},
                        },
                    },
                }
            try:
                jsonschema.validate(data["config_json"], schema)
            except jsonschema.ValidationError as exc:
                # `exc.message` is concise and user-actionable
                # (e.g. "'host' is a required property"); the full
                # path/instance dump is verbose and not useful for the
                # admin UI.
                raise HTTPException(status_code=400, detail=exc.message) from exc
            # Enforce `additionalProperties: false` semantically. Source
            # specs don't all declare it (the documented schema subset
            # in spec.py predates strict mode), so jsonschema would
            # otherwise accept unknown keys and persist them into the
            # JSONB column. Reject them explicitly so config_json stays
            # bounded by the spec's documented contract.
            allowed_keys = set(schema.get("properties", {}))
            unknown = set(data["config_json"].keys()) - allowed_keys
            if unknown:
                raise HTTPException(
                    status_code=400,
                    detail=f"config_json: unknown keys {sorted(unknown)}",
                )

            # Semantic validation. JSON Schema only checks shape; each
            # Source's __init__ enforces the cross-field invariants the
            # schema can't (e.g. CoinGecko's "coin_ids must be a non-
            # empty list of strings"). Mirrors the POST path at
            # `create_connector_from_credentials` so save-time validation
            # is symmetric across create and edit.
            #
            # Contract: Source.__init__ MUST NOT perform I/O. It runs
            # synchronously inside this request and is called on every
            # successful PATCH. If a future Source needs network reach
            # to validate, route it through `check_connection()` and the
            # /preview endpoint instead.
            _apply_owner_choice(session, connector, data["config_json"], user)
            creds: dict[str, Any] | None
            try:
                from backend.core.connectors.security.grants import credentials_for_configuration

                creds = credentials_for_configuration(session, connector, data["config_json"], user)
            except InvalidToken:
                # LODGE_SECRET_KEY rotated since the row was written.
                # Skip semantic validation -- some sources (e.g.
                # OneDriveSource) raise RuntimeError when given empty
                # credentials, which would surface as a confusing 500
                # for an operator who is just editing config. Credential
                # rotation has its own endpoint (POST /credentials).
                creds = None
            if creds is not None:
                try:
                    source_cls(credentials=creds, config=data["config_json"])
                    validated_credentials = creds
                    account = (
                        session.get(ConnectorAccount, connector.account_id)
                        if connector.account_id
                        else None
                    )
                    if account is not None and account.status == "configuring":
                        account.resource_config = data["config_json"]
                        session.add(account)
                except ValueError as exc:
                    # CoinGeckoConfigError, PostgresConfigError, etc. all
                    # subclass ValueError. Source __init__ messages MUST NOT
                    # echo credential values (see test in POST path).
                    raise HTTPException(status_code=400, detail=str(exc)) from exc

        prev_status = connector.status

        # Forked here rather than on entry: every validation above this line
        # can still 4xx, and a request that is about to be rejected should not
        # have deep-copied the connector, inserted a working copy, flushed, and
        # written a branch-change row first. This is the last point before the
        # first mutation, which is also the first point the copy's identity is
        # consumed.
        connector = ensure_working_copy(
            session,
            connector,
            resource_kind=AssetKind.CONNECTOR.value,
            display_name=connector.display_name,
            actor_id=parse_actor(user),
        )

        apply_patch(connector, data, allowed_fields=_PATCH_ALLOWED_FIELDS)

        # A valid config edit resumes a connector blocked by its old error.
        recovery_audit: dict[str, Any] | None = None
        if "config_json" in data and data["config_json"] is not None and prev_status == "error":
            prior_error_kind = connector.last_error_kind
            resume_connector(session, connector)
            logger.info(
                "Cleared error state on connector %s after config edit by user %s",
                connector_id,
                user.user_id,
            )
            recovery_audit = {
                "connector_type": connector.connector_type,
                "project_id": str(connector.project_id),
                "prior_error_kind": prior_error_kind,
            }

        # A configure-later connector graduates to active once its required
        # config is present (no-auth sources) or its credentials are set
        # (credentialed sources, handled on the /credentials endpoint).
        _graduate_configured_connector(connector, credentials=validated_credentials)
        if connector.account_id and connector.status == "active":
            account = session.get(ConnectorAccount, connector.account_id)
            if account is not None and account.status == "configuring":
                account.status = "active"
                session.add(account)

        session.add(connector)
        session.commit()
        session.refresh(connector)
        result = connector_read(session, connector)

    # Audit on a fresh session so a rollback inside record_event() can't
    # detach the connector write above. Mirrors the credentials-rotation
    # audit pattern below.
    if recovery_audit is not None:
        with get_session() as audit_session:
            record_event(
                session=audit_session,
                event_type="connector.error.cleared",
                actor=user,
                target_type="connector",
                target_id=str(connector_id),
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
                details=recovery_audit,
            )

    return result
