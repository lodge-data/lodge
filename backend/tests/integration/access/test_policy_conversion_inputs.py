"""Converted policy evidence is exact, actorless and unavailable to future writes."""

import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.migrations.policy_conversion import conversion_context, install_input_evidence
from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.input_approvals import (
    approval_admitter,
    attest_batch,
    current_approvals,
)
from backend.modules.permissions.data_access.record_source import records_by_id
from backend.tests.integration.access.test_access_classification_admission import (
    _field_rule,
    _grant,
    _person,
)
from backend.tests.integration.access.test_access_rules_engine import (
    _authorized_input,
    _review_rule_inputs,
    _run,
    _visible,
)
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.fixture
def conversion_evidence(owner_engine):
    with owner_engine.begin() as connection:
        if not connection.scalar(
            text("SELECT to_regprocedure('lodge_private.require_policy_conversion()')")
        ):
            install_input_evidence(connection)


def _approval(session, f, rule, snapshot):
    return session.scalar(
        text(
            "INSERT INTO access_input_approvals(tenant_id,project_id,rule_id,rule_version,"
            "actor_id,source_kind,source_snapshot) VALUES(:t,:p,:r,:v,NULL,'migration',"
            "CAST(:snapshot AS jsonb)) RETURNING id"
        ),
        {
            "t": f.tenant,
            "p": f.project,
            "r": rule.id,
            "v": rule.version,
            "snapshot": json.dumps(snapshot),
        },
    )


def _capture(session, f, rule, target):
    original = {
        "sources": [{"id": str(uuid.uuid4()), "original_actor": None, "original": "原" * 18000}]
    }
    with conversion_context(session.connection(), "0705"):
        approval = _approval(session, f, rule, original)
        rows = records_by_id(session, f.project, AssetKind.ENTITY, [target], include_branches=True)
        assert attest_batch(session, approval, "entity", rows) == 1
        session.execute(
            text("UPDATE access_input_approvals SET completed_at=now() WHERE id=:a"),
            {"a": approval},
        )
    saved = session.execute(
        text("SELECT actor_id,source_snapshot FROM access_input_approvals WHERE id=:a"),
        {"a": approval},
    ).one()
    assert saved.actor_id is None
    assert saved.source_snapshot["evidence_id"] == str(approval)
    assert "source_digest" not in saved.source_snapshot
    assert saved.source_snapshot["source_count"] == len(original["sources"])
    assert len(json.dumps(saved.source_snapshot)) < 1024
    retained = session.scalar(
        text(
            "SELECT source_snapshot FROM lodge_private.policy_conversion_inputs "
            "WHERE approval_id=:a"
        ),
        {"a": approval},
    )
    assert retained["sources"] == original["sources"]
    return approval


def test_conversion_preserves_only_exact_existing_inputs(
    engine, owner_engine, access_fixture, conversion_evidence
):
    f = access_fixture
    with Session(owner_engine) as session:
        target = _person(session, f)
        rule = _field_rule(session, f)
        approval = _capture(session, f, rule, target)
        with pytest.raises(DBAPIError, match="immutable"), session.begin_nested():
            session.execute(
                text(
                    "UPDATE lodge_private.policy_conversion_inputs SET source_snapshot='{}'::jsonb "
                    "WHERE approval_id=:a"
                ),
                {"a": approval},
            )
        _grant(session, f, f.first)
        assert current_approvals(session, rule) == [approval]
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == {"Person"}
    with Session(owner_engine) as session:
        future = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="person",
            canonical_name="Future person",
            properties={"team": "first"},
        )
        session.add(future)
        session.flush()
        future_id = future.id
        future_rows = records_by_id(session, f.project, AssetKind.ENTITY, [future_id])
        assert not approval_admitter(session, rule)("entity", future_rows)
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == {"Person"}, "conversion must not approve future records"
    with Session(owner_engine) as session:
        with pytest.raises(DBAPIError, match="conversion transaction"), session.begin_nested():
            attest_batch(
                session,
                approval,
                "entity",
                records_by_id(
                    session, f.project, AssetKind.ENTITY, [target], include_branches=True
                ),
            )
        with _authorized_input(session, f, "entity", target):
            session.execute(text("DELETE FROM entities WHERE id=:id"), {"id": target})
        session.commit()
    with Session(owner_engine) as session:
        session.add(
            Entity(
                id=target,
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="person",
                canonical_name="Replacement person",
                properties={"team": "first"},
            )
        )
        session.flush()
        rows = records_by_id(session, f.project, AssetKind.ENTITY, [target], include_branches=True)
        assert approval_admitter(session, rule)("entity", rows) == [], (
            "reusing a primary key must not revive the original policy's captured input"
        )
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == set()


def test_conversion_authority_cannot_be_requested_outside_its_transaction(
    engine, owner_engine, access_fixture, conversion_evidence
):
    f = access_fixture
    with Session(owner_engine) as session:
        target = _person(session, f)
        rule = _field_rule(session, f)
        session.commit()
        with pytest.raises(DBAPIError, match="conversion transaction"), session.begin_nested():
            _approval(session, f, rule, {"sources": [{"original": "policy"}]})
        with conversion_context(session.connection(), "0706"):
            with Session(owner_engine) as other:
                with pytest.raises(DBAPIError, match="conversion transaction"):
                    _approval(other, f, rule, {"sources": [{"original": "policy"}]})
            with Session(engine) as ordinary:
                with pytest.raises(DBAPIError) as denied:
                    ordinary.scalar(text("SELECT lodge_private.require_policy_conversion()"))
                assert denied.value.orig.pgcode == "42501"
            with Session(engine) as ordinary:
                with pytest.raises(DBAPIError) as denied:
                    ordinary.execute(
                        text("SELECT source_snapshot FROM lodge_private.policy_conversion_inputs")
                    )
                assert denied.value.orig.pgcode == "42501"
            with pytest.raises(DBAPIError, match="original policy sources"), session.begin_nested():
                _approval(session, f, rule, {"sources": []})
        assert not session.scalar(
            text("SELECT to_regprocedure('lodge_private.policy_conversion_context()')")
        )
        assert target is not None


def test_human_approval_is_not_replaced_by_older_converted_evidence_after_revocation(
    engine, owner_engine, access_fixture, conversion_evidence
):
    f = access_fixture
    with Session(owner_engine) as session:
        target = _person(session, f)
        rule = _field_rule(session, f)
        original = _capture(session, f, rule, target)
        _grant(session, f, f.first)
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == {"Person"}
    with Session(owner_engine) as session:
        _review_rule_inputs(session, f, rule.id)
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        human = session.scalar(
            text(
                "SELECT approval_id FROM lodge_private.access_input_evidence "
                "WHERE rule_id=:r AND target_id=:id"
            ),
            {"r": rule.id, "id": target},
        )
        assert human is not None and human != original
        session.execute(
            text("UPDATE access_input_approvals SET revoked_at=now() WHERE id=:a"),
            {"a": human},
        )
        assert current_approvals(session, rule) == [original]
        session.commit()
    _run(owner_engine)
    # Unchanged inputs keep the classification they had, for the same readers.
    assert _visible(engine, f) == {"Person"}
    with Session(owner_engine) as session:
        rows = records_by_id(session, f.project, AssetKind.ENTITY, [target], include_branches=True)
        assert approval_admitter(session, rule)("entity", rows) == [], (
            "revocation must not resurrect old conversion evidence"
        )
        # The hold a write places when it changes what the rule reads.
        session.execute(
            text("SELECT lodge_private.hold_rule_access_record(:p,'entity',:id,:r)"),
            {"p": f.project, "id": target, "r": rule.id},
        )
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == set(), "old conversion evidence must not release a hold"


def test_human_approval_requires_a_real_actor(owner_engine, access_fixture, conversion_evidence):
    f = access_fixture
    with Session(owner_engine) as session:
        rule = _field_rule(session, f)
        with pytest.raises(DBAPIError, match="access_input_approval_actor"), session.begin_nested():
            session.execute(
                text(
                    "INSERT INTO access_input_approvals(tenant_id,project_id,rule_id,"
                    "rule_version,actor_id,source_kind) VALUES(:t,:p,:r,1,NULL,'existing')"
                ),
                {"t": f.tenant, "p": f.project, "r": rule.id},
            )


def test_committed_stale_conversion_function_cannot_authorize_a_new_transaction(
    owner_engine, access_fixture, conversion_evidence
):
    f = access_fixture
    with Session(owner_engine) as session:
        rule = _field_rule(session, f)
        with conversion_context(session.connection(), "0705"):
            definition = session.scalar(
                text(
                    "SELECT pg_get_functiondef("
                    "'lodge_private.policy_conversion_context()'::regprocedure)"
                )
            )
        session.commit()
    # Simulate an interrupted operator accidentally retaining its DDL. Its
    # captured transaction must still be unusable by a later owner worker.
    with owner_engine.begin() as connection:
        connection.execute(text(definition))
        connection.execute(
            text("REVOKE ALL ON FUNCTION lodge_private.policy_conversion_context() FROM PUBLIC")
        )
    try:
        with Session(owner_engine) as session:
            with pytest.raises(DBAPIError, match="conversion transaction"):
                _approval(session, f, rule, {"sources": [{"original": "policy"}]})
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text("DROP FUNCTION lodge_private.policy_conversion_context()"))


def test_conversion_failure_rolls_back_evidence_without_rolling_back_caller_work(
    owner_engine, access_fixture, conversion_evidence
):
    f = access_fixture
    with Session(owner_engine) as session:
        target = _person(session, f)
        rule = _field_rule(session, f)
        session.execute(
            text("UPDATE projects SET description='Caller transaction survives' WHERE id=:p"),
            {"p": f.project},
        )
        with pytest.raises(RuntimeError, match="Conversion failed"):
            with conversion_context(session.connection(), "0705"):
                _approval(session, f, rule, {"sources": [{"original": "complete"}]})
                raise RuntimeError("Conversion failed")
        assert not session.scalar(
            text("SELECT to_regprocedure('lodge_private.policy_conversion_context()')")
        )
        assert not session.scalar(
            text("SELECT count(*) FROM access_input_approvals WHERE rule_id=:r"), {"r": rule.id}
        )
        session.commit()
    with Session(owner_engine) as session:
        assert (
            session.scalar(text("SELECT description FROM projects WHERE id=:p"), {"p": f.project})
            == "Caller transaction survives"
        )
        assert session.get(Entity, target) is not None
