"""Worker offers follow the outer transaction, including nested rollbacks."""

import uuid

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from backend.modules.ontology.operations import execution_run_kind, worker_dispatch


def test_offers_only_committed_executions(monkeypatch):
    sent = []
    monkeypatch.setattr(
        execution_run_kind, "dispatch_operation_execution", lambda **kw: sent.append(kw)
    )
    engine = create_engine("sqlite://")
    first, discarded, second = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with Session(engine) as session:
        session.execute(text("SELECT 1"))
        session.info[worker_dispatch._PENDING_KEY] = {(first, None)}
        with session.begin_nested():
            session.execute(text("SELECT 1"))
            session.info[worker_dispatch._PENDING_KEY].add((second, None))
        assert sent == []
        savepoint = session.begin_nested()
        session.execute(text("SELECT 1"))
        session.info[worker_dispatch._PENDING_KEY].add((discarded, None))
        savepoint.rollback()
        session.commit()
    assert {offer["run_id"] for offer in sent} == {first, second}
