"""One branch that exercises every way a merge treats a graph row.

``build_layered_merge_fixture`` writes a project whose single branch holds, at
merge time:

- committed created entities and a relationship, each with facts in every
  layered fact table (property values, profile, embedding, identifier claim,
  entity and relationship contributions, geo position, object state,
  time-series property ref, tabular contributions and a compact assertion);
- a committed copy-on-write update of a Main entity, with facts on the working
  copy (one per rebased fact column, a tabular contribution among them that
  replaces Main's for the same source row), a branch relationship to it and an
  untouched adjacent Main relationship;
- a committed copy-on-write update of a Main relationship, with a contribution,
  a tabular contribution and a compact assertion on the working copy;
- a committed delete of a live Main entity (effective tombstone) and of one Main
  deleted again before the merge (absent tombstone);
- a fact written directly on an untouched Main entity (no copy-on-write);
- a committed relationship identical to one already in Main (skipped);
- uncommitted created, modified and deleted entities (the modified one's copy
  holds a tabular contribution that must stay behind with it);
- a complete time-series publication for a Main mapping that replaces Main's;
- lineage edges from a Main datatable to committed and uncommitted entities.

Every id the fixture creates is named in ``labels`` so that
``main_visible_state`` output does not depend on generated UUIDs; building the
fixture twice and merging each copy differently must give equal states.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.identity_resolution_identity import IdentityNamespace
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchMergeRun,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition,
    EntityTimeSeriesSourceRef,
)
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    enqueue_branch_run,
    stage_changes,
)
from backend.modules.project_branches.merge import claim_branch_run, execute_branch_run
from backend.modules.project_branches.stage_state import uncommitted_changes
from backend.tests.support.layered_merge_branch_work import (
    build_committed_work,
    build_uncommitted_work,
)
from backend.tests.support.layered_merge_rows import (
    OLD_FINGERPRINT,
    LayeredMergeFixture,
    entity_row,
    relationship_row,
    value_row,
)


def build_layered_merge_fixture(
    session: Session, project: Project, *, include_uncommitted: bool = True
) -> LayeredMergeFixture:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Layered merge fixture",
        clock_at=datetime.now(timezone.utc),
    )
    fixture = LayeredMergeFixture(project, branch, {project.id: "project"})
    fixture.labels[project.tenant_id] = "tenant"
    main = _build_main(session, fixture)
    session.commit()
    fixture.add(session, "branch", branch)
    session.commit()
    with selected_branch_scope(branch.id):
        build_committed_work(session, fixture, main)
        _commit_everything(session, branch)
        if include_uncommitted:
            build_uncommitted_work(session, fixture, main)
        session.commit()
    # Main removes a row the branch already deleted: an absent tombstone.
    session.delete(main["gone"])
    session.commit()
    _label_working_copies(session, fixture)
    return fixture


def run_layered_merge(
    session: Session,
    fixture: LayeredMergeFixture,
    checkpoint: Callable[[], None] | None = None,
) -> dict[str, Any]:
    return run_merge(session, fixture, checkpoint=checkpoint)


def claim_merge(session: Session, fixture: LayeredMergeFixture) -> ProjectBranchMergeRun:
    """Claim the fixture's merge, leaving its uncommitted work out as an explicit choice."""

    with selected_branch_scope(fixture.branch.id):
        left_out, _ = uncommitted_changes(session, fixture.branch.id, example_limit=0)
        run = enqueue_branch_run(
            session,
            branch=fixture.branch,
            action="merge",
            actor_id=None,
            leave_uncommitted=left_out or None,
        )
        session.commit()
        claimed = claim_branch_run(session, run_id=run.id)
    assert claimed is not None
    return claimed


def run_merge(
    session: Session,
    fixture: LayeredMergeFixture,
    *,
    checkpoint: Callable[[], None] | None = None,
    run: ProjectBranchMergeRun | None = None,
) -> dict[str, Any]:
    claimed = run or claim_merge(session, fixture)
    with selected_branch_scope(fixture.branch.id):
        report = execute_branch_run(session, run=claimed, checkpoint=checkpoint)
    session.expire_all()
    return report


def _build_main(session: Session, fixture: LayeredMergeFixture) -> dict[str, Any]:
    project = fixture.project
    add = fixture.add
    source = add(
        session,
        "source_table",
        DataTable(
            tenant_id=project.tenant_id,
            project_id=project.id,
            display_name="Fixture stats",
            pg_table_name="dt_layered_merge_fixture",
            columns=[],
            source_filename="stats.csv",
        ),
    )
    mapping = add(
        session,
        "mapping",
        TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=source.id,
            name="Fixture stats mapping",
            schema_fingerprint="schema",
            mapping_config={},
        ),
    )
    namespace = add(
        session,
        "namespace",
        IdentityNamespace(
            tenant_id=project.tenant_id,
            name="layered_merge_fixture",
            display_name="Fixture namespace",
        ),
    )
    fixture.labels[namespace.id] = "namespace"
    main = {"source": source, "mapping": mapping, "namespace": namespace}
    for name in ("keep", "edit", "delete", "gone", "draft_edit", "draft_delete"):
        main[name] = add(session, name, entity_row(fixture, f"main_{name}"))
    add(session, "main_keep_status", value_row(fixture, "status", "main", entity=main["keep"]))
    add(session, "main_edit_status", value_row(fixture, "status", "main", entity=main["edit"]))
    add(
        session,
        "main_edit_profile",
        EntityProfile(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=main["edit"].id,
            display_name="Main edit profile",
            source_fingerprint="main-profile",
        ),
    )
    main["adjacent"] = add(
        session,
        "main_adjacent",
        relationship_row(fixture, main["keep"], main["edit"], "adjacent_to"),
    )
    main["duplicate"] = add(
        session, "main_duplicate", relationship_row(fixture, main["keep"], main["edit"], "knows")
    )
    main["partner"] = add(
        session,
        "main_partner",
        relationship_row(fixture, main["keep"], main["edit"], "partners_with"),
    )
    main_run = add(
        session,
        "main_materialization_run",
        TabularOntologyMaterializationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=source.id,
            mapping_id=mapping.id,
            schema_fingerprint="schema",
            status="completed",
        ),
    )
    main["run_id"] = main_run.id
    # The source row the branch re-materializes onto its copy of ``edit``:
    # the branch's contribution for the same mapping row replaces this one.
    add(
        session,
        "main_edit_tabular_row",
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=source.id,
            mapping_id=mapping.id,
            materialization_run_id=main_run.id,
            entity_id=main["edit"].id,
            row_key="row-edit",
            source_columns={"name": "main_edit"},
            identity_values={"id": "edit"},
            source_asset_kind="datatable",
            source_asset_id=source.id,
        ),
    )
    add(
        session,
        "main_old_definition",
        EntityTimeSeriesPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            mapping_id=mapping.id,
            definition_fingerprint=OLD_FINGERPRINT,
            property_name="stale_points",
            timestamp_column="old_date",
            value_column="old_points",
            value_type="number",
        ),
    )
    add(
        session,
        "main_old_source",
        EntityTimeSeriesSourceRef(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=main["keep"].id,
            mapping_id=mapping.id,
            datatable_id=source.id,
            definition_fingerprint=OLD_FINGERPRINT,
            identity_filter_key="old",
            identity_filter={"team": "old"},
        ),
    )
    return main


def _commit_everything(session: Session, branch: ProjectBranch) -> None:
    changes = session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch.id)
        .execution_options(include_all_project_branches=True)
    ).all()
    stage_changes(session, branch=branch, changes=changes, staged=True, actor_id=None)
    commit_staged_changes(session, branch=branch, actor_id=None, message="Fixture work")


def _label_working_copies(session: Session, fixture: LayeredMergeFixture) -> None:
    """Name the physical rows copy-on-write created, by their logical row's name."""

    for change in session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == fixture.branch.id)
        .execution_options(include_all_project_branches=True)
    ).all():
        logical = fixture.labels.get(change.logical_resource_id)
        if logical is not None and change.resource_id not in fixture.labels:
            fixture.labels[change.resource_id] = f"{logical}@working_copy"


__all__ = [
    "LayeredMergeFixture",
    "build_layered_merge_fixture",
    "claim_merge",
    "run_layered_merge",
    "run_merge",
]
