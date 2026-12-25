"""Validated public contracts for versioned model cards."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from backend.modules.modeling.bundle_archive import MAX_CARD_BYTES


class ModelAssetUpdate(BaseModel):
    expected_config_version: int | None = Field(default=None, ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=256)
    description: str | None = Field(default=None, max_length=20_000)
    training_spec: dict[str, Any] | None = None
    release_policy: dict[str, Any] | None = None

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value

    @model_validator(mode="after")
    def _require_change(self) -> "ModelAssetUpdate":
        if not self.model_fields_set - {"expected_config_version"}:
            raise ValueError("at least one field must be supplied")
        if "training_spec" in self.model_fields_set and self.training_spec is None:
            raise ValueError("training_spec must be an object")
        if "release_policy" in self.model_fields_set and self.release_policy is None:
            raise ValueError("release_policy must be an object")
        return self


class ModelCardWrite(BaseModel):
    model_version_id: uuid.UUID | None = None
    review_status: Literal["draft", "in_review", "approved"] = "draft"
    risk_rating: Literal["low", "medium", "high", "critical"] = "medium"
    summary: str = Field(min_length=1, max_length=20_000)
    intended_uses: list[str] = Field(default_factory=list, max_length=100)
    out_of_scope_uses: list[str] = Field(default_factory=list, max_length=100)
    limitations: list[str] = Field(default_factory=list, max_length=100)
    ethical_considerations: list[str] = Field(default_factory=list, max_length=100)
    owners: list[str] = Field(default_factory=list, max_length=100)
    review_notes: str | None = Field(default=None, max_length=20_000)
    tags: list[str] = Field(default_factory=list, max_length=100)
    documentation_markdown: str | None = Field(default=None)

    @field_validator("summary", "review_notes", "documentation_markdown")
    @classmethod
    def _strip_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("value must not be blank")
        return stripped

    @field_validator(
        "intended_uses",
        "out_of_scope_uses",
        "limitations",
        "ethical_considerations",
        "owners",
        "tags",
    )
    @classmethod
    def _normalize_lists(cls, values: list[str]) -> list[str]:
        normalized = [value.strip() for value in values]
        if any(not value for value in normalized):
            raise ValueError("list entries must not be blank")
        if len(normalized) != len(set(normalized)):
            raise ValueError("list entries must be unique")
        if any(len(value) > 2_000 for value in normalized):
            raise ValueError("list entries must not exceed 2,000 characters")
        return normalized

    @field_validator("documentation_markdown")
    @classmethod
    def _documentation_size(cls, value: str | None) -> str | None:
        # The same byte limit a bundle's MODEL_CARD.md has, so an imported card stays editable.
        if value is not None and len(value.encode("utf-8")) > MAX_CARD_BYTES:
            raise ValueError(f"documentation must not exceed {MAX_CARD_BYTES} bytes")
        return value


class ModelCardRead(ModelCardWrite):
    id: uuid.UUID | None
    model_id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: uuid.UUID | None
    revision: int
    evidence_snapshot: dict[str, Any]
    hf_metadata: dict[str, Any]
    readme_markdown: str
    created_by: uuid.UUID | None
    approved_by: uuid.UUID | None
    approved_at: datetime | None
    created_at: datetime | None
    updated_at: datetime | None

    model_config = {"from_attributes": True}


__all__ = ["ModelAssetUpdate", "ModelCardRead", "ModelCardWrite"]
