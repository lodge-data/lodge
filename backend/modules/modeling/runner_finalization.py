"""Turn a self-hosted training run's uploaded bundle into a new candidate version."""

from __future__ import annotations

from collections.abc import Callable
from typing import IO, Any

from sqlmodel import Session, select

from backend.models.modeling.lifecycle import ModelAsset, ModelRun
from backend.modules.modeling.artifact_versions import BundleSource, register_bundle_version
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.object_storage import ObjectStorageBackend


class RunnerResultError(RuntimeError):
    """The runner's reported output cannot become a version."""


def finalize_runner_training(
    session: Session,
    *,
    run: ModelRun,
    result: dict[str, Any],
    staging: ObjectStorageBackend,
    record_lineage: Callable[[], None],
) -> None:
    """Register the bundle a training run uploaded as the model's next candidate version.

    The bundle is held to the rules an uploaded one is: safe archive, a valid
    ``lodge-model.json``, and a ``MODEL_CARD.md``. The version carries the training run, so
    approval judges it on an independent evaluation.
    """

    bundle = result.get("bundle")
    if not isinstance(bundle, dict):
        raise RunnerResultError("The training result reports no bundle")
    # Registration takes the model row lock itself once the bundle is stored; locking here
    # would hold it for the whole transfer.
    model = session.exec(select(ModelAsset).where(ModelAsset.id == run.model_id)).one_or_none()
    if model is None:
        raise RunnerResultError("Model asset disappeared before version finalization")
    part_keys = [f"runs/{run.id}/outputs/{part['filename']}" for part in bundle["parts"]]

    def write_to(target: IO[bytes]) -> None:
        for key in part_keys:
            staging.download_to(key, target)

    source = BundleSource(
        filename=str(bundle["filename"]),
        size_bytes=int(bundle["size_bytes"]),
        write_to=write_to,
        origin={"training_run_id": str(run.id), "source": "runner_training"},
        expected_sha256=str(bundle["sha256"]),
    )
    metrics = result.get("metrics")
    try:
        version = register_bundle_version(
            session,
            model=model,
            source=source,
            actor_id=run.requested_by,
            training_run=run,
            metrics=metrics if isinstance(metrics, dict) else None,
            lineage=lambda _version: record_lineage(),
        )
    except ModelAdmissionError as exc:
        raise RunnerResultError(f"The trained bundle was rejected: {exc.message}") from exc
    run.output_model_version_id = version.id


__all__ = ["RunnerResultError", "finalize_runner_training"]
