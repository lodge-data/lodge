"""Run a model's draft source without building a version from it.

A draft run starts from the draft's base version and lays the draft's files over the extracted
bundle on the runner, so editing and running do not mint a version per attempt. Lodge freezes
the draft revision into the run as an immutable object the runner downloads, and admission
judges the run by the ``lodge-model.json`` the runner will actually see.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from backend.models.modeling.lifecycle import ModelAsset
from backend.modules.modeling.bundle_archive import MANIFEST_NAME, BundleManifest
from backend.modules.modeling.contracts import ModelRunCreate
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.modeling.source_draft import canonical_json, load_tree
from backend.modules.object_storage import (
    ObjectStorageError,
    get_object_storage,
    project_storage_scope,
)


@dataclass(frozen=True)
class RunOverlay:
    #: The contract the runner will see; None when the draft leaves the base's untouched.
    manifest: BundleManifest | None
    #: Recorded in the run spec: where the overlay is and which draft revision it froze.
    summary: dict[str, Any]


def prepare_run_overlay(
    model: ModelAsset, body: ModelRunCreate, run_id: uuid.UUID
) -> RunOverlay | None:
    if body.source_draft_revision is None:
        return None
    if model.source_revision != body.source_draft_revision:
        raise ModelAdmissionError(
            "source_revision_stale",
            "The source changed since you opened it. Reload and run the latest revision.",
            status_code=409,
        )
    tree = load_tree(model)
    if tree is None or tree.base_version_id != body.source_model_version_id:
        raise ModelAdmissionError(
            "source_base_mismatch",
            "The draft was started from a different version than the one selected for this run",
            status_code=409,
        )
    manifest: BundleManifest | None = None
    raw = tree.files.get(MANIFEST_NAME)
    if raw is not None:
        try:
            manifest = BundleManifest.model_validate_json(raw)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(part) for part in error['loc']) or 'document'}: {error['msg']}"
                for error in exc.errors()
            )
            raise ModelAdmissionError(
                "source_manifest_invalid", f"{MANIFEST_NAME} is invalid: {problems}"
            ) from exc
    payload = canonical_json({"files": tree.files, "delete": tree.deleted_paths})
    sha256 = hashlib.sha256(payload).hexdigest()
    key = f"models/runs/{run_id}/overlay-{sha256}.json"
    try:
        with project_storage_scope(model.tenant_id, model.project_id):
            get_object_storage().put(key, payload, content_type="application/json")
    except ObjectStorageError as exc:
        raise ModelAdmissionError(
            "run_manifest_unavailable",
            "The draft could not be stored for the run; no run was created",
            status_code=503,
        ) from exc
    return RunOverlay(
        manifest=manifest,
        summary={
            "key": key,
            "sha256": sha256,
            "size_bytes": len(payload),
            "draft_revision": tree.revision,
            "draft_sha256": model.source_sha256,
            "file_count": len(tree.files),
            "deleted_paths": tree.deleted_paths,
        },
    )


__all__ = ["RunOverlay", "prepare_run_overlay"]
