"""Exact reviewed automation cannot publish changed sources or stale authority."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.admin_writes import authorize_admin_transaction
from backend.modules.permissions.data_access.resolution_review_work import (
    ReviewCancelled,
    ReviewProgress,
    run_resolution_review,
)
from backend.modules.permissions.data_access.rule_store import RuleConflict
from backend.tests.integration.access.test_access_grant_input_guard import _setup
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.unit.ontology.test_identity_resolution_revision_activation import _merge_pairs


def _prepare(engine, f, *, pairs=2):
    with Session(engine) as session:
        project = session.get(Project, f.project)
        revision, winners, members = _merge_pairs(session, project, pairs=pairs)
        for entity in members:
            entity.properties = {**entity.properties, "team_id": "first"}
            session.add(entity)
        session.flush()
        revision_id, winner_id, member_id = revision.id, winners[0].id, members[0].id
        unrelated = _setup(session, f)
        rule_id = session.scalar(
            text("SELECT id FROM access_rules WHERE project_id=:p"), {"p": f.project}
        )
        session.execute(
            text(
                "INSERT INTO "
                "access_key_authorities(tenant_id,project_id,dimension_id,holder_kind,holder_id,may_grant)"
                " VALUES(:t,:p,:d,'user',:u,true)"
            ),
            {"t": f.tenant, "p": f.project, "d": f.dimension, "u": f.principal.principal_id},
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        authorize_admin_transaction(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            operation="rules",
            targets=[str(rule_id)],
        )
        review = session.scalar(
            text("SELECT lodge_request_resolution_input_review(:p,:r,1,:revision)"),
            {"p": f.project, "r": rule_id, "revision": revision_id},
        )
        session.commit()
    return review, rule_id, revision_id, winner_id, member_id, unrelated


def _claim(engine, review, action):
    with Session(engine) as session:
        # Isolate the exact job; fixture rules also enqueue ordinary work.
        session.execute(
            text(
                "UPDATE access_work SET "
                "status='running',attempts=attempts+1,lease_until=now()+interval '5 minutes' WHERE "
                "payload->>'resolution_review_id'=:review AND payload->>'action'=:action"
            ),
            {"review": str(review), "action": action},
        )
        row = session.execute(
            text(
                f"SELECT {work._ITEM_COLUMNS} FROM access_work "
                "WHERE payload->>'resolution_review_id'=:review AND payload->>'action'=:action"
            ),
            {"review": str(review), "action": action},
        ).one()
        session.commit()
        return work.WorkItem(*row)


def _execute(engine, item):
    with Session(engine) as session:
        result = run_resolution_review(session, item, lambda: Session(engine))
        work.finish(session, item, result)
        session.commit()
        return result


def _approve(engine, f, rule, review):
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        authorize_admin_transaction(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            operation="rules",
            targets=[str(rule)],
        )
        digest = session.scalar(
            text("SELECT evidence_digest FROM lodge_private.resolution_input_reviews WHERE id=:id"),
            {"id": review},
        )
        session.execute(
            text("SELECT lodge_approve_resolution_input_review(:p,:r,:review,:digest)"),
            {"p": f.project, "r": rule, "review": review, "digest": digest},
        )
        session.commit()
    return _claim(engine, review, "apply")


def test_reviewed_revision_uses_current_authority_and_ignores_unrelated_edits(
    owner_engine, access_fixture
):
    f = access_fixture
    review, rule, revision, winner, member, unrelated = _prepare(owner_engine, f)
    assert _execute(owner_engine, _claim(owner_engine, review, "preview"))["inputs"] == 4
    item = _approve(owner_engine, f, rule, review)
    with owner_engine.begin() as connection:
        connection.execute(
            text("UPDATE entities SET canonical_name='An unrelated edit' WHERE id=:id"),
            {"id": unrelated},
        )
    assert _execute(owner_engine, item)["applied"]
    with Session(owner_engine) as session:
        assert session.get(EntityGraphRevision, revision).activated_by == uuid.UUID(
            f.principal.principal_id
        )
        assert (
            session.scalar(
                text("SELECT properties->>'hometown' FROM entities WHERE id=:id"), {"id": winner}
            )
            == "Town 0"
        )
        assert (
            session.scalar(
                text("SELECT properties->>'team_id' FROM entities WHERE id=:id"), {"id": winner}
            )
            == "first"
        )
        assert session.scalar(
            text("SELECT archived_at IS NOT NULL FROM entities WHERE id=:id"), {"id": member}
        )


def test_changed_member_refuses_publication(owner_engine, access_fixture):
    f = access_fixture
    review, rule, revision, winner, member, _ = _prepare(owner_engine, f)
    _execute(owner_engine, _claim(owner_engine, review, "preview"))
    item = _approve(owner_engine, f, rule, review)
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE entities SET properties=properties::jsonb || "
                "jsonb_build_object('hometown','Changed')"
                " WHERE id=:id"
            ),
            {"id": member},
        )
    with pytest.raises(RuleConflict, match="input changed"):
        _execute(owner_engine, item)
    with Session(owner_engine) as session:
        assert session.get(EntityGraphRevision, revision).status != "active"
        assert (
            session.scalar(
                text("SELECT properties->>'hometown' FROM entities WHERE id=:id"), {"id": winner}
            )
            is None
        )


@pytest.mark.parametrize("withdraw", ["cancel", "review"])
def test_mid_pass_withdrawal_rolls_back_every_activation_write(
    owner_engine, access_fixture, monkeypatch, withdraw
):
    from backend.modules.permissions.data_access.authority import AuthorityRequired

    f = access_fixture
    review, rule, revision, winner, _, _ = _prepare(owner_engine, f)
    _execute(owner_engine, _claim(owner_engine, review, "preview"))
    item = _approve(owner_engine, f, rule, review)
    checkpoint = ReviewProgress.operation_progress_set
    calls = 0

    def revoke(self, completed):
        nonlocal calls
        calls += 1
        if calls == 2:
            with owner_engine.begin() as connection:
                if withdraw == "review":
                    connection.execute(
                        text(
                            "UPDATE lodge_private.resolution_input_reviews SET revoked_at=now() "
                            "WHERE id=:id"
                        ),
                        {"id": review},
                    )
                else:
                    connection.execute(
                        text("UPDATE access_work SET status='cancelling' WHERE id=:id"),
                        {"id": item.id},
                    )
        checkpoint(self, completed)

    monkeypatch.setattr(ReviewProgress, "operation_progress_set", revoke)
    with pytest.raises((AuthorityRequired, ReviewCancelled, RuleConflict)):
        _execute(owner_engine, item)
    with Session(owner_engine) as session:
        assert session.get(EntityGraphRevision, revision).status != "active"
        assert (
            session.scalar(
                text("SELECT properties->>'hometown' FROM entities WHERE id=:id"), {"id": winner}
            )
            is None
        )


def test_committed_authority_withdrawal_refuses_application(owner_engine, access_fixture):
    f = access_fixture
    review, rule, revision, *_ = _prepare(owner_engine, f)
    _execute(owner_engine, _claim(owner_engine, review, "preview"))
    item = _approve(owner_engine, f, rule, review)
    with owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM access_key_authorities WHERE project_id=:p"), {"p": f.project}
        )
    with pytest.raises(PermissionError):
        _execute(owner_engine, item)
    with Session(owner_engine) as session:
        assert session.get(EntityGraphRevision, revision).status != "active"


def test_withdrawal_after_publication_lock_waits_then_revokes_without_deadlock(
    owner_engine, access_fixture, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from time import monotonic, sleep

    f = access_fixture
    review, rule, revision, *_ = _prepare(owner_engine, f)
    _execute(owner_engine, _claim(owner_engine, review, "preview"))
    item = _approve(owner_engine, f, rule, review)
    checkpoint = ReviewProgress.operation_progress_set
    started = Event()
    future = None
    calls = 0

    def withdraw():
        with owner_engine.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout='5s'"))
            started.set()
            connection.execute(
                text("DELETE FROM access_key_authorities WHERE project_id=:p"), {"p": f.project}
            )

    with ThreadPoolExecutor(max_workers=1) as pool:

        def concurrent_withdrawal(self, completed):
            nonlocal future, calls
            calls += 1
            if calls == 2:
                future = pool.submit(withdraw)
                assert started.wait(2)
                deadline = monotonic() + 2
                while monotonic() < deadline:
                    with owner_engine.connect() as connection:
                        waiting = connection.scalar(
                            text(
                                "SELECT EXISTS(SELECT 1 FROM pg_stat_activity "
                                "WHERE datname=current_database() AND "
                                "query LIKE 'DELETE FROM access_key_authorities%' "
                                "AND wait_event='advisory')"
                            )
                        )
                    if waiting:
                        break
                    sleep(0.01)
                assert waiting
                assert not future.done()
            checkpoint(self, completed)

        monkeypatch.setattr(ReviewProgress, "operation_progress_set", concurrent_withdrawal)
        result = _execute(owner_engine, item)
        assert future is not None
        future.result(timeout=5)
    assert result["publication_seconds"] < 5
    with Session(owner_engine) as session:
        assert session.get(EntityGraphRevision, revision).status == "active"
        assert not session.scalar(
            text("SELECT EXISTS(SELECT 1 FROM access_key_authorities WHERE project_id=:p)"),
            {"p": f.project},
        )
        assert not session.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM access_principal_grants "
                "WHERE project_id=:p AND source_kind='rule')"
            ),
            {"p": f.project},
        )


def test_stale_completion_and_failure_cannot_replace_current_lease(owner_engine, access_fixture):
    f = access_fixture
    review, *_ = _prepare(owner_engine, f)
    stale = _claim(owner_engine, review, "preview")
    current = _claim(owner_engine, review, "preview")
    with Session(owner_engine) as session:
        work.finish(session, stale, {"wrong": True})
        work.fail(session, stale, "stale failure")
        session.commit()
        assert session.execute(
            text("SELECT attempts,status,result FROM access_work WHERE id=:id"), {"id": current.id}
        ).one() == (current.attempts, "running", None)
        session.execute(
            text("UPDATE access_work SET status='cancelling' WHERE id=:id"), {"id": current.id}
        )
        work.fail(session, current, "cancelled in a long phase")
        session.commit()
        assert (
            session.scalar(text("SELECT status FROM access_work WHERE id=:id"), {"id": current.id})
            == "cancelled"
        )
        assert work.retry(session, f.project, current.id)
        session.commit()
    renewed = _claim(owner_engine, review, "preview")
    assert renewed.attempts > current.attempts
    with Session(owner_engine) as session:
        assert not work.heartbeat(session, current, processed=999, cursor="stale")
        work.finish(session, current, {"wrong": True})
        work.fail(session, current, "stale after explicit retry")
        session.commit()
        assert session.execute(
            text("SELECT attempts,status,result FROM access_work WHERE id=:id"), {"id": renewed.id}
        ).one() == (renewed.attempts, "running", None)


def test_reviewed_publication_scale(owner_engine, access_fixture, record_property):
    f = access_fixture
    review, rule, *_ = _prepare(owner_engine, f, pairs=500)
    preview = _execute(owner_engine, _claim(owner_engine, review, "preview"))
    assert preview["inputs"] == 1000
    result = _execute(owner_engine, _approve(owner_engine, f, rule, review))
    assert result["applied"]
    record_property("source_inputs", preview["inputs"])
    record_property("publication_seconds", result["publication_seconds"])
