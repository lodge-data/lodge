"""Terminality follows the policy, not the contract row that happens to hold it.

An automated rejection stops being terminal when the policy changes, so that a
contract edit can revisit pairs already scored. It was implemented as an id
comparison, which also made it stop being terminal when the policy did NOT
change and merely moved: every branch authors its own contract for the type, so
every branch rescored the whole of Main's frontier to reach identical verdicts.

These tests pin both halves -- an identical policy in a different row reuses,
an edited policy does not -- because either half alone is easy to satisfy
wrongly.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.contract_policy_identity import (
    adjudication_policy_fingerprint,
    policy_equivalent_contract_ids,
)
from backend.modules.ontology.identity_resolution.decisions.terminal_decisions import (
    protected_cannot_link_pair_actions,
)
from backend.modules.ontology.identity_resolution.profiles import (
    RESOLUTION_PROFILE_HYBRID_SEMANTIC,
)
from backend.tests.unit.ontology.resolution_terminal_decision_helpers import (
    make_contract,
    make_rejection,
    make_run,
)

pytestmark = pytest.mark.unit


def test_an_identical_policy_in_a_new_contract_row_reuses_the_decision(
    db_session: Session,
    project: Project,
) -> None:
    """The waste this fixes: same policy, new row, no rescore."""

    original = make_contract(db_session, project)
    scored = make_run(db_session, project, original)
    decision = make_rejection(db_session, project, scored, automated=True)

    # What authoring a contract in a branch produces: a distinct row carrying
    # the same policy.
    successor = make_contract(db_session, project, version=2)
    rerun = make_run(db_session, project, successor, status="running")

    assert successor.id != original.id
    assert decision.pair_key in protected_cannot_link_pair_actions(db_session, run=rerun)


def test_an_edited_policy_reconsiders_the_pair(
    db_session: Session,
    project: Project,
) -> None:
    """The rule the id comparison was standing in for, still enforced."""

    original = make_contract(db_session, project)
    scored = make_run(db_session, project, original)
    decision = make_rejection(db_session, project, scored, automated=True)

    edited = make_contract(db_session, project, version=2, auto_apply_confidence=0.9)
    rerun = make_run(db_session, project, edited, status="running")

    assert decision.pair_key not in protected_cannot_link_pair_actions(db_session, run=rerun)


def test_an_operator_rejection_survives_a_policy_edit(
    db_session: Session,
    project: Project,
) -> None:
    """Policy equivalence gates automated decisions only. A human's cannot-link
    is a promise about the pair and outlives any contract."""

    original = make_contract(db_session, project)
    scored = make_run(db_session, project, original)
    decision = make_rejection(db_session, project, scored, automated=False)

    edited = make_contract(db_session, project, version=2, auto_apply_confidence=0.9)
    rerun = make_run(db_session, project, edited, status="running")

    assert decision.pair_key in protected_cannot_link_pair_actions(db_session, run=rerun)


def test_a_named_annotation_key_is_not_policy(
    db_session: Session,
    project: Project,
) -> None:
    """metadata_json is exempt per key, and only for keys named as annotation.

    The inverse -- exempting the blob wholesale -- was the first draft, and it
    fails open: several real adjudication knobs live in there, so an operator
    could change the auto-apply gate with every column byte-identical and keep
    every decision taken under the old one.
    """

    original = make_contract(db_session, project)
    annotated = make_contract(
        db_session,
        project,
        persist=False,
        version=2,
        metadata_json={"default_contract": True},
    )

    assert adjudication_policy_fingerprint(annotated) == adjudication_policy_fingerprint(original)


def test_an_unrecognized_metadata_key_fails_closed(
    db_session: Session,
    project: Project,
) -> None:
    """A key nobody has classified is treated as policy, so a knob added to the
    blob later joins the fingerprint the way a new column does. The cost is a
    needless rescore if it turns out to be an annotation; the alternative cost
    is reusing decisions taken under a policy that has since changed."""

    original = make_contract(db_session, project)
    unclassified = make_contract(
        db_session,
        project,
        persist=False,
        version=2,
        metadata_json={"some_future_knob": "on"},
    )

    assert adjudication_policy_fingerprint(unclassified) != adjudication_policy_fingerprint(
        original
    )


def test_the_resolution_profile_inside_metadata_is_policy(
    db_session: Session,
    project: Project,
) -> None:
    """The one policy value that lives in the free-form column, so it is hashed
    explicitly rather than inheriting metadata_json's exemption."""

    original = make_contract(db_session, project)
    reprofiled = make_contract(
        db_session,
        project,
        persist=False,
        version=2,
        metadata_json={"resolution_profile": RESOLUTION_PROFILE_HYBRID_SEMANTIC},
    )

    assert adjudication_policy_fingerprint(reprofiled) != adjudication_policy_fingerprint(original)


def test_an_unrecognized_stored_profile_fingerprints_instead_of_raising(
    db_session: Session,
    project: Project,
) -> None:
    """The normalizer this borrows validates, and validation belongs on the
    write path. Reached from a candidate lookup instead, a rejected value would
    abort a resolution run over a contract it was only asking about."""

    contract = make_contract(
        db_session,
        project,
        persist=False,
        metadata_json={"resolution_profile": "no-such-profile"},
    )
    baseline = make_contract(db_session, project, persist=False, version=2)

    assert adjudication_policy_fingerprint(contract) != adjudication_policy_fingerprint(baseline)


def test_the_equivalent_set_always_contains_the_run_s_own_contract(
    db_session: Session,
    project: Project,
) -> None:
    """The safety property that makes this strictly a widening: whatever the
    fingerprint decides, no pair that used to be reusable stops being reusable."""

    contract = make_contract(db_session, project, auto_apply_confidence=0.42)
    make_contract(db_session, project, version=2, auto_apply_confidence=0.99)

    equivalent = policy_equivalent_contract_ids(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        contract_id=contract.id,
    )

    assert equivalent == [str(contract.id)]


def test_a_different_type_s_policy_does_not_leak_in(
    db_session: Session,
    project: Project,
) -> None:
    """Fingerprint equality is necessary, not sufficient: an unrelated type's
    contract can hash identically and must stay out of the set."""

    contract = make_contract(db_session, project, entity_type_name="organization")
    make_contract(db_session, project, entity_type_name="place")

    equivalent = policy_equivalent_contract_ids(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        contract_id=contract.id,
    )

    assert equivalent == [str(contract.id)]


def test_authorship_is_not_policy(
    db_session: Session,
    project: Project,
) -> None:
    """The oversight that would have made this whole change a no-op in prod.

    Every branch contract is stamped with an ``updated_by``; Main's originals
    carry none. Hashing it makes decision reuse depend on WHO authored the
    contract, so the branch case -- the one this exists for -- would have
    rescored its entire frontier anyway.
    """

    authored = make_contract(db_session, project, persist=False, updated_by=uuid.uuid4())
    unattributed = make_contract(db_session, project, persist=False, version=2)

    assert adjudication_policy_fingerprint(authored) == adjudication_policy_fingerprint(
        unattributed
    )


def test_an_adjudication_knob_stored_in_metadata_is_policy(
    db_session: Session,
    project: Project,
) -> None:
    """metadata_json is exempt per KEY, not wholesale.

    Several real knobs live in that blob. Exempting it entirely would let the
    auto-apply policy change with every column byte-identical, leaving every
    rejection taken under the old gate terminal under the new one.
    """

    original = make_contract(db_session, project)
    regated = make_contract(
        db_session,
        project,
        version=2,
        metadata_json={"application_policy": "all_schema_valid_m3_decisions"},
    )
    rerendered = make_contract(
        db_session,
        project,
        version=3,
        metadata_json={"learned_scorer_render_version": 7},
    )

    baseline = adjudication_policy_fingerprint(original)
    assert adjudication_policy_fingerprint(regated) != baseline
    assert adjudication_policy_fingerprint(rerendered) != baseline


def test_a_branch_reuses_mains_decision_under_identical_policy(
    db_session: Session,
    project: Project,
) -> None:
    """The scenario the change is named for, end to end and in branch scope.

    Main scores a pair; a branch is cut and authors its own contract for the
    type, exactly as the agent does. The branch must inherit the verdict rather
    than pay to reach it again.
    """

    main_contract = make_contract(db_session, project)
    main_run = make_run(db_session, project, main_contract)
    # Read out before the scope switch: inside the branch the overlay no longer
    # returns this Main row to a refresh, and touching the instance then raises
    # rather than returning the value it already had.
    pair_key = make_rejection(db_session, project, main_run, automated=True).pair_key

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="agent-attempt",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()

    with selected_branch_scope(branch.id):
        branch_contract = make_contract(db_session, project, version=2)
        branch_contract.project_branch_id = branch.id
        branch_run = make_run(db_session, project, branch_contract, status="running")
        branch_run.project_branch_id = branch.id
        db_session.commit()

        assert pair_key in protected_cannot_link_pair_actions(db_session, run=branch_run)


def test_a_sibling_branchs_contract_stays_out_of_the_equivalent_set(
    db_session: Session,
    project: Project,
) -> None:
    """The overlay this relies on is Main plus me. If a sibling's contract
    entered the set, a sibling's policy would start deciding what this checkout
    may skip."""

    main_contract = make_contract(db_session, project)

    sibling = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="sibling",
        clock_at=utcnow(),
    )
    db_session.add(sibling)
    db_session.commit()
    with selected_branch_scope(sibling.id):
        sibling_contract = make_contract(db_session, project, version=2)
        sibling_contract.project_branch_id = sibling.id
        db_session.commit()
        sibling_contract_id = str(sibling_contract.id)

    mine = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="mine",
        clock_at=utcnow(),
    )
    db_session.add(mine)
    db_session.commit()
    with selected_branch_scope(mine.id):
        equivalent = policy_equivalent_contract_ids(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="*",
            contract_id=main_contract.id,
        )

    assert str(main_contract.id) in equivalent
    assert sibling_contract_id not in equivalent
