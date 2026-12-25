"""Immutable access evidence for exact pipeline values that outlive their source."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import (
    AccessPrincipal,
    get_access_principal,
    principal_scope,
)
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.actor_access import run_actor
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineSnapshotRefused,
    ManagedPipelineValidationError,
)
from backend.modules.managed_pipelines.runs.state import OUTSIDE_PARTIAL_SCOPE
from backend.modules.managed_pipelines.runtime.model_snapshot_sources import (
    _require_model_sources,
)

SNAPSHOT = "snapshot_access"
Operation = Literal["read", "export"]
_MISSING = "This saved pipeline output has no access evidence. Rerun its producing step."


_QUOTED_CONTENT = ("rows", "text", "content_base64", "preview_text", "preview_rows")
_ONTOLOGY_KINDS = frozenset({AssetKind.ENTITY, AssetKind.RELATIONSHIP})
# What a pre-receipt reference may say about the asset it names: identifiers and
# scalar bookkeeping. Any other field (provenance, warnings, previews) may quote
# source values, so an output carrying one still needs a receipt.
_LIVE_REFERENCE_KEYS = frozenset(
    {
        "asset_kind",
        "asset_id",
        "role",
        "metadata",
        "display_name",
        "filename",
        "content_type",
        "size_bytes",
        "row_count",
        "marker_count",
        "materialized",
        "test_run",
        "pg_table_name",
        "node_key",
        "node_type",
        "output_index",
        "run_node_id",
        "connector_id",
        "function_id",
        "function_name",
        "materialization_id",
        "transaction_id",
        "model_run_id",
        "model_version_id",
        "video_id",
        "agent_task_id",
        "conversation_id",
        "source_asset_id",
        "workflow_agent_task_run_manifest_id",
    }
)
_LIVE_REFERENCE_METADATA_KEYS = frozenset(
    {
        "display_name",
        "filename",
        "content_type",
        "source",
        "mode",
        "rows",
        "row_count",
        "batches",
        "coin_id",
        "stream",
        "stream_name",
        "connector_type",
        "preview_status",
    }
)


def requires_snapshot(asset: dict) -> bool:
    return (
        asset.get("asset_kind") in {kind.value for kind in AssetKind}
        or asset.get("asset_kind") == "primitive_asset_bundle"
        or any(key in asset for key in _QUOTED_CONTENT)
    )


def live_reference(asset: dict) -> tuple[AssetKind, uuid.UUID] | None:
    """The live asset a receipt-less output only points at, quoting none of its content.

    Outputs saved before access receipts existed carry no evidence of who could
    read their sources then. One that merely names a current asset is read
    through that asset's current access, exactly as opening the asset would be.
    An output with any field that could quote values still needs a receipt.
    """
    metadata = asset.get("metadata", {})
    if (
        SNAPSHOT in asset
        or not set(asset) <= _LIVE_REFERENCE_KEYS
        or not isinstance(metadata, dict)
        or not set(metadata) <= _LIVE_REFERENCE_METADATA_KEYS
        or not all(_scalar(value) for key, value in asset.items() if key != "metadata")
        or not all(_scalar(value) for value in metadata.values())
    ):
        return None
    try:
        return AssetKind(asset["asset_kind"]), uuid.UUID(str(asset["asset_id"]))
    except (KeyError, ValueError, TypeError):
        return None


def _scalar(value: object) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def require_live_references(
    session: Session,
    project_id: uuid.UUID,
    references: list[tuple[AssetKind, uuid.UUID]],
    *,
    operation: Operation,
) -> None:
    """The current person can read (or export) every referenced live asset."""
    from backend.modules.permissions.data_access.record_admission import hidden_ids

    if not references:
        return
    actions = any(kind == AssetKind.ONTOLOGY_OPERATION for kind, _ in references)
    _require_project_reader(
        session,
        project_id,
        ontology=actions or any(kind in _ONTOLOGY_KINDS for kind, _ in references),
        actions=actions,
    )
    grouped: dict[AssetKind, set[uuid.UUID]] = {}
    for kind, identity in references:
        grouped.setdefault(kind, set()).add(identity)
    for kind, identities in grouped.items():
        try:
            hidden = hidden_ids(session, project_id, kind, identities, operation)
        except (KeyError, ValueError):
            # A kind with no project-scoped record cannot be admitted live.
            raise ManagedPipelineValidationError(_MISSING) from None
        if hidden:
            message = "cannot export" if operation == "export" else "cannot read"
            raise ManagedPipelineSnapshotRefused(f"The pipeline includes content you {message}")


def snapshot_digest(value: dict) -> str:
    body = {key: item for key, item in value.items() if key != SNAPSHOT}
    return hashlib.sha256(_encoded(body).encode()).hexdigest()


def _encoded(value: dict) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def snapshot_reference(node: ManagedPipelineRunNode, asset: dict) -> dict:
    receipt = asset.get(SNAPSHOT)
    if not isinstance(receipt, dict):
        raise ManagedPipelineValidationError(_MISSING)
    reused = node.input_fingerprints or {}
    identity = (receipt.get("run_id"), receipt.get("node_id"))
    allowed = {(str(node.run_id), str(node.id))}
    if reused.get("run_scope") == "start_from_node":
        previous_run = reused.get("reused_from_run_id")
        previous_node = reused.get("reused_from_run_node_id")
        if isinstance(previous_run, str) and isinstance(previous_node, str):
            allowed.add((previous_run, previous_node))
    if identity not in allowed or receipt.get("digest") != snapshot_digest(asset):
        raise ManagedPipelineValidationError(
            "Saved pipeline output access evidence does not match its values"
        )
    return {"snapshot": receipt}


def require_snapshot_reference(
    session: Session,
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    reference: dict,
    *,
    operation: Operation,
) -> dict:
    """The receipt's own manifest, with every source verified along its ancestry."""
    verified = require_snapshot_references(session, project_id, [reference], operation=operation)
    manifest = verified["manifests"][_receipt(reference)["receipt_id"]]
    return {**manifest, "verified_sources": verified["verified_sources"]}


def require_snapshot_references(
    session: Session,
    project_id: uuid.UUID,
    references: list[dict],
    *,
    operation: Operation,
) -> dict:
    """Verify many receipts at once, each shared ancestor and source checked once.

    Any refusal refuses them all, so this suits a reader that withholds the
    whole record when one piece is unavailable. Returns the verified sources
    and each referenced receipt's manifest keyed by receipt id.
    """
    if not references:
        return {"ontology": False, "verified_sources": [], "manifests": {}}
    try:
        receipts = [_receipt(reference) for reference in references]
        with session.begin_nested():
            verified = session.scalar(
                text(
                    "SELECT lodge_require_pipeline_snapshots("
                    ":project,CAST(:references AS jsonb),:operation)"
                ),
                {
                    "project": project_id,
                    "references": json.dumps(receipts),
                    "operation": operation,
                },
            )
        sources = verified.get("verified_sources", ())
        actions = any(
            isinstance(source, dict)
            and (
                source.get("asset_kind") == "ontology_operation"
                or source.get("action_history") is True
                or (
                    source.get("asset_kind") == "sql_relation"
                    and isinstance(source.get("sql_scope"), dict)
                    and source["sql_scope"].get("relation") == "ontology_operation_runs"
                )
            )
            for source in sources
        )
        _require_project_reader(
            session,
            project_id,
            ontology=bool(verified.get("ontology")) or actions,
            actions=actions,
        )
        from backend.modules.managed_pipelines.runtime.action_key_scope import (
            require_recorded_action_key_scopes,
        )

        require_recorded_action_key_scopes(session, project_id, sources, _MISSING)
        _require_model_sources(session, project_id, sources, operation)
        _require_table_sources(session, project_id, sources, operation)
        return verified
    except ManagedPipelineValidationError:
        raise
    except (KeyError, ValueError, TypeError):
        raise ManagedPipelineValidationError(_MISSING) from None
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) not in {"42501", "55000"}:
            raise
        message = "cannot export" if operation == "export" else "cannot read"
        raise ManagedPipelineSnapshotRefused(
            f"The pipeline includes saved content you {message}"
        ) from None


def _receipt(reference: dict) -> dict[str, str]:
    receipt = reference["snapshot"]
    return {
        "receipt_id": str(uuid.UUID(receipt["receipt_id"])),
        "run_id": str(uuid.UUID(receipt["run_id"])),
        "node_id": str(uuid.UUID(receipt["node_id"])),
        "digest": str(receipt["digest"]),
    }


def require_output_snapshot(
    session: Session,
    node: ManagedPipelineRunNode,
    asset: dict,
    *,
    operation: Operation,
    as_run_actor: bool = False,
) -> dict:
    """Check a viewer directly, or the run's current person for an internal read.

    A receipt-less output that only names a live asset is checked against that
    asset's current access; every other output needs its exact receipt.
    """
    live = live_reference(asset)
    reference = {} if live is not None else snapshot_reference(node, asset)
    project_id, run_id = node.project_id, node.run_id
    scope: AbstractContextManager[Any] = nullcontext()
    if as_run_actor:
        project = session.get(Project, node.project_id)
        run = session.get(ManagedPipelineRun, node.run_id)
        if project is None or run is None:
            raise ManagedPipelineValidationError("Pipeline output is unavailable")
        actor = run_actor(session, project, run)
        scope = _actor_scope(project.tenant_id, actor)
        project_id, run_id = project.id, run.id
    with scope:
        if live is not None:
            require_live_references(session, project_id, [live], operation=operation)
            kind, identity = live
            return {"live_reference": {"asset_kind": kind.value, "asset_id": str(identity)}}
        return require_snapshot_reference(
            session, project_id, run_id, reference, operation=operation
        )


@contextmanager
def _actor_scope(tenant_id: uuid.UUID | None, actor: uuid.UUID) -> Iterator[None]:
    with tenant_scope(tenant_id), principal_scope(AccessPrincipal("user", str(actor))):
        yield


def has_saved_node_state(node: ManagedPipelineRunNode) -> bool:
    """Saved progress, counts, errors and fingerprints can quote the step's inputs.

    A step left out of a partial run read nothing; its note is Lodge's own text.
    """
    skipped = node.skipped_reason if node.skipped_reason != OUTSIDE_PARTIAL_SCOPE else None
    return bool(node.counts or node.error_samples or skipped or node.input_fingerprints)


def node_input_reference(session: Session, node: ManagedPipelineRunNode) -> dict | None:
    """The step's input receipt, or None when its inputs were never verified.

    A step reused by a later run did not run again, so its receipt is the one
    saved when it did. The reader is still checked against every source in it.
    """
    reference = _input_receipt(session, node.project_id, node.run_id, node.id)
    if reference is not None:
        return reference
    fingerprints = node.input_fingerprints or {}
    run, original = (
        fingerprints.get("reused_from_run_id"),
        fingerprints.get("reused_from_run_node_id"),
    )
    if not run or not original:
        return None
    return _input_receipt(session, node.project_id, run, original)


def _input_receipt(
    session: Session, project_id: uuid.UUID, run_id: uuid.UUID | str, node_id: uuid.UUID | str
) -> dict | None:
    return session.scalar(
        text(
            "SELECT lodge_pipeline_input_snapshot("
            "CAST(:project AS uuid),CAST(:run AS uuid),CAST(:node AS uuid))"
        ),
        {"project": str(project_id), "run": str(run_id), "node": str(node_id)},
    )


def require_node_state(session: Session, node: ManagedPipelineRunNode) -> None:
    """Saved progress, counts, errors and events quote inputs as well as outputs."""
    if not has_saved_node_state(node):
        return
    reference = node_input_reference(session, node)
    if reference is None:
        raise ManagedPipelineValidationError(_MISSING)
    require_snapshot_reference(session, node.project_id, node.run_id, reference, operation="read")


def _require_table_sources(session: Session, project, sources, operation: Operation):
    from backend.core.auth.base import AuthUser
    from backend.core.tables.access.pinned_selection import open_pinned_selection
    from backend.models.access.users import User
    from backend.models.tables.data_tables import DataTable

    principal = get_access_principal()
    if principal is None or principal.kind != "user":
        raise ManagedPipelineValidationError("A current person must read pipeline content")
    account = session.get(User, uuid.UUID(principal.principal_id))
    if account is None or not account.is_active:
        raise ManagedPipelineValidationError("The pipeline reader is unavailable")
    user = AuthUser(
        user_id=str(account.id),
        email=account.email,
        display_name=account.display_name,
        is_admin=account.is_admin,
        tenant_id=account.tenant_id,
    )
    checked = set()
    for source in sources:
        scope = source.get("table_scope")
        if scope is None:
            continue
        try:
            if source["asset_kind"] != "datatable":
                raise ValueError
            identity = uuid.UUID(source["asset_id"])
            transaction = uuid.UUID(scope["transaction"]) if scope["transaction"] else None
            columns = scope["columns"]
            if not isinstance(columns, list) or any(not isinstance(name, str) for name in columns):
                raise ValueError
            key = (identity, transaction, tuple(columns))
            if key in checked:
                continue
            table = session.get(DataTable, identity)
            if table is None or table.project_id != project:
                raise ValueError
            with open_pinned_selection(
                session,
                table,
                user,
                transaction_id=transaction,
                columns=columns,
                operation=operation,
            ) as selected:
                for _ in selected:
                    pass
            checked.add(key)
        except (KeyError, ValueError, TypeError, PermissionError):
            raise ManagedPipelineValidationError(
                "The pipeline's original table inputs are unavailable. Restore their verified "
                "snapshots or rerun the producing step."
            ) from None


def capture_snapshot(
    session: Session,
    project: Project,
    node: ManagedPipelineRunNode,
    asset: dict,
    *,
    actor_id: uuid.UUID,
    sources: list[dict],
    parents: list[dict],
    purpose: str = "output",
    table_read_tuples: list[str] | None = None,
    table_export_tuples: list[str] | None = None,
    table_read_markings: list[str] | None = None,
    target: dict | None = None,
) -> dict:
    """Sign only evidence captured by the renderer, never a persisted old payload."""
    manifest = _encoded(
        {
            "digest": snapshot_digest(asset),
            "purpose": purpose,
            "sources": sources,
            "parents": [parent["snapshot"] for parent in parents],
            "table_read_tuples": table_read_tuples or [],
            "table_export_tuples": table_export_tuples or [],
            "table_read_markings": table_read_markings or [],
            "target": target,
        }
    )
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(actor_id))):
        context = session.scalar(
            text("SELECT lodge_pipeline_snapshot_context(:project,:run,:node,:manifest)"),
            {"project": project.id, "run": node.run_id, "node": node.id, "manifest": manifest},
        )
        payload, signature = sign_auth_assertion("lodge-db:pipeline-snapshot", context)
        receipt = session.scalar(
            text("SELECT lodge_capture_pipeline_snapshot(:payload,:signature,:manifest)"),
            {"payload": payload, "signature": signature, "manifest": manifest},
        )
    return {
        **asset,
        SNAPSHOT: {
            "receipt_id": str(receipt),
            "run_id": str(node.run_id),
            "node_id": str(node.id),
            "digest": snapshot_digest(asset),
        },
    }


def _require_project_reader(
    session: Session, project: uuid.UUID, *, ontology: bool, actions: bool = False
) -> None:
    from backend.core.authz.memo import authz_memo_scope
    from backend.core.authz.resolver import resolve_project_authz
    from backend.models.access.users import User

    principal = get_access_principal()
    if principal is None or principal.kind != "user":
        raise ManagedPipelineValidationError("A current person must read pipeline content")
    with (
        Session(session.connection(), join_transaction_mode="rollback_only") as current,
        authz_memo_scope(),
    ):
        account = current.get(User, uuid.UUID(principal.principal_id))
        authz = resolve_project_authz(
            current, project, principal.principal_id, is_admin=bool(account and account.is_admin)
        )
    if (
        authz is None
        or not authz.can("asset.read.content")
        or (ontology and not authz.can("ontology.data.read"))
        or (actions and not authz.can("operation.run.read"))
    ):
        raise ManagedPipelineValidationError(
            "The pipeline's content is no longer available to this person"
        )
    if actions:
        from backend.modules.managed_pipelines.runtime.action_key_scope import (
            require_action_key_scope,
        )

        require_action_key_scope(session, project)
