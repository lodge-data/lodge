"""Request models for entity-resolution run administration."""

from __future__ import annotations

import uuid
from typing import Optional

from pydantic import BaseModel, Field, model_validator


def disabled_contract_detail(entity_type_name: str) -> str:
    """Why a run against a disabled contract is refused, and how to enable one."""

    return (
        f"Resolution for {entity_type_name!r} is disabled, so a run would consider no "
        "candidate pairs. Lodge creates disabled contracts for types without a built-in "
        "hard identifier namespace. Create a contract with POST "
        "/api/admin/entity-resolution-contracts: strategy deterministic_only with "
        "hard_identifier_namespaces, or probabilistic_auto with "
        'splink_blocking_config.blocking_rules ["canonical_name_normalized", '
        '"name_trigram"] when no embedder is configured. Then start the run with its '
        "contract_id."
    )


class EntityResolutionRunCreate(BaseModel):
    project_id: uuid.UUID
    contract_id: Optional[uuid.UUID] = None
    entity_type_name: Optional[str] = Field(default=None, max_length=64)
    apply_auto_merge: bool = Field(
        default=False,
        description=(
            "Apply the run's auto-merge decisions. False (the default) records them as "
            "proposed decisions for review without merging any entity."
        ),
    )
    run_to_convergence: bool = True
    restart_project_from_source: bool = False
    restart_confirmation: Optional[str] = Field(default=None, max_length=64)
    discard_human_decisions: Optional[int] = Field(
        default=None,
        ge=0,
        description=(
            "A restart keeps every person's merge and cannot-link. To discard them as "
            "well, state their exact current count. A different count is refused with "
            "409 naming the current one."
        ),
    )

    target_project_id: Optional[uuid.UUID] = Field(
        default=None,
        description=(
            "Match this project's records to records of another project of your "
            "organization instead of to each other. Needs link_relationship_type. A match "
            "is never a merge: it becomes a link of that type from this project's record "
            "to the other project's record (auto-applied when apply_auto_merge is true), "
            "and uncertain pairs go to this project's review queue. The run matches readable "
            "records on the source branch against readable records on the target project’s Main "
            "in one pass."
        ),
    )
    link_relationship_type: Optional[str] = Field(
        default=None,
        max_length=64,
        description=(
            "The active relationship type of this project that records a cross-project "
            "match. Its source side must be the run's entity type in this project and its "
            "target side must name target_project_id; its target entity type is the type "
            "matched there."
        ),
    )

    @model_validator(mode="after")
    def validate_restart_mode(self) -> "EntityResolutionRunCreate":
        if (self.target_project_id is None) != (self.link_relationship_type is None):
            raise ValueError("target_project_id and link_relationship_type go together")
        if self.target_project_id is not None and self.restart_project_from_source:
            raise ValueError("a cross-project run cannot restart the project from source")
        if self.restart_project_from_source and not (
            self.apply_auto_merge and self.run_to_convergence
        ):
            raise ValueError(
                "restart_project_from_source requires apply_auto_merge and run_to_convergence"
            )
        if self.restart_project_from_source and self.restart_confirmation != (
            "RESET_ALL_PROJECT_RESOLUTION_STATE"
        ):
            raise ValueError(
                "restart_project_from_source requires restart_confirmation="
                "RESET_ALL_PROJECT_RESOLUTION_STATE"
            )
        if self.discard_human_decisions is not None and not self.restart_project_from_source:
            raise ValueError("discard_human_decisions applies only to restart_project_from_source")
        return self


class EntityResolutionRunResume(BaseModel):
    embedding_reservoir_ceiling: int = Field(ge=1, le=2000)
