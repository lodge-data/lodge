"""Certified immutable native-file identity positions for bounded source selection."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, Column, ForeignKey, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, UUIDMixin


class DataTableIdentityFileIndex(UUIDMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True):
    __tablename__ = "data_table_identity_file_indexes"
    __table_args__ = (
        Index(
            "uq_identity_file_scope",
            "datatable_id",
            "file_id",
            "identity_fingerprint",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "physical_rows >= 0 AND indexed_rows >= 0 AND invalid_rows >= 0",
            name="ck_identity_file_counts",
        ),
        CheckConstraint(
            "NOT complete OR indexed_rows + invalid_rows = physical_rows",
            name="ck_identity_file_complete",
        ),
    )
    project_id: uuid.UUID = Field(foreign_key="projects.id", ondelete="CASCADE")
    datatable_id: uuid.UUID = Field(foreign_key="data_tables.id", ondelete="CASCADE")
    file_id: uuid.UUID = Field(foreign_key="data_table_files.id", ondelete="CASCADE")
    parquet_object_key: str = Field(max_length=512)
    identity_fingerprint: str = Field(max_length=64)
    identity_configuration: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    builder_run_id: uuid.UUID | None = Field(
        default=None, foreign_key="tabular_ontology_materialization_runs.id", ondelete="SET NULL"
    )
    physical_rows: int = Field(sa_column=Column(BigInteger, nullable=False))
    indexed_rows: int = Field(default=0, sa_column=Column(BigInteger, nullable=False))
    invalid_rows: int = Field(default=0, sa_column=Column(BigInteger, nullable=False))
    complete: bool = Field(default=False)


class DataTableIdentityFilePosition(SQLModel, table=True):
    __tablename__ = "data_table_identity_file_positions"
    __table_args__ = (
        Index("ix_identity_file_key", "coverage_id", "row_key", "position"),
        CheckConstraint("position >= 0", name="ck_identity_file_position"),
    )
    coverage_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("data_table_identity_file_indexes.id", ondelete="CASCADE"), primary_key=True
        )
    )
    position: int = Field(sa_column=Column(BigInteger, primary_key=True))
    row_key: str = Field(max_length=64)
