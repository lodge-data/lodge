"""List a database's tables, so a person can tick the ones to bring in."""

import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.connectors.security.key_reuse import reuse_saved_key
from backend.core.connectors.sources.postgres import PostgresSource
from backend.core.connectors.sources.postgres.errors import PostgresConfigError
from backend.core.connectors.sources.postgres.listing import list_tables
from backend.models.connectors.configs import ConnectorConfig

router = APIRouter()
logger = logging.getLogger(__name__)

_Name = Annotated[str, Field(min_length=1, max_length=255)]


class DatabaseTablesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID
    host: _Name
    port: int = Field(default=5432, ge=1, le=65535)
    database: _Name
    username: _Name
    password: str = Field(default="", max_length=1000, repr=False)
    #: Sign in with the password saved on this connection instead of typing one.
    reuse_credentials_from_connector_id: uuid.UUID | None = None


class DatabaseTableRead(BaseModel):
    schema_name: str
    name: str
    rows: int | None
    columns: list[str]
    can_sync: bool


class DatabaseTablesRead(BaseModel):
    tables: list[DatabaseTableRead]
    more: bool


def _refusal(exc: Exception) -> str:
    """What to try next, in words. The driver's text can name internal addresses."""

    if isinstance(exc, PostgresConfigError):
        return str(exc)
    text = str(exc).lower()
    if "password authentication failed" in text or "no password supplied" in text:
        return "The username or password is not right."
    if "does not exist" in text and "database" in text:
        return "There is no database with that name on this server."
    if "no pg_hba.conf entry" in text:
        return "The database refused this sign-in. Allow connections from Lodge, then try again."
    return "Lodge could not reach the database. Check the host and port, then try again."


@router.post("/database-tables", response_model=DatabaseTablesRead)
def list_database_tables(
    body: DatabaseTablesRequest, user: AuthUser = Depends(get_current_user)
) -> DatabaseTablesRead:
    """The tables a Postgres sign-in can read. Reads names and columns, never rows."""

    import psycopg2

    # A person setting up a connection, never an app or a key: the call dials an
    # address the caller names.
    if user.granted_scopes is not None or user.principal_kind != "user":
        raise HTTPException(403, "Sign in to choose tables")
    password = body.password
    with get_session() as session:
        project = verify_project_access(
            session, body.project_id, user, capability="asset.write.content"
        )
        verify_project_export_controls(
            session, body.project_id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        if body.reuse_credentials_from_connector_id is not None:
            source_id = body.reuse_credentials_from_connector_id
            saved = session.get(ConnectorConfig, source_id)
            config = dict(saved.config_json or {}) if saved is not None else {}
            credentials, _account = reuse_saved_key(
                session,
                project=project,
                source_id=source_id,
                connector_type=PostgresSource.connector_type,
                user=user,
                config=config,
            )
            # A saved password goes only to the server it was saved for.
            if (config.get("host"), int(config.get("port") or 5432)) != (body.host, body.port):
                raise HTTPException(
                    422, "The saved password is for another server. Type the password instead."
                )
            password = str(credentials.get("password") or "")
    try:
        tables, more = list_tables(
            body.model_dump(include={"host", "port", "database", "username"}), password
        )
    except (psycopg2.Error, PostgresConfigError, UnicodeError) as exc:
        logger.info("Database table listing refused: %s", type(exc).__name__)
        raise HTTPException(422, _refusal(exc)) from exc
    return DatabaseTablesRead(
        tables=[
            DatabaseTableRead(
                schema_name=table.schema,
                name=table.name,
                rows=table.rows,
                columns=table.columns,
                can_sync=table.can_sync,
            )
            for table in tables
        ],
        more=more,
    )
