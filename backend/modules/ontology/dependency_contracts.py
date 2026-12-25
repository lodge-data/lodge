"""Bounded, declarative typed dependency traversal contracts."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.core.network.projections.layer_scope import GraphLayer


class DependencyRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: str = Field(min_length=1, max_length=64)
    relationship_type: str = Field(min_length=1, max_length=200)
    direction: Literal["inbound", "outbound"]
    next_state: str = Field(min_length=1, max_length=64)
    entity_types: list[str] = Field(default_factory=list, max_length=16)


class DependencyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entity_ids: list[uuid.UUID] = Field(min_length=1, max_length=32)
    start_state: str = Field(default="root", min_length=1, max_length=64)
    rules: list[DependencyRule] = Field(min_length=1, max_length=64)
    layer: GraphLayer = GraphLayer.ALL
    max_nodes: int = Field(default=5000, ge=1, le=10000)
    max_edges: int = Field(default=10000, ge=1, le=20000)
    max_hops: int = Field(default=24, ge=1, le=32)
    include_type_dependents: bool = Field(
        default=False,
        description=(
            "Also list, for each entity type of the requested project that the result "
            "reaches, the relationship types and mappings of other projects that use it."
        ),
    )

    @model_validator(mode="after")
    def bounded_states(self) -> DependencyRequest:
        states = (
            {self.start_state} | {r.state for r in self.rules} | {r.next_state for r in self.rules}
        )
        if len(states) > 32:
            raise ValueError("At most 32 traversal states are allowed")
        if not any(r.state == self.start_state for r in self.rules):
            raise ValueError("The start state must have a traversal rule")
        if any(not value or len(value) > 200 for r in self.rules for value in r.entity_types):
            raise ValueError("Entity type names must contain 1 to 200 characters")
        return self
