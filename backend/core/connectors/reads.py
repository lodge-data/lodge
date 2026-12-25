"""API views of connections: who saved the key, input waiting for a pipeline, and
the files a Drive connection reads when it is narrowed to them one by one."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.models.connectors.configs import ConnectorConfig, ConnectorConfigRead


def connector_reads(
    session: Session, connectors: list[ConnectorConfig]
) -> dict[uuid.UUID, ConnectorConfigRead]:
    """Read views for a connector list, naming who saved each key in one query."""
    result = {
        connector.id: ConnectorConfigRead.model_validate(connector) for connector in connectors
    }
    from backend.core.connectors.sources.google_drive import reads_only_file_ids

    for connector in connectors:
        if connector.connector_type == "google_drive":
            result[connector.id].reads_only_file_ids = reads_only_file_ids(
                dict(connector.config_json or {})
            )
    from backend.modules.managed_pipelines.dispatch.connector_events import waiting_states

    for connector_id, waiting in waiting_states(session, connectors).items():
        view = result[connector_id]
        view.waiting_events = waiting.count
        view.waiting_events_capped = waiting.capped
        view.waiting_reason = waiting.reason  # type: ignore[assignment]
        view.waiting_pipeline_id = waiting.pipeline_id
    savers = {c.credentials_saved_by for c in connectors if c.credentials_saved_by}
    if not savers:
        return result
    from backend.models.access.users import User

    names = dict(
        session.exec(select(User.id, User.display_name).where(col(User.id).in_(savers))).all()
    )
    for connector in connectors:
        if connector.credentials_saved_by:
            result[connector.id].credentials_saved_by_name = names.get(
                connector.credentials_saved_by
            )
    return result


def connector_read(session: Session, connector: ConnectorConfig) -> ConnectorConfigRead:
    return connector_reads(session, [connector])[connector.id]
