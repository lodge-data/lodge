"""Personal presentation preferences for the project Ontology Studio."""

from __future__ import annotations

import uuid

from sqlalchemy import CheckConstraint, Column, ForeignKey, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class OntologyStudioView(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "ontology_studio_views"
    __table_args__ = (
        CheckConstraint(
            "jsonb_typeof(settings_json)='object'", name="ck_ontology_studio_view_object"
        ),
        Index(
            "uq_ontology_studio_view_scope",
            "project_id",
            "user_id",
            text("coalesce(branch_id,'00000000-0000-0000-0000-000000000000'::uuid)"),
            unique=True,
        ),
    )
    tenant_id: uuid.UUID | None = Field(default=None)
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    user_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    )
    branch_id: uuid.UUID | None = Field(
        default=None, sa_column=Column(ForeignKey("project_branches.id", ondelete="CASCADE"))
    )
    settings_json: dict = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, server_default="{}")
    )
