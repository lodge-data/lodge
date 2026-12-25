"""Request and response shapes for a model's editable source."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field, model_validator


class ModelSourceEntry(BaseModel):
    """A file of the base bundle the editor does not hold (weights, binaries, large files)."""

    path: str
    size_bytes: int


class ModelSourceRead(BaseModel):
    #: 0 means the model has no source draft yet.
    revision: int
    base_version_id: uuid.UUID | None
    files: dict[str, str]
    locked_entries: list[ModelSourceEntry]


class ModelSourceWrite(BaseModel):
    content: str
    expected_revision: int = Field(ge=0)


class ModelSourceStart(BaseModel):
    """Start (or restart) the draft from a version's bundle, or from the reference model."""

    version_id: uuid.UUID | None = None
    template: bool = False
    expected_revision: int = Field(ge=0)

    @model_validator(mode="after")
    def _one_origin(self) -> "ModelSourceStart":
        if (self.version_id is None) != self.template:
            raise ValueError("Start from either a version or the template")
        return self


class ModelSourceBuild(BaseModel):
    expected_revision: int = Field(ge=1)


__all__ = [
    "ModelSourceBuild",
    "ModelSourceEntry",
    "ModelSourceRead",
    "ModelSourceStart",
    "ModelSourceWrite",
]
