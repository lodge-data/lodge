"""Current-viewer source floors for completed results from a pinned M2 version."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from typing import Literal

from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.core.auth.base import AuthUser
from backend.core.authz.memo import authz_memo_scope
from backend.core.db.session import get_session
from backend.core.middleware.principal_context import get_access_principal
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.knowledge.entity_resolution_checkpoints import EntityResolutionCheckpoint
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.modeling.lifecycle import ModelVersion
from backend.modules.modeling.snapshot_access import require_version
from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
    MODEL_REQUESTER_KEY,
    uses_model_asset,
)
from backend.modules.ontology.identity_resolution.durable_checkpoints import (
    CHECKPOINT_MODEL_INPUT_USE,
)
from backend.modules.ontology.identity_resolution.model_input_result_access import (
    require_run_input_reads,
)
from backend.modules.ontology.identity_resolution.model_input_use_reads import collect_input_uses
from backend.modules.permissions.data_access.record_admission import assert_governed

_NAMESPACE = re.compile(r"model-asset-([0-9a-f-]{36})-([0-9a-f]{12})\Z")
_MISSING_PIN = "The saved encoder result has no exact model version"
_UNAVAILABLE = (
    "Original model evidence is unavailable. "
    "Start a new authorized resolution run to replace this result."
)


def require_resolution_run_model_reads(
    session: Session,
    runs: Sequence[EntityResolutionRun],
    *,
    user: AuthUser,
    allow_operational: bool = False,
    operation: Literal["read", "export"] = "read",
) -> set[uuid.UUID]:
    """Keep normal read refusals; distinguish a withheld result after an action commits."""
    from backend.modules.ontology.identity_resolution.model_result_errors import ModelResultWithheld

    try:
        return _require_resolution_run_model_reads(
            session,
            runs,
            user=user,
            allow_operational=allow_operational,
            operation=operation,
        )
    except ModelResultWithheld:
        raise
    except HTTPException as exc:
        if exc.status_code not in {403, 404, 409}:
            raise
        raise ModelResultWithheld(exc.status_code, detail=exc.detail, headers=exc.headers) from None


def _require_resolution_run_model_reads(
    session: Session,
    runs: Sequence[EntityResolutionRun],
    *,
    user: AuthUser,
    allow_operational: bool = False,
    operation: Literal["read", "export"] = "read",
) -> set[uuid.UUID]:
    """Read historical pins as this viewer; stopped deployments need no new inference."""
    if not runs:
        return set()
    unavailable: set[uuid.UUID] = set()
    pinned = _pinned_runs(session, runs, unavailable=unavailable)
    if not pinned and not unavailable and not _has_input_uses(session, runs):
        return set()
    if unavailable and not allow_operational:
        raise HTTPException(409, _UNAVAILABLE)
    principal = get_access_principal()
    if (
        principal is None
        or user is None
        or principal.kind != user.principal_kind
        or principal.principal_id != user.user_id
    ):
        raise HTTPException(403, "The model result reader must match the current principal")
    from backend.api.modeling.routes import _model_or_404
    from backend.core.agent.authorized_tools import agent_principal

    with authz_memo_scope(enabled=False), get_session() as reader:
        assert_governed(reader)
        caller = agent_principal(reader, None, user.model_copy(deep=True))
        if not caller.user_id or caller.user_id != user.user_id:
            raise HTTPException(403, "The model result reader is unavailable")
        try:
            uses, consumers = collect_input_uses(reader, runs)
        except HTTPException as exc:
            if exc.status_code == 409 and allow_operational:
                return {run.id for run in runs}
            raise
        original_ids = {run.id for run in runs}
        pinned.extend(
            _pinned_runs(
                reader,
                [run for run in consumers if run.id not in original_ids],
                unavailable=unavailable,
            )
        )
        if unavailable and not allow_operational:
            raise HTTPException(409, _UNAVAILABLE)
        if uses and not pinned:
            if allow_operational:
                return {run.id for run in runs}
            raise HTTPException(409, _UNAVAILABLE)
        versions = {}
        checked = set()
        for run, config, version_id, digest_prefix in pinned:
            if version_id not in versions:
                versions[version_id] = visible_scoped_row_or_none(reader, ModelVersion, version_id)
            version = versions[version_id]
            if (
                version is None
                or version.project_id != run.project_id
                or version.tenant_id != run.tenant_id
                or not str(version.artifact_sha256 or "").startswith(digest_prefix)
                or (
                    "embedding_model_asset_id" in config
                    and config["embedding_model_asset_id"] != str(version.model_id)
                )
                or (
                    "embedding_artifact_sha256" in config
                    and config["embedding_artifact_sha256"] != version.artifact_sha256
                )
            ):
                raise HTTPException(404, "The saved encoder result is unavailable")
            if version_id not in checked:
                _model_or_404(reader, version.model_id, caller, "model.read")
                require_version(reader, version, operation=operation)
                checked.add(version_id)
        try:
            withheld = require_run_input_reads(
                reader, pinned, uses=uses, allow_operational=allow_operational, operation=operation
            )
        except HTTPException as exc:
            if exc.status_code == 409 and allow_operational:
                return {run.id for run in runs}
            raise
        return withheld | unavailable


def _pinned_runs(session, runs, *, unavailable):
    contracts = {
        row.id: row
        for row in session.exec(
            select(EntityResolutionContract).where(
                col(EntityResolutionContract.id).in_({run.contract_id for run in runs})
            )
        )
    }
    pinned = []
    for run in runs:
        contract = contracts.get(run.contract_id)
        if contract is None:
            unavailable.add(run.id)
            continue
        config = contract.splink_blocking_config or {}
        if not uses_model_asset(config):
            if MODEL_REQUESTER_KEY in (run.metadata_json or {}):
                unavailable.add(run.id)
            continue
        namespace = _NAMESPACE.fullmatch(str(config.get("embedding_model_version") or ""))
        if (
            contract.version != run.contract_version
            or contract.project_id != run.project_id
            or contract.tenant_id != run.tenant_id
            or namespace is None
            or config.get("embedding_project_id") != str(run.project_id)
        ):
            raise HTTPException(409, _MISSING_PIN)
        try:
            version_id = uuid.UUID(namespace[1])
            if (
                "embedding_model_version_id" in config
                and uuid.UUID(str(config["embedding_model_version_id"])) != version_id
            ):
                raise ValueError
        except ValueError:
            raise HTTPException(409, _MISSING_PIN) from None
        pinned.append((run, config, version_id, namespace[2]))
    return pinned


def _has_input_uses(session, runs) -> bool:
    roots = set()
    for run in runs:
        roots.add(run.id)
        raw = ((run.metadata_json or {}).get("resolution_cycle") or {}).get("cycle_run_id")
        try:
            roots.add(uuid.UUID(str(raw)) if raw else run.id)
        except ValueError:
            return True
    return (
        session.exec(
            select(EntityResolutionCheckpoint.id)
            .where(
                EntityResolutionCheckpoint.checkpoint_kind == CHECKPOINT_MODEL_INPUT_USE,
                col(EntityResolutionCheckpoint.producer_run_id).in_(roots),
            )
            .limit(1)
        ).first()
        is not None
    )
