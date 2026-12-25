"""Worker event notifications cannot outrun the terminal commit boundary."""

import uuid
from unittest.mock import MagicMock

import backend.workers.tabular_materialization as worker
from backend.models.events.domain_events import DomainEvent
from backend.modules.events.bus import publish_and_persist, subscription


def test_worker_keeps_projector_events_deferred_until_execution_returns(monkeypatch) -> None:
    delivered: list[DomainEvent] = []
    observed_inside: list[int] = []
    event = DomainEvent(verb="ontology.tabular.materialized", payload={})
    session = MagicMock()

    def fake_execution(**_kwargs) -> None:
        publish_and_persist(session, event)
        observed_inside.append(len(delivered))

    monkeypatch.setattr(worker, "_execute_materialization_run", fake_execution)
    with subscription(delivered.append):
        worker.execute_materialization_run(
            run_id=uuid.uuid4(),
            lease=object(),
            lease_token=uuid.uuid4(),
        )

    assert observed_inside == [0]
    assert delivered == [event]
