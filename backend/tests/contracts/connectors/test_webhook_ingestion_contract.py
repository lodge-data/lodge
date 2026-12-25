"""Real HTTP receipt, database inbox, worker stream, and governed table transactions."""

import json
import uuid
from contextlib import nullcontext
from datetime import datetime, timezone
from unittest.mock import Mock

import httpx
import pytest
from fastapi import FastAPI
from sqlmodel import Session, select

from backend.api.connectors import webhooks as api
from backend.config import settings
from backend.core.connectors.runtime import SyncCancelledError
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.epicor import EpicorSource
from backend.core.connectors.sources.paperless_parts import PaperlessPartsSource
from backend.core.connectors.webhooks import dispatch
from backend.core.connectors.webhooks.receipt import accept_webhook
from backend.core.connectors.webhooks.stream import _load_events
from backend.core.tables.duckdb.single import read_datatable_rows
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.connectors.webhook_events import ConnectorWebhookEvent
from backend.models.tables.data_tables import DataTable
from backend.tests.support.pipeline_actors import (  # noqa: F401
    as_pipeline_worker,
    pipeline_actor_scope,
)
from backend.tests.unit.operations.test_connector_webhook_signatures import PAYLOAD, SECRET, signature

pytestmark = pytest.mark.integration


@pytest.fixture
def webhook_setup(db_session, session_factory, connector, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    connection = db_session.connection()
    monkeypatch.setattr(
        "backend.core.db.session._session_factory",
        lambda: Session(bind=connection, join_transaction_mode="create_savepoint"),
    )
    for name in ("resource_operation", "storage_capacity", "storage_release"):
        monkeypatch.setattr(
            f"backend.core.tables.iceberg.metered_fileio.{name}", lambda **kw: nullcontext()
        )
    connector.connector_type = "paperless_parts"
    connector.config_json = {"webhook_enabled": True}
    connector.credentials_encrypted = encrypt_credentials(
        {"api_token": "token", "webhook_signing_secret": SECRET}
    )
    db_session.add(connector)
    db_session.commit()
    monkeypatch.setattr(api, "get_session", session_factory)
    monkeypatch.setattr(api, "dispatch_received_events", Mock())
    app = FastAPI()
    app.include_router(api.router, prefix="/connectors")
    return app, connector


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["paperless_parts", "epicor"])
async def test_signed_receipt_worker_replay_and_provenance(
    webhook_setup, db_session, session_factory, kind
):
    app, connector = webhook_setup
    connector.connector_type = kind
    db_session.add(connector)
    db_session.commit()
    raw = json.dumps(
        {**PAYLOAD, "data": {"status": "error", "number": 12, "nested": ["x" * 4000]}}
    ).encode()
    header = "Paperless-Parts-Signature" if kind == "paperless_parts" else "Lodge-Event-Signature"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            f"/connectors/{connector.id}/webhook", content=raw, headers={header: signature(raw)}
        )
        assert response.status_code == 202, response.text
        event_id = response.json()["event_id"]
        duplicate = await client.post(
            f"/connectors/{connector.id}/webhook", content=raw, headers={header: signature(raw)}
        )
        assert duplicate.json()["event_id"] == event_id
    events = db_session.exec(select(ConnectorWebhookEvent)).all()
    assert len(events) == 1
    assert events[0].raw_body.encode() == raw
    assert events[0].processed_at is None
    credentials = {
        "api_token": "token",
        "webhook_signing_secret": SECRET,
        "api_key": "k",
        "username": "u",
        "password": "p",
    }
    config = {
        "webhook_enabled": True,
        "baq_url": "https://example.com/api/v2/odata/C/BaqSvc/Q/Data",
        "primary_keys": ["number"],
    }
    cls = PaperlessPartsSource if kind == "paperless_parts" else EpicorSource
    for _ in range(2):
        source = cls(credentials, config)
        source.bind_runtime(session_factory=session_factory, connector=connector)
        source.api.get = Mock(side_effect=AssertionError("No upstream scans for push ingestion"))
        source.set_runtime_context({"webhook_event_ids": [event_id]})
        records = [r async for r in source.streams()[0].read_records(SyncMode.INCREMENTAL)]
        assert "status" not in records[0].data
        source.finalize_sync(
            session_factory=session_factory, connector=connector, processed_document_ids=[]
        )
    db_session.expire_all()
    table = db_session.exec(
        select(DataTable).where(DataTable.connector_config_id == connector.id)
    ).one()
    assert table.tenant_id == connector.tenant_id
    assert table.project_id == connector.project_id
    assert table.source_path == f"{kind}:webhook_events"
    assert table.live_transaction_id is not None
    rows = read_datatable_rows(db_session, table).rows
    assert len(rows) == 1
    assert rows[0]["source_payload"].encode() == raw
    assert json.loads(rows[0]["data"])["status"] == "error"
    assert db_session.get(ConnectorWebhookEvent, (connector.id, event_id)).processed_at is not None
    for values in (
        {"id": uuid.uuid4(), "project_id": connector.project_id, "tenant_id": connector.tenant_id},
        {"id": connector.id, "project_id": uuid.uuid4(), "tenant_id": connector.tenant_id},
        {"id": connector.id, "project_id": connector.project_id, "tenant_id": uuid.uuid4()},
    ):
        source._connector = Mock(**values)
        with pytest.raises(RuntimeError, match="scope"):
            _load_events(source, [event_id])


@pytest.mark.asyncio
async def test_auth_and_body_limits_at_http_boundary(webhook_setup, db_session):
    app, connector = webhook_setup
    body = json.dumps(PAYLOAD).encode()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        url = f"/connectors/{connector.id}/webhook"
        for path, raw, headers in [
            (url, body, {}),
            (url, body + b" ", {"Paperless-Parts-Signature": signature(b"{}")}),
            (
                f"/connectors/{uuid.uuid4()}/webhook",
                body,
                {"Paperless-Parts-Signature": signature(body)},
            ),
        ]:
            response = await client.post(path, content=raw, headers=headers)
            assert response.status_code == 401
        response = await client.post(url, content=b"x" * (4 * 1024 * 1024 + 1))
        assert response.status_code == 413
    assert not db_session.exec(select(ConnectorWebhookEvent)).all()


def _receive(db_session, connector, number: int = 12) -> str:
    body = json.dumps({**PAYLOAD, "data": {"number": number}}).encode()
    return accept_webhook(
        db_session, connector.id, body, {"paperless-parts-signature": signature(body)}
    ).event_id


def _listening_pipeline(db_session, project, connector, admin_user):
    from backend.models.pipelines import ManagedPipelineDefinitionCreate
    from backend.modules.managed_pipelines import create_pipeline_definition

    definition = create_pipeline_definition(
        db_session,
        project=project,
        actor_id=admin_user.id,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": f"Paperless events {uuid.uuid4()}",
                "nodes": [
                    {
                        "node_key": "read_events",
                        "node_type": "connector_sync",
                        "display_name": "Read events",
                        "config": {
                            "connector_id": str(connector.id),
                            "dispatch_mode": "pipeline",
                        },
                    }
                ],
                "triggers": [
                    {
                        "trigger_key": "events",
                        "trigger_type": "connector_event",
                        "display_name": "When Paperless sends events",
                        "config": {"connector_id": str(connector.id)},
                    }
                ],
            }
        ),
    )
    db_session.commit()
    return definition


@pytest.fixture
def offered_runs(monkeypatch):
    offered: list[uuid.UUID] = []
    monkeypatch.setattr(
        "backend.workers.managed_pipelines.enqueue_managed_pipeline_advance",
        lambda **kwargs: offered.append(kwargs["run_id"]),
    )
    return offered


def _runs(db_session):
    from backend.models.pipelines import ManagedPipelineRun

    return db_session.exec(select(ManagedPipelineRun)).all()


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_events_with_no_listening_pipeline_stay_stored_and_unclaimed(
    webhook_setup, db_session, monkeypatch, offered_runs
):
    from backend.workers.ingest import process_connector_sync

    _, connector = webhook_setup
    event_id = _receive(db_session, connector)
    monkeypatch.setattr(
        process_connector_sync, "send", Mock(side_effect=AssertionError("no bare sync"))
    )

    assert as_pipeline_worker(dispatch.dispatch_pending_events)(db_session, connector.id) is False
    assert as_pipeline_worker(dispatch.recover_pending_events)(db_session) == 0

    db_session.expire_all()
    event = db_session.get(ConnectorWebhookEvent, (connector.id, event_id))
    assert event.job_id is None and event.processed_at is None
    assert db_session.exec(select(IngestionJob)).all() == []
    assert _runs(db_session) == []
    assert offered_runs == []


def _hold_dispatch_lock(monkeypatch):
    for name in ("recover_stale_dispatch_lock", "release_dispatch_lock"):
        monkeypatch.setattr(f"backend.modules.managed_pipelines.runtime.connector.{name}", Mock())
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runtime.connector.acquire_dispatch_lock",
        Mock(return_value=True),
    )
    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.bind_dispatch_lock_owner", Mock())


def _event(db_session, connector, event_id):
    db_session.expire_all()
    return db_session.get(ConnectorWebhookEvent, (connector.id, event_id))


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_events_start_one_run_that_claims_its_batch_once_and_reads_exactly_it(
    webhook_setup, db_session, monkeypatch, offered_runs, project, admin_user
):
    from backend.modules.managed_pipelines import advance_pipeline_run
    from backend.modules.managed_pipelines.dispatch.connector_events import release_job_events
    from backend.workers.ingest import process_connector_sync

    _, connector = webhook_setup
    definition = _listening_pipeline(db_session, project, connector, admin_user)
    first = _receive(db_session, connector, 1)
    second = _receive(db_session, connector, 2)
    _hold_dispatch_lock(monkeypatch)
    sent: list[dict] = []
    monkeypatch.setattr(process_connector_sync, "send", lambda **kwargs: sent.append(kwargs))

    assert as_pipeline_worker(dispatch.dispatch_pending_events)(db_session, connector.id) is True
    [run] = _runs(db_session)
    assert run.definition_id == definition.id
    assert run.trigger_reason == "connector_event"
    assert run.input_fingerprints["start_node_keys"] == ["read_events"]
    assert offered_runs == [run.id]
    # The run claimed the whole batch when it was created.
    assert {_event(db_session, connector, e).pipeline_run_id for e in (first, second)} == {run.id}

    # A third event arrives while that run is open: no second run, still unclaimed.
    third = _receive(db_session, connector, 3)
    assert as_pipeline_worker(dispatch.dispatch_pending_events)(db_session, connector.id) is False
    assert len(_runs(db_session)) == 1
    assert _event(db_session, connector, third).pipeline_run_id is None

    advance_pipeline_run(db_session, project=project, run_id=run.id)
    db_session.commit()
    db_session.expire_all()
    [job] = db_session.exec(select(IngestionJob)).all()
    assert job.pipeline_run_id == run.id and job.pipeline_node_key == "read_events"
    context = job.result_details["dispatch_context"]
    assert sorted(context["webhook_event_ids"]) == sorted([first, second])
    assert len(sent) == 1

    # The sync processed one event and failed: only the other goes back to the inbox.
    _event(db_session, connector, first).processed_at = datetime.now(timezone.utc)
    db_session.commit()
    assert release_job_events(db_session, job) == 1
    db_session.commit()
    assert _event(db_session, connector, first).pipeline_run_id == run.id
    assert _event(db_session, connector, second).pipeline_run_id is None


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_a_broken_sibling_connection_does_not_hold_event_runs(
    webhook_setup, db_session, monkeypatch, offered_runs, project, admin_user
):
    from backend.models.connectors.configs import ConnectorConfig
    from backend.models.pipelines import ManagedPipelineNode

    _, connector = webhook_setup
    definition = _listening_pipeline(db_session, project, connector, admin_user)
    broken = ConnectorConfig(
        tenant_id=connector.tenant_id,
        project_id=connector.project_id,
        connector_type=connector.connector_type,
        display_name="Broken sibling",
        credentials_encrypted=connector.credentials_encrypted,
        status="error",
        last_error_kind="config_invalid",
        config_json={},
    )
    db_session.add(broken)
    db_session.flush()
    # A second, independent sync step in the same pipeline, for a connection that
    # retrying cannot fix. The event run never reaches it.
    db_session.add(
        ManagedPipelineNode(
            definition_id=definition.id,
            project_id=definition.project_id,
            tenant_id=definition.tenant_id,
            node_key="sync_broken",
            node_type="connector_sync",
            display_name="Sync broken",
            config={"connector_id": str(broken.id), "dispatch_mode": "pipeline"},
            dependencies=[],
        )
    )
    db_session.commit()
    _receive(db_session, connector, 1)
    _hold_dispatch_lock(monkeypatch)

    assert as_pipeline_worker(dispatch.dispatch_pending_events)(db_session, connector.id) is True
    [run] = _runs(db_session)
    assert run.input_fingerprints["start_node_keys"] == ["read_events"]


def _finish(db_session, run_id, *, cancelled=False, monkeypatch=None):
    from backend.models.pipelines import ManagedPipelineRun
    from backend.modules.managed_pipelines.runs.finalization import finalize_run

    if monkeypatch is not None:
        monkeypatch.setattr(
            "backend.core.jobs.cancel_flag.is_run_cancel_requested", lambda _run_id: cancelled
        )
    run = db_session.get(ManagedPipelineRun, run_id)
    finalize_run(db_session, run, {}, now=datetime.now(timezone.utc))
    db_session.commit()
    return run


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_a_run_that_joins_an_open_sync_hands_its_events_back_when_it_ends(
    webhook_setup, db_session, monkeypatch, offered_runs, project, admin_user
):
    from backend.models.pipelines import ManagedPipelineRunNode
    from backend.modules.managed_pipelines import advance_pipeline_run

    _, connector = webhook_setup
    _listening_pipeline(db_session, project, connector, admin_user)
    event_id = _receive(db_session, connector, 1)
    assert as_pipeline_worker(dispatch.dispatch_pending_events)(db_session, connector.id) is True
    [run] = _runs(db_session)

    # Another sync of the connection is already open; the run follows it
    # instead of starting its own, so no job of this run reads the events.
    open_sync = IngestionJob(
        project_id=project.id,
        tenant_id=project.tenant_id,
        started_by=admin_user.id,
        connector_id=connector.id,
        job_type="connector_sync",
        status="running",
    )
    db_session.add(open_sync)
    db_session.commit()
    _hold_dispatch_lock(monkeypatch)
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runtime.connector.acquire_dispatch_lock",
        Mock(return_value=False),
    )
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runtime.connector_job_lookup.dispatch_lock_owner",
        Mock(return_value=str(open_sync.id)),
    )
    advance_pipeline_run(db_session, project=project, run_id=run.id)
    db_session.commit()
    [node] = db_session.exec(
        select(ManagedPipelineRunNode).where(ManagedPipelineRunNode.run_id == run.id)
    ).all()
    # It follows the open sync and dispatched none of its own.
    assert str(open_sync.id) in json.dumps(node.output_assets)
    assert db_session.exec(select(IngestionJob)).all() == [open_sync]
    event = _event(db_session, connector, event_id)
    assert (event.pipeline_run_id, event.job_id) == (run.id, None)

    # The followed sync finishes and the run ends: the events go back to the inbox.
    open_sync.status = "completed"
    node.status = "succeeded"
    db_session.add_all([open_sync, node])
    db_session.commit()
    assert _finish(db_session, run.id, monkeypatch=monkeypatch).status == "succeeded"
    assert _event(db_session, connector, event_id).pipeline_run_id is None

    # The next pass offers them to a new run, which claims them.
    assert as_pipeline_worker(dispatch.recover_pending_events)(db_session) == 1
    [new_run] = [other for other in _runs(db_session) if other.id != run.id]
    assert _event(db_session, connector, event_id).pipeline_run_id == new_run.id


@pytest.mark.usefixtures("pipeline_actor_scope")
@pytest.mark.parametrize("ending", ["cancelled", "worker_failed"])
def test_a_run_ended_before_its_sync_step_hands_its_events_back(
    webhook_setup, db_session, monkeypatch, offered_runs, project, admin_user, ending
):
    from backend.workers.managed_pipelines import _mark_run_failed_after_worker_exception

    _, connector = webhook_setup
    _listening_pipeline(db_session, project, connector, admin_user)
    event_id = _receive(db_session, connector, 1)
    assert as_pipeline_worker(dispatch.dispatch_pending_events)(db_session, connector.id) is True
    [run] = _runs(db_session)
    assert _event(db_session, connector, event_id).pipeline_run_id == run.id

    if ending == "cancelled":
        assert _finish(db_session, run.id, cancelled=True, monkeypatch=monkeypatch).status == (
            "cancelled"
        )
    else:
        _mark_run_failed_after_worker_exception(
            db_session, run_id=run.id, exc=RuntimeError("worker died")
        )
        db_session.commit()

    event = _event(db_session, connector, event_id)
    assert (event.pipeline_run_id, event.job_id, event.processed_at) == (None, None, None)


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_recovery_releases_events_held_by_a_run_that_already_ended(
    webhook_setup, db_session, offered_runs, project, admin_user
):
    from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineRunNode

    _, connector = webhook_setup
    _listening_pipeline(db_session, project, connector, admin_user)
    event_id = _receive(db_session, connector, 1)
    assert as_pipeline_worker(dispatch.dispatch_pending_events)(db_session, connector.id) is True
    [run] = _runs(db_session)
    # A run that ended on a release that did not hand events back.
    for node in db_session.exec(
        select(ManagedPipelineRunNode).where(ManagedPipelineRunNode.run_id == run.id)
    ).all():
        node.status = "cancelled"
        db_session.add(node)
    ended = db_session.get(ManagedPipelineRun, run.id)
    ended.status = "cancelled"
    db_session.add(ended)
    db_session.commit()
    assert _event(db_session, connector, event_id).pipeline_run_id == run.id

    assert as_pipeline_worker(dispatch.recover_pending_events)(db_session) == 1
    [new_run] = [other for other in _runs(db_session) if other.id != run.id]
    assert _event(db_session, connector, event_id).pipeline_run_id == new_run.id


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_a_run_never_claims_another_connections_events(
    webhook_setup, db_session, offered_runs, project, admin_user
):
    from backend.models.connectors.configs import ConnectorConfig

    _, connector = webhook_setup
    _listening_pipeline(db_session, project, connector, admin_user)
    other = ConnectorConfig(
        tenant_id=connector.tenant_id,
        project_id=connector.project_id,
        connector_type=connector.connector_type,
        display_name="Other Paperless",
        credentials_encrypted=connector.credentials_encrypted,
        config_json={"webhook_enabled": True},
    )
    db_session.add(other)
    db_session.commit()
    mine = _receive(db_session, connector, 1)
    theirs = _receive(db_session, other, 1)

    assert as_pipeline_worker(dispatch.dispatch_pending_events)(db_session, connector.id) is True
    [run] = _runs(db_session)
    assert _event(db_session, connector, mine).pipeline_run_id == run.id
    assert _event(db_session, other, theirs).pipeline_run_id is None
    # Nothing listens to the other connection, so its event waits, unclaimed.
    assert as_pipeline_worker(dispatch.dispatch_pending_events)(db_session, other.id) is False


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_recovery_skips_dead_listeners_and_takes_the_oldest_wait_first(
    webhook_setup, db_session, offered_runs, project, admin_user
):
    from backend.models.connectors.configs import ConnectorConfig
    from backend.modules.managed_pipelines.dispatch.connector_events import (
        connectors_ready_for_events,
    )

    _, paused_one = webhook_setup
    paused = _listening_pipeline(db_session, project, paused_one, admin_user)
    paused.triggers_enabled = False
    db_session.add(paused)
    live_ones = []
    for name in ("Live A", "Live B"):
        live = ConnectorConfig(
            tenant_id=paused_one.tenant_id,
            project_id=paused_one.project_id,
            connector_type=paused_one.connector_type,
            display_name=name,
            credentials_encrypted=paused_one.credentials_encrypted,
            config_json={"webhook_enabled": True},
        )
        db_session.add(live)
        db_session.commit()
        _listening_pipeline(db_session, project, live, admin_user)
        live_ones.append(live)
    # The paused listener's backlog is the oldest; Live B waits longer than Live A.
    _receive(db_session, paused_one, 1)
    _receive(db_session, live_ones[1], 1)
    _receive(db_session, live_ones[0], 1)

    receives = ConnectorConfig.config_json["webhook_enabled"].as_boolean().is_(True)
    ready = as_pipeline_worker(connectors_ready_for_events)(db_session, receives=receives, limit=1)
    assert ready == [live_ones[1].id]
    assert as_pipeline_worker(connectors_ready_for_events)(
        db_session, receives=receives, limit=10
    ) == [live_ones[1].id, live_ones[0].id]


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_the_connection_says_why_events_wait(
    webhook_setup, db_session, offered_runs, project, admin_user
):
    from backend.core.connectors.reads import connector_read

    _, connector = webhook_setup
    _receive(db_session, connector, 1)
    _receive(db_session, connector, 2)
    view = connector_read(db_session, connector)
    assert (view.waiting_events, view.waiting_reason) == (2, "no_listener")

    definition = _listening_pipeline(db_session, project, connector, admin_user)
    definition.triggers_enabled = False
    db_session.add(definition)
    db_session.commit()
    view = connector_read(db_session, connector)
    assert (view.waiting_reason, view.waiting_pipeline_id) == ("listener_paused", definition.id)

    definition.triggers_enabled = True
    db_session.add(definition)
    db_session.commit()
    view = connector_read(db_session, connector)
    assert (view.waiting_events, view.waiting_reason) == (0, None)


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_open_run_leaves_receipt_for_scheduler(
    webhook_setup, db_session, monkeypatch, offered_runs, project, admin_user
):
    _, connector = webhook_setup
    _listening_pipeline(db_session, project, connector, admin_user)
    event_id = _receive(db_session, connector)
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.connector_pipelines.dispatch.connector_pipeline_ready",
        Mock(return_value=False),
    )
    assert as_pipeline_worker(dispatch.dispatch_pending_events)(db_session, connector.id) is False
    assert db_session.get(ConnectorWebhookEvent, (connector.id, event_id)).job_id is None
    assert _runs(db_session) == []
    dispatch_mock = Mock(return_value=True)
    monkeypatch.setattr(dispatch, "dispatch_pending_events", dispatch_mock)
    assert as_pipeline_worker(dispatch.recover_pending_events)(db_session) == 1
    assert dispatch_mock.call_args.args[1] == connector.id


@pytest.mark.asyncio
async def test_cancel_does_not_acknowledge_receipt(webhook_setup, db_session, session_factory):
    _, connector = webhook_setup
    body = json.dumps(PAYLOAD).encode()
    event_id = accept_webhook(
        db_session, connector.id, body, {"paperless-parts-signature": signature(body)}
    ).event_id
    source = PaperlessPartsSource(
        {"api_token": "t", "webhook_signing_secret": SECRET}, {"webhook_enabled": True}
    )
    source.bind_runtime(session_factory=session_factory, connector=connector)
    source.set_runtime_context({"webhook_event_ids": [event_id]})
    source.set_cancel_checker(lambda: True)
    with pytest.raises(SyncCancelledError):
        _ = [r async for r in source.streams()[0].read_records(SyncMode.INCREMENTAL)]
    assert db_session.get(ConnectorWebhookEvent, (connector.id, event_id)).processed_at is None


@pytest.mark.parametrize("state", ["disabled", "disconnected", "branch", "wrong_key", "policy"])
def test_receipt_rejects_revocation_and_policy(webhook_setup, db_session, monkeypatch, state):
    from fastapi import HTTPException

    from backend.core.connectors.webhooks import receipt
    from backend.core.policies.project_policy import ProjectPolicyError

    _, connector = webhook_setup
    body = json.dumps(PAYLOAD).encode()
    headers = {"paperless-parts-signature": signature(body)}
    if state == "disabled":
        connector.config_json = {"webhook_enabled": False}
    elif state == "disconnected":
        connector.status = "disconnected"
    elif state == "branch":
        # No commit: exercise the scope rejection before SQL autoflush.
        connector.project_branch_id = uuid.uuid4()
    elif state == "wrong_key":
        headers = {"paperless-parts-signature": signature(body, secret="02" * 32)}
    else:
        monkeypatch.setattr(
            receipt,
            "enforce_project_policy",
            Mock(side_effect=ProjectPolicyError("irb", "blocked")),
        )
    with db_session.no_autoflush, pytest.raises(HTTPException) as error:
        accept_webhook(db_session, connector.id, body, headers)
    assert error.value.status_code == (403 if state == "policy" else 401)
    connector.project_branch_id = None
    assert not db_session.exec(select(ConnectorWebhookEvent)).all()


@pytest.mark.parametrize(("kind", "accepted"), [("rate_limited", True), ("auth_revoked", False)])
def test_receipt_follows_whether_an_errored_connection_is_still_in_service(
    webhook_setup, db_session, kind, accepted
):
    # Repeated rate limits put the connection in error, but its pipelines keep
    # syncing it, so the provider's events must keep landing. An error that
    # only a person can fix refuses them.
    from fastapi import HTTPException

    _, connector = webhook_setup
    connector.status = "error"
    connector.last_error_kind = kind
    db_session.add(connector)
    db_session.commit()
    body = json.dumps(PAYLOAD).encode()
    headers = {"paperless-parts-signature": signature(body)}
    if accepted:
        assert accept_webhook(db_session, connector.id, body, headers).event_id
    else:
        with pytest.raises(HTTPException) as error:
            accept_webhook(db_session, connector.id, body, headers)
        assert error.value.status_code == 401


@pytest.mark.asyncio
async def test_table_commit_failure_keeps_receipt_unacknowledged(
    webhook_setup, db_session, session_factory, monkeypatch
):
    from backend.core.connectors.webhooks import stream

    _, connector = webhook_setup
    raw = json.dumps(PAYLOAD).encode()
    event_id = accept_webhook(
        db_session, connector.id, raw, {"paperless-parts-signature": signature(raw)}
    ).event_id
    source = PaperlessPartsSource(
        {"api_token": "t", "webhook_signing_secret": SECRET}, {"webhook_enabled": True}
    )
    source.bind_runtime(session_factory=session_factory, connector=connector)
    source.set_runtime_context({"webhook_event_ids": [event_id]})
    monkeypatch.setattr(
        stream, "commit_tabular_table", Mock(side_effect=RuntimeError("storage unavailable"))
    )
    with pytest.raises(RuntimeError, match="storage unavailable"):
        _ = [r async for r in source.streams()[0].read_records(SyncMode.INCREMENTAL)]
    assert db_session.get(ConnectorWebhookEvent, (connector.id, event_id)).processed_at is None


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_a_pipeline_created_for_a_webhook_connection_listens_for_its_events(
    webhook_setup, db_session, offered_runs, project, admin_user
):
    from backend.models.pipelines import ManagedPipelineTrigger
    from backend.modules.managed_pipelines.connector_pipelines import create_connection_pipeline
    from backend.modules.managed_pipelines.dispatch.connector_events import listening_trigger

    _, connector = webhook_setup
    definition = create_connection_pipeline(
        db_session, project=project, connector=connector, name="Orders", actor_id=admin_user.id
    )
    db_session.commit()

    kinds = {
        trigger.trigger_type
        for trigger in db_session.exec(
            select(ManagedPipelineTrigger).where(
                ManagedPipelineTrigger.definition_id == definition.id
            )
        ).all()
    }
    assert kinds == {"manual", "connector_event"}
    assert listening_trigger(db_session, connector).definition_id == definition.id
