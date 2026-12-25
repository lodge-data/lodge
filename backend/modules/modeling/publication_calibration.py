"""A bounded public calibration projection, distinct from its full protected source bytes."""

import hashlib
import json
import math

from fastapi import HTTPException

from backend.modules.modeling.managed_specs import canonical_hash, spec_for_version
from backend.modules.modeling.publication_access import deployment_publication


def calibration_projection(payload: bytes, spec) -> dict:
    if hashlib.sha256(payload).hexdigest() != spec.runtime_identity_sha256:
        raise ValueError("Public calibration source differs from the exact registered metadata")
    metadata = json.loads(payload)
    from training.m3.datasets.certify_m3_multi_outcome_dataset import MULTI_OUTCOMES

    thresholds, outcomes = metadata["outcome_auto_thresholds"], metadata["auto_outcomes"]
    if (
        not isinstance(thresholds, dict)
        or not thresholds
        or any(
            key not in MULTI_OUTCOMES
            or type(value) not in (float, int)
            or not math.isfinite(value)
            or not 0 <= value <= 1
            for key, value in thresholds.items()
        )
        or not isinstance(outcomes, list)
        or not outcomes
        or any(value not in MULTI_OUTCOMES for value in outcomes)
        or type(metadata["render_version"]) is not int
        or metadata["render_version"] != spec.render_version
        or metadata["prompt_contract"] != spec.manifest.get("prompt_contract")
    ):
        raise ValueError("Complete canonical categorical calibration is required")
    values = {
        key: metadata[key]
        for key in ("render_version", "prompt_contract", "outcome_auto_thresholds", "auto_outcomes")
    }
    # Training reports, examples, owners, paths and arbitrary metadata never enter publication.
    return {
        "source_sha256": spec.runtime_identity_sha256,
        "projection_sha256": canonical_hash(values),
        "values": values,
    }


def published_calibration(session, deployment, version) -> dict | None:
    publication = deployment_publication(session, deployment.id)
    if publication is None:
        return None
    try:
        calibration = publication.certification["calibration"]
        metadata = calibration["values"]
        entries = publication.specification["manifest"]["files"]
        source = [row for row in entries if row["path"] == "reranker_meta.json"]
        if (
            len(source) != 1
            or source[0]["sha256"] != calibration["source_sha256"]
            or version.id != deployment.model_version_id
            or spec_for_version(version).runtime_identity_sha256 != calibration["source_sha256"]
            or publication.specification["runtime_identity_sha256"] != calibration["source_sha256"]
            or canonical_hash(metadata) != calibration["projection_sha256"]
        ):
            raise ValueError("Calibration projection identity changed")
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(409, "Published model calibration is unavailable") from exc
    return {
        **metadata,
        "model_id": publication.specification["served_model_id"],
        "model_meta_sha256": calibration["source_sha256"],
        "deployment_manifest_sha256": deployment.serving_manifest_sha256,
    }
