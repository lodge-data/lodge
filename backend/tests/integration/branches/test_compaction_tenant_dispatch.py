"""Table maintenance keeps the table owner across the broker boundary."""

from __future__ import annotations

import uuid
from contextlib import nullcontext

import dramatiq
import pandas as pd
import pytest
from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.middleware.principal_context import get_access_principal, principal_scope
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.tables.transactions import commit_append
from backend.core.tables.transactions.compaction import _maybe_enqueue_compaction
from backend.models.projects.projects import Project
from backend.models.tables.files import DataTableFile, DataTableStats
from backend.tests.support.branch_worker import branch_worker_scope
from backend.workers import TenantContextMiddleware
from backend.workers.ingest import compact_datatable_actor

pytestmark = pytest.mark.integration


def _deliver(
    session: Session,
    middleware: TenantContextMiddleware,
    message: dramatiq.Message,
    tenant_id: uuid.UUID,
) -> None:
    """Run the message as a worker does, then return to the test's own principal."""
    with principal_scope(get_access_principal()):
        middleware.before_process_message(None, message)
        try:
            assert get_tenant_id() == tenant_id
            with branch_worker_scope(session):
                compact_datatable_actor.fn(**message.kwargs)
        finally:
            middleware.after_process_message(None, message)
    session.commit()


@pytest.mark.parametrize("ambient_tenant", [None, "owner", "other"])
def test_fragmented_table_compacts_under_its_owner_not_the_enqueueing_context(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    ambient_tenant: str | None,
    redis_client,
) -> None:
    monkeypatch.setattr(settings, "iceberg_enabled", False)
    monkeypatch.setattr(settings, "new_table_storage_format", "native")
    frame = pd.DataFrame({"reading": [0]})
    table = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="Streaming measurements",
        df=frame,
        source_filename="measurements.csv",
    )
    schema = [{"name": "reading", "type": "BIGINT"}]
    for value in range(1, 32):
        commit_append(
            db_session,
            datatable_id=table.id,
            df=pd.DataFrame({"reading": [value]}),
            schema_snapshot=schema,
            idempotency_key=f"measurement-{value}",
            enqueue_compaction=False,
        )
    db_session.commit()
    stats = db_session.get(DataTableStats, table.id)
    assert stats is not None
    messages = []
    middleware = TenantContextMiddleware()

    def enqueue(*, kwargs, **options):
        message = compact_datatable_actor.message_with_options(kwargs=kwargs, **options)
        middleware.before_enqueue(None, message, None)
        messages.append(message)

    monkeypatch.setattr(compact_datatable_actor, "send_with_options", enqueue)
    monkeypatch.setattr(compact_datatable_actor, "send", lambda **kwargs: enqueue(kwargs=kwargs))
    caller_tenant = (
        project.tenant_id if ambient_tenant == "owner" else uuid.uuid4() if ambient_tenant else None
    )
    with tenant_scope(caller_tenant):
        _maybe_enqueue_compaction(datatable_id=table.id, stats=stats)
        _maybe_enqueue_compaction(datatable_id=table.id, stats=stats)
    if ambient_tenant == "other":
        assert messages == [], "maintenance must not escape an unrelated tenant's visibility"
        return
    assert len(messages) == 1
    message = messages[0]
    assert message.options["tenant_id"] == str(project.tenant_id)
    claim_key = f"lodge:compaction-enqueued:{table.id}"
    assert redis_client.get(claim_key) == message.kwargs["enqueue_token"].encode()
    monkeypatch.setattr("backend.workers.ingest._refresh_settings", lambda: None)
    monkeypatch.setattr("backend.workers.ingest._get_session", lambda: nullcontext(db_session))

    _deliver(db_session, middleware, message, project.tenant_id)
    assert get_tenant_id() is None
    assert redis_client.get(claim_key) is None
    for value in range(32, 63):
        commit_append(
            db_session,
            datatable_id=table.id,
            df=pd.DataFrame({"reading": [value]}),
            schema_snapshot=schema,
            idempotency_key=f"measurement-{value}",
            enqueue_compaction=False,
        )
    db_session.commit()

    def broker_unavailable(**_kwargs):
        raise ConnectionError("broker unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(compact_datatable_actor, "send_with_options", broker_unavailable)
        _maybe_enqueue_compaction(datatable_id=table.id, stats=stats)
    assert redis_client.get(claim_key) is None
    _maybe_enqueue_compaction(datatable_id=table.id, stats=stats)
    assert len(messages) == 2, "a completed job must re-arm before the five-minute TTL"
    assert messages[1].kwargs["enqueue_token"] != message.kwargs["enqueue_token"]
    _deliver(db_session, middleware, messages[1], project.tenant_id)
    active = db_session.exec(
        select(DataTableFile).where(
            DataTableFile.datatable_id == table.id,
            col(DataTableFile.end_transaction_id).is_(None),
            DataTableFile.content == "data",
        )
    ).all()
    assert len(active) == 1
    from backend.core.tables.duckdb import query_datatable

    result = query_datatable(db_session, table, "SELECT reading FROM dt ORDER BY reading")
    assert result.rows == [{"reading": value} for value in range(63)]
