"""Before-images for resumable mapping date repairs, owned by audited worker runs."""

import uuid

from sqlalchemy import Column, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlmodel import Field, SQLModel


class TabularOutputRepairBackup(SQLModel, table=True):
    __tablename__ = "tabular_output_repair_backups"

    run_id: uuid.UUID = Field(
        sa_column=Column(
            UUID(as_uuid=True),
            ForeignKey("tabular_ontology_materialization_runs.id", ondelete="CASCADE"),
            primary_key=True,
        )
    )
    bundle_id: uuid.UUID = Field(primary_key=True)
    before: dict = Field(sa_column=Column(JSONB, nullable=False))
