"""Observe real materialization offers without sending them to a broker."""

import pytest

from backend.core.middleware.tenant_context import get_tenant_id
from backend.workers.tabular_materialization import (
    run_quick_materialization_actor,
    run_tabular_materialization_actor,
)


@pytest.fixture
def dispatches(monkeypatch: pytest.MonkeyPatch, session_factory) -> list[dict[str, object]]:
    sent: list[dict[str, object]] = []

    def offer(*, args, kwargs, **options):
        tenant_id = get_tenant_id()
        assert options["tenant_id"] == (str(tenant_id) if tenant_id is not None else None)
        sent.append({"run_id": args[0], **kwargs})

    for actor in (run_quick_materialization_actor, run_tabular_materialization_actor):
        monkeypatch.setattr(actor, "send_with_options", offer)
    # The durable run belongs to this test's savepoint transaction. The real
    # producer's owner/tenant lookup must read it before constructing the offer.
    monkeypatch.setattr("backend.workers.runtime.get_session", session_factory)
    return sent
