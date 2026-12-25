"""Stored M3 verdicts persist across runs, stay in their project, and never overwrite."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    SAME_ENTITY,
    PairResolution,
)
from backend.modules.ontology.identity_resolution.pair_verdicts import (
    PairVerdictStore,
    pair_content_digest,
)
from backend.tests.support.branch_main_writes import new_branch
from backend.tests.support.cross_project_world import add_project

pytestmark = pytest.mark.integration

MODEL = '{"model":"m3-v148"}'


def _digest(key: str) -> str:
    return pair_content_digest(model_identity=MODEL, key=key, pair=[f"left {key}", f"right {key}"])


def _store(project, session_factory, *, tenant_id=None) -> PairVerdictStore:
    return PairVerdictStore(
        tenant_id=tenant_id or project.tenant_id,
        project_id=project.id,
        run_id=None,
        session_factory=session_factory,
    )


def test_a_later_run_reads_what_an_earlier_run_stored(project, session_factory) -> None:
    _store(project, session_factory).save([(_digest("a:b"), PairResolution(SAME_ENTITY, 0.97))])

    later = _store(project, session_factory).load([_digest("a:b"), _digest("c:d")])

    assert later == {_digest("a:b"): PairResolution(SAME_ENTITY, 0.97)}


def test_the_first_verdict_for_a_content_stands(project, session_factory) -> None:
    store = _store(project, session_factory)
    store.save([(_digest("a:b"), PairResolution(DISTINCT, 0.99))])
    store.save([(_digest("a:b"), PairResolution(SAME_ENTITY, 0.5))])

    assert store.load([_digest("a:b")])[_digest("a:b")].outcome == DISTINCT


def test_verdicts_stay_in_their_project_and_tenant(
    db_session: Session, project, session_factory
) -> None:
    _store(project, session_factory).save([(_digest("a:b"), PairResolution(SAME_ENTITY, 0.97))])
    other = add_project(db_session, project.owner_id, "Elsewhere")

    assert _store(other, session_factory).load([_digest("a:b")]) == {}
    assert _store(project, session_factory, tenant_id=uuid.uuid4()).load([_digest("a:b")]) == {}


def test_a_malformed_digest_is_refused(project, session_factory) -> None:
    with pytest.raises(ValueError, match="sha256"):
        _store(project, session_factory).load(["not-a-digest"])


def test_a_branch_run_stores_verdicts_any_checkout_can_reuse(
    db_session: Session, project, session_factory
) -> None:
    """Branch runs write through the same store; a verdict carries no branch label."""

    branch = new_branch(db_session, project)
    with selected_branch_scope(branch.id):
        _store(project, session_factory).save([(_digest("a:b"), PairResolution(DISTINCT, 0.98))])
        on_branch = _store(project, session_factory).load([_digest("a:b")])

    assert on_branch == {_digest("a:b"): PairResolution(DISTINCT, 0.98)}
    assert _store(project, session_factory).load([_digest("a:b")]) == on_branch
