"""Rebase replays branch edits onto current Main instead of guessing.

``main_has_not_diverged`` used to fail with a message telling the caller the
branch "requires rebase" while no rebase existed anywhere in the backend. The
gate named a remedy the system did not implement, so an agent that read it and
tried to comply had nowhere to go.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.assets.edges import EmitterEnvelope
from backend.models.assets.provenance_operations import ORIGIN_DETERMINISTIC_SYSTEM
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.workspaces.network import NetworkWorkspace
from backend.modules.assets import AssetKind
from backend.modules.project_branches.branch_checks import NAMED_MODELS
from backend.modules.project_branches.branch_conflicts import name_conflicts
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.project_branches.rebase import rebase_branch_edits
from backend.modules.provenance.mutation_gateway import create_provenance_operation

pytestmark = pytest.mark.unit


def _branch(db_session: Session, project: Project, name: str) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)
    return branch


def _entity(db_session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="org",
        canonical_name="Northstar Athletics",
        properties={"conference": "Big Ten", "coach": "unknown"},
        source_locator={"url": "https://example.test/northstar"},
    )
    db_session.add(entity)
    db_session.commit()
    db_session.refresh(entity)
    return entity


def _working_copy(db_session: Session, branch: ProjectBranch, entity: Entity) -> Entity:
    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            entity,
            resource_kind="entity",
            display_name=entity.canonical_name,
        )
        db_session.flush()
        return working


def test_rebase_adopts_main_changes_and_keeps_the_branch_edit(
    db_session: Session,
    project: Project,
) -> None:
    """The whole point: neither side's work is lost."""

    entity = _entity(db_session, project)
    branch = _branch(db_session, project, "rebase-clean")
    working = _working_copy(db_session, branch, entity)

    with selected_branch_scope(branch.id):
        # The branch edits properties only.
        working.properties = {"conference": "Big Ten", "coach": "Kelda Sheffcote"}
        db_session.add(working)
        db_session.commit()

    # Main independently renames the entity, touching a field the branch did not.
    entity.canonical_name = "Wisconsin Badgers Athletics"
    db_session.add(entity)
    db_session.commit()

    with selected_branch_scope(branch.id):
        outcomes = rebase_branch_edits(
            db_session, branch=branch, named_models=NAMED_MODELS, actor_id=None
        )
        db_session.commit()

    assert len(outcomes) == 1
    outcome = outcomes[0]
    assert outcome.rebased is True
    assert outcome.adopted == ["canonical_name"]
    assert outcome.kept == ["properties"]

    # Re-read inside the branch scope: a branch-owned row is invisible to a
    # query that is not scoped to its branch.
    with selected_branch_scope(branch.id):
        db_session.refresh(working)
        # Main's rename arrived; the branch's edit survived.
        assert working.canonical_name == "Wisconsin Badgers Athletics"
        assert working.properties["coach"] == "Kelda Sheffcote"


def test_rebase_refuses_a_field_both_sides_changed_differently(
    db_session: Session,
    project: Project,
) -> None:
    """Picking a side here would silently discard somebody's work."""

    entity = _entity(db_session, project)
    branch = _branch(db_session, project, "rebase-conflict")
    working = _working_copy(db_session, branch, entity)

    with selected_branch_scope(branch.id):
        working.canonical_name = "Wisconsin Rowing"
        db_session.add(working)
        db_session.commit()

    entity.canonical_name = "Wisconsin Badgers Athletics"
    db_session.add(entity)
    db_session.commit()

    with selected_branch_scope(branch.id):
        outcomes = rebase_branch_edits(
            db_session, branch=branch, named_models=NAMED_MODELS, actor_id=None
        )
        db_session.commit()

    outcome = outcomes[0]
    assert outcome.rebased is False
    assert outcome.conflicted == ["canonical_name"]

    with selected_branch_scope(branch.id):
        db_session.refresh(working)
        # Nothing was written: a partial rebase would leave the working copy in
        # a state that is neither the branch's nor Main's.
        assert working.canonical_name == "Wisconsin Rowing"


def test_rebase_is_a_noop_when_main_has_not_moved(
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project)
    branch = _branch(db_session, project, "rebase-noop")
    working = _working_copy(db_session, branch, entity)

    with selected_branch_scope(branch.id):
        working.properties = {"conference": "Big Ten", "coach": "Kelda Sheffcote"}
        db_session.add(working)
        db_session.commit()

        outcomes = rebase_branch_edits(
            db_session, branch=branch, named_models=NAMED_MODELS, actor_id=None
        )

    assert outcomes == []


def test_rebase_supports_ontology_operation_definitions(
    db_session: Session,
    project: Project,
) -> None:
    operation = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="move_athlete_up",
        display_name="Move athlete up",
        description="Move an athlete up one rank.",
        target_entity_type="athlete_ranking",
        parameter_schema={},
        effect_schema={},
    )
    db_session.add(operation)
    db_session.commit()
    db_session.refresh(operation)
    # Inside the branch Main's row is replaced by the working copy and reads as
    # absent, so take the logical id while it is still Main's to read.
    operation_id = operation.id
    branch = _branch(db_session, project, "rebase-operation")

    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            operation,
            resource_kind="ontology_operation",
            display_name=operation.display_name,
        )
        working.effect_schema = {
            "version": 1,
            "effects": [
                {
                    "kind": "swap_entity_properties",
                    "entity_ref": "param:neighbor_entity_id",
                    "properties": ["rank_position"],
                }
            ],
        }
        db_session.add(working)
        db_session.commit()

    operation.description = "Move an athlete up by swapping adjacent ranks."
    db_session.add(operation)
    db_session.commit()

    with selected_branch_scope(branch.id):
        outcomes = rebase_branch_edits(
            db_session, branch=branch, named_models=NAMED_MODELS, actor_id=None
        )
        db_session.commit()
        db_session.refresh(working)

    assert len(outcomes) == 1
    assert outcomes[0].rebased is True
    assert outcomes[0].adopted == ["description"]
    assert outcomes[0].kept == ["effect_schema"]
    assert working.description == "Move an athlete up by swapping adjacent ranks."
    assert working.effect_schema["effects"][0]["kind"] == "swap_entity_properties"

    with selected_branch_scope(branch.id):
        conflicts = name_conflicts(
            db_session,
            branch,
            [
                SimpleNamespace(
                    resource_kind="ontology_operation",
                    resource_id=working.id,
                    logical_resource_id=operation_id,
                )
            ],
            NAMED_MODELS,
        )

    assert conflicts == []


def test_rebase_reports_a_deleted_main_resource_rather_than_inventing_one(
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project)
    branch = _branch(db_session, project, "rebase-gone")
    _working_copy(db_session, branch, entity)
    db_session.commit()

    db_session.delete(entity)
    db_session.commit()

    with selected_branch_scope(branch.id):
        outcomes = rebase_branch_edits(
            db_session, branch=branch, named_models=NAMED_MODELS, actor_id=None
        )

    assert outcomes[0].rebased is False
    assert "no longer exists" in (outcomes[0].reason or "")


def test_rebase_never_writes_tenant_or_project_scope_columns(
    db_session: Session,
    project: Project,
) -> None:
    """A merge algorithm must not be able to compute who a row belongs to.

    tenant_id and project_id are equal across a legitimate working-copy/Main
    pair, so this can only trigger through a bug elsewhere -- which is the
    point. Excluding them structurally means such a bug stays a data-merge
    bug instead of becoming a cross-tenant write.
    """

    from backend.core.ontology.branch_fingerprint import (
        SCOPE_COLUMNS,
        UNMERGEABLE_COLUMNS,
    )

    assert SCOPE_COLUMNS <= UNMERGEABLE_COLUMNS

    entity = _entity(db_session, project)
    branch = _branch(db_session, project, "rebase-scope")
    working = _working_copy(db_session, branch, entity)

    with selected_branch_scope(branch.id):
        working.properties = {"conference": "Big Ten", "coach": "Kelda Sheffcote"}
        db_session.add(working)
        db_session.commit()

    foreign_tenant = uuid.uuid4()
    entity.canonical_name = "Wisconsin Badgers Athletics"
    # Force the pathological case the exclusion exists for.
    entity.tenant_id = foreign_tenant
    db_session.add(entity)
    db_session.commit()

    with selected_branch_scope(branch.id):
        outcomes = rebase_branch_edits(
            db_session, branch=branch, named_models=NAMED_MODELS, actor_id=None
        )
        db_session.commit()
        db_session.refresh(working)

    assert outcomes[0].rebased is True
    # The rename was adopted; the tenant was not, and is not even reported as
    # a field the merge considered.
    assert working.canonical_name == "Wisconsin Badgers Athletics"
    assert working.tenant_id == project.tenant_id != foreign_tenant
    assert "tenant_id" not in outcomes[0].adopted + outcomes[0].kept + outcomes[0].conflicted


def test_rebase_supports_network_workspaces(
    db_session: Session,
    project: Project,
) -> None:
    """The dead end this entry exists to close.

    ``api/network/workspaces.py`` forks working copies under the
    ``network_workspace`` kind and merge promotes them generically, but the kind
    was absent from ``NAMED_MODELS``. So the moment a branch edited a network
    workspace, every check reported ``main_diverged`` with "unsupported
    copy-on-write resource kind" and rebase refused it for the same reason --
    a blocker with no resolution from inside the branch, and no way out except
    abandoning the work. This pins that a branch edit survives a Main edit the
    same way every other forkable kind's does.
    """

    workspace = NetworkWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Green Bay AFG outage impact network",
        description="Outage blast radius.",
        source_type="entities",
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    branch = _branch(db_session, project, "rebase-network-workspace")

    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            workspace,
            resource_kind="network_workspace",
            display_name=workspace.name,
        )
        working.description = "Outage blast radius, geographic mode."
        db_session.add(working)
        db_session.commit()

    # Main moves under the branch edit, on a different column.
    workspace.name = "Green Bay AFG outage impact network (2026)"
    db_session.add(workspace)
    db_session.commit()

    with selected_branch_scope(branch.id):
        outcomes = rebase_branch_edits(
            db_session, branch=branch, named_models=NAMED_MODELS, actor_id=None
        )
        db_session.commit()
        db_session.refresh(working)

    assert len(outcomes) == 1
    # Rebased, not refused: the reason that used to come back here was
    # "unsupported copy-on-write resource kind".
    assert outcomes[0].rebased is True
    assert outcomes[0].reason is None
    assert outcomes[0].adopted == ["name"]
    assert outcomes[0].kept == ["description"]
    assert working.name == "Green Bay AFG outage impact network (2026)"
    assert working.description == "Outage blast radius, geographic mode."


def test_a_network_workspace_working_copy_does_not_conflict_with_its_own_original(
    db_session: Session,
    project: Project,
) -> None:
    """Registering the kind must not trade one blocker for another.

    ``NAMED_MODELS`` also drives the name-uniqueness check, and a working copy
    carries its original's name by construction, so the risk of registering a
    kind is swapping an unresolvable ``main_diverged`` for an unresolvable
    ``name_taken_in_main``.

    Two things stop that, and this pins the outcome rather than either
    mechanism: the branch read overlay hides the Main original from a branch
    reader (so the lookup finds nothing), and where it does not, the
    ``live == logical_resource_id`` guard excludes the row's own original.
    """

    workspace = NetworkWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Supply chain exposure",
        source_type="entities",
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    branch = _branch(db_session, project, "network-workspace-name-check")
    # Captured before the branch scope: committing inside it expires these, and
    # a reload under exact branch scope cannot see the Main row.
    main_id = workspace.id
    main_name = workspace.name

    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            workspace,
            resource_kind="network_workspace",
            display_name=main_name,
        )
        db_session.flush()
        working_id = working.id
        conflicts = name_conflicts(
            db_session,
            branch,
            [
                SimpleNamespace(
                    resource_kind="network_workspace",
                    resource_id=working_id,
                    logical_resource_id=main_id,
                )
            ],
            NAMED_MODELS,
        )

    assert conflicts == []


def test_rebase_does_not_alias_mains_json_into_the_working_copy(
    db_session: Session,
    project: Project,
) -> None:
    """An adopted JSONB column must be copied, not shared.

    Without a deepcopy the working copy and the Main row hold the SAME dict in
    the identity map, so the next in-place edit of a nested key on the branch
    is a write into Main -- the branch isolation the whole copy-on-write scheme
    exists to provide, lost silently and only for JSON columns. The publishing
    code documents this class of bug biting once already; registering
    workspaces for rebase is what makes it reachable here, because
    ``settings_json`` is a workspace's entire payload.
    """

    workspace = NetworkWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Layout aliasing",
        source_type="entities",
        settings_json={"layout": {"node_positions": {"a": [0, 0]}}},
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    branch = _branch(db_session, project, "rebase-json-aliasing")

    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            workspace,
            resource_kind="network_workspace",
            display_name=workspace.name,
        )
        # Branch edits a DIFFERENT column, so settings_json is Main's to give.
        working.description = "branch edit"
        db_session.add(working)
        db_session.commit()

    create_provenance_operation(
        db_session,
        target_kind=AssetKind.NETWORK_WORKSPACE,
        target_id=workspace.id,
        project_id=project.id,
        operation_type="test_main_edit",
        origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
        emitter=EmitterEnvelope(tool_name="test_rebase"),
        tenant_id=project.tenant_id,
    )
    workspace.settings_json = {"layout": {"node_positions": {"a": [5, 5]}}}
    db_session.add(workspace)
    db_session.commit()

    with selected_branch_scope(branch.id):
        outcomes = rebase_branch_edits(
            db_session, branch=branch, named_models=NAMED_MODELS, actor_id=None
        )
        db_session.commit()
        db_session.refresh(working)
        assert "settings_json" in outcomes[0].adopted

        # The branch moves a node. Main must not move with it.
        working.settings_json["layout"]["node_positions"]["a"] = [9, 9]
        db_session.add(working)
        db_session.commit()

    db_session.refresh(workspace)
    assert workspace.settings_json["layout"]["node_positions"]["a"] == [5, 5]


def test_an_archived_main_name_does_not_block_a_branch_that_reuses_it(
    db_session: Session,
    project: Project,
) -> None:
    """A tombstone does not hold a name.

    Deleting a registered asset is a soft archive, so a Main row deleted last
    week still matched the name query. An operator who deleted a workspace on
    Main and rebuilt it on a branch got ``name_taken_in_main`` pointing at a
    row that no longer exists anywhere in the product -- nothing to rename
    against and nothing to reconcile.
    """

    archived = NetworkWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Retired network",
        source_type="entities",
        archived_at=datetime.now(timezone.utc),
    )
    db_session.add(archived)
    db_session.commit()
    branch = _branch(db_session, project, "reuses-archived-name")

    with selected_branch_scope(branch.id):
        rebuilt = NetworkWorkspace(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            name="Retired network",
            source_type="entities",
        )
        db_session.add(rebuilt)
        db_session.flush()
        rebuilt_id = rebuilt.id

        conflicts = name_conflicts(
            db_session,
            branch,
            [
                SimpleNamespace(
                    resource_kind="network_workspace",
                    resource_id=rebuilt_id,
                    # A fresh row, not a fork: its own id is the logical id, so
                    # the self-exclusion guard cannot be what saves this.
                    logical_resource_id=rebuilt_id,
                )
            ],
            NAMED_MODELS,
        )

    assert conflicts == []


def test_rebase_supports_every_kind_a_branch_can_fork(
    db_session: Session,
    project: Project,
) -> None:
    """The registration is derived, so the assertion is about coverage.

    Naming one kind at a time is how this drifted fourteen kinds behind in the
    first place. What matters is that every kind the fork path can produce is
    resolvable here -- the per-kind behaviour is the same three-way merge that
    the entity and operation tests above already pin.
    """

    from backend.core.project_branches.contract import CONVERSATION_PLANE_TABLES
    from backend.modules.assets.registry import all_kinds

    forkable = set()
    for module in all_kinds():
        model = module.model_loader()
        if not hasattr(model, "project_branch_id"):
            continue
        # Carrying the column is not the same as being branch-owned: the
        # conversation plane keeps a branch id to record where work happened
        # and is never filtered, guarded or forked, so claiming rebase
        # semantics for it would be a lie in the other direction.
        if getattr(model, "__tablename__", "") in CONVERSATION_PLANE_TABLES:
            continue
        forkable.add(module.kind.value)

    unregistered = sorted(forkable - set(NAMED_MODELS))
    assert not unregistered, (
        f"Asset kinds a branch can fork but rebase cannot resolve: {unregistered}"
    )

    # Spot-check a kind that was unreachable before the map was derived, end to
    # end rather than by membership: transform is the kind with the most fork
    # call sites in the codebase.
    from backend.models.transforms import Transform

    transform = Transform(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Normalize facilities",
        kind="python",
    )
    db_session.add(transform)
    db_session.commit()
    db_session.refresh(transform)
    branch = _branch(db_session, project, "rebase-transform")
    main_id = transform.id

    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            transform,
            resource_kind="transform",
            display_name="Normalize facilities",
        )
        working.description = "branch edit"
        db_session.add(working)
        db_session.commit()

    reloaded = db_session.get(Transform, main_id)
    reloaded.display_name = "Normalize facility rows"
    db_session.add(reloaded)
    db_session.commit()

    with selected_branch_scope(branch.id):
        outcomes = rebase_branch_edits(
            db_session, branch=branch, named_models=NAMED_MODELS, actor_id=None
        )
        db_session.commit()
        db_session.refresh(working)

    assert len(outcomes) == 1
    assert outcomes[0].reason is None
    assert outcomes[0].rebased is True
    assert outcomes[0].adopted == ["display_name"]
    assert outcomes[0].kept == ["description"]
    assert working.display_name == "Normalize facility rows"
    assert working.description == "branch edit"


def test_both_sides_retiring_a_row_is_agreement_not_a_conflict(
    db_session: Session,
    project: Project,
) -> None:
    """Archiving on a branch and on Main is one decision made twice.

    The timestamps differ because each side stamped its own, so a plain
    three-way compare calls it a conflict and rebase writes nothing -- leaving
    the branch blocked on an argument nobody is having. This is the COMMON
    case for most kinds rather than a corner: archiving is what forks the row
    in the first place, so a branch that deleted an asset Main also deleted
    would otherwise be unmergeable with nothing to resolve.
    """

    workspace = NetworkWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Retired both ways",
        source_type="entities",
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    branch = _branch(db_session, project, "retire-both-sides")
    main_id = workspace.id

    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            workspace,
            resource_kind="network_workspace",
            display_name="Retired both ways",
        )
        working.archived_at = datetime(2026, 8, 6, 10, 1, tzinfo=timezone.utc)
        db_session.add(working)
        db_session.commit()

    reloaded = db_session.get(NetworkWorkspace, main_id)
    # Three minutes later, and independently: a different timestamp for the
    # same decision.
    reloaded.archived_at = datetime(2026, 8, 6, 10, 4, tzinfo=timezone.utc)
    db_session.add(reloaded)
    db_session.commit()

    with selected_branch_scope(branch.id):
        outcomes = rebase_branch_edits(
            db_session, branch=branch, named_models=NAMED_MODELS, actor_id=None
        )
        db_session.commit()

    assert len(outcomes) == 1
    assert outcomes[0].conflicted == [], "both sides archiving is not a disagreement"
    assert outcomes[0].rebased is True


def test_a_genuine_content_disagreement_is_still_a_conflict(
    db_session: Session,
    project: Project,
) -> None:
    """The retirement carve-out must not soften the real case.

    Only the columns that record THAT a row was retired are treated as
    agreement. Two different descriptions are two different claims about what
    the row says, and picking a side silently discards someone's work.
    """

    workspace = NetworkWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Contested",
        source_type="entities",
        description="original",
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    branch = _branch(db_session, project, "contested-description")
    main_id = workspace.id

    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            workspace,
            resource_kind="network_workspace",
            display_name="Contested",
        )
        working.description = "branch wording"
        db_session.add(working)
        db_session.commit()

    reloaded = db_session.get(NetworkWorkspace, main_id)
    reloaded.description = "main wording"
    db_session.add(reloaded)
    db_session.commit()

    with selected_branch_scope(branch.id):
        outcomes = rebase_branch_edits(
            db_session, branch=branch, named_models=NAMED_MODELS, actor_id=None
        )
        db_session.commit()

    assert outcomes[0].conflicted == ["description"]
    assert outcomes[0].rebased is False
