"""Connector configuration model: credentials, settings, and last sync health."""

import uuid
from datetime import datetime
from typing import Literal, Optional

from sqlalchemy import Column, ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin
from backend.models.connectors.accounts import ConnectorAccount  # noqa: F401


class ConnectorConfig(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "connector_configs"

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="project_branches.id",
        index=True,
    )
    account_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("connector_accounts.id", ondelete="RESTRICT"), index=True),
    )
    # Who saved the key a source holds itself (no reusable login). NULL when
    # it was saved before this was recorded, or the source needs no sign-in.
    credentials_saved_by: Optional[uuid.UUID] = Field(default=None)
    # The account the key this source holds itself belongs to (see
    # ConnectorAccount.provider_login), recorded when the key is replaced.
    provider_subject: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    provider_login: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    previous_provider_login: Optional[str] = Field(
        default=None, sa_column=Column(Text, nullable=True)
    )
    connector_type: str = Field(max_length=64)  # "google_drive"
    display_name: str = Field(max_length=256, default="")
    credentials_encrypted: str = Field(sa_column=Column(Text))
    config_json: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    last_sync_at: Optional[datetime] = Field(default=None)
    status: str = Field(default="active", max_length=32)  # active, error, disconnected
    # A connection never schedules itself: pipelines decide when it syncs.
    consecutive_failures: int = Field(default=0)
    # The provider asked for no request before this time (its retry-after).
    # Pipelines that sync this connection wait for it; cleared on success.
    retry_not_before: Optional[datetime] = Field(default=None)
    last_error_at: Optional[datetime] = Field(default=None)
    last_error_kind: Optional[str] = Field(default=None, max_length=64)
    # Snapshot of `IngestionJob.result_details` from the most recent
    # sync (manual or scheduled). Carries the reconciliation dict
    # (renamed/moved/restored/etc.) and any source-finalize details
    # so the admin UI can surface conflicts without a separate jobs
    # query — `IngestionJob` has no FK back to ConnectorConfig.
    last_sync_summary: Optional[dict] = Field(default=None, sa_column=Column(JSONB))


class ConnectorConfigRead(SQLModel):
    id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: Optional[uuid.UUID] = None
    account_id: Optional[uuid.UUID] = None
    credentials_saved_by: Optional[uuid.UUID] = None
    #: Display name of credentials_saved_by, filled by list reads.
    credentials_saved_by_name: Optional[str] = None
    #: The account the key this source holds itself belongs to, when recorded.
    provider_login: Optional[str] = None
    #: The account that key belonged to before its owner switched it.
    previous_provider_login: Optional[str] = None
    connector_type: str
    display_name: str
    config_json: Optional[dict] = None
    last_sync_at: Optional[datetime] = None
    status: str
    consecutive_failures: int
    last_error_at: Optional[datetime] = None
    last_error_kind: Optional[str] = None
    last_sync_summary: Optional[dict] = None
    #: Received input (webhook events, or machine messages for a live source)
    #: that no running pipeline reads yet. Zero when a pipeline reads it.
    waiting_events: int = Field(
        default=0,
        description=(
            "Events this connection received that wait because no running pipeline "
            "reads them. A connection never syncs on its own: create or resume a "
            "pipeline whose sync step uses it."
        ),
    )
    waiting_events_capped: bool = Field(
        default=False, description="True when there are more waiting events than counted."
    )
    waiting_reason: Optional[Literal["no_listener", "listener_paused"]] = Field(
        default=None,
        description=(
            "no_listener: no pipeline listens for this connection's input; "
            "listener_paused: the pipeline that listens has its automatic starts paused."
        ),
    )
    waiting_pipeline_id: Optional[uuid.UUID] = Field(
        default=None, description="The paused pipeline that would read the waiting events."
    )
    reads_only_file_ids: list[str] = Field(
        default_factory=list,
        description=(
            "Google Drive only: when the connection names no folder or file but turns "
            "files on one by one in ingest_overrides, the ids of the only files its syncs "
            "read. Empty when it names its folders or files, or reads everything."
        ),
    )
    created_at: datetime
    updated_at: datetime
    # credentials_encrypted is intentionally excluded
