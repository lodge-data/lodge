"""Validated manifest contracts for project artifact recovery."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG


class ProjectArtifactSpec(BaseModel):
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID] = None
    owner_id: Optional[uuid.UUID] = None
    name: str = Field(min_length=1, max_length=512)
    description: Optional[str] = Field(default=None, max_length=4096)
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    @model_validator(mode="after")
    def tenant_recovery_has_owner(self) -> "ProjectArtifactSpec":
        if self.tenant_id is not None and self.owner_id is None:
            raise ValueError("tenant-scoped project recovery requires owner_id")
        return self


class ConnectorArtifactSpec(BaseModel):
    id: uuid.UUID
    connector_type: str = Field(min_length=1, max_length=64)
    display_name: str = Field(default="", max_length=256)
    config_json: Optional[dict[str, Any]] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class FileArtifactSpec(BaseModel):
    id: uuid.UUID
    name: str = Field(min_length=1, max_length=1024)
    filename: str = Field(min_length=1, max_length=512)
    content_type: str = Field(default="application/octet-stream", max_length=256)
    size_bytes: int = Field(default=0, ge=0)
    blob_key: str = Field(min_length=1, max_length=1024)
    content_hash: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    metadata: Optional[dict[str, Any]] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    @field_validator("content_hash")
    @classmethod
    def normalize_content_hash(cls, value: str) -> str:
        return value.lower()


class DataTableColumnSpec(BaseModel):
    name: str = Field(min_length=1, max_length=512)
    type: str = Field(min_length=1, max_length=64)


class DataTableArtifactSpec(BaseModel):
    id: uuid.UUID
    display_name: str = Field(min_length=1, max_length=256)
    storage_format: Literal["iceberg", "native"] = "iceberg"
    metadata_location: Optional[str] = Field(default=None, min_length=1, max_length=4096)
    native_transaction_id: Optional[uuid.UUID] = None
    native_parquet_object_key: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=512,
    )
    native_committed_at: Optional[datetime] = None
    row_count: Optional[int] = Field(default=None, ge=0)
    size_bytes: Optional[int] = Field(default=None, ge=0)
    columns: Optional[list[DataTableColumnSpec]] = Field(default=None, min_length=1)
    source_filename: str = Field(default="", max_length=512)
    source_path: Optional[str] = Field(default=None, max_length=2048)
    connector_config_id: Optional[uuid.UUID] = None
    content_hash: Optional[str] = Field(default=None, max_length=64)
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    @field_validator("metadata_location")
    @classmethod
    def metadata_file_required(cls, value: str | None) -> str | None:
        if value is not None and not value.endswith(".metadata.json"):
            raise ValueError("metadata_location must identify an Iceberg .metadata.json file")
        return value

    @model_validator(mode="after")
    def storage_contract_complete(self) -> "DataTableArtifactSpec":
        if self.storage_format == STORAGE_FORMAT_ICEBERG:
            if self.metadata_location is None:
                raise ValueError("Iceberg recovery requires metadata_location")
            return self
        missing = [
            name
            for name, value in (
                ("native_transaction_id", self.native_transaction_id),
                ("native_parquet_object_key", self.native_parquet_object_key),
                ("native_committed_at", self.native_committed_at),
                ("row_count", self.row_count),
                ("size_bytes", self.size_bytes),
                ("columns", self.columns),
            )
            if value is None
        ]
        if missing:
            raise ValueError(f"native recovery requires {', '.join(missing)}")
        return self


class ProjectArtifactRecoveryManifest(BaseModel):
    version: int = Field(default=1)
    project: ProjectArtifactSpec
    connectors: list[ConnectorArtifactSpec] = Field(default_factory=list)
    files: list[FileArtifactSpec] = Field(default_factory=list)
    tables: list[DataTableArtifactSpec] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_artifact_ids(self) -> "ProjectArtifactRecoveryManifest":
        for label, values in (
            ("connector", self.connectors),
            ("file", self.files),
            ("table", self.tables),
        ):
            ids = [item.id for item in values]
            if len(ids) != len(set(ids)):
                raise ValueError(f"duplicate {label} id in recovery manifest")
        if self.version != 1:
            raise ValueError(f"unsupported recovery manifest version: {self.version}")
        return self


__all__ = [
    "ConnectorArtifactSpec",
    "DataTableArtifactSpec",
    "DataTableColumnSpec",
    "FileArtifactSpec",
    "ProjectArtifactRecoveryManifest",
    "ProjectArtifactSpec",
]
