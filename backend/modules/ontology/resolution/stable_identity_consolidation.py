"""Guarded consolidation of duplicate materialized entities by a stable property."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.modules.ontology.resolution.decision_errors import (
    InvalidResolutionDecisionError,
)
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch


@dataclass(frozen=True)
class StableIdentityConsolidationPlan:
    project_id: uuid.UUID
    entity_type: str
    identity_property: str
    keeper_mapping_id: uuid.UUID
    duplicate_mapping_ids: tuple[uuid.UUID, ...]
    identity_count: int
    duplicate_entity_count: int
    keeper_entity_ids: tuple[uuid.UUID, ...]
    duplicate_entity_ids: tuple[uuid.UUID, ...]

    def payload(self) -> dict[str, object]:
        return asdict(self)


def plan_stable_identity_consolidation(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    identity_property: str,
    keeper_mapping_id: uuid.UUID,
    duplicate_mapping_ids: list[uuid.UUID],
    expected_identity_count: int,
    expected_duplicate_entity_count: int,
) -> StableIdentityConsolidationPlan:
    """Validate an exact Main-only keeper/duplicate cohort without mutating it."""

    if current_project_branch_id() is not None:
        raise InvalidResolutionDecisionError(
            "stable identity consolidation must run on Main, never inside a project branch"
        )
    duplicate_mapping_ids = list(dict.fromkeys(duplicate_mapping_ids))
    if not duplicate_mapping_ids:
        raise InvalidResolutionDecisionError("at least one duplicate mapping ID is required")
    if keeper_mapping_id in duplicate_mapping_ids:
        raise InvalidResolutionDecisionError("keeper mapping cannot be a duplicate mapping")
    normalized_type = entity_type.strip().lower()
    normalized_property = identity_property.strip()
    if not normalized_type or not normalized_property:
        raise InvalidResolutionDecisionError("entity type and identity property are required")

    mapping_ids = [keeper_mapping_id, *duplicate_mapping_ids]
    stmt = (
        select(Entity)
        .where(
            col(Entity.project_id) == project_id,
            main_owned_clause(Entity),
            col(Entity.archived_at).is_(None),
            col(Entity.entity_type) == normalized_type,
            col(Entity.source_mapping_id).in_(mapping_ids),
        )
        .with_for_update()
    )
    if tenant_id is None:
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(Entity.tenant_id) == tenant_id)
    rows = list(session.scalars(stmt).all())
    active_entity_count = _active_main_entity_count(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type=normalized_type,
    )
    expected_entity_count = expected_identity_count + expected_duplicate_entity_count
    if active_entity_count != expected_entity_count or len(rows) != expected_entity_count:
        raise InvalidResolutionDecisionError(
            "active Main entity cohort does not exactly match the asserted mappings: "
            f"active={active_entity_count}, mapped={len(rows)}, expected={expected_entity_count}"
        )

    by_identity: dict[str, dict[uuid.UUID, list[Entity]]] = {}
    for entity in rows:
        raw_identity = (entity.properties or {}).get(normalized_property)
        identity = str(raw_identity or "").strip()
        if not identity:
            raise InvalidResolutionDecisionError(
                f"entity {entity.id} has no {normalized_property!r} identity"
            )
        source_mapping_id = entity.source_mapping_id
        if source_mapping_id is None:
            raise InvalidResolutionDecisionError(f"entity {entity.id} has no source mapping")
        by_identity.setdefault(identity, {}).setdefault(source_mapping_id, []).append(entity)

    if len(by_identity) != expected_identity_count:
        raise InvalidResolutionDecisionError(
            f"expected {expected_identity_count} identities, found {len(by_identity)}"
        )
    keepers: list[Entity] = []
    duplicates: list[Entity] = []
    expected_mappings = set(mapping_ids)
    for identity, rows_by_mapping in sorted(by_identity.items()):
        if set(rows_by_mapping) != expected_mappings:
            missing = sorted(str(value) for value in expected_mappings - set(rows_by_mapping))
            extra = sorted(str(value) for value in set(rows_by_mapping) - expected_mappings)
            raise InvalidResolutionDecisionError(
                f"identity {identity!r} has incomplete mapping coverage; "
                f"missing={missing}, extra={extra}"
            )
        if any(len(mapping_rows) != 1 for mapping_rows in rows_by_mapping.values()):
            counts = {str(key): len(value) for key, value in rows_by_mapping.items()}
            raise InvalidResolutionDecisionError(
                f"identity {identity!r} does not have exactly one row per mapping: {counts}"
            )
        keeper = rows_by_mapping[keeper_mapping_id][0]
        victims = [rows_by_mapping[mapping_id][0] for mapping_id in duplicate_mapping_ids]
        if any(
            str((victim.properties or {}).get(normalized_property) or "").strip() != identity
            for victim in victims
        ):
            raise InvalidResolutionDecisionError(f"identity mismatch in cohort {identity!r}")
        keepers.append(keeper)
        duplicates.extend(victims)

    if len(duplicates) != expected_duplicate_entity_count:
        raise InvalidResolutionDecisionError(
            f"expected {expected_duplicate_entity_count} duplicate entities, "
            f"found {len(duplicates)}"
        )
    _reject_live_branch_overlays(
        session,
        project_id=project_id,
        entity_ids={entity.id for entity in [*keepers, *duplicates]},
    )
    return StableIdentityConsolidationPlan(
        project_id=project_id,
        entity_type=normalized_type,
        identity_property=normalized_property,
        keeper_mapping_id=keeper_mapping_id,
        duplicate_mapping_ids=tuple(duplicate_mapping_ids),
        identity_count=len(by_identity),
        duplicate_entity_count=len(duplicates),
        keeper_entity_ids=tuple(entity.id for entity in keepers),
        duplicate_entity_ids=tuple(entity.id for entity in duplicates),
    )


def apply_stable_identity_consolidation(
    session: Session,
    *,
    plan: StableIdentityConsolidationPlan,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    note: str,
) -> dict[str, int]:
    """Apply a validated plan atomically through audited manual-merge decisions."""

    if current_project_branch_id() is not None:
        raise InvalidResolutionDecisionError(
            "stable identity consolidation must run on Main, never inside a project branch"
        )
    _reject_live_branch_overlays(
        session,
        project_id=plan.project_id,
        entity_ids={*plan.keeper_entity_ids, *plan.duplicate_entity_ids},
    )
    duplicate_count = len(plan.duplicate_mapping_ids)
    for index, keeper_id in enumerate(plan.keeper_entity_ids):
        start = index * duplicate_count
        duplicate_ids = list(plan.duplicate_entity_ids[start : start + duplicate_count])
        merge_entity_batch(
            session,
            project_id=plan.project_id,
            tenant_id=tenant_id,
            keeper_entity_id=keeper_id,
            duplicate_entity_ids=duplicate_ids,
            actor_id=actor_id,
            canonical_name=None,
            note=note,
        )
    session.flush()
    remaining = _active_main_identity_counts(
        session,
        project_id=plan.project_id,
        tenant_id=tenant_id,
        entity_type=plan.entity_type,
        identity_property=plan.identity_property,
    )
    active_entity_count = _active_main_entity_count(
        session,
        project_id=plan.project_id,
        tenant_id=tenant_id,
        entity_type=plan.entity_type,
    )
    duplicates_remaining = sum(1 for count in remaining.values() if count != 1)
    if (
        len(remaining) != plan.identity_count
        or active_entity_count != plan.identity_count
        or duplicates_remaining
    ):
        raise InvalidResolutionDecisionError(
            "post-merge uniqueness check failed: "
            f"entities={active_entity_count}, identities={len(remaining)}, "
            f"non_unique={duplicates_remaining}"
        )
    return {
        "entity_count": active_entity_count,
        "identity_count": len(remaining),
        "merged_entity_count": plan.duplicate_entity_count,
        "duplicates_remaining": duplicates_remaining,
    }


def _reject_live_branch_overlays(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_ids: set[uuid.UUID],
) -> None:
    overlays = list(
        session.exec(
            select(ProjectBranchChange, ProjectBranch)
            .join(ProjectBranch, col(ProjectBranch.id) == col(ProjectBranchChange.branch_id))
            .where(
                ProjectBranch.project_id == project_id,
                col(ProjectBranch.archived_at).is_(None),
                col(ProjectBranch.status).in_({"active", "merging"}),
                ProjectBranchChange.resource_kind == "entity",
                col(ProjectBranchChange.logical_resource_id).in_(entity_ids),
            )
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    if not overlays:
        return
    branch_names = sorted({branch.name for _change, branch in overlays})
    examples = ", ".join(branch_names[:5])
    raise InvalidResolutionDecisionError(
        "stable identity consolidation would move Main beneath live branch entity "
        f"overlays: {len(overlays)} change(s) across {len(branch_names)} branch(es) "
        f"({examples}); discard, commit/merge, or delete those branch changes first"
    )


def _active_main_identity_counts(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    identity_property: str,
) -> dict[str, int]:
    stmt = select(Entity).where(
        col(Entity.project_id) == project_id,
        main_owned_clause(Entity),
        col(Entity.archived_at).is_(None),
        col(Entity.entity_type) == entity_type,
    )
    if tenant_id is None:
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(Entity.tenant_id) == tenant_id)
    counts: dict[str, int] = {}
    for entity in session.scalars(stmt):
        identity = str((entity.properties or {}).get(identity_property) or "").strip()
        if identity:
            counts[identity] = counts.get(identity, 0) + 1
    return counts


def _active_main_entity_count(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
) -> int:
    stmt = select(Entity.id).where(
        col(Entity.project_id) == project_id,
        main_owned_clause(Entity),
        col(Entity.archived_at).is_(None),
        col(Entity.entity_type) == entity_type,
    )
    if tenant_id is None:
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(Entity.tenant_id) == tenant_id)
    return len(list(session.scalars(stmt)))


__all__ = [
    "StableIdentityConsolidationPlan",
    "apply_stable_identity_consolidation",
    "plan_stable_identity_consolidation",
]
