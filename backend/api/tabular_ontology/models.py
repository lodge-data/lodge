"""Pydantic schemas for tabular ontology API routes."""

from __future__ import annotations

import uuid
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, model_validator


class ProposalCreate(BaseModel):
    datatable_id: uuid.UUID
    refresh_profile: bool = False
    # Opt-in LLM-backed proposer. False keeps the deterministic rule
    # behaviour (no network call, no agent dependency); True attempts
    # the LLM. By default the historical endpoint falls back to rules
    # on failure; strict UI flows set require_llm=True so an AI action
    # either returns an AI proposal or fails visibly.
    use_llm: bool = False
    require_llm: bool = False


class MappingCreate(BaseModel):
    datatable_id: uuid.UUID
    mapping_config: dict[str, Any]


class ProposalPatch(BaseModel):
    title: Optional[str] = Field(default=None, max_length=256)
    proposal: Optional[dict[str, Any]] = None
    mapping_config: Optional[dict[str, Any]] = None
    status: Optional[str] = Field(default=None, max_length=32)


class ProposalApprove(BaseModel):
    mapping_config: Optional[dict[str, Any]] = None
    allow_stale_schema: bool = False


class MaterializeBody(BaseModel):
    allow_stale_schema: bool = False
    # Inferred relationships may invoke a model over project-wide candidate
    # pairs. Keep deterministic table projection fast unless the operator
    # explicitly requests that separate compute.
    include_inferred_relationships: bool = False
    # Rebuild graph state even when the latest clean run already consumed this
    # exact mapping and source transaction. Intended for explicit repair only.
    force_rebuild: bool = False
    # Keep the latest completed run's entities and re-resolve only the
    # mapping's relationships, after its targets changed (a target mapping
    # rematerialized, a merge repaired their contributions). Minutes where a
    # rebuild takes hours; requires an unchanged source, mapping and schema.
    relationship_refresh: bool = False

    @model_validator(mode="after")
    def _one_kind_of_run(self) -> "MaterializeBody":
        if self.relationship_refresh and (
            self.force_rebuild or self.include_inferred_relationships
        ):
            raise ValueError(
                "relationship_refresh cannot be combined with force_rebuild or "
                "inferred relationships"
            )
        return self


class MappingPurgeBody(BaseModel):
    """Queue a mapping-output preview or confirmed destructive purge.

    ``scope`` ``all`` removes every output only this mapping supports.
    ``links`` removes only the relationships only this mapping supports and
    leaves its records, their sources and their history in place.
    """

    dry_run: bool = True
    scope: Literal["all", "links"] = "all"
    confirm_mapping_name: Optional[str] = Field(default=None, max_length=256)
    preview_run_id: Optional[uuid.UUID] = None


class MappingRetireBody(BaseModel):
    """Retire an active mapping; its outputs stay until a purge run removes them."""

    confirm_mapping_name: str = Field(max_length=256)


class AggregationOption(BaseModel):
    """One row of the aggregation choice card.

    ``predicted_entity_count`` is the number of Entity rows the
    materializer would create. ``required_fields`` lists the additional
    ``mapping_config`` keys the operator must fill in for this mode to
    validate (e.g. ``latest_recency_column`` for latest_per_identity).
    """

    aggregation: str
    label: str
    description: str
    predicted_entity_count: int
    required_fields: list[str]


class AggregationOptions(BaseModel):
    row_count: int
    distinct_identity_count: Optional[int] = None
    options: list[AggregationOption]
    recommended: str
    recommended_reason: str
    connector_display_name: Optional[str] = None


class IdentifierTargetNamespace(BaseModel):
    """A namespace a relationship may resolve its targets of one kind by."""

    name: str
    display_name: str
