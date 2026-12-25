"""The work manifest a runner receives when it claims a run.

Every download is a capability URL bound to one stored object: videos are
media playback grants (served by byte range, so a runner resumes an
interrupted multi-gigabyte download), and the code bundle and table snapshots
are purpose-bound object download grants. The grants outlive the run's maximum
runtime by a margin, up to a fixed cap, and carry no runner credential.
"""

from __future__ import annotations

from typing import Any

from backend.config import settings
from backend.models.modeling.lifecycle import ModelRun
from backend.modules.object_storage.download_tokens import make_resource_download_token
from backend.modules.object_storage.factory import object_signing_secret
from backend.modules.object_storage.media_tokens import MediaGrant, make_media_token


class CapabilitySigningUnavailable(RuntimeError):
    """The deployment has no key to sign download capabilities with."""


#: What an entrypoint writes into its output directory for each kind of run.
RUN_OUTPUTS: dict[str, dict[str, Any]] = {
    "batch_predict": {"predictions": {"format": "parquet", "filename": "predictions.parquet"}},
    "evaluate": {
        "metrics": {"format": "json", "filename": "metrics.json"},
        "predictions": {"format": "parquet", "filename": "predictions.parquet", "optional": True},
        "evaluation": {"format": "json", "filename": "evaluation.json", "optional": True},
    },
    "train": {
        "bundle": {
            "format": "archive",
            "filenames": ["model-bundle.zip", "model-bundle.tar.gz"],
        },
        "metrics": {"format": "json", "filename": "metrics.json", "optional": True},
    },
}


def capability_ttl_seconds(run: ModelRun) -> int:
    return min(
        run.max_runtime_seconds + settings.model_runner_capability_margin_seconds,
        settings.model_runner_capability_max_seconds,
    )


def _object_url(run: ModelRun, key: str, secret: str, ttl: int) -> str:
    token = make_resource_download_token(
        key, tenant_id=run.tenant_id, secret=secret, expires_in_seconds=ttl
    )
    return f"/api/objects/{token}"


def _media_url(run: ModelRun, key: str, content_type: str, secret: str, ttl: int) -> str:
    grant = MediaGrant(
        key=key, tenant_id=run.tenant_id, project_id=run.project_id, content_type=content_type
    )
    return f"/api/media/{make_media_token(grant, secret=secret, expires_in_seconds=ttl)}"


def build_runner_manifest(run: ModelRun) -> dict[str, Any]:
    secret = object_signing_secret()
    if not secret:
        raise CapabilitySigningUnavailable("Signed downloads are not configured")
    ttl = capability_ttl_seconds(run)
    state = run.provider_state
    bundle = state["bundle"]
    inputs = []
    for staged in state["inputs"]:
        url = (
            _media_url(run, staged["key"], staged["content_type"], secret, ttl)
            if staged["kind"] == "video"
            else _object_url(run, staged["key"], secret, ttl)
        )
        entry = {
            "role": staged["role"],
            "kind": staged["kind"],
            "url": url,
            "content_type": staged["content_type"],
            "size_bytes": staged["size_bytes"],
            "sha256": staged["sha256"],
            "duration_seconds": staged.get("duration_seconds"),
            "filename": staged["filename"],
        }
        if staged["kind"] == "datatable":
            entry["row_count"] = staged.get("row_count")
        inputs.append(entry)
    overlay = state.get("overlay")
    return {
        "schema_version": 1,
        "run_id": str(run.id),
        "run_kind": run.run_kind,
        "model_id": str(run.model_id),
        "runner_label": state["runner_label"],
        "model_version": {
            "id": bundle["model_version_id"],
            "version": bundle["version"],
            "artifact_sha256": bundle["sha256"],
            "artifact_size_bytes": bundle["size_bytes"],
            # Lets the runner check its disk holds the archive and its contents before it
            # downloads; absent for runs staged before it was recorded.
            "artifact_extracted_bytes": bundle.get("extracted_bytes"),
            "artifact_format": bundle["format"],
            "artifact_url": _object_url(run, bundle["key"], secret, ttl),
        },
        "source_overlay": (
            {
                "url": _object_url(run, overlay["key"], secret, ttl),
                "sha256": overlay["sha256"],
                "size_bytes": overlay["size_bytes"],
            }
            if overlay
            else None
        ),
        "parameters": run.run_spec.get("parameters") or {},
        "max_runtime_seconds": run.max_runtime_seconds,
        "inputs": inputs,
        "outputs": RUN_OUTPUTS[run.run_kind],
    }


__all__ = ["CapabilitySigningUnavailable", "build_runner_manifest", "capability_ttl_seconds"]
