"""Merged-member name surfacing on canonical entities."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityMergeHistory
from backend.models.projects.projects import Project
from backend.modules.ontology.resolution.helpers import merged_member_names


def _merge_record(
    project: Project,
    *,
    keeper_id: uuid.UUID,
    retired_id: uuid.UUID,
    retired_name: str,
    retired_aliases: list[str] | None = None,
    keeper_deleted: bool = False,
) -> EntityMergeHistory:
    # When the keeper entity is later deleted (it was itself merged away),
    # the FK is SET NULL and only the snapshot id remains — production
    # chains look exactly like this.
    return EntityMergeHistory(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        keeper_entity_id=None if keeper_deleted else keeper_id,
        keeper_entity_snapshot_before={"id": str(keeper_id)},
        retired_entity_id=retired_id,
        retired_entity_snapshot_before={
            "id": str(retired_id),
            "canonical_name": retired_name,
            "aliases": retired_aliases or [],
        },
        merged_at=utcnow(),
    )


def test_merged_member_names_walks_chains_and_dedupes(
    db_session: Session,
    project: Project,
) -> None:
    keeper = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Mark Millbrook, M.D.",
    )
    db_session.add(keeper)
    db_session.flush()

    # Chain: "Dr. M" merged into an intermediate "Dr. Mark Millbrook", which
    # then merged into the keeper. Both layers must surface.
    intermediate_id = uuid.uuid4()
    dr_m_id = uuid.uuid4()
    db_session.add(
        _merge_record(
            project,
            keeper_id=keeper.id,
            retired_id=intermediate_id,
            retired_name="Dr. Mark Millbrook",
            retired_aliases=["the deponent", "DR. MARK MILLBROOK"],  # dup, case-only
        )
    )
    db_session.add(
        _merge_record(
            project,
            keeper_id=intermediate_id,
            retired_id=dr_m_id,
            retired_name="Dr. M",
            keeper_deleted=True,
        )
    )
    db_session.flush()

    names = merged_member_names(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=keeper.id,
    )

    assert names == ["Dr. Mark Millbrook", "the deponent", "Dr. M"]


def test_merged_member_names_bounds_and_isolation(
    db_session: Session,
    project: Project,
) -> None:
    keeper = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Acme Health",
    )
    db_session.add(keeper)
    db_session.flush()
    # A self-referential record must not loop, and an unrelated keeper's
    # record must not leak in.
    db_session.add(
        _merge_record(
            project,
            keeper_id=keeper.id,
            retired_id=keeper.id,
            retired_name="Acme Health Inc.",
        )
    )
    db_session.add(
        _merge_record(
            project,
            keeper_id=uuid.uuid4(),
            retired_id=uuid.uuid4(),
            retired_name="Unrelated Org",
            keeper_deleted=True,
        )
    )
    db_session.flush()

    names = merged_member_names(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=keeper.id,
    )

    assert names == []
