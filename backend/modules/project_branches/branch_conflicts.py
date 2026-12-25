"""What stands between a committed branch and Main, as addressable rows.

``branch_checks`` answers "can this merge". It is a verdict function, and it
was the only thing that knew *why* a merge could not proceed -- it computed
the full conflict set, formatted five of them as human-readable strings, and
discarded the rest.

That is fine for an operator reading a UI, who can go look at the list. It is
a wall for an agent, whose only view is the JSON:

* 42 duplicate relationships arrived as five example strings.
* The strings were ``EntityRelationship`` primary keys and
  ``"kind: name"`` labels -- neither is a ``change_id``, which is what
  staging and revert consume. So even the five it could see were not
  actionable.
* Nothing could recompute the set: "which of my changes already exist in
  Main" is a join against Main that only ``branch_checks`` performed.

An agent facing that correctly reports it cannot safely identify what to
drop, and reverts the whole commit -- losing the good work along with the
duplicates. This module makes the conflict set a first-class collection:
every row carries the ``change_id`` that resolves it, and the caller can page
the whole thing.

A second distinction lives here. Not every conflict is a decision:

* A relationship or table byte-identical to one already in Main is not a
  conflict at all, it is *already applied*. Git drops an already-applied hunk
  and moves on. These are auto-skipped at merge (see ``AUTO_SKIPPABLE``).
* A name collision or a diverged copy-on-write base needs a human or agent
  judgement -- rename, drop, or rebase -- and still blocks.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, cast

from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select

from backend.core.ontology.branch_fingerprint import (
    IDENTITY_COLUMNS,
    main_matches_branch_point,
    scoped_object_snapshot,
    snapshot_fingerprint,
)
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.core.ontology.branch_visibility_arms import main_arm_clauses
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.tables.data_tables import DataTable
from backend.modules.project_branches.copy_on_write import logical_resource_ids_for_branch

#: A committed change whose exact content is already in Main. Promoting it
#: would write a duplicate fact; dropping it loses nothing.
ALREADY_IN_MAIN = "already_in_main"
#: A committed tombstone whose target is already absent from Main. Replaying
#: it adds no state change, so a merge may drop it without losing work.
ALREADY_ABSENT_FROM_MAIN = "already_absent_from_main"
#: A different resource in Main already holds this name. Needs a rename or a
#: drop -- which one is a judgement about intent, so it blocks.
NAME_TAKEN_IN_MAIN = "name_taken_in_main"
#: Main moved under an edited resource after it was checked out. Needs a
#: rebase onto the current Main state.
MAIN_DIVERGED = "main_diverged"
#: A new table whose content Main already holds under another name. Main
#: keeps one table per content, so the branch's table cannot merge as it is,
#: and dropping it silently would lose its name and intent: it blocks.
CONTENT_IN_MAIN = "content_in_main"

#: Conflicts a merge may resolve on its own, because there is exactly one
#: sensible resolution and it discards nothing.
AUTO_SKIPPABLE = frozenset({ALREADY_IN_MAIN, ALREADY_ABSENT_FROM_MAIN})


@dataclass(frozen=True)
class BranchConflict:
    """One resolvable obstacle between a committed resource and Main."""

    #: The ledger row that staging, revert, and unstaging act on. This is the
    #: field that makes a conflict actionable rather than merely reported.
    change_id: uuid.UUID | None
    resource_kind: str
    resource_id: uuid.UUID
    display_name: str
    reason: str
    detail: str

    @property
    def auto_skippable(self) -> bool:
        """Whether a merge may resolve this itself, discarding nothing."""

        return self.reason in AUTO_SKIPPABLE

    def as_row(self) -> dict[str, Any]:
        return {
            "change_id": str(self.change_id) if self.change_id else None,
            "kind": self.resource_kind,
            "resource_id": str(self.resource_id),
            "name": self.display_name,
            "reason": self.reason,
            "detail": self.detail,
            "auto_skippable": self.auto_skippable,
        }


def _change_ids_by_resource(
    session: Session,
    branch: ProjectBranch,
    keys: set[tuple[str, uuid.UUID]],
) -> dict[tuple[str, uuid.UUID], uuid.UUID]:
    """Map (kind, resource_id) to the ledger row, in one query.

    ``uq_project_branch_change_resource`` makes this a unique lookup. Without
    it a conflict names a resource the caller has no handle for.
    """

    if not keys:
        return {}
    rows = session.exec(
        select(
            ProjectBranchChange.id,
            ProjectBranchChange.resource_kind,
            ProjectBranchChange.resource_id,
        )
        .where(ProjectBranchChange.branch_id == branch.id)
        .where(col(ProjectBranchChange.resource_kind).in_({kind for kind, _ in keys}))
        .where(col(ProjectBranchChange.resource_id).in_({rid for _, rid in keys}))
    ).all()
    return {(kind, resource_id): change_id for change_id, kind, resource_id in rows}


def _with_handles(
    session: Session,
    branch: ProjectBranch,
    conflicts: list[BranchConflict],
) -> list[BranchConflict]:
    """Attach the ledger row that resolves each conflict, in one query.

    The handle is what separates a reported conflict from an actionable one,
    so every detector ends here rather than each re-implementing the lookup.
    """

    if not conflicts:
        return []
    handles = _change_ids_by_resource(
        session,
        branch,
        {(item.resource_kind, item.resource_id) for item in conflicts},
    )
    return [
        replace(item, change_id=handles.get((item.resource_kind, item.resource_id)))
        for item in conflicts
    ]


def _relationship_fingerprint(
    row: EntityRelationship, logical_endpoint_ids: Mapping[uuid.UUID, uuid.UUID]
) -> str:
    snapshot = scoped_object_snapshot(row)
    for column in IDENTITY_COLUMNS:
        snapshot.pop(column, None)
    for column in ("from_entity_id", "to_entity_id"):
        endpoint = getattr(row, column)
        snapshot[column] = str(logical_endpoint_ids.get(endpoint, endpoint))
    return snapshot_fingerprint(snapshot)


def relationship_conflicts(
    session: Session,
    branch: ProjectBranch,
    relationships: list[EntityRelationship],
) -> list[BranchConflict]:
    """Committed relationships whose exact fact already exists in Main.

    Endpoints and type select candidates, but only equal durable content may
    be skipped. Different properties, time bounds, or evidence are distinct
    records; ignoring them would silently discard branch work.
    """

    if not relationships:
        return []
    endpoint_ids = {
        endpoint_id
        for row in relationships
        for endpoint_id in (row.from_entity_id, row.to_entity_id)
    }
    logical_endpoint_ids = logical_resource_ids_for_branch(
        session,
        branch_id=branch.id,
        project_id=branch.project_id,
        resource_kind="entity",
        resource_ids=endpoint_ids,
    )
    relationship_keys = {
        (
            logical_endpoint_ids.get(row.from_entity_id, row.from_entity_id),
            logical_endpoint_ids.get(row.to_entity_id, row.to_entity_id),
            row.relationship_type,
        )
        for row in relationships
    }
    live = {
        _relationship_fingerprint(row, {})
        for row in session.exec(
            select(EntityRelationship)
            .where(
                EntityRelationship.project_id == branch.project_id,
                main_owned_clause(EntityRelationship),
                col(EntityRelationship.from_entity_id).in_(
                    {from_id for from_id, _, _ in relationship_keys}
                ),
                col(EntityRelationship.to_entity_id).in_(
                    {to_id for _, to_id, _ in relationship_keys}
                ),
                col(EntityRelationship.relationship_type).in_(
                    {relationship_type for _, _, relationship_type in relationship_keys}
                ),
            )
            .execution_options(include_all_project_branches=True)
        ).all()
    }
    duplicates = [
        row for row in relationships if _relationship_fingerprint(row, logical_endpoint_ids) in live
    ]
    return _with_handles(
        session,
        branch,
        [
            BranchConflict(
                change_id=None,
                resource_kind="relationship",
                resource_id=row.id,
                display_name=row.relationship_type,
                reason=ALREADY_IN_MAIN,
                detail="Main already records this exact relationship",
            )
            for row in duplicates
        ],
    )


def table_conflicts(
    session: Session,
    branch: ProjectBranch,
    tables: list[DataTable],
) -> list[BranchConflict]:
    """Committed tables whose content Main already holds.

    The same name with identical content is already in Main and is skipped. A
    differently named table with identical content is new intent that Main's
    one-table-per-content rule cannot take: it blocks with Main's table named,
    to be renamed, changed or dropped on purpose, never dropped silently.
    """

    hashes = {table.content_hash for table in tables if table.content_hash}
    if not hashes:
        return []
    live = dict(
        session.exec(
            select(DataTable.content_hash, DataTable.display_name).where(
                DataTable.project_id == branch.project_id,
                main_owned_clause(DataTable),
                col(DataTable.archived_at).is_(None),
                col(DataTable.content_hash).in_(hashes),
            )
        ).all()
    )
    conflicts = []
    for table in tables:
        main_name = live.get(table.content_hash) if table.content_hash else None
        if main_name is None:
            continue
        same = main_name == table.display_name
        conflicts.append(
            BranchConflict(
                change_id=None,
                resource_kind="datatable",
                resource_id=table.id,
                display_name=table.display_name,
                reason=ALREADY_IN_MAIN if same else CONTENT_IN_MAIN,
                detail=(
                    "Main already holds this dataset with identical content"
                    if same
                    else f"Main already holds identical content as {main_name!r}"
                ),
            )
        )
    return _with_handles(session, branch, conflicts)


def name_conflicts(
    session: Session,
    branch: ProjectBranch,
    committed: list[Any],
    named_models: Mapping[str, tuple[type, str]],
) -> list[BranchConflict]:
    """Committed resources whose name is taken by a different Main resource.

    An update keeping its own Main name introduces no new name conflict;
    a new collision requires an explicit rename or drop.
    """

    conflicts: list[BranchConflict] = []
    for kind in sorted({entry.resource_kind for entry in committed}):
        spec = named_models.get(kind)
        if spec is None:
            continue
        model, name_field = spec
        entries = [entry for entry in committed if entry.resource_kind == kind]
        query = select(getattr(model, "id"), getattr(model, name_field)).where(
            col(getattr(model, "id")).in_([entry.resource_id for entry in entries])
        )
        if hasattr(model, "archived_at"):
            query = query.where(col(getattr(model, "archived_at")).is_(None))
        rows = session.exec(query).all()
        names = dict(rows)
        if not names:
            continue
        name_taken = [
            getattr(model, "project_id") == branch.project_id,
            col(getattr(model, name_field)).in_(set(names.values())),
        ]
        if hasattr(model, "archived_at"):
            name_taken.append(col(getattr(model, "archived_at")).is_(None))
        taken: dict[Any, set[Any]] = {}
        main_names: dict[Any, Any] = {}
        # One read per owner of Main's rows, so each uses its own partial name index.
        for owned in main_arm_clauses(model):
            for live_id, name in session.exec(
                select(getattr(model, "id"), getattr(model, name_field))
                .where(*name_taken, owned)
                .execution_options(include_all_project_branches=True)
            ).all():
                taken.setdefault(name, set()).add(live_id)
                main_names[live_id] = name
        for entry in entries:
            name = names.get(entry.resource_id)
            if name is None or not (taken.get(name, set()) - {entry.logical_resource_id}):
                continue
            if entry.change_type == "updated" and main_names.get(entry.logical_resource_id) == name:
                continue
            conflicts.append(
                BranchConflict(
                    change_id=None,
                    resource_kind=kind,
                    resource_id=entry.resource_id,
                    display_name=str(name),
                    reason=NAME_TAKEN_IN_MAIN,
                    detail=f"Main already has a {kind} named {name!r}",
                )
            )
    return _with_handles(session, branch, conflicts)


def divergence_conflicts(
    session: Session,
    branch: ProjectBranch,
    committed: list[Any],
    named_models: Mapping[str, tuple[type, str]],
) -> list[BranchConflict]:
    """Edited resources whose Main base moved after checkout.

    These are what ``rebase`` exists for: the branch edit is still wanted, it
    is just expressed against a Main state that no longer holds.
    """

    conflicts: list[BranchConflict] = []
    main_by_resource: dict[tuple[str, uuid.UUID], Any] = {}
    for kind in sorted({entry.resource_kind for entry in committed}):
        named = named_models.get(kind)
        ids = {
            entry.logical_resource_id
            for entry in committed
            if entry.resource_kind == kind and entry.logical_resource_id != entry.resource_id
        }
        if named is None or not ids:
            continue
        model, _ = named
        scoped_model = cast(Any, model)
        main: Any
        for main in session.exec(
            select(model)
            .where(
                col(scoped_model.id).in_(ids),
                main_owned_clause(scoped_model),
                col(scoped_model.project_id) == branch.project_id,
            )
            .execution_options(include_all_project_branches=True)
        ).all():
            main_by_resource[(kind, main.id)] = main
    for entry in committed:
        if entry.logical_resource_id == entry.resource_id:
            continue
        named = named_models.get(entry.resource_kind)
        if named is None:
            conflicts.append(
                BranchConflict(
                    change_id=None,
                    resource_kind=entry.resource_kind,
                    resource_id=entry.resource_id,
                    display_name=entry.display_name,
                    reason=MAIN_DIVERGED,
                    detail="unsupported copy-on-write resource kind",
                )
            )
            continue
        main = main_by_resource.get((entry.resource_kind, entry.logical_resource_id))
        expected = entry.details.get("base_fingerprint")
        if main is not None and main_matches_branch_point(
            scoped_object_snapshot(main), entry.details
        ):
            continue
        if main is None:
            detail = "the Main resource this edit was branched from is gone; revert this change"
        elif not expected:
            detail = (
                "this edit's branch point was not recorded; rebase recovers it while "
                "Main is untouched since the fork, otherwise rebase with a resolution "
                "for this change, then stage and commit again"
            )
        else:
            detail = (
                "Main changed after this edit was branched; rebase replays the edit "
                "onto Main's current state"
            )
        conflicts.append(
            BranchConflict(
                change_id=None,
                resource_kind=entry.resource_kind,
                resource_id=entry.resource_id,
                display_name=entry.display_name,
                reason=MAIN_DIVERGED,
                detail=detail,
            )
        )
    return _with_handles(session, branch, conflicts)


def committed_entities_and_relationships(
    session: Session,
    committed: list[Any],
) -> tuple[list[Any], list[EntityRelationship]]:
    """The committed graph rows, loaded once for every check that needs them.

    Entities come back as the few columns the checks read (id, name, source
    evidence), not whole rows: each readiness batch loaded 1,000 complete
    entities with their properties JSON, the bulk of a multi-million-entry
    merge's check time. Relationships stay whole because the duplicate check
    compares their full content.
    """

    entity_ids = {entry.resource_id for entry in committed if entry.resource_kind == "entity"}
    relationship_ids = {
        entry.resource_id for entry in committed if entry.resource_kind == "relationship"
    }
    entities = (
        list(
            session.execute(
                sa_select(
                    col(Entity.id),
                    col(Entity.canonical_name),
                    col(Entity.source_asset_id),
                    col(Entity.source_mapping_id),
                    col(Entity.source_locator),
                    col(Entity.source_documents),
                ).where(col(Entity.id).in_(entity_ids))
            ).all()
        )
        if entity_ids
        else []
    )
    relationships = (
        list(
            session.exec(
                select(EntityRelationship).where(col(EntityRelationship.id).in_(relationship_ids))
            ).all()
        )
        if relationship_ids
        else []
    )
    return entities, relationships


__all__ = [
    "ALREADY_ABSENT_FROM_MAIN",
    "ALREADY_IN_MAIN",
    "CONTENT_IN_MAIN",
    "AUTO_SKIPPABLE",
    "MAIN_DIVERGED",
    "NAME_TAKEN_IN_MAIN",
    "BranchConflict",
    "committed_entities_and_relationships",
    "divergence_conflicts",
    "name_conflicts",
    "relationship_conflicts",
    "table_conflicts",
]
