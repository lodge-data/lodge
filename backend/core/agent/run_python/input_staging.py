"""Stage conversation blob assets into a run_python session's ``inputs/``.

A manifest beside the session workdir (next to data_provenance.json)
records each staged asset's blob key, staged path, and size, so repeat
run/list_files calls skip the object-storage download for assets whose
blob key is unchanged and whose staged file is still intact. Only new
or re-uploaded assets (or staged files the session mutated/deleted)
are fetched.
"""

from __future__ import annotations

import json
import mimetypes
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy.exc import DBAPIError

from backend.core.agent.agent_project_assets import load_agent_project_assets
from backend.core.agent.authorized_tools import agent_principal
from backend.core.agent.run_python.session_executor import stage_stream
from backend.core.auth.database_principal import database_principal
from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.documents.documents import Document
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.object_storage import ObjectStorageError
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.permissions.data_access.operation_requirements import (
    admitted_document_payload_evidence,
    denied_operations,
)
from backend.modules.permissions.data_access.record_admission import visible_ids


def stage_conversation_inputs(*, session_factory, project_id, user_or_id, conversation_id, workdir):
    from backend.core.agent.contracts import AgentInvocationContext
    from backend.core.agent.pipeline_read_evidence import pipeline_tool_read_scope

    with session_factory() as session:
        caller = agent_principal(session, None, user_or_id)
        project = session.get(Project, project_id)
        if project is None:
            return []
        tenant = project.tenant_id
    context = AgentInvocationContext(
        conversation_id=conversation_id,
        model_id=None,
        tool_name="stage_inputs",
        tool_call_id=None,
        turn_index=None,
    )
    with (
        tenant_scope(tenant),
        principal_scope(database_principal(caller)),
    ):
        with pipeline_tool_read_scope(
            session_factory, project_id, context, "stage_inputs"
        ) as evidence:
            result = _stage_conversation_inputs(
                session_factory=session_factory,
                project_id=project_id,
                user_or_id=caller,
                conversation_id=conversation_id,
                workdir=workdir,
            )
            if evidence is not None:
                with session_factory() as publication:
                    evidence.publish(publication)
                    publication.commit()
            return result


def _stage_conversation_inputs(
    *,
    session_factory,
    project_id: uuid.UUID,
    user_or_id: Any,
    conversation_id: uuid.UUID,
    workdir: Path,
) -> list[dict[str, Any]]:
    """Stage conversation blob assets into inputs/; skips ones already there."""
    staged: list[dict[str, Any]] = []
    existing = {f"inputs/{path.name}" for path in (workdir / "inputs").iterdir() if path.is_file()}
    manifest = _load_staging_manifest(workdir)
    manifest_changed = False
    with session_factory() as session:
        caller = agent_principal(session, None, user_or_id)
        authz = resolve_project_authz(session, project_id, caller)
        project = session.get(Project, project_id)
        if project is None or authz is None or "asset.read.content" not in authz.capabilities:
            return []
        # The detached agent loop may carry no ambient identity. Reads run as
        # the person and downloads under the project's tenant, which the
        # fail-closed TenantScopedBackend requires.
        with (
            tenant_scope(project.tenant_id),
            principal_scope(database_principal(caller)),
        ):
            from backend.core.agent.pipeline_read_evidence import begin_reader
            from backend.core.agent.run_python.staging_access import (
                checkpoint_staged,
                initialize_workbench,
            )

            begin_reader(session, project_id)
            initialize_workbench(session, workdir, manifest, conversation_id)
            assets = load_agent_project_assets(
                session,
                project_id=project_id,
                tenant_id=project.tenant_id,
                conversation_id=conversation_id,
            )
            allowed = _stageable_assets(session, project_id, assets)
            for asset in assets:
                if (asset["asset_kind"], uuid.UUID(asset["asset_id"])) not in allowed:
                    continue
                located = _asset_blob_location(session, asset)
                if located is None:
                    continue
                key, filename = located
                asset_id = str(asset.get("asset_id"))
                if _manifest_entry_is_current(workdir, manifest.get(asset_id), key):
                    cached = manifest[asset_id]
                    proof = checkpoint_staged(
                        session, asset, key, workdir / cached["path"], cached["path"], cached=cached
                    )
                    if proof is not None:
                        cached["access_evidence"] = proof
                        manifest_changed = True
                    continue
                try:
                    storage = get_object_storage()
                    rel, size_bytes = stage_stream(
                        workdir,
                        filename,
                        lambda destination: storage.download_to(key, destination),
                    )
                except ObjectStorageError as exc:
                    raise ValueError(
                        f"Could not stage chat attachment {filename!r} from object storage"
                    ) from exc
                manifest[asset_id] = {
                    "key": key,
                    "path": rel,
                    "size_bytes": size_bytes,
                }
                proof = checkpoint_staged(session, asset, key, workdir / rel, rel)
                if proof is not None:
                    manifest[asset_id]["access_evidence"] = proof
                manifest_changed = True
                if rel not in existing:
                    staged.append(
                        {
                            "path": rel,
                            "size_bytes": size_bytes,
                            "display_name": asset.get("display_name"),
                            "asset_kind": asset.get("asset_kind"),
                        }
                    )
            session.commit()
    if manifest_changed:
        _save_staging_manifest(workdir, manifest)
    return staged


_STAGED_KINDS = frozenset({AssetKind.DOCUMENT.value, AssetKind.FILE.value})


def _stageable_assets(
    session: Any, project_id: uuid.UUID, assets: list[dict[str, Any]]
) -> set[tuple[str, uuid.UUID]]:
    """Assets whose complete original the agent may receive.

    An original blob cannot redact anything, so the asset must be readable and
    free of any agent denial, on the asset or on one of its fields. A
    document's original also carries every chunk and element, so each of
    those must be readable too.
    """
    by_kind: dict[str, list[uuid.UUID]] = {}
    for asset in assets:
        if asset["asset_kind"] in _STAGED_KINDS:
            by_kind.setdefault(asset["asset_kind"], []).append(uuid.UUID(asset["asset_id"]))
    allowed: set[tuple[str, uuid.UUID]] = set()
    for kind, ids in by_kind.items():
        asset_kind = AssetKind(kind)
        visible = visible_ids(session, project_id, asset_kind, ids)
        denied = denied_operations(session, project_id, asset_kind, list(visible), "agent")
        allowed.update((kind, asset_id) for asset_id in visible if asset_id not in denied)
    for kind, asset_id in list(allowed):
        if kind != AssetKind.DOCUMENT.value:
            continue
        try:
            with session.begin_nested():
                admitted_document_payload_evidence(session, project_id, asset_id, "agent")
        except DBAPIError as exc:
            if getattr(exc.orig, "pgcode", None) != "42501":
                raise
            allowed.discard((kind, asset_id))
    return allowed


def _asset_blob_location(session: Any, asset: dict[str, Any]) -> tuple[str, str] | None:
    """Resolve an asset to its ``(blob key, staged filename)`` without fetching."""
    try:
        asset_id = uuid.UUID(str(asset.get("asset_id")))
    except ValueError:
        return None
    kind = asset.get("asset_kind")
    if kind == AssetKind.DOCUMENT.value:
        document = session.get(Document, asset_id)
        if document is None or not document.original_blob_key:
            return None
        key = document.original_blob_key
        filename = document.title or "document.bin"
        if "." not in filename.rsplit("/", 1)[-1]:
            extension = mimetypes.guess_extension(document.mime_type or "") or ".bin"
            filename = f"{filename}{extension}"
    elif kind == AssetKind.FILE.value:
        file_asset = session.get(FileAsset, asset_id)
        if file_asset is None or not file_asset.blob_key:
            return None
        key = file_asset.blob_key
        filename = file_asset.filename or "file.bin"
    else:
        return None
    return key, filename


def _staging_manifest_path(workdir: Path) -> Path:
    """Staged-input record; beside (not inside) the sandbox jail root."""
    return workdir.parent / "staging_manifest.json"


def _load_staging_manifest(workdir: Path) -> dict[str, dict[str, Any]]:
    """Read the staged-input manifest; unreadable or malformed reads as empty."""
    try:
        raw = json.loads(_staging_manifest_path(workdir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    manifest: dict[str, dict[str, Any]] = {}
    for asset_id, entry in raw.items():
        if (
            isinstance(entry, dict)
            and isinstance(entry.get("key"), str)
            and isinstance(entry.get("path"), str)
            and isinstance(entry.get("size_bytes"), int)
        ):
            manifest[str(asset_id)] = {
                "key": entry["key"],
                "path": entry["path"],
                "size_bytes": entry["size_bytes"],
                "access_evidence": entry.get("access_evidence"),
            }
    return manifest


def _manifest_entry_is_current(workdir: Path, entry: dict[str, Any] | None, key: str) -> bool:
    """True when a staged file from an earlier call can be reused as-is.

    The blob key must match (re-uploaded assets get a new key) and the staged
    file must still exist at its recorded size, so session code deleting or
    rewriting an input forces a re-stage instead of running on stale bytes.
    """
    if entry is None or entry["key"] != key:
        return False
    staged_file = workdir / entry["path"]
    if not staged_file.resolve().is_relative_to(workdir.resolve()):
        return False
    try:
        return staged_file.is_file() and staged_file.stat().st_size == entry["size_bytes"]
    except OSError:
        return False


def _save_staging_manifest(workdir: Path, manifest: dict[str, dict[str, Any]]) -> None:
    try:
        _staging_manifest_path(workdir).write_text(json.dumps(manifest), encoding="utf-8")
    except OSError:
        # Best-effort bookkeeping: a manifest-write failure must not break the
        # run; the next call simply re-fetches and re-records.
        return


__all__ = ["stage_conversation_inputs"]
