"""Durable, cancellable work that reads a whole model code bundle.

Registering a bundle, starting a draft from a version's bundle, and building a version from a
draft each copy, hash or unpack a bundle of up to ``model_bundle_max_bytes``. That outlives an
HTTP request, so each runs as one of these jobs on the ``modeling`` worker queue.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Column, ForeignKey, Index, SmallInteger, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.core.runtime import (
    RunLeaseMixin,
    RunStatusVocabulary,
    run_dispatch_activity_index,
    run_lease_activity_index,
)
from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

MODEL_BUNDLE_JOB_STATUSES = RunStatusVocabulary(
    queued=("queued",),
    running="running",
    stalled="stalled",
    failed="failed",
    terminal=("succeeded", "failed", "cancelled"),
)

#: Copy a project file's bundle into the model and record it as a candidate version.
REGISTER_FILE = "register_file"
#: Replace the model's draft source with a version's bundle files or the template.
START_SOURCE = "start_source"
#: Pack the draft over its base bundle and record the result as a candidate version.
BUILD_SOURCE = "build_source"
MODEL_BUNDLE_OPERATIONS = (REGISTER_FILE, START_SOURCE, BUILD_SOURCE)


class ModelBundleJob(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, RunLeaseMixin, SQLModel, table=True
):
    __tablename__ = "model_bundle_jobs"
    __table_args__ = (
        run_lease_activity_index("model_bundle_jobs", MODEL_BUNDLE_JOB_STATUSES),
        run_dispatch_activity_index("model_bundle_jobs", MODEL_BUNDLE_JOB_STATUSES),
        Index("ix_model_bundle_jobs_model_created", "model_id", "created_at"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    model_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("model_assets.id", ondelete="CASCADE"), nullable=False)
    )
    requested_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    )
    operation: str = Field(max_length=32)
    #: The operation's pinned inputs, fixed when the job is queued.
    request: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    status: str = Field(default="queued", max_length=32)
    phase: str = Field(default="Waiting for a worker", max_length=128)
    #: ``model_version_id`` for a registration or build, ``source_revision`` for a start.
    result: dict[str, Any] | None = Field(default=None, sa_column=Column(JSONB(none_as_null=True)))
    error: str | None = Field(default=None, sa_column=Column(Text))
    #: The stable rejection code and the HTTP status the request would have answered with.
    error_code: str | None = Field(default=None, max_length=64)
    error_status: int | None = Field(default=None, sa_column=Column(SmallInteger))
    cancel_requested_at: datetime | None = Field(default=None)
    completed_at: datetime | None = Field(default=None)


__all__ = [
    "BUILD_SOURCE",
    "MODEL_BUNDLE_JOB_STATUSES",
    "MODEL_BUNDLE_OPERATIONS",
    "REGISTER_FILE",
    "START_SOURCE",
    "ModelBundleJob",
]
