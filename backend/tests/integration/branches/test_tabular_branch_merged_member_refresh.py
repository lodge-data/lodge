"""A branch re-materializes a mapping whose Main records include merged-away members.

Main's resolution merges archive the member and keep its tabular contribution,
so every later run of the mapping refreshes that archived member in place. A
branch run must do the same through a working copy; before the fix it refused
to fork any archived Main row and the whole run failed with "Main resource
changed before the branch working copy was created". Its copy also has to
stay archived: the merge still holds, so a refresh must not revive it.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _patch_rows,
    _seed_ontology,
)
from backend.tests.integration.network.test_tabular_cross_table_mapping_replacement import (
    _approve,
    _materialize,
    _possession_config,
    _possession_table,
    _possessions,
    _row,
)
from backend.tests.support.database_roles import system_scope


def _merge_into(session: Session, project: Project, keeper: Entity, member: Entity) -> None:
    with system_scope(session):
        merge_entity_batch(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            keeper_entity_id=keeper.id,
            duplicate_entity_ids=[member.id],
            actor_id=None,
            canonical_name=None,
            note="same possession",
        )
    session.commit()


def _branch_rows(session: Session, branch_id: uuid.UUID) -> list[Entity]:
    session.expire_all()
    return list(
        session.scalars(
            select(Entity)
            .where(col(Entity.project_branch_id) == branch_id)
            .execution_options(include_all_project_branches=True)
        ).all()
    )


def test_branch_rematerialization_refreshes_a_merged_away_member(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["possession"]
    )
    table = _possession_table(db_session, project, "Possessions")
    mapping = _approve(db_session, project, table, _possession_config(table))
    _patch_rows(monkeypatch, {table.id: [_row("p1", "make", "v1"), _row("p2", "miss", "v1")]})
    _materialize(db_session, project, mapping, table)
    main = _possessions(db_session, project)
    member_id = main["p2"].id
    _merge_into(db_session, project, main["p1"], main["p2"])
    db_session.expire_all()
    member = db_session.get(Entity, member_id)
    assert member is not None and member.archived_at is not None

    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Refresh")
    db_session.add(branch)
    db_session.commit()
    branch_id = branch.id

    _patch_rows(monkeypatch, {table.id: [_row("p1", "foul", "v2"), _row("p2", "make", "v2")]})
    with project_branch_scope(branch_id):
        _materialize(db_session, project, mapping, table)
        db_session.commit()

    copies = _branch_rows(db_session, branch_id)
    by_outcome = {row.properties.get("outcome"): row for row in copies}
    # The keeper and the member are both refreshed on the branch; the member's
    # copy stays archived because the merge still holds on the branch.
    assert set(by_outcome) == {"foul", "make"}
    assert by_outcome["foul"].archived_at is None
    assert by_outcome["make"].archived_at is not None
    db_session.expire_all()
    main_member = db_session.scalars(
        select(Entity)
        .where(col(Entity.id) == member_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert main_member.properties["outcome"] == "miss"


def test_an_archived_main_entity_is_forked_only_on_request(
    db_session: Session,
    project: Project,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="possession",
        canonical_name="Possession p9",
        archived_at=datetime.now(timezone.utc),
    )
    db_session.add(entity)
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Archived")
    db_session.add(branch)
    db_session.commit()

    with project_branch_scope(branch.id):
        with pytest.raises(ValueError, match="Main resource changed"):
            ensure_branch_entity(db_session, entity)
        working = ensure_branch_entity(db_session, entity, allow_archived=True)
        db_session.flush()
    assert working.id != entity.id
    assert working.project_branch_id == branch.id
    assert working.archived_at is not None
