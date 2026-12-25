"""Original source requirements for model values that outlive their inputs."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Collection, Iterator, Sequence
from contextlib import contextmanager
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import NestedTransaction
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import get_access_principal, in_http_request
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.modules.modeling.errors import ModelAdmissionError, ModelInputsRestricted
from backend.modules.modeling.input_evidence import transaction_identity
from backend.modules.modeling.read_fence import begin_fenced_reads

Operation = Literal["read", "export"]
#: Named by the database when only this entry's sources refused the reader.
_SOURCE_REFUSAL = "model_source_access"
_MISSING = (
    "This saved model content has no original access evidence. "
    "Register a newly reviewed version and rerun it."
)


def _worker(actor: uuid.UUID | None = None) -> None:
    """A system worker, or a principal worker acting as the person who owns the content."""
    from backend.workers.access_context import principal_worker_active, system_access_active

    if not in_http_request() and system_access_active():
        return
    principal = get_access_principal()
    if (
        actor is not None
        and principal_worker_active()
        and principal is not None
        and principal.kind == "user"
        and principal.principal_id == str(actor)
    ):
        return
    raise PermissionError("Model input publication requires a reviewed worker")


def _command(
    session: Session,
    kind: str,
    identity: uuid.UUID,
    command: str,
    *,
    data: Any = None,
    actor: uuid.UUID | None = None,
    worker: bool = False,
    operation: Operation = "read",
) -> dict[str, Any]:
    principal = get_access_principal()
    if worker:
        _worker(actor)
    elif principal is None or principal.kind != "user":
        raise ModelAdmissionError(
            "model_reader_unavailable", "A current person is required", status_code=403
        )
    encoded = (
        json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        if data is not None
        else None
    )
    tenant, branch = get_tenant_id(), current_project_branch_id()
    transaction, backend = transaction_identity(session)
    proof, signature = sign_auth_assertion(
        "lodge-db:model-snapshot",
        {
            "command": command,
            "kind": kind,
            "id": str(identity),
            "worker": worker,
            "actor": str(actor) if worker else principal.principal_id if principal else None,
            "tenant": str(tenant) if tenant else None,
            "branch": str(branch) if branch else None,
            "operation": operation,
            "transaction": transaction,
            "backend": backend,
            "data_sha256": hashlib.sha256(encoded.encode()).hexdigest()
            if encoded is not None
            else None,
        },
    )
    try:
        nested = session.connection().begin_nested if command == "require" else session.begin_nested
        with session.no_autoflush, nested():
            result = session.scalar(
                text("SELECT lodge_model_snapshot_command(:p,:s,:d)"),
                {"p": proof, "s": signature, "d": encoded},
            )
    except DBAPIError as exc:
        code = getattr(exc.orig, "pgcode", None)
        if code == "55000":
            raise ModelAdmissionError(
                "model_access_evidence_missing", _MISSING, status_code=409
            ) from None
        if code == "42501":
            if exc.orig.diag.constraint_name == _SOURCE_REFUSAL:
                raise ModelInputsRestricted() from None
            raise ModelAdmissionError(
                "model_content_unavailable",
                "The model's original inputs are unavailable to this reader",
                status_code=403,
            ) from None
        raise
    return result


@contextmanager
def _scope(subject) -> Iterator[None]:
    if get_tenant_id() is not None and get_tenant_id() != subject.tenant_id:
        raise PermissionError("Model content belongs to another organization")
    with tenant_scope(subject.tenant_id), selected_branch_scope(subject.project_branch_id):
        yield


def register_run(session: Session, run) -> None:
    principal = get_access_principal()
    with _scope(run):
        _command(
            session, "run", run.id, "register", actor=run.requested_by, worker=principal is None
        )


def capture_run(
    session: Session,
    run,
    *,
    read_tuples: set[str],
    export_tuples: set[str],
    schema_markings: Collection[str] = (),
) -> None:
    with _scope(run):
        _command(
            session,
            "run",
            run.id,
            "capture",
            actor=run.requested_by,
            worker=True,
            data={
                "read_tuples": sorted(read_tuples),
                "export_tuples": sorted(export_tuples),
                "schema_markings": sorted(schema_markings),
            },
        )


def capture_version(
    session: Session, version, *, sources: Sequence[dict] = (), parents: Sequence[dict] = ()
) -> None:
    from backend.models.modeling.lifecycle import ModelRun, ModelVersion

    inherited: dict[str, set[str]] = {"read_tuples": set(), "export_tuples": set()}
    links = (
        [{"kind": "run", "id": str(version.training_run_id)}]
        if version.training_run_id
        else parents
    )
    for link in links:
        model, guard = (
            (ModelRun, require_run) if link["kind"] == "run" else (ModelVersion, require_version)
        )
        parent = session.get(model, uuid.UUID(link["id"]))
        if parent is None:
            raise ModelAdmissionError("model_source_unavailable", _MISSING, status_code=409)
        proof = guard(session, parent)
        for kind in inherited:
            inherited[kind].update(proof[kind])
    principal = get_access_principal()
    with _scope(version):
        _command(
            session,
            "version",
            version.id,
            "capture",
            actor=version.created_by,
            worker=principal is None,
            data={
                "sources": list(sources),
                "parents": list(parents),
                **{kind: sorted(values) for kind, values in inherited.items()},
            },
        )


def _require(session: Session, subject, kind: str, operation: Operation) -> dict:
    with _require_evidence_scope(session, subject, kind, operation) as (evidence, _):
        return evidence


@contextmanager
def _require_evidence_scope(
    session: Session, subject, kind: str, operation: Operation
) -> Iterator[tuple[dict, NestedTransaction]]:
    try:
        worker = get_access_principal() is None
        actor = subject.requested_by if kind == "run" else subject.created_by
        caller_branch = current_project_branch_id()
        with _scope(subject):
            evidence = _command(
                session,
                kind,
                subject.id,
                "require",
                operation=operation,
                actor=actor,
                worker=worker,
            )
            from backend.models.projects.projects import Project
            from backend.modules.managed_pipelines.actor_access import actor_reader

            with session.no_autoflush:
                project = session.get(Project, subject.project_id)
            if project is None:
                raise ModelAdmissionError(
                    "model_project_unavailable", "Project unavailable", status_code=403
                )
            principal = get_access_principal()
            reader_id = uuid.UUID(principal.principal_id) if principal else actor
            with actor_reader(session, project, reader_id) as reader:
                from backend.modules.permissions.data_access.record_admission import assert_governed

                assert_governed(reader)
                connection = reader.connection()
                if connection.get_isolation_level() != "READ COMMITTED":
                    raise ModelAdmissionError(
                        "model_reader_isolation",
                        "Refresh model access in a new read-committed request",
                        status_code=409,
                    )
                read_fence = connection.begin_nested()
                try:
                    with Session(
                        connection, join_transaction_mode="rollback_only", autoflush=False
                    ) as current:
                        begin_fenced_reads(current)
                        assert_governed(current)
                        _current_inputs(current, evidence, operation)
                    # The fence holds the subject's evidence; the caller's own
                    # work (a branch request using a Main version) keeps its scope.
                    with selected_branch_scope(caller_branch):
                        yield evidence, read_fence
                finally:
                    if read_fence.is_active:
                        read_fence.rollback()
    except ModelAdmissionError as exc:
        raise HTTPException(exc.status_code, {"code": exc.code, "message": exc.message}) from None


def require_run(
    session: Session, run, *, operation: Operation = "read", record: bool = True
) -> dict:
    """``record=False`` verifies without recording a read (the background warm-up)."""
    evidence = _require(session, run, "run", operation)
    if record:
        from backend.core.agent.pipeline_read_evidence import record_model_read

        record_model_read(session, run, "run", evidence)
    return evidence


def require_version(session: Session, version, *, operation: Operation = "read") -> dict:
    evidence = _require(session, version, "version", operation)
    from backend.core.agent.pipeline_read_evidence import record_model_read

    record_model_read(session, version, "version", evidence)
    return evidence


@contextmanager
def version_evidence_scope(
    session: Session, version, *, operation: Operation = "read"
) -> Iterator[dict]:
    """Hold canonical source fences until an authorized producer captures its use."""
    from backend.core.agent.pipeline_read_evidence import record_model_read
    from backend.modules.permissions.data_access.record_admission import assert_governed

    assert_governed(session)
    if session.connection().get_isolation_level() != "READ COMMITTED":
        raise HTTPException(409, "Capture model inputs in a new read-committed request")
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:project,1963))"),
        {"project": str(version.project_id)},
    )
    with _require_evidence_scope(session, version, "version", operation) as (evidence, fence):
        # RELEASE promotes these read locks to this fresh reader's transaction;
        # its lifetime spans the producer's independent writer commit.
        fence.commit()
        record_model_read(session, version, "version", evidence)
        yield evidence


def _current_inputs(session: Session, evidence: dict, operation: Operation) -> None:
    from backend.modules.modeling.snapshot_inputs import require_current_inputs

    current = require_current_inputs(
        session,
        evidence.get("input_runs", ()),
        operation,
        reviewed_runs=evidence.get("reviewed_runs", ()),
    )
    for kind in ("read_tuples", "export_tuples", "schema_markings"):
        evidence[kind] = sorted(set(evidence.get(kind, ())) | current[kind])
    # The SQL receipt has authenticated these sources and every retained run digest.
    # A missing binding cannot certify that an old table input had no schema floor.
    sources = evidence.get("sources")
    if not isinstance(sources, list) or any(
        not isinstance(source, dict)
        or source.get("asset_kind") not in {"model", "file", "video", "datatable"}
        for source in sources
    ):
        raise ModelAdmissionError("model_schema_evidence_missing", _MISSING, status_code=409)
    tables = {
        str(uuid.UUID(source["asset_id"]))
        for source in sources
        if source["asset_kind"] == "datatable"
    }
    if evidence.get("captured") and not tables <= current["schema_tables"]:
        raise ModelAdmissionError("model_schema_evidence_missing", _MISSING, status_code=409)
    evidence["has_schema_inputs"] = bool(tables or current["schema_tables"])


def protect_output(session: Session, run, table, *, transaction_id: uuid.UUID) -> None:
    """Stamp original input floors before the table snapshot is published."""
    _worker()
    evidence = require_run(session, run)
    with _scope(run):
        _command(
            session,
            "run",
            run.id,
            "protect_output",
            actor=run.requested_by,
            worker=True,
            data={
                "table_id": str(table.id),
                "transaction_id": str(transaction_id),
                "read_tuples": evidence["read_tuples"],
                "export_tuples": evidence["export_tuples"],
            },
        )
