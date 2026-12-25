"""Exercise scoring across a real PostgreSQL idle timeout, including rollback."""

from __future__ import annotations

import time
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates import classification
from backend.modules.ontology.identity_resolution.candidates.scoring_transaction import (
    active_scoring_transaction,
)
from backend.modules.ontology.identity_resolution.type_scope import TypeCandidateScope

pytestmark = pytest.mark.unit


@pytest.fixture
def scoring_engine(database_url):
    engine = create_engine(database_url, pool_size=1, max_overflow=0)
    try:
        yield engine
    finally:
        engine.dispose()


def _timeout(session):
    return session.execute(text("SHOW idle_in_transaction_session_timeout")).scalar_one()


def test_classification_survives_external_scoring_without_committing(scoring_engine, monkeypatch):
    tenant_id, project_id = uuid4(), uuid4()
    contract = EntityResolutionContract(
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name="organization",
        strategy="probabilistic_auto",
    )
    run = EntityResolutionRun(tenant_id=tenant_id, project_id=project_id, contract_id=contract.id)
    entities = [
        Entity(
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type="organization",
            canonical_name="Example organization",
            properties={},
        )
        for _ in range(2)
    ]
    key = ":".join(str(entity.id) for entity in entities)
    monkeypatch.setattr(
        classification, "_entities_by_id", lambda *_a, **_k: {e.id: e for e in entities}
    )
    monkeypatch.setattr(classification, "_claims_by_entity", lambda *_a, **_k: {})
    monkeypatch.setattr(
        classification,
        "persist_candidates_tolerating_retirement",
        lambda _session, *, candidates, run_id: (candidates, 0),
    )
    reads = []

    def schema_lookup(session, **_kwargs):
        reads.append(session.execute(text("SELECT 1")).scalar_one())
        return {}

    monkeypatch.setattr(classification, "rigid_family_keys", schema_lookup)

    def slow_adjudicator(_session, **_kwargs):
        time.sleep(0.6)  # External work: PostgreSQL sees an idle transaction.
        return {}, {}, None

    with Session(scoring_engine) as session:
        session.execute(text("CREATE TEMP TABLE scoring_probe (value integer)"))
        session.commit()
        session.execute(text("INSERT INTO scoring_probe VALUES (7)"))
        session.execute(text("SET LOCAL idle_in_transaction_session_timeout = '300ms'"))
        state = classification.CandidateBatchState(registered_world_types=frozenset())
        classification.score_and_classify_pairs(
            session,
            run=run,
            contract=contract,
            batch_pair_keys=[key],
            pair_actions={},
            batch_truncated=False,
            state=state,
            scope=TypeCandidateScope(False, ("organization",), (), False),
            adjudicate_pairs=slow_adjudicator,
        )
        assert reads == [1]
        assert state.action_totals["review"] == 1
        assert _timeout(session) == "300ms"
        session.rollback()
        assert session.execute(text("SELECT count(*) FROM scoring_probe")).scalar_one() == 0
        session.execute(text("DROP TABLE scoring_probe"))
        session.commit()


def test_scorer_failure_restores_timeout_and_preserves_exception(scoring_engine):
    with Session(scoring_engine) as session:
        session.execute(text("SET LOCAL idle_in_transaction_session_timeout = '300ms'"))
        failure = RuntimeError("adjudication stopped")
        with pytest.raises(RuntimeError) as caught:
            with active_scoring_transaction(session):
                time.sleep(0.6)
                raise failure
        assert caught.value is failure
        assert _timeout(session) == "300ms"


@pytest.mark.parametrize("finish", ["commit", "rollback"])
def test_ended_transaction_does_not_change_next_transaction(scoring_engine, finish):
    with Session(scoring_engine) as session:
        baseline = _timeout(session)
        session.rollback()
        session.execute(text("SET LOCAL idle_in_transaction_session_timeout = '300ms'"))
        with active_scoring_transaction(session):
            getattr(session, finish)()
            assert _timeout(session) == baseline
        assert _timeout(session) == baseline
    # Pool size one ensures this is the same physical connection.
    with Session(scoring_engine) as next_session:
        assert _timeout(next_session) == baseline


def test_database_failure_does_not_mask_original_error(scoring_engine, caplog):
    with Session(scoring_engine) as session:
        baseline = _timeout(session)
        with pytest.raises(DBAPIError) as caught:
            with active_scoring_transaction(session):
                session.execute(text("SELECT 1 / 0"))
        assert "division by zero" in str(caught.value)
        assert "Could not restore scoring transaction idle timeout" in caplog.text
        session.rollback()
        assert _timeout(session) == baseline


def test_invalidated_connection_does_not_reconnect_during_unwind(scoring_engine):
    with Session(scoring_engine) as session:
        with pytest.raises(RuntimeError, match="connection lost"):
            with active_scoring_transaction(session):
                session.connection().invalidate()
                raise RuntimeError("connection lost")
        assert session.connection().invalidated
        session.rollback()
        assert session.execute(text("SELECT 1")).scalar_one() == 1
