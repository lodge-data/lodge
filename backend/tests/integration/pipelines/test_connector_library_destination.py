"""Separate connector execution must place real outputs beside its saved pipeline."""

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.library_context import (
    get_library_folder,
    library_destination_scope,
    library_folder_scope,
)
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.documents.documents import Document
from backend.models.pipelines.definitions import ManagedPipelineDefinition, ManagedPipelineNode
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.modules.library import operations as library
from backend.modules.library.destinations import DestinationUnavailable, connector_destination
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401
from backend.workers.connectors.sync_actor import run_connector_sync_actor

pytestmark = pytest.mark.integration


@pytest.fixture
def pipeline(owner_engine, access_fixture):
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        root = library.project_root(session, f.project)
        folder = library.create_folder(session, f.project, root, "Source data")
        with library_folder_scope(folder):
            definition = ManagedPipelineDefinition(
                tenant_id=f.tenant,
                project_id=f.project,
                name="Source sync",
                workspace_kind="workflow_automation",
            )
            session.add(definition)
            session.commit()
        run = ManagedPipelineRun(
            tenant_id=f.tenant,
            project_id=f.project,
            definition_id=definition.id,
            definition_version=1,
            run_key=str(uuid.uuid4()),
            trigger_reason="manual",
        )
        session.add(run)
        session.commit()
        return SimpleNamespace(f=f, folder=folder, root=root, definition=definition.id, run=run.id)


def _context(p):
    return {"source": "managed_pipeline", "pipeline_run_id": str(p.run)}


def _document(owner_engine, p, title):
    with Session(owner_engine) as session:
        doc = Document(
            tenant_id=p.f.tenant, project_id=p.f.project, title=title, source_path=str(uuid.uuid4())
        )
        session.add(doc)
        session.commit()
        return doc.id


def _placed(owner_engine, document_id):
    with Session(owner_engine) as session:
        return session.execute(
            text(
                "SELECT folder_id FROM asset_folder_placements "
                "WHERE asset_kind='document' AND logical_asset_id=:id"
            ),
            {"id": document_id},
        ).scalar_one()


@pytest.mark.parametrize("outcome", ["success", "source_error", "foreign_run"])
def test_actual_worker_restores_folder_for_startup_and_ingestion_and_cleans_up(
    owner_engine, pipeline, monkeypatch, outcome
):
    p = pipeline
    docs = []
    failures = []

    @contextmanager
    def sessions():
        with Session(owner_engine) as session:
            yield session

    def start(**kwargs):
        docs.append(_document(owner_engine, p, "Source startup"))
        return SimpleNamespace(source=SimpleNamespace(), streams=[], pipeline=None, loop=None)

    def ingest(**kwargs):
        docs.append(_document(owner_engine, p, "Synced table"))
        if outcome == "source_error":
            raise RuntimeError("Source failed")
        return SimpleNamespace(
            sync_result=None,
            result_details={},
            cumulative_processed_document_ids=set(),
            prior_document_count=0,
        )

    setup = SimpleNamespace(
        connector_type="test",
        should_return=False,
        project_id=uuid.uuid4() if outcome == "foreign_run" else p.f.project,
        connector_snapshot=SimpleNamespace(account_id=None),
        credentials={},
        connector_config_json={},
        started_by=None,
        prior_processed_files=0,
        prior_skipped_files=0,
        prior_failed_files=0,
        prior_total_files=0,
        dispatch_context=_context(p),
        cumulative_processed_document_ids=set(),
        reprocess=False,
    )
    monkeypatch.setattr(
        "backend.workers.connectors.sync_setup.load_connector_sync_setup", lambda **kwargs: setup
    )
    monkeypatch.setattr("backend.workers.connectors.sync_source.start_connector_sync_source", start)
    monkeypatch.setattr("backend.workers.connectors.sync_runner.run_connector_sync_streams", ingest)
    monkeypatch.setattr(
        "backend.workers.connectors.sync_completion.complete_connector_sync", lambda **kwargs: None
    )

    def failure(**kwargs):
        failures.append(kwargs["exc"])
        return SimpleNamespace(keep_dispatch_lock_for_retry=False, should_return=False)

    monkeypatch.setattr(
        "backend.workers.connectors.sync_failure.handle_connector_sync_failure", failure
    )

    def noop(*args, **kwargs):
        return None

    with (
        tenant_scope(p.f.tenant),
        library_folder_scope(None),
        library_destination_scope("personal"),
    ):
        run_connector_sync_actor(
            job_id=str(uuid.uuid4()),
            connector_id=str(uuid.uuid4()),
            retry_token=None,
            refresh_settings=noop,
            get_session=sessions,
            get_pipeline=noop,
            get_loop=noop,
            update_job=noop,
            job_result_details=lambda _: {},
            job_progress_counts=lambda _: {},
            update_pipeline_connector_progress=noop,
            pipeline_source_progress_reporter=noop,
            announce_documents_ingested=noop,
            release_dispatch_lock=noop,
            advance_pipeline_for_connector_job=noop,
            connector_error_from_sync_result=noop,
            enqueue_retry=noop,
            connector_job_retry_delay_seconds=noop,
            transient_failure_escalation_threshold=3,
            listing_progress_update_every_files=10,
            listing_progress_update_min_seconds=1,
            pipeline_node_progress_update_min_seconds=1,
        )
        assert get_library_folder() is None
    if outcome == "foreign_run":
        assert docs == []
        assert len(failures) == 1 and isinstance(failures[0], DestinationUnavailable)
    else:
        assert len(docs) == 2, failures
        assert all(_placed(owner_engine, d) == p.folder for d in docs)
        assert [str(e) for e in failures] == (
            ["Source failed"] if outcome == "source_error" else []
        )


def test_placement_is_resolved_at_execution_after_pipeline_move(owner_engine, pipeline):
    p = pipeline
    with tenant_scope(p.f.tenant), Session(owner_engine) as session:
        folder = library.create_folder(session, p.f.project, p.root, "New destination")
        library.move_items(
            session, p.f.project, [library.ItemRef("workflow_automation", p.definition)], folder
        )
        session.commit()
    with (
        tenant_scope(p.f.tenant),
        connector_destination(lambda: Session(owner_engine), p.f.project, _context(p)),
    ):
        doc = _document(owner_engine, p, "After move")
    assert _placed(owner_engine, doc) == folder


def test_the_sync_step_places_outputs_in_its_own_folder(owner_engine, pipeline):
    p = pipeline
    with tenant_scope(p.f.tenant), Session(owner_engine) as session:
        asana = library.create_folder(session, p.f.project, p.root, "Asana")
        session.add(
            ManagedPipelineNode(
                tenant_id=p.f.tenant,
                project_id=p.f.project,
                definition_id=p.definition,
                node_key="sync_asana",
                node_type="connector_sync",
                display_name="Sync Asana",
                config={"connector_id": str(uuid.uuid4()), "output_folder_id": str(asana)},
            )
        )
        session.commit()
    for node_key, expected in (("sync_asana", asana), (None, p.folder)):
        context = {**_context(p), "pipeline_node_key": node_key} if node_key else _context(p)
        with (
            tenant_scope(p.f.tenant),
            connector_destination(lambda: Session(owner_engine), p.f.project, context),
        ):
            doc = _document(owner_engine, p, f"Synced by {node_key}")
        assert _placed(owner_engine, doc) == expected


@pytest.mark.parametrize("context", [None, {"source": "old_sync"}])
def test_older_jobs_stay_shared_and_ignore_personal_request_context(
    owner_engine, pipeline, context
):
    p = pipeline
    with (
        tenant_scope(p.f.tenant),
        library_folder_scope(p.folder),
        library_destination_scope("personal"),
    ):
        with connector_destination(lambda: Session(owner_engine), p.f.project, context):
            doc = _document(owner_engine, p, "Legacy sync")
        assert get_library_folder() == p.folder
    assert _placed(owner_engine, doc) == p.root


def test_foreign_and_missing_runs_cannot_choose_a_destination(owner_engine, pipeline):
    p = pipeline
    with tenant_scope(p.f.tenant):
        for project, context in [
            (uuid.uuid4(), _context(p)),
            (p.f.project, {"source": "managed_pipeline", "pipeline_run_id": str(uuid.uuid4())}),
        ]:
            with pytest.raises(DestinationUnavailable):
                with connector_destination(lambda: Session(owner_engine), project, context):
                    pytest.fail("Destination was accepted")


def test_private_pipeline_does_not_make_automated_outputs_private(owner_engine, pipeline):
    from backend.core.middleware.library_context import (
        DeferredDestination,
        deferred_destination_scope,
    )

    p = pipeline
    owner = uuid.UUID(p.f.principal.principal_id)
    with tenant_scope(p.f.tenant), Session(owner_engine) as session:
        with deferred_destination_scope(DeferredDestination(None, owner)):
            definition = ManagedPipelineDefinition(
                tenant_id=p.f.tenant,
                project_id=p.f.project,
                name="Private pipeline",
                workspace_kind="workflow_automation",
                owner_id=owner,
            )
            session.add(definition)
            session.commit()
        run = ManagedPipelineRun(
            tenant_id=p.f.tenant,
            project_id=p.f.project,
            definition_id=definition.id,
            definition_version=1,
            run_key=str(uuid.uuid4()),
            trigger_reason="manual",
        )
        session.add(run)
        session.commit()
        context = {"source": "managed_pipeline", "pipeline_run_id": str(run.id)}
    with (
        tenant_scope(p.f.tenant),
        connector_destination(lambda: Session(owner_engine), p.f.project, context),
    ):
        doc = _document(owner_engine, p, "Shared automation")
    assert _placed(owner_engine, doc) == p.root
