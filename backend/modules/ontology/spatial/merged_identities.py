"""Present stored spatial rows on the entities that answer for them now.

A merge is a revision membership: the merged-away entity keeps its row, and
the site-model roots, geometry, CAD node bindings and frame transforms stored
under its id stay as written, so a split restores the stored world exactly.
Readers pass those rows through here. Each id maps to its fold target (its
survivor, unless it is a restricted member that may not fold onto an open
survivor), and only plain values or detached copies carry the mapped ids, so
nothing a session would flush is rewritten.

Where stored rows collapse onto one survivor, the rules the physical merge
applied still decide what is presented: the survivor's own row wins over a
member's row for the same site model, a transform whose child and parent
collapse to one entity is dropped, and a CAD node identity that becomes
ambiguous is an error.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owned_by_clause, owner_of
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import (
    SiteModelEntityGeometry,
    SiteModelVersion,
    SpatialFrameTransform,
)
from backend.modules.ontology.entity_survivors import (
    fold_targets,
    foldable_members_of,
    survivor_ids,
)
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_ACCEPTED,
    REVIEW_STATUS_MANUAL_ASSERTED,
)

# The same ranking frame_graph applies in SQL to order one child's claims.
_REVIEW_RANK = {REVIEW_STATUS_MANUAL_ASSERTED: 3, REVIEW_STATUS_ACCEPTED: 2}


class MergedVisualNodeAmbiguityError(ValueError):
    """Two CAD visual nodes, or a node and its owner, now name one entity."""


@dataclass(frozen=True)
class SpatialIdentityFold:
    """Where each spatial entity id is presented, for one project's active revision."""

    project_id: uuid.UUID
    targets: Mapping[uuid.UUID, uuid.UUID]
    merged_away: frozenset[uuid.UUID]

    def of(self, entity_id: uuid.UUID) -> uuid.UUID:
        """The presented id; every id read must have been covered first."""

        return self.targets[entity_id]

    def covering(self, session: Session, entity_ids: Iterable[uuid.UUID]) -> SpatialIdentityFold:
        """This fold extended with any of ``entity_ids`` it has not mapped yet."""

        missing = set(entity_ids) - self.targets.keys()
        if not missing:
            return self
        extra = spatial_identity_fold(session, project_id=self.project_id, entity_ids=missing)
        return SpatialIdentityFold(
            project_id=self.project_id,
            targets={**self.targets, **extra.targets},
            merged_away=self.merged_away | extra.merged_away,
        )


@dataclass(frozen=True)
class PresentedSiteModel:
    facility_entity_id: uuid.UUID
    version: int


def spatial_identity_fold(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_ids: Iterable[uuid.UUID],
) -> SpatialIdentityFold:
    """Map ids to their fold targets and note which ids a merge took away.

    A merged-away id that may not fold stays presented as itself. On Main its
    row is archived by the merge, so readers that require a live entity accept
    the ids in ``merged_away`` as well.
    """

    ids = set(entity_ids)
    survivors = survivor_ids(session, project_id=project_id, entity_ids=ids)
    merged_away = frozenset(entity for entity, survivor in survivors.items() if entity != survivor)
    return SpatialIdentityFold(
        project_id=project_id,
        targets=fold_targets(session, project_id=project_id, entity_ids=ids, survivors=survivors),
        merged_away=merged_away,
    )


def site_model_identity_fold(
    session: Session,
    *,
    model: SiteModelVersion,
    geometries: Iterable[SiteModelEntityGeometry],
) -> SpatialIdentityFold:
    """The fold covering a site model's root and every id its geometry rows cite."""

    ids = {model.facility_entity_id}
    for geometry in geometries:
        ids.add(geometry.entity_id)
        ids.update(_binding_entity_id(item) for item in geometry.visual_node_bindings)
        ids.update(_binding_entity_id(item) for item in geometry.visual_node_frames)
    return spatial_identity_fold(session, project_id=model.project_id, entity_ids=ids)


def fold_entity(session: Session, entity: Entity) -> Entity:
    """The entity a new spatial row about ``entity`` should be written for."""

    target_id = fold_targets(session, project_id=entity.project_id, entity_ids=[entity.id])[
        entity.id
    ]
    if target_id == entity.id:
        return entity
    target = session.get(Entity, target_id)
    if target is None:
        raise ValueError(f"merge survivor {target_id} of entity {entity.id} is unavailable")
    return target


def present_geometries(
    geometries: Iterable[SiteModelEntityGeometry],
    fold: SpatialIdentityFold,
) -> list[SiteModelEntityGeometry]:
    """One geometry per presented entity and site model, ordered by entity id.

    The survivor's own row wins; among members only, the earliest row does.
    Binding and node-frame targets are presented too, and a fold that makes a
    node identity ambiguous raises ``MergedVisualNodeAmbiguityError``.
    """

    kept: dict[tuple[uuid.UUID, uuid.UUID], SiteModelEntityGeometry] = {}
    for row in sorted(
        geometries,
        key=lambda item: (fold.of(item.entity_id) != item.entity_id, item.created_at, item.id),
    ):
        kept.setdefault((row.site_model_id, fold.of(row.entity_id)), row)

    presented: list[SiteModelEntityGeometry] = []
    bound_by_model: dict[uuid.UUID, dict[uuid.UUID, bool]] = {}
    for (site_model_id, entity_id), row in sorted(kept.items(), key=lambda item: item[0][1]):
        bound = bound_by_model.setdefault(site_model_id, {})
        owner_folded = entity_id != row.entity_id
        bindings: list[dict[str, Any]] = []
        for binding in row.visual_node_bindings:
            stored_id = _binding_entity_id(binding)
            target_id = fold.of(stored_id)
            folded = target_id != stored_id
            if target_id == entity_id or (target_id in bound and (folded or bound[target_id])):
                raise MergedVisualNodeAmbiguityError(
                    "merged identities make a CAD visual-node identity ambiguous"
                )
            bound.setdefault(target_id, folded)
            bindings.append({**binding, "entity_id": str(target_id)} if folded else binding)
        frames = [
            {**frame, "entity_id": str(fold.of(_binding_entity_id(frame)))}
            for frame in row.visual_node_frames
        ]
        if (
            not owner_folded
            and bindings == row.visual_node_bindings
            and frames == row.visual_node_frames
        ):
            presented.append(row)
            continue
        presented.append(
            SiteModelEntityGeometry(
                **{
                    **row.model_dump(),
                    "entity_id": entity_id,
                    "visual_node_bindings": bindings,
                    "visual_node_frames": frames,
                }
            )
        )
    return presented


def present_frame_claims(
    claims: Iterable[SpatialFrameTransform],
    fold: SpatialIdentityFold,
    *,
    window: timedelta | None,
) -> list[SpatialFrameTransform]:
    """Transform claims with child and parent presented, in frame_graph's order.

    A claim whose ends collapse to one entity is dropped. A claim the fold
    moved is dropped when another claim already presents the same child at
    the same ``observed_at``. ``window`` re-applies the latest-observation
    window per presented child; the stored per-child window always contains
    it, because a presented child's latest observation is the latest of its
    stored children's.
    """

    groups: dict[uuid.UUID, list[tuple[SpatialFrameTransform, bool]]] = {}
    regrouped: set[uuid.UUID] = set()
    for claim in claims:
        child_id = fold.of(claim.child_entity_id)
        parent_id = fold.of(claim.parent_entity_id)
        moved = (child_id, parent_id) != (claim.child_entity_id, claim.parent_entity_id)
        if not moved:
            groups.setdefault(child_id, []).append((claim, False))
            continue
        regrouped.add(child_id)
        if child_id == parent_id:
            continue
        copy = SpatialFrameTransform(
            **{**claim.model_dump(), "child_entity_id": child_id, "parent_entity_id": parent_id}
        )
        groups.setdefault(child_id, []).append((copy, True))

    presented: list[SpatialFrameTransform] = []
    for child_id in sorted(groups):
        group = groups[child_id]
        if child_id not in regrouped:
            presented.extend(row for row, _moved in group)
            continue
        presented.extend(_presented_child_claims(group, window=window))
    return presented


def present_site_models(
    session: Session,
    *,
    project_id: uuid.UUID,
    models: Iterable[SiteModelVersion],
) -> dict[uuid.UUID, PresentedSiteModel]:
    """The facility and version each site model answers for.

    A model whose facility was merged away answers for the survivor. Version
    numbers stay unique per survivor and owner: the survivor's own models keep
    theirs, and a member's model whose number is taken presents as the next
    free one, in creation order.
    """

    requested = list(models)
    fold = spatial_identity_fold(
        session,
        project_id=project_id,
        entity_ids={model.facility_entity_id for model in requested},
    )
    facilities = {fold.of(model.facility_entity_id) for model in requested}
    members = foldable_members_of(session, canonical_ids=facilities)
    siblings = _models_for_facilities(
        session,
        project_id=project_id,
        facility_ids=facilities | {member for ids in members.values() for member in ids},
        owners={owner_of(model, session) for model in requested},
    )
    fold = fold.covering(session, (model.facility_entity_id for model in siblings))
    by_scope: dict[tuple[uuid.UUID | None, uuid.UUID], dict[uuid.UUID, SiteModelVersion]] = {}
    for model in [*siblings, *requested]:
        scope = (owner_of(model, session), fold.of(model.facility_entity_id))
        by_scope.setdefault(scope, {})[model.id] = model
    versions: dict[uuid.UUID, int] = {}
    for (_owner, facility_id), scoped in by_scope.items():
        versions.update(_presented_versions(list(scoped.values()), facility_id=facility_id))
    return {
        model.id: PresentedSiteModel(
            facility_entity_id=fold.of(model.facility_entity_id),
            version=versions[model.id],
        )
        for model in requested
    }


def site_models_presented_on(
    session: Session,
    *,
    project_id: uuid.UUID,
    facility_entity_id: uuid.UUID,
    owner: uuid.UUID | None,
) -> list[SiteModelVersion]:
    """Every model ``owner`` stores that answers for ``facility_entity_id``."""

    members = foldable_members_of(session, canonical_ids=[facility_entity_id])
    candidates = _models_for_facilities(
        session,
        project_id=project_id,
        facility_ids={facility_entity_id, *members.get(facility_entity_id, [])},
        owners={owner},
    )
    fold = spatial_identity_fold(
        session,
        project_id=project_id,
        entity_ids={model.facility_entity_id for model in candidates},
    )
    return [
        model for model in candidates if fold.of(model.facility_entity_id) == facility_entity_id
    ]


def next_site_model_version(
    session: Session,
    *,
    project_id: uuid.UUID,
    facility_entity_id: uuid.UUID,
    owner: uuid.UUID | None,
) -> int:
    """One past the highest version presented for the facility in ``owner``."""

    models = site_models_presented_on(
        session, project_id=project_id, facility_entity_id=facility_entity_id, owner=owner
    )
    presented = present_site_models(session, project_id=project_id, models=models)
    return max((item.version for item in presented.values()), default=0) + 1


def _presented_child_claims(
    group: list[tuple[SpatialFrameTransform, bool]],
    *,
    window: timedelta | None,
) -> list[SpatialFrameTransform]:
    ordered = sorted(group, key=lambda item: _claim_rank(item[0]))
    times = {row.observed_at for row, moved in ordered if not moved}
    kept: list[SpatialFrameTransform] = []
    for row, moved in ordered:
        if moved and row.observed_at in times:
            continue
        times.add(row.observed_at)
        kept.append(row)
    if window is None:
        return kept
    latest = max((row.observed_at for row in kept if row.observed_at is not None), default=None)
    if latest is None:
        return kept
    return [row for row in kept if row.observed_at is None or row.observed_at >= latest - window]


def _claim_rank(row: SpatialFrameTransform) -> tuple[Any, ...]:
    return (
        row.observed_at is None,
        -row.observed_at.timestamp() if row.observed_at is not None else 0.0,
        -_REVIEW_RANK.get(row.review_status, 1),
        row.confidence is None,
        -(row.confidence or 0.0),
        -row.created_at.timestamp(),
        -row.id.int,
    )


def _presented_versions(
    models: list[SiteModelVersion], *, facility_id: uuid.UUID
) -> dict[uuid.UUID, int]:
    own = [model for model in models if model.facility_entity_id == facility_id]
    used = {model.version for model in own}
    versions = {model.id: model.version for model in own}
    for model in sorted(
        (model for model in models if model.facility_entity_id != facility_id),
        key=lambda item: (item.created_at, item.id),
    ):
        version = max(used, default=0) + 1 if model.version in used else model.version
        used.add(version)
        versions[model.id] = version
    return versions


def _models_for_facilities(
    session: Session,
    *,
    project_id: uuid.UUID,
    facility_ids: set[uuid.UUID],
    owners: set[uuid.UUID | None],
) -> list[SiteModelVersion]:
    """The facilities' models stored by exactly ``owners`` (``None`` is Main).

    Versions are numbered per owner, so a model's number depends on the other
    models its own owner stores, including Main rows a branch copy shadows.
    The read is bound to those owners and never reaches a sibling branch.
    """
    if not facility_ids or not owners:
        return []
    return list(
        session.exec(
            select(SiteModelVersion)
            .execution_options(include_all_project_branches=True)
            .where(col(SiteModelVersion.project_id) == project_id)
            .where(col(SiteModelVersion.facility_entity_id).in_(facility_ids))
            .where(or_(*(owned_by_clause(SiteModelVersion, owner) for owner in owners)))
            .order_by(col(SiteModelVersion.created_at), col(SiteModelVersion.id))
        ).all()
    )


def _binding_entity_id(item: Mapping[str, Any]) -> uuid.UUID:
    return uuid.UUID(str(item["entity_id"]))


__all__ = [
    "MergedVisualNodeAmbiguityError",
    "PresentedSiteModel",
    "SpatialIdentityFold",
    "fold_entity",
    "next_site_model_version",
    "present_frame_claims",
    "present_geometries",
    "present_site_models",
    "site_model_identity_fold",
    "site_models_presented_on",
    "spatial_identity_fold",
]
