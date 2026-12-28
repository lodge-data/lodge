"""Pydantic schemas for transform create, update, and read payloads."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import computed_field, field_validator, model_validator
from sqlmodel import Field, SQLModel

from backend.models.transforms.storage import TransformKind, TransformOperationKind
from backend.models.transforms.validation import (
    _normalize_operation_contract,
    _validate_inputs,
    _validate_kind,
    _validate_operation_config,
    _validate_operation_kind,
    _validate_python_source,
    _validate_schedule_cron,
    _validate_source_code,
    transform_source_warnings,
)


class TransformCreate(SQLModel):
    project_id: uuid.UUID
    display_name: str = Field(min_length=1, max_length=256)
    description: Optional[str] = Field(default=None, max_length=4096)
    kind: str = Field(max_length=32)
    operation_kind: str = Field(default=TransformOperationKind.CODE.value, max_length=64)
    operation_config: dict[str, Any] = Field(default_factory=dict)
    source_code: str = Field(default="")
    inputs: list[dict[str, Any]] = Field(default_factory=list)
    schedule_cron: Optional[str] = Field(default=None, max_length=128)
    auto_rerun_on_upstream: bool = Field(default=False)

    @field_validator("display_name")
    @classmethod
    def _normalize_display_name(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("display_name must not be empty")
        return trimmed

    @field_validator("description")
    @classmethod
    def _normalize_description(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None

    @field_validator("kind")
    @classmethod
    def _check_kind(cls, value: str) -> str:
        return _validate_kind(value)

    @field_validator("operation_kind")
    @classmethod
    def _check_operation_kind(cls, value: str) -> str:
        return _validate_operation_kind(value)

    @field_validator("operation_config")
    @classmethod
    def _check_operation_config(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _validate_operation_config(value)

    @field_validator("source_code")
    @classmethod
    def _check_source_code(cls, value: str) -> str:
        return _validate_source_code(value)

    @field_validator("inputs")
    @classmethod
    def _check_inputs(cls, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return _validate_inputs(value)

    @field_validator("schedule_cron")
    @classmethod
    def _check_schedule_cron(cls, value: Optional[str]) -> Optional[str]:
        return _validate_schedule_cron(value)

    @model_validator(mode="after")
    def _check_kind_operation_contract(self) -> "TransformCreate":
        self.operation_config = _normalize_operation_contract(
            kind=self.kind,
            operation_kind=self.operation_kind,
            operation_config=self.operation_config,
        )
        if self.kind == TransformKind.PYTHON.value and self.source_code:
            _validate_python_source(self.source_code)
        return self


class TransformUpdate(SQLModel):
    """Partial-update payload."""

    display_name: Optional[str] = Field(default=None, min_length=1, max_length=256)
    description: Optional[str] = Field(default=None, max_length=4096)
    operation_kind: Optional[str] = Field(default=None, max_length=64)
    operation_config: Optional[dict[str, Any]] = Field(default=None)
    source_code: Optional[str] = Field(default=None)
    inputs: Optional[list[dict[str, Any]]] = Field(default=None)
    schedule_cron: Optional[str] = Field(default=None, max_length=128)
    auto_rerun_on_upstream: Optional[bool] = Field(default=None)

    @field_validator("schedule_cron")
    @classmethod
    def _check_schedule_cron(cls, value: Optional[str]) -> Optional[str]:
        return _validate_schedule_cron(value)

    @field_validator("display_name")
    @classmethod
    def _normalize_display_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("display_name must not be empty")
        return trimmed

    @field_validator("description")
    @classmethod
    def _normalize_description(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None

    @field_validator("source_code")
    @classmethod
    def _check_source_code(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return _validate_source_code(value)

    @field_validator("operation_kind")
    @classmethod
    def _check_operation_kind(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return _validate_operation_kind(value)

    @field_validator("operation_config")
    @classmethod
    def _check_operation_config(cls, value: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if value is None:
            return None
        return _validate_operation_config(value)

    @field_validator("inputs")
    @classmethod
    def _check_inputs(cls, value: Optional[list[dict[str, Any]]]) -> Optional[list[dict[str, Any]]]:
        if value is None:
            return None
        return _validate_inputs(value)


class TransformRead(SQLModel):
    model_config = {"from_attributes": True}

    schedule_cron: Optional[str] = None
    auto_rerun_on_upstream: bool = False
    last_run_at: Optional[datetime] = None
    published_version_id: Optional[uuid.UUID] = None
    published_at: Optional[datetime] = None
    published_by: Optional[uuid.UUID] = None

    id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: Optional[uuid.UUID] = None
    display_name: str
    description: Optional[str]
    kind: str
    operation_kind: str = TransformOperationKind.CODE.value
    operation_config: dict[str, Any] = Field(default_factory=dict)
    source_code: str
    inputs: list[dict[str, Any]]
    output_asset_kind: Optional[str]
    output_asset_id: Optional[uuid.UUID]
    version: int
    created_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime
    archived_at: Optional[datetime]

    @computed_field(  # type: ignore[prop-decorator]
        description=(
            "Problems that do not stop the transform from saving or running. Python code "
            "that never returns `__lodge_row_sources` is listed here: its values cannot be "
            "traced to the rows they came from. Fix the code with `update_transform`."
        )
    )
    @property
    def warnings(self) -> list[str]:
        return transform_source_warnings(
            kind=self.kind, source_code=self.source_code, inputs=self.inputs
        )
