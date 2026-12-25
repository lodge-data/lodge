"""Exact authenticated serving admissions, current readers and derived floors."""

from __future__ import annotations

import copy
import hashlib
import json
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

from fastapi import HTTPException
from sqlalchemy import and_, exists, select, text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, col

from backend.core.auth.base import AuthUser
from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.authz.memo import authz_memo_scope
from backend.core.middleware.principal_context import (
    AccessPrincipal,
    get_access_principal,
    in_http_request,
    principal_scope,
)
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import (
    branch_scope_clause,
    current_project_branch_id,
    selected_branch_scope,
)
from backend.core.ontology.branch_visibility import is_main_owned, is_owned_by
from backend.models.access.users import User
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.modeling.lifecycle import ModelAsset, ModelVersion
from backend.models.modeling.serving import ModelDeployment, ModelInferenceRequest
from backend.models.project_branches import ProjectBranch
from backend.modules.modeling.snapshot_access import require_version, version_evidence_scope
from backend.modules.permissions.data_access.record_admission import (
    UngovernedSession,
    assert_governed,
)

Subject = ModelDeployment | ModelInferenceRequest


def inference_actor(actor: uuid.UUID | None) -> uuid.UUID:
    """Internal scorers inherit the authenticated person, never a supplied identity."""
    principal = get_access_principal()
    if principal is None or principal.kind != "user":
        raise HTTPException(403, "A current person must request model inference")
    try:
        authenticated = uuid.UUID(principal.principal_id)
    except ValueError:
        raise HTTPException(403, "A current person must request model inference") from None
    if actor is not None and actor != authenticated:
        raise HTTPException(403, "The inference requester must be the authenticated person")
    return authenticated


def deployment_usable(
    session: Session, deployment: ModelDeployment, branch_id: uuid.UUID | None
) -> bool:
    """Whether ``branch_id`` may infer against ``deployment``.

    Its own deployment, or a Main deployment of the same project whose model an
    active branch still inherits (it has not taken a branch copy of the model), exactly
    as the branch reads every other Main asset. Requests made this way belong to
    the branch, and lifecycle changes stay with the owner. One query, the same
    rule ``lodge_private.model_serving_branch_inherits`` enforces in the
    database.
    """
    if is_owned_by(deployment, branch_id):
        return True
    if branch_id is None or not is_main_owned(deployment):
        return False
    branch_live = exists().where(
        col(ProjectBranch.id) == branch_id,
        col(ProjectBranch.project_id) == deployment.project_id,
        col(ProjectBranch.tenant_id).is_not_distinct_from(deployment.tenant_id),
        col(ProjectBranch.status) == "active",
        col(ProjectBranch.archived_at).is_(None),
    )
    with selected_branch_scope(branch_id):
        # The branch's ordinary read rule: Main's model unless it took a copy.
        model_inherited = exists().where(
            col(ModelAsset.id) == deployment.model_id,
            branch_scope_clause(ModelAsset),
        )
        return bool(session.scalar(select(and_(branch_live, model_inherited))))


def _kind(subject: Subject | OntologyOperationRun) -> str:
    if isinstance(subject, OntologyOperationRun):
        return "operation"
    return "deployment" if isinstance(subject, ModelDeployment) else "inference"


def _command(
    session: Session,
    subject: Subject | OntologyOperationRun,
    command: str,
    *,
    data=None,
    worker=False,
):
    principal = get_access_principal()
    if worker:
        from backend.workers.access_context import system_access_active

        if in_http_request() or not system_access_active():
            raise PermissionError("Serving recovery requires a reviewed worker")
    elif principal is None or (command != "requests" and principal.kind != "user"):
        raise HTTPException(403, {"code": "model_reader_unavailable", "message": "Sign in again"})
    caller_branch = current_project_branch_id()
    # A branch may check (``require``) a Main deployment it inherits; every
    # other command, and every request or operation subject, is exact-scope.
    if caller_branch != subject.project_branch_id and not (
        command == "require"
        and isinstance(subject, ModelDeployment)
        and deployment_usable(session, subject, caller_branch)
    ):
        raise HTTPException(404, "Model serving request not found")
    encoded = (
        json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        if data is not None
        else None
    )
    with tenant_scope(subject.tenant_id):
        xact_id, backend_pid = session.execute(
            text("SELECT pg_current_xact_id()::text, pg_backend_pid()")
        ).one()
        payload, signature = sign_auth_assertion(
            "lodge-db:model-serving-intent",
            {
                "command": command,
                "kind": _kind(subject),
                "id": str(subject.id),
                "actor": principal.principal_id if principal is not None else None,
                "reader_kind": principal.kind if principal else None,
                "worker": worker,
                "tenant": str(subject.tenant_id) if subject.tenant_id else None,
                # The caller's scope, never the subject's: the receiver decides
                # whether this scope may use a deployment another scope owns.
                "branch": str(caller_branch) if caller_branch else None,
                "transaction": xact_id,
                "backend": backend_pid,
                "data_sha256": hashlib.sha256(encoded.encode()).hexdigest()
                if encoded is not None
                else None,
            },
        )
        try:
            nested = (
                session.connection().begin_nested
                if command == "capture_use"
                else session.begin_nested
            )
            with nested():
                return session.scalar(
                    text("SELECT lodge_model_serving_intent(:p,:s,:d)"),
                    {"p": payload, "s": signature, "d": encoded},
                )
        except DBAPIError as exc:
            code = getattr(exc.orig, "pgcode", None)
            if code == "55000":
                raise HTTPException(
                    409,
                    {
                        "code": "model_serving_evidence_missing",
                        "message": "This saved serving request has no original access evidence. "
                        "Create a new deployment or inference request.",
                    },
                ) from None
            if code == "42501":
                raise HTTPException(
                    403,
                    {
                        "code": "model_content_unavailable",
                        "message": "The model or its original inputs are unavailable",
                    },
                ) from None
            raise


@contextmanager
def _reader(
    session: Session, subject: Subject, actor: uuid.UUID, capability: str, *, fresh=False
) -> Iterator[Session]:
    with tenant_scope(subject.tenant_id), principal_scope(AccessPrincipal("user", str(actor))):
        if not fresh:
            try:
                assert_governed(session)
            except UngovernedSession:
                pass
            else:
                _authorize_reader(session, subject, actor, capability)
                yield session
                return
        from backend.workers.runtime import get_session

        with get_session() as reader:
            assert_governed(reader)
            _authorize_reader(reader, subject, actor, capability)
            yield reader


def _authorize_reader(session, subject, actor, capability):
    from backend.core.auth.asset_capability import verify_project_capability
    from backend.core.policies.compliance_gates import (
        ProjectPolicyOperation,
        verify_project_export_controls,
        verify_project_irb_active,
    )

    account = session.get(User, actor)
    if (
        account is None
        or not account.is_active
        or (account.force_password_change and capability in {"model.infer", "model.release"})
        or (
            account.tenant_id != subject.tenant_id
            and not (account.is_admin and account.tenant_id is None)
        )
    ):
        raise HTTPException(403, "Model reader is no longer active in this organization")
    user = AuthUser(
        user_id=str(account.id),
        email=account.email,
        display_name=account.display_name,
        is_admin=account.is_admin,
        tenant_id=account.tenant_id,
        force_password_change=account.force_password_change,
    )
    verify_project_capability(
        session,
        subject.project_id,
        user,
        capability,
        detail="Model serving content unavailable",
    )
    verify_project_irb_active(
        session, subject.project_id, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
    )
    verify_project_export_controls(
        session, subject.project_id, user, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
    )


def register_intent(
    session: Session,
    subject: Subject,
    *,
    sources: Sequence[dict] = (),
    targets: Sequence[dict] = (),
    operation_run_id: uuid.UUID | None = None,
) -> None:
    """Seal a fresh admission, never certify an old unsigned control row."""
    principal = get_access_principal()
    if principal is None or principal.kind != "user":
        raise HTTPException(403, "A current person must admit model serving")
    actor = uuid.UUID(principal.principal_id)
    capability = "model.release" if isinstance(subject, ModelDeployment) else "model.infer"
    with _reader(session, subject, actor, capability) as reader:
        version = reader.get(ModelVersion, subject.model_version_id)
        if version is None or version.model_id != subject.model_id:
            raise HTTPException(404, "Model version not found")
        evidence = require_version(reader, version)
    _command(
        session,
        subject,
        "register",
        data={
            "sources": list(sources),
            "targets": list(targets),
            "operation_run_id": str(operation_run_id) if operation_run_id else None,
            "read_tuples": evidence["read_tuples"],
            "export_tuples": evidence["export_tuples"],
            **_schema_evidence(evidence),
        },
    )


@contextmanager
def serving_reader(
    session: Session, subject: Subject, *, capability: str = "model.read"
) -> Iterator[tuple[Session, dict]]:
    """HTTP keeps its viewer; only a signed original intent can restore a worker person."""
    actor, capability = _serving_actor(session, subject, capability)
    with (
        authz_memo_scope(enabled=False),
        _reader(session, subject, actor, capability, fresh=True) as reader,
    ):
        version = reader.get(ModelVersion, subject.model_version_id)
        if version is None or version.model_id != subject.model_id:
            raise HTTPException(404, "Model version not found")
        evidence = require_version(reader, version)
        intent = _command(reader, subject, "require", data=_schema_evidence(evidence))
        yield (
            reader,
            {
                **evidence,
                **{
                    name: sorted(set(evidence.get(name, ())) | set(intent.get(name, ())))
                    for name in ("read_tuples", "export_tuples", "schema_markings")
                },
            },
        )


def _serving_actor(session: Session, subject: Subject, capability: str) -> tuple[uuid.UUID, str]:
    principal = get_access_principal()
    if principal is None:
        actor = uuid.UUID(_command(session, subject, "actor", worker=True)["actor_id"])
        capability = "model.release" if isinstance(subject, ModelDeployment) else "model.infer"
    elif principal.kind == "user":
        actor = uuid.UUID(principal.principal_id)
    else:
        raise HTTPException(403, "A current person must read model serving content")
    return actor, capability


@contextmanager
def inference_use_scope(session: Session, request: ModelInferenceRequest) -> Iterator[None]:
    """Capture actual handoff floors; the owning handoff commits while fences stay held."""
    if session.is_modified(request):
        raise HTTPException(409, "Persist the exact inference handoff before capturing its inputs")
    use = {
        "input_sha256": request.input_sha256,
        "model_version_id": str(request.model_version_id),
        "deployment_id": str(request.deployment_id),
        "routing_state": copy.deepcopy(request.routing_state),
    }
    actor, capability = _serving_actor(session, request, "model.infer")
    with (
        authz_memo_scope(enabled=False),
        _reader(session, request, actor, capability, fresh=True) as reader,
    ):
        version = reader.get(ModelVersion, request.model_version_id)
        if version is None or version.model_id != request.model_id:
            raise HTTPException(404, "Model version not found")
        with version_evidence_scope(reader, version) as evidence:
            intent = _command(reader, request, "require", data=_schema_evidence(evidence))
            data = {
                name: sorted(set(evidence.get(name, ())) | set(intent.get(name, ())))
                for name in ("read_tuples", "export_tuples", "schema_markings")
            }
            with Session(
                reader.connection(), join_transaction_mode="rollback_only", autoflush=False
            ) as current:
                assert_governed(current)
                _authorize_reader(current, request, actor, capability)
            _command(
                session,
                request,
                "capture_use",
                data={
                    **data,
                    "has_schema_inputs": evidence["has_schema_inputs"],
                    "capture_use": use,
                },
            )
            yield


def _schema_evidence(evidence: dict) -> dict:
    if not isinstance(evidence.get("schema_markings"), list) or not isinstance(
        evidence.get("has_schema_inputs"), bool
    ):
        raise HTTPException(409, "Current model schema evidence is unavailable")
    return {
        "schema_markings": evidence["schema_markings"],
        "has_schema_inputs": evidence["has_schema_inputs"],
    }


def protect_inference_properties(session: Session, request: ModelInferenceRequest) -> None:
    evidence = require_serving_intent(session, request, capability="model.infer")
    # The receiver serializes classification writes. Release the independent
    # reader fence first so this writer cannot wait on its own connection.
    _command(
        session,
        request,
        "protect",
        data={
            **{key: evidence[key] for key in ("read_tuples", "export_tuples")},
            **_schema_evidence(evidence),
        },
    )


def seal_inference_result(session: Session, request: ModelInferenceRequest) -> None:
    """Retain exact completed bytes even if authority was withdrawn during the call."""
    session.flush()
    _command(session, request, "complete", worker=get_access_principal() is None)


def require_serving_intent(
    session: Session, subject: Subject, *, capability: str = "model.read"
) -> dict:
    with serving_reader(session, subject, capability=capability) as (_, evidence):
        return evidence


def operation_request_ids(session: Session, runs) -> dict[str, str]:
    """Lookup sealed associations after the route's operation.read admission.

    Public request rows and cached operation results cannot rewrite which
    original inference produced a run. The transaction-bound signature limits
    this private lookup to this admitted backend call and exact scoped IDs.
    """
    if not runs:
        return {}
    return _command(
        session, runs[0], "requests", data={"operation_ids": [str(run.id) for run in runs]}
    )
