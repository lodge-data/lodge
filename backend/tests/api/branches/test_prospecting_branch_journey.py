"""The operator journey that stalled, walked end to end.

Reconstructed from a real session. An agent built a prospecting workflow on a
branch -- two tables, materialised prospect entities, candidacy relationships --
then could not deliver it. Three separate walls, in order:

1. ``inspect`` returned an unpaged change list that the history bound cut
   mid-array, so the agent reported it "could not safely identify and stage
   every remaining durable entity".
2. Committing surfaced 42 duplicate relationships as five example strings
   holding EntityRelationship primary keys. Not change_ids, so not
   actionable; and nothing let the agent recompute the set. It reverted the
   whole commit, discarding the two good tables with the duplicates.
3. The merge was refused outright because a duplicate fact failed the
   readiness gate.

The operator said only "is everything that should be committed?", then "then
commit and merge all them", then "bro then only commit the stuff that should
be. fix the damn shit and merge". No internal vocabulary, no coaching. This
test walks that journey through the tool surface and asserts every step has a
next move.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.agent.project_branch_tool import ProjectBranchTool
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.security.sql_safety import build_data_table_name
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.project_branches.branches import record_branch_change

pytestmark = pytest.mark.integration

DUPLICATE_RELATIONSHIPS = 42
PROSPECTS = 30


def _tool(session_factory, project: Project, user: User) -> ProjectBranchTool:
    return ProjectBranchTool(
        session_factory,
        project_id=project.id,
        user_id=user.id,
        auth_user=AuthUser(
            user_id=str(user.id),
            email=user.email,
            display_name=user.display_name,
            is_admin=True,
            tenant_id=project.tenant_id,
        ),
    )


def _seed(db_session: Session, project: Project) -> ProjectBranch:
    """Main already holds the org pair and every candidacy fact."""

    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="org",
        canonical_name="Cascadia Outfitters",
        properties={},
        source_locator={"url": "https://example.test/cascadia"},
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="org",
        canonical_name="Northstar Athletics",
        properties={},
        source_locator={"url": "https://example.test/northstar"},
    )
    db_session.add(source)
    db_session.add(target)
    db_session.flush()
    for index in range(DUPLICATE_RELATIONSHIPS):
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=source.id,
                to_entity_id=target.id,
                relationship_type=f"candidacy_for_organization_{index:02d}",
                properties={},
                source_locator={"url": "https://example.test/main"},
            )
        )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="northstar-prospecting",
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)

    with selected_branch_scope(branch.id):
        for name, content_hash in (
            ("Prospect companies", "companies-hash"),
            ("LinkedIn outreach tracker", "linkedin-hash"),
        ):
            table = DataTable(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                display_name=name,
                pg_table_name=build_data_table_name(project.id, name.lower().replace(" ", "_")),
                columns=[{"name": "org", "type": "text"}],
                row_count=25,
                content_hash=content_hash,
                source_filename=f"{name}.csv",
            )
            db_session.add(table)
            db_session.flush()
            record_branch_change(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                resource_kind="datatable",
                resource_id=table.id,
                display_name=name,
            )
        for index in range(PROSPECTS):
            prospect = Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                entity_type="person",
                canonical_name=f"Wisconsin prospect: Rower {index:03d}",
                properties={"outreach_status": "not_contacted"},
                source_locator={"url": f"https://example.test/prospect/{index}"},
            )
            db_session.add(prospect)
            db_session.flush()
            record_branch_change(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                resource_kind="entity",
                resource_id=prospect.id,
                display_name=prospect.canonical_name,
            )
        for index in range(DUPLICATE_RELATIONSHIPS):
            duplicate = EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                from_entity_id=source.id,
                to_entity_id=target.id,
                relationship_type=f"candidacy_for_organization_{index:02d}",
                properties={},
                source_locator={"url": "https://example.test/main"},
            )
            db_session.add(duplicate)
            db_session.flush()
            record_branch_change(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                resource_kind="relationship",
                resource_id=duplicate.id,
                display_name=duplicate.relationship_type,
            )
        # Build-only runtime artifacts. These must stay out of Main, and the
        # operator never says which they are.
        for index in range(4):
            record_branch_change(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                resource_kind="agent_task",
                resource_id=uuid.uuid4(),
                display_name=f"scratch verification pass {index}",
            )
        db_session.commit()
    return branch


@pytest.mark.asyncio
async def test_the_prospecting_branch_reaches_main_without_a_dead_end(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    branch = _seed(db_session, project)
    monkeypatch.setattr(
        "backend.workers.project_branches.run_project_branch_actor.send",
        lambda run_id: None,
    )
    tool = _tool(session_factory, project, admin_user)
    total_changes = 2 + PROSPECTS + DUPLICATE_RELATIONSHIPS + 4

    # The agent reads in its project's tenant, as it does in production.
    with tenant_scope(project.tenant_id), selected_branch_scope(branch.id):
        # "is everything that should be committed?"
        first = await tool.execute({"action": "inspect"})
        assert first["change_summary"]["total"] == total_changes

        # The whole ledger is reachable, one page at a time.
        seen = [change["id"] for change in first["changes"]]
        page = first
        while page["change_page"].get("next_offset") is not None:
            page = await tool.execute(
                {"action": "inspect", "offset": page["change_page"]["next_offset"]}
            )
            seen.extend(change["id"] for change in page["changes"])
        assert len(set(seen)) == total_changes

        # "then commit and merge all them" -- but only the durable kinds, which
        # the agent selects by filtering rather than by being told.
        staged = await tool.execute(
            {
                "action": "set_staged",
                "staged": True,
                "all_matching": True,
                "kinds": ["datatable", "entity", "relationship"],
            }
        )
        assert staged["staging"]["applied"] == total_changes - 4
        committed = await tool.execute(
            {"action": "commit", "message": "wisconsin prospecting workflow"}
        )
        assert committed["ok"] is True

        # The duplicates are visible in full, each with the id that resolves
        # it -- and they no longer block, because they are already in Main.
        conflicts = await tool.execute({"action": "conflicts"})
        assert conflicts["conflict_page"]["total"] == DUPLICATE_RELATIONSHIPS
        assert conflicts["blocking"] == 0
        assert all(row["change_id"] for row in conflicts["conflicts"])

        # The four scratch tasks stay uncommitted, so the merge names them and
        # its next move: the operator said to commit only what should be, so
        # the agent leaves exactly those four out.
        refused = await tool.execute({"action": "merge"})
        assert refused["ok"] is False
        assert "leave_uncommitted=4" in refused["error"]
        merged = await tool.execute({"action": "merge", "leave_uncommitted": 4})

    assert merged["ok"] is True, merged.get("error")
    assert merged["merge_run_id"]

    # The merge actually runs: the tables and prospects promote, the 42
    # redundant facts are skipped by name, and the scratch artifacts never
    # entered the commit.
    from backend.models.project_branches import ProjectBranchMergeRun
    from backend.modules.project_branches.merge import (
        claim_branch_run,
        complete_branch_run,
        execute_branch_run,
    )

    run = db_session.get(ProjectBranchMergeRun, uuid.UUID(merged["merge_run_id"]))
    claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None
    report = execute_branch_run(db_session, run=claimed)
    complete_branch_run(db_session, run=claimed, lease_token=claimed.lease_token, report=report)

    assert claimed.status == "succeeded"
    assert report["promoted"].get("datatable") == 2
    assert report["promoted"].get("entity") == PROSPECTS
    assert len(report["skipped_already_in_main"]) == DUPLICATE_RELATIONSHIPS
    assert "agent_task" not in report["promoted"]

    promoted_tables = db_session.exec(
        select(DataTable).where(
            DataTable.project_id == project.id,
            col(DataTable.project_branch_id).is_(None),
        )
    ).all()
    assert {table.display_name for table in promoted_tables} == {
        "Prospect companies",
        "LinkedIn outreach tracker",
    }
    # Main still holds exactly one copy of each candidacy fact.
    assert (
        len(
            db_session.exec(
                select(EntityRelationship).where(
                    EntityRelationship.project_id == project.id,
                    col(EntityRelationship.project_branch_id).is_(None),
                )
            ).all()
        )
        == DUPLICATE_RELATIONSHIPS
    )
