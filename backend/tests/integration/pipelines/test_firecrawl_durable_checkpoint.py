"""Database-backed Firecrawl checkpoint persistence tests."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.core.connectors.sources.firecrawl.durable_scrape import DurableScrapeRuntime
from backend.core.tables.duckdb.single import read_datatable_rows
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.stream_states import ConnectorStreamState
from backend.models.events.domain_events import DomainEvent
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.integration


def _runtime(
    *,
    session_factory,
    connector: ConnectorConfig,
    job_id: uuid.UUID,
) -> DurableScrapeRuntime:
    return DurableScrapeRuntime(
        session_factory=session_factory,
        connector=connector,
        job_id=job_id,
        stream_name="scraped_pages",
        display_name="Scraped pages",
        source_path="firecrawl:Scraped pages",
        key_columns=["url"],
    )


def test_checkpoint_survives_runtime_reconstruction_and_is_job_scoped(
    db_session: Session,
    session_factory,
    connector: ConnectorConfig,
) -> None:
    job_id = uuid.uuid4()
    items = [f"https://example.com/{index}" for index in range(40)]
    runtime = _runtime(
        session_factory=session_factory,
        connector=connector,
        job_id=job_id,
    )
    runtime.prepare(items, None)
    checkpoint = runtime.candidate_checkpoint(
        next_item_index=32,
        emitted_rows=32,
        successful_rows=30,
        error_rows=2,
        table_summary={"id": str(uuid.uuid4())},
    )
    runtime.persist(checkpoint)

    db_session.expire_all()
    stored = db_session.get(
        ConnectorStreamState,
        (connector.id, "scraped_pages"),
    )
    assert stored is not None
    assert stored.tenant_id == connector.tenant_id
    assert stored.project_branch_id == connector.project_branch_id

    reconstructed = _runtime(
        session_factory=session_factory,
        connector=connector,
        job_id=job_id,
    )
    assert reconstructed.reconcile_progress((99, 0, 0, 99), items=items) == (
        30,
        0,
        2,
        32,
    )

    later_job = _runtime(
        session_factory=session_factory,
        connector=connector,
        job_id=uuid.uuid4(),
    )
    assert later_job.reconcile_progress((30, 0, 2, 32), items=items) == (0, 0, 0, 0)
    assert reconstructed.reconcile_progress(
        (30, 0, 2, 32),
        items=list(reversed(items)),
    ) == (0, 0, 0, 0)


def test_committed_batch_is_readable_and_restart_upserts_remaining_rows(
    db_session: Session,
    session_factory,
    connector: ConnectorConfig,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    job_id = uuid.uuid4()
    items = [f"https://example.com/{index}" for index in range(3)]
    runtime = _runtime(
        session_factory=session_factory,
        connector=connector,
        job_id=job_id,
    )
    runtime.prepare(items, None)
    first_summary = runtime.commit_rows(
        [{"url": items[0], "status": "ok"}, {"url": items[1], "status": "ok"}],
        final_batch=False,
    )
    first_checkpoint = runtime.candidate_checkpoint(
        next_item_index=2,
        emitted_rows=2,
        successful_rows=2,
        error_rows=0,
        table_summary=first_summary,
    )
    runtime.persist(first_checkpoint)

    restarted = _runtime(
        session_factory=session_factory,
        connector=connector,
        job_id=job_id,
    )
    resumed = restarted.prepare(items, first_checkpoint.as_state())
    assert resumed.next_item_index == 2
    second_summary = restarted.commit_rows(
        [{"url": items[2], "status": "ok"}],
        final_batch=True,
    )
    restarted.persist(
        restarted.candidate_checkpoint(
            next_item_index=3,
            emitted_rows=3,
            successful_rows=3,
            error_rows=0,
            table_summary=second_summary,
        )
    )

    db_session.expire_all()
    table = db_session.scalars(
        select(DataTable).where(
            DataTable.connector_config_id == connector.id,
            DataTable.source_path == "firecrawl:Scraped pages",
        )
    ).one()
    assert table.row_count == 3
    result = read_datatable_rows(db_session, table)
    assert sorted(row["url"] for row in result.rows) == items
    events = db_session.scalars(
        select(DomainEvent)
        .where(
            DomainEvent.verb == "datatable.materialized",
            DomainEvent.asset_id == table.id,
        )
        .order_by(DomainEvent.emitted_at)
    ).all()
    assert [event.payload.get("downstream_policy") for event in events] == [
        "pipeline_deferred",
        None,
    ]
