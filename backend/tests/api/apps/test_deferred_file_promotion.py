"""The Library releases uploads before extraction and keeps conversion controllable."""
# ruff: noqa: F811 -- pytest injects the imported fixture by name.

import asyncio

import pytest
from dramatiq.middleware import Shutdown, TimeLimitExceeded

from backend.core.ingestion.results import IngestionCancelled
from backend.models.documents.documents import Document, DocumentChunk
from backend.modules.assets import AssetKind
from backend.tests.api.apps.test_file_promotion import (  # noqa: F401
    DOCX_MIME,
    _docx_bytes,
    _promotion_edges,
    _seed_file,
    ingestion_pipeline,
)
from backend.workers import runtime
from backend.workers.documents.file_promotion import run_file_promotion

pytestmark = pytest.mark.integration


@pytest.fixture
def stored_file(db_session, project, admin_user):
    return _seed_file(
        db_session,
        project,
        admin_user,
        data=_docx_bytes(),
        filename="report.docx",
        content_type=DOCX_MIME,
    )


@pytest.fixture
def dispatches(monkeypatch):
    from backend.workers.documents.file_promotion import promote_saved_file

    sent = []
    monkeypatch.setattr(promote_saved_file, "send", lambda *args: sent.append(args))
    return sent


def defer(client, project, file):
    return client.post(f"/api/projects/{project.id}/files/{file.id}/promote?defer_processing=true")


def execute(job_id, session_factory, ingestion_pipeline):
    loop = asyncio.new_event_loop()
    try:
        run_file_promotion(
            job_id,
            get_session=session_factory,
            update_job=lambda jid, **values: runtime.update_job(
                jid, session_factory=session_factory, **values
            ),
            get_pipeline=lambda: ingestion_pipeline,
            get_loop=lambda: loop,
            announce=lambda *args, **kwargs: None,
        )
    finally:
        loop.close()


def test_fast_ack_worker_completion_and_idempotency(
    admin_client,
    project,
    stored_file,
    dispatches,
    db_session,
    session_factory,
    ingestion_pipeline,
):
    response = defer(admin_client, project, stored_file)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "pending"
    assert response.json()["assets"] == []
    job_id = response.json()["job_id"]
    assert len(dispatches) == 1
    assert not _promotion_edges(db_session, stored_file.id, AssetKind.DOCUMENT)
    assert defer(admin_client, project, stored_file).json()["job_id"] == job_id
    assert len(dispatches) == 1

    execute(job_id, session_factory, ingestion_pipeline)
    read = admin_client.get(f"/api/jobs/{job_id}")
    assert read.status_code == 200, read.text
    job = read.json()
    assert job["status"] == "complete", job
    document = job["result_details"]["promotion_result"]["assets"][0]
    assert document["chunk_count"] > 0
    assert document["ingest_status"] == "complete"
    db_session.expire_all()
    assert len(_promotion_edges(db_session, stored_file.id, AssetKind.DOCUMENT)) == 1
    assert defer(admin_client, project, stored_file).json()["status"] == "existing"
    assert len(dispatches) == 1
    listed = admin_client.get(f"/api/jobs?project_id={project.id}&source_file_id={stored_file.id}")
    assert [row["id"] for row in listed.json()] == [job_id]


def test_queue_recovers_the_persisted_uploader_without_system_access(
    admin_client,
    project,
    stored_file,
    dispatches,
    admin_user,
    monkeypatch,
    session_factory,
):
    import os
    from types import SimpleNamespace

    from backend.workers import access_context, runtime
    from backend.workers.principal_recovery import recover_job_principal

    job_id = defer(admin_client, project, stored_file).json()["job_id"]
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(runtime, "get_session", session_factory)
    token = access_context._mode.set("principal")
    try:
        principal = recover_job_principal(
            SimpleNamespace(actor_name="promote_saved_file", args=[job_id])
        )
        assert principal.principal_id == str(admin_user.id)
        assert principal.kind == "user"
        assert not access_context.system_access_active()
    finally:
        access_context._mode.reset(token)


def test_global_administrator_conversion_uses_the_project_tenant(
    admin_client,
    project,
    stored_file,
    dispatches,
    admin_user,
    db_session,
    session_factory,
    ingestion_pipeline,
):
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.tests.support.asset_sharing_api import authenticate
    from backend.tests.support.database_roles import owner_role

    actor_id, tenant_id, file_id, project_id = (
        admin_user.id,
        project.tenant_id,
        stored_file.id,
        project.id,
    )
    with owner_role(db_session):
        admin_user.tenant_id = None
        db_session.add(admin_user)
        db_session.commit()
    authenticate(admin_client, admin_user)
    admin_client.headers.pop("X-Tenant-ID", None)
    response = admin_client.post(
        f"/api/projects/{project_id}/files/{file_id}/promote?defer_processing=true"
    )
    assert response.status_code == 200, response.text
    job_id = response.json()["job_id"]
    db_session.expire_all()
    with tenant_scope(tenant_id), principal_scope(AccessPrincipal("user", str(actor_id))):
        execute(job_id, session_factory, ingestion_pipeline)
    job = admin_client.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == "complete", job


def test_cancel_before_work_is_durable_and_retry_creates_new_job(
    admin_client,
    project,
    stored_file,
    dispatches,
    db_session,
    session_factory,
    ingestion_pipeline,
):
    job_id = defer(admin_client, project, stored_file).json()["job_id"]
    response = admin_client.post(f"/api/jobs/{job_id}/cancel")
    assert response.status_code == 202, response.text
    execute(job_id, session_factory, ingestion_pipeline)
    read = admin_client.get(f"/api/jobs/{job_id}").json()
    assert read["status"] == "cancelled"
    assert read["result_details"]["cancel_requested"] is True
    assert not _promotion_edges(db_session, stored_file.id, AssetKind.DOCUMENT)
    assert defer(admin_client, project, stored_file).json()["job_id"] != job_id


@pytest.mark.parametrize("interruption", [Shutdown, TimeLimitExceeded])
def test_interrupted_worker_records_a_retryable_failure(
    admin_client,
    project,
    stored_file,
    dispatches,
    session_factory,
    ingestion_pipeline,
    monkeypatch,
    interruption,
):
    job_id = defer(admin_client, project, stored_file).json()["job_id"]

    async def interrupted(**kwargs):
        raise interruption()

    monkeypatch.setattr(ingestion_pipeline, "process_file", interrupted)
    execute(job_id, session_factory, ingestion_pipeline)
    job = admin_client.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == "failed"
    assert "original file is saved" in job["error_message"]


def test_another_uploader_does_not_receive_the_first_persons_cached_job(
    admin_client,
    project,
    stored_file,
    dispatches,
    normal_user,
    db_session,
    session_factory,
    ingestion_pipeline,
):
    from backend.tests.support.asset_sharing_api import authenticate, member

    project_id, file_id = project.id, stored_file.id
    first = defer(admin_client, project, stored_file).json()["job_id"]
    execute(first, session_factory, ingestion_pipeline)
    first_document = admin_client.get(f"/api/jobs/{first}").json()["result_details"][
        "promotion_result"
    ]["assets"][0]["id"]
    member(db_session, project, normal_user, "editor")
    authenticate(admin_client, normal_user)
    response = admin_client.post(
        f"/api/projects/{project_id}/files/{file_id}/promote?defer_processing=true"
    )
    assert response.status_code == 200, response.text
    second = response.json()["job_id"]
    assert second != first and response.json()["assets"] == []
    execute(second, session_factory, ingestion_pipeline)
    job = admin_client.get(f"/api/jobs/{second}").json()
    assert job["status"] == "complete", job
    assert job["result_details"]["promotion_result"]["assets"][0]["id"] != first_document


def test_api_key_authority_cannot_be_promoted_to_a_human_background_job(
    admin_client,
    project,
    stored_file,
    admin_user,
    dispatches,
):
    from backend.api.auth import get_current_user
    from backend.core.auth.base import AuthUser

    delegated = AuthUser(
        user_id=str(admin_user.id),
        email=admin_user.email,
        display_name=admin_user.display_name,
        is_admin=True,
        tenant_id=admin_user.tenant_id,
        granted_scopes=["*"],
    )
    previous = dict(admin_client.app.dependency_overrides)
    admin_client.app.dependency_overrides[get_current_user] = lambda: delegated
    try:
        response = defer(admin_client, project, stored_file)
        assert response.status_code == 403, response.text
        assert not dispatches
    finally:
        admin_client.app.dependency_overrides.clear()
        admin_client.app.dependency_overrides.update(previous)


def test_job_owner_is_required_for_reads_streams_and_cancellation(
    admin_client,
    normal_user,
    db_session,
    project,
    stored_file,
    dispatches,
):
    from backend.tests.support.asset_sharing_api import authenticate, member

    member(db_session, project, normal_user)
    job_id = defer(admin_client, project, stored_file).json()["job_id"]
    authenticate(admin_client, normal_user)
    user_client = admin_client
    for path in [f"/api/jobs/{job_id}", f"/api/jobs/{job_id}/stream"]:
        assert user_client.get(path).status_code == 404
    assert user_client.post(f"/api/jobs/{job_id}/cancel").status_code == 404
    listed = user_client.get(f"/api/jobs?project_id={project.id}")
    assert listed.status_code == 200
    assert job_id not in [row["id"] for row in listed.json()]


def test_broker_failure_keeps_saved_file_and_records_retryable_failure(
    admin_client,
    project,
    stored_file,
    monkeypatch,
    db_session,
):
    from backend.workers.documents.file_promotion import promote_saved_file

    def fail(*args):
        raise RuntimeError("broker unavailable")

    monkeypatch.setattr(promote_saved_file, "send", fail)
    response = defer(admin_client, project, stored_file)
    assert response.status_code == 503
    listed = admin_client.get(
        f"/api/jobs?project_id={project.id}&source_file_id={stored_file.id}"
    ).json()
    assert listed[0]["status"] == "failed"
    assert admin_client.get(f"/api/projects/{project.id}/files/{stored_file.id}").json()["has_blob"]


def test_pipeline_checks_cancellation_after_extraction_before_indexing(
    project,
    ingestion_pipeline,
    db_session,
):
    cancelled = False

    def progress(details):
        nonlocal cancelled
        if details["phase_label"] == "Extracting document text":
            cancelled = True

    with pytest.raises(IngestionCancelled):
        asyncio.run(
            ingestion_pipeline.process_file(
                filename="cancelled.docx",
                data=_docx_bytes(),
                mime_type=DOCX_MIME,
                project_id=project.id,
                should_cancel=lambda: cancelled,
                on_progress=progress,
            )
        )
    from sqlmodel import select

    document = db_session.exec(
        select(Document).where(Document.source_path == "cancelled.docx")
    ).one()
    assert document.processing_status == "pending"
    assert not db_session.exec(
        select(DocumentChunk).where(DocumentChunk.document_id == document.id)
    ).all()


def test_upload_says_why_a_document_waits_when_no_search_model_is_connected(
    admin_client, project, stored_file, dispatches, monkeypatch
):
    from backend.core.llm import dispatch

    def no_search_model(_session, *, enforce_spend_limits=True):
        raise dispatch.EmbeddingModelMissingError()

    monkeypatch.setattr(dispatch, "get_active_embedder", no_search_model)
    response = defer(admin_client, project, stored_file)

    assert response.status_code == 200, response.text
    assert response.json()["indexing_blocked"].startswith("No search model is connected")


def test_upload_reports_nothing_when_a_search_model_is_connected(
    admin_client, project, stored_file, dispatches, monkeypatch
):
    from backend.core.llm import dispatch

    monkeypatch.setattr(
        dispatch, "get_active_embedder", lambda _session, *, enforce_spend_limits=True: object()
    )
    response = defer(admin_client, project, stored_file)

    assert response.status_code == 200, response.text
    assert response.json()["indexing_blocked"] is None
