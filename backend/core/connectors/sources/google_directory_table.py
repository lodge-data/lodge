"""Publish a complete staff snapshot through governed table transactions."""

import uuid

import pandas as pd
from fastapi import HTTPException
from sqlmodel import select

from backend.core.connectors.security.accounts import require_credential_release
from backend.core.connectors.service_state import in_service_clause
from backend.core.connectors.sources.google_directory import (
    SOURCE_PATH,
    TABLE_NAME,
    GoogleDirectoryError,
    table_row,
)
from backend.core.connectors.sources.tabular_sync import _connector_physical_name_hint
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig


def require_publication(source, session, connector) -> None:
    source.check_cancelled()
    current = session.exec(
        select(ConnectorConfig)
        .where(
            ConnectorConfig.id == connector.id,
            ConnectorConfig.project_id == connector.project_id,
            ConnectorConfig.tenant_id == connector.tenant_id,
            ConnectorConfig.connector_type == source.connector_type,
            in_service_clause(),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if current is None:
        raise GoogleDirectoryError("The connection is unavailable in this project.")
    if current.account_id is not None:
        session.exec(
            select(ConnectorAccount)
            .where(ConnectorAccount.id == current.account_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one_or_none()
    try:
        require_credential_release(
            session,
            current,
            actor_id=source.credentials.get("__lodge_actor_id"),
            background=bool(source.credentials.get("__lodge_background")),
            action="read",
        )
    except HTTPException as exc:
        raise GoogleDirectoryError(str(exc.detail)) from exc


def commit_staff(source, session_factory, connector) -> dict:
    columns = list(table_row({"id": ""}))
    frame = pd.DataFrame(source.rows, columns=columns)
    if frame.duplicated(subset=["id"]).any():
        raise GoogleDirectoryError("Google returned duplicate staff IDs; the table was preserved.")
    for column in columns:
        frame[column] = frame[column].astype(
            "boolean" if column in {"suspended", "archived"} else "string"
        )
    frame["__row_id"] = [str(uuid.uuid5(connector.id, row["id"])) for row in source.rows]

    def before_publish(session, table):
        # Use this transaction: a second connection's credential lock would
        # wait on the foreign-key lock held by the new table.
        require_publication(source, session, connector)
        table.pk_columns = ["id"]
        session.add(table)

    source.access_token()
    with session_factory() as session:
        table = create_table_from_dataframe(
            session=session,
            project_id=connector.project_id,
            display_name=TABLE_NAME,
            df=frame,
            source_filename=SOURCE_PATH,
            connector_config_id=connector.id,
            source_path=SOURCE_PATH,
            physical_name_hint=_connector_physical_name_hint(
                connector_id=str(connector.id), source_path=SOURCE_PATH, display_name=TABLE_NAME
            ),
            transaction_message="Google Workspace directory refresh",
            before_publish=before_publish,
        )
        return {
            "id": str(table.id),
            "rows": len(frame),
            "mode": "snapshot",
            "display_name": TABLE_NAME,
        }
