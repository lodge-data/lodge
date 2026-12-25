"""A branch inherits Main's terminal decisions; it does not inherit a sibling's.

A branch is a checkout of Main, so a pair Main already settled is settled in the
branch too. These lookups used an exact branch match, which had two costs. The
cheap one was money: every branch re-adjudicated the whole of Main's frontier,
which on the archive corpus was the entire pass-1 workload each time the agent made
a branch. The expensive one was correctness -- an operator's PROTECTED
cannot-link recorded on Main did not reach the branch, so a branch could merge a
pair a human had explicitly forbidden.

The sibling case is the one that keeps the fix honest: overlay must mean Main
plus me, never every branch in the project.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.decisions.terminal_decisions import (
    protected_cannot_link_pair_actions,
    terminal_decision_pair_keys,
)
from backend.tests.unit.ontology.resolution_terminal_decision_helpers import (
    make_contract,
    make_rejection,
    make_run,
)

pytestmark = pytest.mark.unit


def _branch(session: Session, project: Project, name: str) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        clock_at=utcnow(),
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def _protected_rejection(
    session: Session,
    project: Project,
    run: EntityResolutionRun,
) -> str:
    """An operator's cannot-link: protected, and not an automated disposition."""

    return make_rejection(session, project, run, automated=False).pair_key


def test_branch_inherits_a_terminal_decision_recorded_on_main(
    db_session: Session,
    project: Project,
) -> None:
    """The cost fix: a branch must not rescore what Main already settled."""

    contract = make_contract(db_session, project)
    run = make_run(db_session, project, contract)
    pair_key = _protected_rejection(db_session, project, run)

    branch = _branch(db_session, project, "inherits-main")
    with selected_branch_scope(branch.id):
        assert terminal_decision_pair_keys(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="*",
            contract_id=contract.id,
            run=None,
            pair_keys={pair_key},
        ) == {pair_key}


def test_branch_inherits_a_protected_cannot_link_recorded_on_main(
    db_session: Session,
    project: Project,
) -> None:
    """The correctness fix: a human's 'never merge these' has to cross into the
    branch, or the branch quietly merges the pair they forbade."""

    contract = make_contract(db_session, project)
    main_run = make_run(db_session, project, contract)
    pair_key = _protected_rejection(db_session, project, main_run)

    # A run of the branch's own, rather than Main's run re-parented: the
    # ambient scope is what selects the branch, and reassigning a Main-owned
    # row's branch is exactly the write the flush guard exists to refuse.
    branch = _branch(db_session, project, "inherits-cannot-link")
    with selected_branch_scope(branch.id):
        branch_run = make_run(db_session, project, contract)
        branch_run.project_branch_id = branch.id
        db_session.commit()
        assert pair_key in protected_cannot_link_pair_actions(db_session, run=branch_run)


def test_a_cannot_link_recorded_inside_the_branch_binds_that_branch(
    db_session: Session,
    project: Project,
) -> None:
    """The case the frozen predicate silently dropped.

    This query lived in a module-level f-string, so its branch predicate was
    built once at import -- with no branch pinned -- and baked in
    ``project_branch_id IS NULL`` for the life of the process. Every caller
    read Main no matter what scope it was in, so an operator's cannot-link
    recorded inside a branch never reached the run in that branch and the pair
    could be merged anyway. Building the SQL per call is what fixes it, and
    this test fails against a frozen predicate.
    """

    contract = make_contract(db_session, project)
    branch = _branch(db_session, project, "own-cannot-link")
    with selected_branch_scope(branch.id):
        run = make_run(db_session, project, contract)
        run.project_branch_id = branch.id
        pair_key = _protected_rejection(db_session, project, run)

        assert pair_key in protected_cannot_link_pair_actions(db_session, run=run)


def test_a_branch_does_not_inherit_a_sibling_branchs_decision(
    db_session: Session,
    project: Project,
) -> None:
    """Overlay means Main plus me. A sibling is not an ancestor."""

    contract = make_contract(db_session, project)
    sibling = _branch(db_session, project, "sibling")
    with selected_branch_scope(sibling.id):
        run = make_run(db_session, project, contract)
        run.project_branch_id = sibling.id
        pair_key = _protected_rejection(db_session, project, run)

    other = _branch(db_session, project, "other")
    with selected_branch_scope(other.id):
        assert (
            terminal_decision_pair_keys(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="*",
                contract_id=contract.id,
                run=None,
                pair_keys={pair_key},
            )
            == set()
        )


def test_main_does_not_see_a_branchs_decision(
    db_session: Session,
    project: Project,
) -> None:
    """The overlay is one-directional. Unmerged branch work stays unmerged --
    otherwise a branch would silently suppress rescoring on Main."""

    contract = make_contract(db_session, project)
    branch = _branch(db_session, project, "unmerged")
    with selected_branch_scope(branch.id):
        run = make_run(db_session, project, contract)
        run.project_branch_id = branch.id
        pair_key = _protected_rejection(db_session, project, run)

    with selected_branch_scope(None):
        assert (
            terminal_decision_pair_keys(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="*",
                contract_id=contract.id,
                run=None,
                pair_keys={pair_key},
            )
            == set()
        )
