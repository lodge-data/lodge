"""Bind cached staged bytes to their original immutable pipeline access evidence."""

import hashlib

from sqlalchemy import text

from backend.core.agent.pipeline_read_evidence import current_evidence
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.runtime.snapshot_access import (
    SNAPSHOT,
    capture_snapshot,
    require_snapshot_reference,
    snapshot_digest,
)
from backend.modules.managed_pipelines.runtime.snapshot_capture import input_snapshot


def initialize_workbench(session, workdir, manifest, conversation_id):
    state = current_evidence()
    if state is None:
        return
    body = {"pipeline_workbench": str(workdir.resolve()), "conversation": str(conversation_id)}
    previous = session.scalar(
        text("SELECT lodge_pipeline_staging_snapshot(:p,:r,:n,:d)"),
        {
            "p": state.project.id,
            "r": state.node.run_id,
            "n": state.node.id,
            "d": snapshot_digest(body),
        },
    )
    if previous is not None:
        require_snapshot_reference(
            session, state.project.id, state.node.run_id, previous, operation="read"
        )
        return
    # Existing attachment bytes may carry a genuine immutable receipt; ordinary
    # computed files have no proof of which old run/person read their inputs.
    proved = set()
    for entry in manifest.values():
        path = workdir / entry["path"]
        if not path.is_file():
            continue
        if not path.resolve().is_relative_to(workdir.resolve()):
            raise ManagedPipelineValidationError("The cached input path is outside this workbench")
        proof = entry.get("access_evidence")
        if not isinstance(proof, dict) or not isinstance(proof.get("staged_asset"), dict):
            continue
        checkpoint_staged(
            session, proof["staged_asset"], entry["key"], path, entry["path"], cached=entry
        )
        proved.add(str(entry["path"]))
    unknown = any(
        path.is_file() and str(path.relative_to(workdir)) not in proved
        for path in workdir.rglob("*")
    )
    if unknown:
        raise ManagedPipelineValidationError(
            "This existing workbench has no original pipeline access evidence. "
            "Start a fresh run; its files were preserved."
        )
    parent = input_snapshot(session, state.project, state.node, state.actor)
    if parent is None:
        raise ManagedPipelineValidationError("The pipeline input access evidence is unavailable")
    capture_snapshot(
        session,
        state.project,
        state.node,
        body,
        actor_id=state.actor,
        sources=[],
        parents=[parent],
        purpose="input",
    )


def checkpoint_staged(session, asset, blob_key, path, relative, *, cached=None):
    state = current_evidence()
    if state is None:
        return None
    digest = hashlib.sha256()
    with path.open("rb") as content:
        while block := content.read(1024 * 1024):
            digest.update(block)
    body = {
        "staged_asset": {"asset_kind": asset["asset_kind"], "asset_id": asset["asset_id"]},
        "blob_key": blob_key,
        "path": relative,
        "sha256": digest.hexdigest(),
    }
    parents = []
    if cached is not None:
        proof = cached.get("access_evidence")
        if not isinstance(proof, dict) or proof.get(SNAPSHOT, {}).get("digest") != snapshot_digest(
            body
        ):
            raise ManagedPipelineValidationError(
                "Cached pipeline input bytes have no matching original access evidence. "
                "Start a new run with fresh inputs; the cached bytes were preserved."
            )
        reference = {"snapshot": proof[SNAPSHOT]}
        require_snapshot_reference(
            session, state.project.id, state.node.run_id, reference, operation="read"
        )
        parents.append(reference)
    previous = input_snapshot(session, state.project, state.node, state.actor)
    if previous is None:
        raise ManagedPipelineValidationError("The pipeline input access evidence is unavailable")
    return capture_snapshot(
        session,
        state.project,
        state.node,
        body,
        actor_id=state.actor,
        sources=[body["staged_asset"]],
        parents=[previous, *parents],
        purpose="input",
    )
