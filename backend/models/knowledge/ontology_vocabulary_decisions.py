"""Operator vocabulary decisions: the future training set for a learned binder.

One append-only row per bind/dismiss/promote decision, capturing the surface,
the operator's canonical target (or rejection), the resolver's ranked
candidates at decision time (hard negatives), and sample contexts. Raw
observation rows cannot hold this: they are replace-then-inserted on
re-extraction, and training labels must outlive that churn.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlalchemy import Column, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Index, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

DECISION_BIND = "bind"
DECISION_DISMISS = "dismiss"
DECISION_PROMOTE = "promote"


class OntologyVocabularyDecision(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    __tablename__ = "ontology_vocabulary_decisions"
    __table_args__ = (
        Index(
            "ix_ontology_vocab_decisions_project_kind",
            "project_id",
            "observation_kind",
            "surface_normalized",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    decision: str = Field(max_length=32)
    observation_kind: str = Field(max_length=64)
    surface_raw: str = Field(max_length=512)
    surface_normalized: str = Field(max_length=512)
    # NULL for dismiss.
    canonical_kind: Optional[str] = Field(default=None, max_length=32)
    canonical_name: Optional[str] = Field(default=None, max_length=128)
    observation_count: int = Field(default=0)
    document_count: int = Field(default=0)
    # The resolver's ranked candidates for a representative row at decision
    # time - the hard negatives a learned binder trains against.
    candidate_summary: list[Any] = Field(default_factory=list, sa_column=Column(JSONB))
    sample_contexts: list[str] = Field(default_factory=list, sa_column=Column(JSONB))
    extractor: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSONB))
    decided_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL")),
    )


__all__ = [
    "DECISION_BIND",
    "DECISION_DISMISS",
    "DECISION_PROMOTE",
    "OntologyVocabularyDecision",
]
