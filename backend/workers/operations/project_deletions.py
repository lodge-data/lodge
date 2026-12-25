"""Execute project deletion with a durable, resumable storage cleanup manifest."""

import logging
import uuid
from typing import Any

import dramatiq
from sqlalchemy import text
from sqlmodel import col, select

import backend.workers.runtime as runtime
from backend.api.projects.deletions import authorize_deletion
from backend.core.auth.base import AuthUser
from backend.core.runtime import (
    Refused,
    RunCancellationRequested,
    RunLeaseLost,
    apply_run_timeouts,
    cancel_run,
    claim_run,
    complete_run,
    fail_run,
    lock_run_for_commit,
    report_progress,
    run_lease,
)
from backend.models.access.users import User
from backend.models.operations.project_deletions import TERMINAL, ProjectDeletion
from backend.models.projects.projects import Project
from backend.modules.events.bus import build_domain_event, deferred_dispatch, publish_and_persist
from backend.modules.projects.deletion_run_kind import DELETION_RUN_KIND

logger = logging.getLogger(__name__)


class DeletionCancelled(Exception):
    """The operator stopped the remaining work."""


def progress(
    job_id: uuid.UUID,
    token: uuid.UUID,
    phase: str,
    completed: int = 0,
    total: int = 0,
    database_pid: int | None = None,
    storage_cursor: str | None = None,
) -> None:
    values: dict[str, Any] = {"completed": completed, "total": total, "database_pid": database_pid}
    if storage_cursor is not None:
        values[storage_cursor] = completed
    report_progress(
        DELETION_RUN_KIND,
        job_id,
        lease_token=token,
        stage=phase,
        done=completed,
        total=total,
        values=values,
        session_factory=runtime.get_session,
        cancel_requested_field="cancel_requested_at",
    )


def _remove_records(
    job_id: uuid.UUID, token: uuid.UUID, user: AuthUser, project_id: uuid.UUID
) -> None:
    from backend.core.db.owner_operations import drop_asset_table
    from backend.models.documents.documents import Document
    from backend.models.documents.workspace_attachments import DocumentWorkspaceAttachment
    from backend.models.documents.workspaces import DocumentWorkspace
    from backend.models.file_asset import FileAsset
    from backend.models.knowledge.hive_raw_envelopes import HiveRawEnvelope
    from backend.models.tables.data_tables import DataTable
    from backend.models.tables.files import DataTableFile
    from backend.models.tables.identity_files import DataTableIdentityFileIndex
    from backend.models.tables.transactions import DataTableTransaction
    from backend.models.video_storyboards import VideoStoryboard
    from backend.models.workspaces.network_graph_artifact_requests import (
        NetworkGraphArtifactRequest,
    )

    with deferred_dispatch(), runtime.get_session() as session:
        apply_run_timeouts(session, DELETION_RUN_KIND)
        session.execute(
            text("SELECT set_config('application_name', :tag, true)"),
            {"tag": f"project-delete:{job_id}"},
        )
        pid = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
        progress(job_id, token, "Preparing project deletion", database_pid=pid)
        project = session.scalars(
            select(Project).where(Project.id == project_id).with_for_update()
        ).one()
        from backend.core.ingestion.connector_staging_owner import require_no_connector_staging

        require_no_connector_staging(session, project_id, project.tenant_id)
        from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
        from backend.modules.permissions.data_access.table_storage_project import (
            claim_project_table_storage,
        )

        with principal_scope(AccessPrincipal("user", user.user_id)):
            authorize_deletion(session, project_id, user)

        keys = []
        for model, field in (
            (Document, Document.original_blob_key),
            (DataTable, DataTable.archived_parquet_key),
            (HiveRawEnvelope, HiveRawEnvelope.blob_key),
            (FileAsset, FileAsset.blob_key),
            (DocumentWorkspace, DocumentWorkspace.blob_key),
            (DocumentWorkspaceAttachment, DocumentWorkspaceAttachment.blob_key),
            (NetworkGraphArtifactRequest, NetworkGraphArtifactRequest.blob_key),
            (DataTableIdentityFileIndex, DataTableIdentityFileIndex.parquet_object_key),
            (VideoStoryboard, VideoStoryboard.blob_key),
        ):
            keys.extend(
                session.scalars(
                    select(field).where(model.project_id == project_id).with_for_update()
                ).all()
            )
        tables = session.scalars(
            select(DataTable).where(DataTable.project_id == project_id).with_for_update()
        ).all()
        for ledger_model, ledger_field in (
            (DataTableTransaction, DataTableTransaction.parquet_object_key),
            (DataTableTransaction, DataTableTransaction.delta_object_key),
            (DataTableFile, DataTableFile.parquet_object_key),
        ):
            keys.extend(
                session.scalars(
                    select(ledger_field)
                    .join(DataTable, col(ledger_model.datatable_id) == col(DataTable.id))
                    .where(DataTable.project_id == project_id)
                    .with_for_update(of=ledger_model)
                ).all()
            )
        manifest = {
            "keys": list(
                dict.fromkeys(key for key in keys if key and not key.startswith("iceberg://"))
            ),
            "tables": [
                {
                    "id": str(table.id),
                    "project_id": str(table.project_id),
                    "tenant_id": str(table.tenant_id) if table.tenant_id else None,
                }
                for table in tables
                if table.storage_format == "iceberg"
            ],
        }
        for index, table in enumerate(tables):
            progress(
                job_id, token, "Removing database tables", index, len(tables), database_pid=pid
            )
            drop_asset_table(session, table.pg_table_name)
        progress(job_id, token, "Removing project records", database_pid=pid)
        # Publish before deleting: SET NULL retains the audit event at commit.
        deletion_event = publish_and_persist(
            session,
            build_domain_event(
                verb="project.deleted",
                actor_id=uuid.UUID(user.user_id),
                project_id=project.id,
                tenant_id=project.tenant_id,
                payload={
                    "project_id": str(project.id),
                    "name": project.name,
                    "deletion_id": str(job_id),
                },
            ),
        )
        session.delete(project)
        session.flush()
        # The reviewed deletion actor uses the system pool for its cascade. Bind
        # its revalidated persisted initiator only to this exact lease claim.
        with principal_scope(AccessPrincipal("user", user.user_id)):
            storage = claim_project_table_storage(
                session, project_id, job_id, token, user, manifest["keys"]
            )
        managed = storage["claimed"] + storage["retained"]
        managed_keys = {obj["key"] for obj in managed}
        managed_catalogs = {
            obj["id"] for obj in managed if obj["storage_kind"] == "iceberg_catalog"
        }
        manifest["keys"] = [key for key in manifest["keys"] if key not in managed_keys]
        manifest["table_objects"] = [
            obj for obj in storage["claimed"] if obj["storage_kind"] in {"parquet", "iceberg_file"}
        ]
        manifest["tables"] = [
            spec for spec in manifest["tables"] if spec["id"] not in managed_catalogs
        ] + [obj for obj in storage["claimed"] if obj["storage_kind"] == "iceberg_catalog"]
        manifest["retained_table_objects"] = storage["retained"]
        lock_run_for_commit(session, DELETION_RUN_KIND, job_id, token)
        # Lock only after the cascade: cancellation remains available during long SQL.
        job = session.scalars(
            select(ProjectDeletion).where(ProjectDeletion.id == job_id).with_for_update()
        ).one()
        session.refresh(job)
        if job.cancel_requested:
            raise DeletionCancelled()
        # Preserve every storage pointer atomically with deletion, before removing bytes.
        job.storage_manifest = manifest
        job.records_deleted = True
        job.phase = "Removing stored files"
        job.database_pid = None
        session.add(job)
        session.commit()
        session.refresh(deletion_event)


def _run(job_id: uuid.UUID, token: uuid.UUID) -> None:
    from backend.core.project_branches.namespace import assert_main_branch_external_mutation

    assert_main_branch_external_mutation("project deletion cleanup")
    with runtime.get_session() as session:
        job = session.scalars(select(ProjectDeletion).where(ProjectDeletion.id == job_id)).one()
        if job.cancel_requested:
            raise DeletionCancelled()
        user = AuthUser.model_validate(job.principal)
        project_id = job.target_project_id
        records_deleted = job.records_deleted
        if not records_deleted:
            current = session.get(User, uuid.UUID(user.user_id))
            if current is None or not current.is_active:
                raise RuntimeError("The requesting account is no longer active")
            from backend.core.agent.credential_authority import credential_is_current

            if not credential_is_current(session, user):
                raise RuntimeError("The requesting credential is no longer active")
            user = user.model_copy(
                update={
                    "is_admin": current.is_admin and user.is_admin,
                    "key_owner_is_admin": current.is_admin and user.key_owner_is_admin,
                    "tenant_id": current.tenant_id,
                }
            )
    if not records_deleted:
        progress(job_id, token, "Checking project access")
        _remove_records(job_id, token, user, project_id)
    with runtime.get_session() as session:
        job = session.get(ProjectDeletion, job_id)
        assert job is not None
        session.refresh(job)

    from backend.core.middleware.tenant_context import tenant_scope

    with tenant_scope(job.tenant_id):
        _cleanup_storage(job, token)
    with runtime.get_session() as session:
        lock_run_for_commit(session, DELETION_RUN_KIND, job_id, token)
        job = session.get(ProjectDeletion, job_id)
        assert job is not None
        session.refresh(job)
        if job.cancel_requested:
            raise DeletionCancelled()
        from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
        from backend.modules.permissions.data_access.table_storage_project import (
            finish_project_table_storage,
        )

        with principal_scope(AccessPrincipal("user", user.user_id)):
            finish_project_table_storage(session, job, token, user)
        retained = len(job.storage_manifest.get("retained_table_objects", []))
        phase = (
            f"Project deleted; {retained} stored objects retained"
            if retained
            else "Project deleted"
        )
        complete_run(
            session,
            DELETION_RUN_KIND,
            job_id,
            lease_token=token,
            status="succeeded",
            values={"phase": phase, "principal": {}, "database_pid": None},
        )
        session.commit()


def _cleanup_storage(job: ProjectDeletion, token: uuid.UUID) -> None:
    from backend.core.tables.iceberg.writer import drop_datatable_table
    from backend.models.tables.data_tables import DataTable
    from backend.modules.object_storage.factory import get_object_storage
    from backend.modules.object_storage.tenant_scoped import project_storage_scope

    job_id = job.id
    manifest = job.storage_manifest
    keys = [
        {"key": key, "tenant_id": job.tenant_id, "project_id": job.target_project_id}
        for key in manifest.get("keys", [])
    ] + manifest.get("table_objects", [])
    files_completed = job.files_completed
    tables_completed = job.tables_completed
    if files_completed < len(keys):
        progress(job_id, token, "Removing stored files", files_completed, len(keys))
        for index in range(files_completed, len(keys)):
            spec = keys[index]
            with project_storage_scope(
                uuid.UUID(str(spec["tenant_id"])) if spec["tenant_id"] else None,
                uuid.UUID(str(spec["project_id"])),
            ):
                if spec.get("storage_kind") == "iceberg_file":
                    from backend.modules.object_storage.allocated_cleanup import (
                        delete_allocated_warehouse_object,
                    )

                    with runtime.get_session() as session:
                        lock_run_for_commit(session, DELETION_RUN_KIND, job_id, token)
                        if not delete_allocated_warehouse_object(session, spec):
                            session.execute(
                                text(
                                    "UPDATE lodge_private.table_storage_objects SET state='active' "
                                    "WHERE project_id=:p AND object_key=:key"
                                ),
                                {"p": spec["project_id"], "key": spec["key"]},
                            )
                            current = session.get(ProjectDeletion, job_id)
                            saved = dict(current.storage_manifest)
                            retained = list(saved.get("retained_table_objects", []))
                            if spec not in retained:
                                retained.append(spec)
                            current.storage_manifest = {**saved, "retained_table_objects": retained}
                            session.add(current)
                        session.commit()
                else:
                    storage = get_object_storage()
                    storage.delete(spec["key"])
            progress(
                job_id,
                token,
                "Removing stored files",
                index + 1,
                len(keys),
                storage_cursor="files_completed",
            )
    tables = manifest.get("tables", [])
    for index in range(tables_completed, len(tables)):
        spec = tables[index]
        progress(job_id, token, "Removing table storage", index, len(tables))
        table = DataTable.model_construct(
            id=uuid.UUID(spec["id"]),
            project_id=uuid.UUID(spec["project_id"]),
            tenant_id=uuid.UUID(spec["tenant_id"]) if spec["tenant_id"] else None,
        )
        drop_datatable_table(
            table,
            strict=True,
            checkpoint=lambda: progress(
                job_id, token, "Removing table storage", index, len(tables)
            ),
        )
        progress(
            job_id,
            token,
            "Removing table storage",
            index + 1,
            len(tables),
            storage_cursor="tables_completed",
        )


@dramatiq.actor(
    max_retries=0,
    queue_name="background",
    time_limit=DELETION_RUN_KIND.actor_time_limit_ms(),
    notify_shutdown=True,
)
def run_project_deletion(job_id: str) -> None:
    identifier = uuid.UUID(job_id)
    with runtime.get_session() as session:
        claim = claim_run(session, DELETION_RUN_KIND, identifier)
        session.commit()
    if isinstance(claim, Refused):
        return
    token = claim.lease_token
    try:
        with run_lease(DELETION_RUN_KIND, identifier, lease_token=token):
            _run(identifier, token)
    except RunLeaseLost:
        logger.info("Project deletion %s no longer owns its lease", identifier)
    except BaseException as exc:
        logger.exception("Project deletion %s stopped", identifier)
        with runtime.get_session() as session:
            row = session.get(ProjectDeletion, identifier)
            if row is not None:
                session.refresh(row)
            if row is None or row.status in TERMINAL or row.lease_token != token:
                return
            cancelled = row.cancel_requested or isinstance(
                exc, (DeletionCancelled, RunCancellationRequested)
            )
            phase = (
                "Cleanup paused; project already removed"
                if row.records_deleted
                else "Project deletion stopped"
            )
            if cancelled:
                cancel_run(
                    session,
                    DELETION_RUN_KIND,
                    identifier,
                    lease_token=token,
                    status="cancelled",
                    values={"phase": phase, "database_pid": None},
                )
            else:
                from backend.core.ingestion.connector_staging_owner import (
                    ConnectorStagingInProgress,
                )

                fail_run(
                    session,
                    DELETION_RUN_KIND,
                    identifier,
                    lease_token=token,
                    error=(
                        str(exc)
                        if isinstance(exc, ConnectorStagingInProgress)
                        else "Deletion failed. Retry to continue from the saved cleanup manifest."
                    ),
                    values={"phase": phase, "database_pid": None},
                )
            session.commit()
        if not isinstance(exc, Exception):
            raise
