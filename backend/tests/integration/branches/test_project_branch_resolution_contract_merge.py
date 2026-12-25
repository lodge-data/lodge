"""Name rules approved inside a project branch survive the merge to Main.

Resolution contracts are authored, not copied: nothing forks Main's row and
edits it, so a contract change produces no ``ProjectBranchChange`` and the
generic promotion loop never sees it. Merge then purged the branch's rows and
Main's older contract -- still enabled, and now the highest surviving version --
came back into force with no rules on it.

The agent branches before it mutates, so this is the ordinary path a review
takes, not an edge case. The tests drive the real merge run rather than the
promotion helper, because the wiring into ``execute_branch_run`` is the part
that was missing.

What promotion is allowed to do is pinned here too: it may not revert a Main
policy edit made after the branch was cut, may not touch a project the branch
does not belong to, may not be performed by an actor who could not author the
same change directly, and must carry values the authoring validators accept.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_fingerprint import scoped_object_fingerprint
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.contract_admin import (
    create_resolution_contract,
)
from backend.modules.ontology.identity_resolution.name_rules import apply_name_rules
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    enqueue_branch_run,
    set_change_staged,
)
from backend.modules.project_branches.copy_on_write import (
    ensure_working_copy,
    record_working_copy_change,
)
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)

pytestmark = pytest.mark.integration

ENTITY_TYPE = "organization"


def _main_rule_names(session: Session, project_id: uuid.UUID) -> set[str]:
    """Main's active contract rules, read straight from the table."""

    contract = session.exec(
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project_id)
        .where(col(EntityResolutionContract.entity_type_name) == ENTITY_TYPE)
        .where(col(EntityResolutionContract.enabled).is_(True))
        .where(col(EntityResolutionContract.project_branch_id).is_(None))
        .order_by(col(EntityResolutionContract.version).desc())
        .execution_options(include_all_project_branches=True)
    ).first()
    return {
        str(rule.get("normalized_name"))
        for rule in (contract.name_rules if contract else None) or []
        if isinstance(rule, dict)
    }


def _main_contract(session: Session, project_id: uuid.UUID) -> EntityResolutionContract:
    contract = session.exec(
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project_id)
        .where(col(EntityResolutionContract.entity_type_name) == ENTITY_TYPE)
        .where(col(EntityResolutionContract.enabled).is_(True))
        .where(col(EntityResolutionContract.project_branch_id).is_(None))
        .order_by(col(EntityResolutionContract.version).desc())
        .execution_options(include_all_project_branches=True)
    ).first()
    assert contract is not None
    return contract


def _seed(db_session: Session, project: Project) -> tuple[EntityTypeDefinition, ProjectBranch]:
    """A Main contract for the type, and a branch cut from it."""

    entity_type = EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=ENTITY_TYPE,
        display_name="Organization",
        properties=[],
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Name rule review",
    )
    db_session.add_all([entity_type, branch])
    db_session.commit()

    create_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ENTITY_TYPE,
        strategy="disabled",
    )
    db_session.commit()
    assert _main_rule_names(db_session, project.id) == set()
    return entity_type, branch


def _rule_names_in_branch(
    db_session: Session,
    project: Project,
    branch: ProjectBranch,
    entity_type: EntityTypeDefinition,
) -> None:
    """Approve rules inside the branch, alongside one committable change.

    The committed entity-type edit is what a real session produces: the agent
    edits the type and rules its names in one branch, and a merge needs a commit.
    """

    with project_branch_scope(branch.id):
        apply_name_rules(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=ENTITY_TYPE,
            changes=[
                {
                    "name": "CIA",
                    "decision": "same_entity",
                    "note": "one agency in this corpus",
                    "aliases": ["Central Intelligence Agency"],
                },
                {"name": "Headquarters", "decision": "adjudicate"},
            ],
            approved_via="agent",
        )
        working = ensure_working_copy(
            db_session,
            entity_type,
            resource_kind="entity_type",
            display_name=entity_type.display_name,
        )
        working.description = "Organizations named in the corpus."
        db_session.add(working)
        record_working_copy_change(
            db_session,
            working,
            resource_kind="entity_type",
            display_name=working.display_name,
            row_fingerprint=scoped_object_fingerprint(working),
        )
        db_session.flush()
        change = db_session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.resource_id == working.id,
            )
        ).one()
        set_change_staged(
            db_session,
            branch=branch,
            change_id=change.id,
            staged=True,
            actor_id=None,
        )
        commit_staged_changes(
            db_session,
            branch=branch,
            actor_id=None,
            message="Rule the ambiguous organization names",
        )
        db_session.commit()


def _merge(
    db_session: Session,
    branch: ProjectBranch,
    *,
    actor_id: uuid.UUID | None,
    publish_progress: Any = None,
) -> dict[str, Any]:
    merge_run = enqueue_branch_run(db_session, branch=branch, action="merge", actor_id=actor_id)
    claimed = claim_branch_run(db_session, run_id=merge_run.id)
    assert claimed is not None
    report = execute_branch_run(db_session, run=claimed, publish_progress=publish_progress)
    complete_branch_run(
        db_session,
        run=claimed,
        lease_token=claimed.lease_token,
        report=report,
    )
    return report


def test_merge_carries_branch_approved_name_rules_onto_main(
    db_session: Session,
    project: Project,
) -> None:
    entity_type, branch = _seed(db_session, project)
    _rule_names_in_branch(db_session, project, branch, entity_type)

    report = _merge(db_session, branch, actor_id=project.owner_id)

    assert report["resolution_contracts"] == 1
    assert _main_rule_names(db_session, project.id) == {"cia", "headquarters"}


def test_a_contract_edit_never_reaches_the_ledger_and_is_still_counted_work(
    db_session: Session,
    project: Project,
) -> None:
    """The trade this promoter makes, pinned.

    A contract edit produces no branch change and therefore no commit entry, so
    it merges whether or not the branch committed anything about it. That is a
    deliberate decision -- there is no staging surface for policy, and requiring
    one would silently drop an agent's approved rules at merge -- and the price
    of it is that the work has to be visible in the progress accounting instead.
    """

    entity_type, branch = _seed(db_session, project)
    _rule_names_in_branch(db_session, project, branch, entity_type)

    contract_changes = db_session.exec(
        select(ProjectBranchChange).where(
            ProjectBranchChange.branch_id == branch.id,
            col(ProjectBranchChange.resource_kind).in_(
                {"resolution_contract", "entity_resolution_contract"}
            ),
        )
    ).all()
    assert contract_changes == []

    progress: list[tuple[str, int, int, int]] = []
    report = _merge(
        db_session,
        branch,
        actor_id=project.owner_id,
        publish_progress=lambda stage, completed, total, records: progress.append(
            (stage, completed, total, records)
        ),
    )

    assert report["resolution_contracts"] == 1
    # The contract promotion is its own published step and counts as work:
    # the records published after it include it, and never go backwards.
    records = [entry[3] for entry in progress]
    assert records == sorted(records)
    index = next(
        i for i, entry in enumerate(progress) if entry[0] == "layered_flip.resolution_contracts"
    )
    assert progress[index][3] - progress[index - 1][3] == 1


def test_merge_refuses_to_revert_a_main_policy_edit_made_after_the_branch(
    db_session: Session,
    project: Project,
) -> None:
    """The branch's snapshot may not silently overwrite a newer Main policy.

    Branch cut Monday, Main tightened Tuesday, branch merged Wednesday: without
    an ancestry check the Tuesday tightening is reverted and every rule approved
    on Main in between is destroyed -- this module's own bug class, reversed.
    """

    entity_type, branch = _seed(db_session, project)
    _rule_names_in_branch(db_session, project, branch, entity_type)

    # Tuesday: an admin tightens Main after the branch authored its version.
    create_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ENTITY_TYPE,
        review_mode="llm",
        name_rules=[
            {
                "normalized_name": "langley",
                "display_name": "Langley",
                "decision": "same_entity",
                "approved_via": "human",
            }
        ],
    )
    db_session.commit()

    with pytest.raises(ValueError, match="changed on Main after this branch edited it"):
        _merge(db_session, branch, actor_id=project.owner_id)

    db_session.rollback()
    main = _main_contract(db_session, project.id)
    assert main.review_mode == "llm"
    assert {rule["normalized_name"] for rule in main.name_rules} == {"langley"}


def test_promoting_policy_requires_the_authority_authoring_it_requires(
    db_session: Session,
    project: Project,
) -> None:
    """Merging is a ``branch.write`` action; authoring policy needs admin.

    Without this check an editor obtains a resolution-policy write on Main that
    the contract routes would refuse them directly.
    """

    entity_type, branch = _seed(db_session, project)
    _rule_names_in_branch(db_session, project, branch, entity_type)

    editor = User(
        tenant_id=project.tenant_id,
        email="editor@example.com",
        display_name="Branch editor",
    )
    db_session.add(editor)
    db_session.commit()
    db_session.add(
        ProjectMember(
            tenant_id=project.tenant_id,
            project_id=project.id,
            user_id=editor.id,
            role_id=role_id_for_key(db_session, key="editor", tenant_id=project.tenant_id),
        )
    )
    db_session.commit()

    # Pins the REASON. The message no longer says "project admin" because the
    # gate no longer asks for a role -- it asks for the capability the
    # resolution-contract routes require to author a policy, which is the
    # equivalence this test is named after. The closing "ask a project admin"
    # stays, naming a PERSON to go to rather than the authority being checked.
    with pytest.raises(
        ValueError, match="the same authority the resolution-contract routes require"
    ):
        _merge(db_session, branch, actor_id=editor.id)

    db_session.rollback()
    assert _main_rule_names(db_session, project.id) == set()


def test_promotion_records_the_actor_that_merged(
    db_session: Session,
    project: Project,
) -> None:
    entity_type, branch = _seed(db_session, project)
    _rule_names_in_branch(db_session, project, branch, entity_type)

    _merge(db_session, branch, actor_id=project.owner_id)

    assert _main_contract(db_session, project.id).updated_by == project.owner_id


def test_a_branch_stamped_row_from_another_project_is_not_promoted(
    db_session: Session,
    project: Project,
) -> None:
    """Promotion is scoped to the merging branch's own project.

    ``project_branch_id`` is stamped from the request's branch header, and the
    admin contract routes are not mounted under ``/api/projects/{id}/``, so the
    middleware never compares the header's branch to the edited contract's
    project. A row stamped with this branch can therefore name a project this
    branch has nothing to do with, and promoting it would rewrite that
    project's Main policy with no authorization against it.
    """

    entity_type, branch = _seed(db_session, project)
    _rule_names_in_branch(db_session, project, branch, entity_type)

    other = Project(
        tenant_id=project.tenant_id,
        name="Another project",
        owner_id=project.owner_id,
    )
    db_session.add(other)
    db_session.commit()
    create_resolution_contract(
        db_session,
        tenant_id=other.tenant_id,
        project_id=other.id,
        entity_type_name=ENTITY_TYPE,
        strategy="disabled",
        review_mode="manual",
    )
    db_session.commit()
    with project_branch_scope(branch.id):
        smuggled = EntityResolutionContract(
            tenant_id=other.tenant_id,
            project_id=other.id,
            project_branch_id=branch.id,
            entity_type_name=ENTITY_TYPE,
            version=99,
            enabled=True,
            strategy="disabled",
            review_mode="llm",
        )
        db_session.add(smuggled)
        db_session.commit()

    report = _merge(db_session, branch, actor_id=project.owner_id)

    assert report["resolution_contracts"] == 1
    assert _main_rule_names(db_session, project.id) == {"cia", "headquarters"}
    other_main = _main_contract(db_session, other.id)
    assert other_main.review_mode == "manual"
    assert other_main.version == 1


def test_a_branch_policy_that_no_longer_validates_fails_the_merge_by_name(
    db_session: Session,
    project: Project,
) -> None:
    """Promotion supersedes directly, so it runs the authoring validators itself."""

    entity_type, branch = _seed(db_session, project)
    _rule_names_in_branch(db_session, project, branch, entity_type)

    with project_branch_scope(branch.id):
        branch_contract = db_session.exec(
            select(EntityResolutionContract)
            .where(col(EntityResolutionContract.project_branch_id) == branch.id)
            .where(col(EntityResolutionContract.enabled).is_(True))
            .execution_options(include_all_project_branches=True)
        ).one()
        branch_contract.review_mode = "whatever-the-agent-felt-like"
        db_session.add(branch_contract)
        db_session.commit()

    with pytest.raises(ValueError, match="review_mode"):
        _merge(db_session, branch, actor_id=project.owner_id)

    db_session.rollback()
    assert _main_rule_names(db_session, project.id) == set()
