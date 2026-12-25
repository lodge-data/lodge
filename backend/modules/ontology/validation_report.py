"""Structured ontology validation report.

The per-write validators (``entity_types.parent_type_validation``,
``relationship_types`` endpoint checks, operation-run state checks) reject
bad writes one at a time, but nothing audits the ontology as a whole:
types deprecated after a relationship referenced them, operation types
whose target lost its operational states, or parent chains broken by a
later edit. This module walks the full vocabulary and returns every
violation as a structured issue so the Ontology workspace (and the agent)
can show a single "is my DAG sound" report.

Severity contract: ``error`` means the write-path validators would reject
the referenced definition if it were re-submitted today (the invariant is
broken); ``warning`` means the definition still functions but references
a deprecated neighbor and will break on the next hard edit.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any, Optional

from sqlmodel import Session

from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.base import utcnow
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_WORLD,
    EntityTypeDefinition,
)
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITIES,
    ENTITY_TYPE_WILDCARD,
)
from backend.modules.ontology.entity_types import list_type_definitions
from backend.modules.ontology.operations import list_operation_types
from backend.modules.ontology.operations.effect_shapes import moves_target_state
from backend.modules.ontology.operations.object_state import state_names
from backend.modules.ontology.operations.run_validation import names_target_states
from backend.modules.ontology.relationship_types import list_relationship_types

# Parent-chain walk bound. Mirrors the identity-resolution walker's
# guard: a legal chain is never remotely this deep, so hitting the bound
# means a pre-existing cycle that must be reported, not looped on.
_MAX_PARENT_DEPTH = 64


def _issue(
    *,
    severity: str,
    code: str,
    kind: str,
    subject: str,
    detail: str,
) -> dict[str, str]:
    return {
        "severity": severity,
        "code": code,
        "kind": kind,
        "subject": subject,
        "detail": detail,
    }


def _entity_type_issues(
    active: dict[str, EntityTypeDefinition],
    deprecated: dict[str, EntityTypeDefinition],
) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    for row in active.values():
        parent = row.parent_type
        if not parent:
            continue
        if parent not in active:
            if parent in deprecated:
                issues.append(
                    _issue(
                        severity="error",
                        code="parent_deprecated",
                        kind="entity_type",
                        subject=row.name,
                        detail=(
                            f"parent_type {parent!r} is deprecated; re-parent "
                            f"{row.name!r} or undeprecate the parent"
                        ),
                    )
                )
            else:
                issues.append(
                    _issue(
                        severity="error",
                        code="parent_missing",
                        kind="entity_type",
                        subject=row.name,
                        detail=f"parent_type {parent!r} does not exist in this project",
                    )
                )
            continue
        parent_row = active[parent]
        if parent_row.stratum != row.stratum:
            issues.append(
                _issue(
                    severity="error",
                    code="parent_stratum_mismatch",
                    kind="entity_type",
                    subject=row.name,
                    detail=(
                        f"parent_type {parent!r} is in stratum {parent_row.stratum!r} "
                        f"but {row.name!r} is in stratum {row.stratum!r}"
                    ),
                )
            )
        cycle = _parent_cycle(row, active)
        if cycle is not None:
            issues.append(
                _issue(
                    severity="error",
                    code="parent_cycle",
                    kind="entity_type",
                    subject=row.name,
                    detail="parent chain revisits " + " -> ".join(cycle),
                )
            )
    return issues


def _parent_cycle(
    row: EntityTypeDefinition,
    active: dict[str, EntityTypeDefinition],
) -> Optional[list[str]]:
    """Return the walked chain if ``row``'s parent chain cycles, else None."""
    chain = [row.name]
    seen = {row.name}
    current = row.parent_type
    depth = 0
    while current is not None and depth < _MAX_PARENT_DEPTH:
        chain.append(current)
        if current in seen:
            return chain
        seen.add(current)
        parent_row = active.get(current)
        current = parent_row.parent_type if parent_row is not None else None
        depth += 1
    if current is not None:
        return chain
    return None


_KindRegistry = tuple[dict[str, EntityTypeDefinition], dict[str, EntityTypeDefinition]]


def _kind_registry(entity_types: list[EntityTypeDefinition]) -> _KindRegistry:
    """The active and deprecated kinds of one project, by name."""

    active = {row.name: row for row in entity_types if row.deprecated_at is None}
    deprecated = {row.name: row for row in entity_types if row.deprecated_at is not None}
    return active, deprecated


def _relationship_type_issues(
    relationship_types: list[Any],
    kinds_of: Callable[[Optional[uuid.UUID]], _KindRegistry],
) -> list[dict[str, str]]:
    """Endpoint and cardinality problems of each active link kind.

    ``kinds_of`` answers the kinds of the project a side names, or of this
    project for a side that names none.
    """
    issues: list[dict[str, str]] = []
    for rel in relationship_types:
        if rel.deprecated_at is not None:
            continue
        for side, endpoint, side_project_id in (
            ("from", rel.from_entity_type, rel.from_type_project_id),
            ("to", rel.to_entity_type, rel.to_type_project_id),
        ):
            if endpoint == ENTITY_TYPE_WILDCARD:
                continue
            active, deprecated = kinds_of(side_project_id)
            if endpoint in active:
                continue
            if endpoint in deprecated:
                issues.append(
                    _issue(
                        severity="warning",
                        code="endpoint_deprecated",
                        kind="relationship_type",
                        subject=rel.name,
                        detail=(
                            f"{side}_entity_type {endpoint!r} is deprecated; "
                            "new edges of this type can no longer bind"
                        ),
                    )
                )
            else:
                issues.append(
                    _issue(
                        severity="error",
                        code="endpoint_missing",
                        kind="relationship_type",
                        subject=rel.name,
                        detail=(
                            f"{side}_entity_type {endpoint!r} does not exist in "
                            + (f"project {side_project_id}" if side_project_id else "this project")
                        ),
                    )
                )
        if rel.cardinality not in CARDINALITIES:
            issues.append(
                _issue(
                    severity="error",
                    code="cardinality_invalid",
                    kind="relationship_type",
                    subject=rel.name,
                    detail=(
                        f"cardinality {rel.cardinality!r} is not one of {', '.join(CARDINALITIES)}"
                    ),
                )
            )
    return issues


def _operation_type_issues(
    operation_types: list[Any],
    active: dict[str, EntityTypeDefinition],
) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    for op in operation_types:
        if getattr(op, "status", None) == "archived":
            continue
        target = active.get(op.target_entity_type)
        if target is None:
            issues.append(
                _issue(
                    severity="error",
                    code="operation_target_missing",
                    kind="operation_type",
                    subject=op.name,
                    detail=(
                        f"target_entity_type {op.target_entity_type!r} does not "
                        "exist or is deprecated"
                    ),
                )
            )
            continue
        if target.stratum == STRATUM_WORLD:
            # A world record has no states: its action is valid unless it names one.
            if names_target_states(op) or any(
                moves_target_state(effect)
                for effect in ((op.effect_schema or {}).get("effects") or [])
            ):
                issues.append(
                    _issue(
                        severity="error",
                        code="operation_world_target_states",
                        kind="operation_type",
                        subject=op.name,
                        detail=(
                            f"target_entity_type {op.target_entity_type!r} is a world type "
                            "with no states, but the action requires, sets, or moves a "
                            "state of its target"
                        ),
                    )
                )
            continue
        if not bool((target.operational_config or {}).get("enabled")):
            issues.append(
                _issue(
                    severity="error",
                    code="operation_target_not_operational",
                    kind="operation_type",
                    subject=op.name,
                    detail=(
                        f"target_entity_type {op.target_entity_type!r} is not "
                        "operational (operational_config.enabled is false)"
                    ),
                )
            )
            continue
        names = state_names(target)
        unknown_allowed = sorted(set(op.allowed_source_states or []) - names)
        if unknown_allowed:
            issues.append(
                _issue(
                    severity="error",
                    code="operation_state_unknown",
                    kind="operation_type",
                    subject=op.name,
                    detail=(
                        "allowed_source_states reference undeclared states: "
                        + ", ".join(unknown_allowed)
                    ),
                )
            )
        if op.resulting_state and op.resulting_state not in names:
            issues.append(
                _issue(
                    severity="error",
                    code="operation_state_unknown",
                    kind="operation_type",
                    subject=op.name,
                    detail=(
                        f"resulting_state {op.resulting_state!r} is not a declared "
                        f"state of {op.target_entity_type!r}"
                    ),
                )
            )
    return issues


def build_ontology_validation_report(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
) -> dict[str, Any]:
    """Audit the project's full ontology and return every violation.

    The report never raises on bad definitions — its whole purpose is to
    describe them. Returns ``{generated_at, counts, issues, ok}`` where
    ``ok`` is True iff there are no ``error``-severity issues.
    """
    entity_types = list_type_definitions(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        include_deprecated=True,
    )
    relationship_types = list_relationship_types(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        include_deprecated=True,
    )
    operation_types = list_operation_types(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        include_archived=False,
    )

    active, deprecated = _kind_registry(entity_types)
    registries: dict[Optional[uuid.UUID], _KindRegistry] = {None: (active, deprecated)}

    def kinds_of(side_project_id: Optional[uuid.UUID]) -> _KindRegistry:
        if side_project_id is None:
            return registries[None]
        if side_project_id not in registries:
            # Another project's kinds are read on that project's Main.
            with owner_main_scope(side_project_id, session):
                registries[side_project_id] = _kind_registry(
                    list_type_definitions(
                        session,
                        tenant_id=tenant_id,
                        project_id=side_project_id,
                        include_deprecated=True,
                    )
                )
        return registries[side_project_id]

    issues = (
        _entity_type_issues(active, deprecated)
        + _relationship_type_issues(relationship_types, kinds_of)
        + _operation_type_issues(operation_types, active)
    )
    active_relationships = [rel for rel in relationship_types if rel.deprecated_at is None]
    return {
        "generated_at": utcnow().isoformat(),
        "counts": {
            "entity_types": len(active),
            "entity_types_deprecated": len(deprecated),
            "relationship_types": len(active_relationships),
            "relationship_types_deprecated": len(relationship_types) - len(active_relationships),
            "operation_types": len(operation_types),
            "issues": len(issues),
            "errors": sum(1 for issue in issues if issue["severity"] == "error"),
            "warnings": sum(1 for issue in issues if issue["severity"] == "warning"),
        },
        "issues": issues,
        "ok": not any(issue["severity"] == "error" for issue in issues),
    }


__all__ = ["build_ontology_validation_report"]
