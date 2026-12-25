"""Response schemas for the project function routes.

The routes keep serving the dicts ``_function_read`` and the dry-run handler
build (see ``backend/api/response_docs.py`` for why these are documented
rather than enforced); ``test_function_response_schemas`` checks the declared
fields against real responses.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from backend.api.response_docs import OpenResponse


class FunctionPackageRequest(OpenResponse):
    """An access request for one package a function's source imports."""

    id: uuid.UUID
    package_name: str
    version_specifier: str | None
    status: str = Field(description='"requested", "approved", or "denied".')
    reviewed_by: uuid.UUID | None
    reviewed_at: datetime | None


class ProjectFunction(OpenResponse):
    """A project function: its contract, source, and package access state."""

    id: uuid.UUID = Field(
        description="On a checked-out branch, edits fork the function and return the copy's id."
    )
    name: str
    description: str | None
    settings_schema: dict[str, Any]
    input_schema: list[dict[str, Any]]
    output_schema: list[dict[str, Any]]
    package_requirements: list[str]
    package_requests: list[FunctionPackageRequest] = Field(
        description="Access requests matching package_requirements, in requirement order."
    )
    source_code: str
    created_at: datetime
    updated_at: datetime


class FunctionDryRunOutput(OpenResponse):
    """One output the function emitted; the remaining keys are function-authored."""

    asset_kind: str
    rows: list[dict[str, Any]] | None = None


class FunctionDryRunManifest(OpenResponse):
    """The manifest the sandboxed run produced, otherwise unchanged."""

    outputs: list[FunctionDryRunOutput]


class FunctionDryRun(OpenResponse):
    function_id: uuid.UUID
    dry_run: bool = Field(description="Always true.")
    materialized: bool = Field(description="Always false: a dry run writes nothing.")
    manifest: FunctionDryRunManifest


class FunctionDryRunRequest(BaseModel):
    source_code: str | None = None
    settings: dict[str, Any] = Field(default_factory=dict)
    inputs: list[dict[str, Any]] = Field(default_factory=list)


__all__ = [
    "FunctionDryRun",
    "FunctionDryRunManifest",
    "FunctionDryRunOutput",
    "FunctionDryRunRequest",
    "FunctionPackageRequest",
    "ProjectFunction",
]
