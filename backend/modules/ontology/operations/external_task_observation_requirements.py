"""Ontology-configured completion requirements for external observations."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.site_models import SpatialObservationEvidence
from backend.modules.ontology.operations.errors import OperationValidationError

MAX_OBSERVATION_REQUIREMENTS = 32
MAX_REQUIRED_OBSERVATIONS_PER_ENTITY = 10_000
MAX_REQUIRED_DISTINCT_OBSERVERS = 32
_REQUIREMENT_KEYS = frozenset(
    {
        "observed_role",
        "observer_role",
        "minimum_observations_per_entity",
        "minimum_distinct_observers",
        "allow_ambiguous_identity",
    }
)


@dataclass(frozen=True)
class ObservationRequirement:
    observed_role: str
    observer_role: str | None
    minimum_observations_per_entity: int
    minimum_distinct_observers: int
    allow_ambiguous_identity: bool


def parse_observation_requirements(
    config: dict[str, Any],
) -> tuple[ObservationRequirement, ...]:
    """Validate optional requirements against the configured resource roles."""

    raw_requirements = config.get("observation_requirements", [])
    if not isinstance(raw_requirements, list):
        raise OperationValidationError("external_task observation_requirements must be a list")
    if len(raw_requirements) > MAX_OBSERVATION_REQUIREMENTS:
        raise OperationValidationError(
            f"external_task supports at most {MAX_OBSERVATION_REQUIREMENTS} "
            "observation requirements"
        )
    role_names = {
        str(role.get("name"))
        for role in config.get("roles", [])
        if isinstance(role, dict) and isinstance(role.get("name"), str)
    }
    parsed: list[ObservationRequirement] = []
    identities: set[tuple[str, str | None]] = set()
    for index, raw in enumerate(raw_requirements):
        prefix = f"external_task observation_requirements[{index}]"
        if not isinstance(raw, dict):
            raise OperationValidationError(f"{prefix} must be an object")
        unknown = sorted(set(raw) - _REQUIREMENT_KEYS)
        if unknown:
            raise OperationValidationError(f"{prefix} has unsupported fields: {', '.join(unknown)}")
        observed_role = _configured_role(raw.get("observed_role"), role_names, prefix)
        observer_role = raw.get("observer_role")
        if observer_role is not None:
            observer_role = _configured_role(observer_role, role_names, prefix)
        identity = (observed_role, observer_role)
        if identity in identities:
            raise OperationValidationError(
                f"{prefix} duplicates the same observed and observer roles"
            )
        identities.add(identity)
        minimum_observations = _bounded_integer(
            raw.get("minimum_observations_per_entity", 1),
            minimum=1,
            maximum=MAX_REQUIRED_OBSERVATIONS_PER_ENTITY,
            label=f"{prefix}.minimum_observations_per_entity",
        )
        minimum_observers = _bounded_integer(
            raw.get("minimum_distinct_observers", 0),
            minimum=0,
            maximum=MAX_REQUIRED_DISTINCT_OBSERVERS,
            label=f"{prefix}.minimum_distinct_observers",
        )
        allow_ambiguous = raw.get("allow_ambiguous_identity", False)
        if not isinstance(allow_ambiguous, bool):
            raise OperationValidationError(f"{prefix}.allow_ambiguous_identity must be boolean")
        parsed.append(
            ObservationRequirement(
                observed_role=observed_role,
                observer_role=observer_role,
                minimum_observations_per_entity=minimum_observations,
                minimum_distinct_observers=minimum_observers,
                allow_ambiguous_identity=allow_ambiguous,
            )
        )
    return tuple(parsed)


def bind_observation_requirements(
    config: dict[str, Any],
    roles: dict[str, tuple[Entity, ...]],
) -> list[dict[str, Any]]:
    """Bind configured role names to the exact entities in this operation run."""

    return [
        {
            "observed_role": requirement.observed_role,
            "observed_entity_ids": [str(entity.id) for entity in roles[requirement.observed_role]],
            "observer_role": requirement.observer_role,
            "observer_entity_ids": (
                [str(entity.id) for entity in roles[requirement.observer_role]]
                if requirement.observer_role is not None
                else []
            ),
            "minimum_observations_per_entity": (requirement.minimum_observations_per_entity),
            "minimum_distinct_observers": requirement.minimum_distinct_observers,
            "allow_ambiguous_identity": requirement.allow_ambiguous_identity,
        }
        for requirement in parse_observation_requirements(config)
    ]


def audit_observation_requirements(
    session: Session,
    *,
    run: OntologyOperationRun,
    bound_requirements: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Audit requirements against evidence durably retained for this exact run."""

    if not bound_requirements:
        return []
    rows = list(
        session.exec(
            select(SpatialObservationEvidence)
            .where(col(SpatialObservationEvidence.source_operation_run_id) == run.id)
            .where(col(SpatialObservationEvidence.project_id) == run.project_id)
            .where(col(SpatialObservationEvidence.tenant_id) == run.tenant_id)
            .where(col(SpatialObservationEvidence.project_branch_id) == run.project_branch_id)
            .order_by(col(SpatialObservationEvidence.id))
        ).all()
    )
    audits: list[dict[str, Any]] = []
    for requirement in bound_requirements:
        allowed_observers = {uuid.UUID(value) for value in requirement["observer_entity_ids"]}
        entities = []
        for raw_entity_id in requirement["observed_entity_ids"]:
            entity_id = uuid.UUID(raw_entity_id)
            matches = [
                row
                for row in rows
                if _matches_entity(
                    row,
                    entity_id=entity_id,
                    allow_ambiguous=requirement["allow_ambiguous_identity"],
                )
                and (not allowed_observers or row.observer_entity_id in allowed_observers)
            ]
            distinct_observers = sorted(
                {
                    str(row.observer_entity_id)
                    for row in matches
                    if row.observer_entity_id is not None
                }
            )
            satisfied = (
                len(matches) >= requirement["minimum_observations_per_entity"]
                and len(distinct_observers) >= requirement["minimum_distinct_observers"]
            )
            entities.append(
                {
                    "entity_id": raw_entity_id,
                    "observation_count": len(matches),
                    "distinct_observer_entity_ids": distinct_observers,
                    "satisfied": satisfied,
                }
            )
        audits.append(
            {
                **requirement,
                "entities": entities,
                "satisfied": all(entity["satisfied"] for entity in entities),
            }
        )
    return audits


def enforce_observation_requirements(audits: list[dict[str, Any]]) -> None:
    failed = [audit for audit in audits if not audit["satisfied"]]
    if not failed:
        return
    roles = ", ".join(str(audit["observed_role"]) for audit in failed)
    raise OperationValidationError(
        f"external task completed without satisfying observation requirements for: {roles}"
    )


def _matches_entity(
    row: SpatialObservationEvidence,
    *,
    entity_id: uuid.UUID,
    allow_ambiguous: bool,
) -> bool:
    if row.resolved_entity_id == entity_id:
        return True
    if not allow_ambiguous or row.resolution_status != "ambiguous":
        return False
    return any(
        candidate.get("entity_id") == str(entity_id)
        for candidate in row.identity_candidates or []
        if isinstance(candidate, dict)
    )


def _configured_role(value: Any, role_names: set[str], prefix: str) -> str:
    if not isinstance(value, str) or value not in role_names:
        raise OperationValidationError(f"{prefix} must reference a configured role")
    return value


def _bounded_integer(value: Any, *, minimum: int, maximum: int, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise OperationValidationError(f"{label} must be an integer from {minimum} to {maximum}")
    return value


__all__ = [
    "audit_observation_requirements",
    "bind_observation_requirements",
    "enforce_observation_requirements",
    "parse_observation_requirements",
]
