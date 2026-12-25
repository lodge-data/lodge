"""Bind native candidate outputs to the full captured immutable provider execution."""

import hashlib
import json

from backend.modules.modeling.publication_footprint import require_execution_provider


def execution_capture(read, reference: dict, identity: dict) -> dict:
    from backend.modules.modeling.publication_quality import _json

    captured = _json(read, reference)
    for name in ("provider_before", "provider_after"):
        require_execution_provider(captured[name], identity)
    if not isinstance(captured.get("batches"), list) or not captured["batches"]:
        raise ValueError("Complete provider execution batches are required")
    return captured


def execution_rows(captured: dict, identity: dict, *, dataset: str | None = None):
    inputs, outputs = [], []
    batches = [row for row in captured["batches"] if row.get("dataset") == dataset]
    if not batches:
        raise ValueError("Native candidate dataset has no captured provider execution")
    for batch in batches:
        request, response = batch["request"], batch["response"]
        body = response["body"]
        digest = hashlib.sha256(
            json.dumps(
                request,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode()
        ).hexdigest()
        if (
            response["status"] != 200
            or batch["request_sha256"] != digest
            or request["deployment_id"] != identity["deployment_id"]
            or body["deployment_id"] != identity["deployment_id"]
            or body["model_version_id"] != identity["model_version_id"]
            or body["request_id"] != request["request_id"]
            or not isinstance(request["rows"], list)
            or not request["rows"]
            or not isinstance(body["predictions"], list)
            or len(body["predictions"]) != len(request["rows"])
        ):
            raise ValueError("Captured native execution changed input, output or provider identity")
        inputs.extend(request["rows"])
        outputs.extend(body["predictions"])
    return inputs, outputs
