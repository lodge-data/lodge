"""Calculate security, complete-context and provider protocol gates from retained raw records."""

import hashlib
import json
import math
import re
import uuid

from backend.modules.modeling.publication_quality import _json, _payload

TRIVY_SCANNER = (
    "aquasec/trivy:0.69.3@sha256:bcc376de8d77cfe086a917230e818dc9f8528e3c852f7b1aff648949b6258d1c"
)
TRIVY_SKIP_FILES = [
    f"opt/openvscode-server/extensions/{name}/package.json"
    for name in ("diff", "grunt", "handlebars", "ini", "json", "npm")
]
TRIVY_OPTIONS = {
    "scanners": ["vuln"],
    "severity": ["HIGH", "CRITICAL"],
    "ignore_unfixed": True,
    "exit_code": 1,
    "skip_files": TRIVY_SKIP_FILES,
}


def security_evidence(read, descriptor, spec, identity):
    inventory = _json(read, descriptor["inventory"])
    audit = _json(read, descriptor["audit"])
    scan_log = _payload(read, descriptor["scan_log"]).decode("utf-8")
    lock = _json(read, descriptor["environment_lock"])
    if lock != spec.environment_lock or inventory.get("image") != identity["image"]:
        raise ValueError("Installed inventory/lock belongs to a different immutable image")
    expected_python = str(lock["python"]).split(".")
    if str(inventory["python"]).split(".")[: len(expected_python)] != expected_python:
        raise ValueError("Installed Python differs from the frozen environment")

    def normalize(value):
        return re.sub(r"[-_.]+", "-", value).lower()

    installed = inventory.get("installed")
    report = audit.get("report", {})
    if not isinstance(installed, list) or not installed:
        raise ValueError("Full installed inventory is required")
    packages = {normalize(row["name"]): row["version"] for row in installed}
    if len(packages) != len(installed):
        raise ValueError("Installed inventory contains duplicate distributions")
    if (
        audit.get("scanner_image") != TRIVY_SCANNER
        or audit.get("options") != TRIVY_OPTIONS
        or audit.get("exit_code") != 0
        or report.get("SchemaVersion") != 2
        or report.get("Trivy", {}).get("Version") != "0.69.3"
        or report.get("ArtifactType") != "container_image"
        or report.get("ArtifactName") != identity["image"]
        or identity["image"] not in report.get("Metadata", {}).get("RepoDigests", [])
        or TRIVY_SCANNER not in scan_log
        or identity["image"] not in scan_log
        or "was successful" not in scan_log
    ):
        raise ValueError("Production security scan evidence does not match the immutable image")
    # ACR can interleave Trivy's version notice into stdout; retain the original
    # log, remove only that notice for parsing, and compare the complete report.
    clean_log = re.sub(
        r"\n📣 Notices:\n  - Version [^\n]+ of Trivy is now available, "
        r"current version is 0\.69\.3\n\n"
        r"To suppress version checks, run Trivy scans with the --skip-version-check flag\n\n",
        "",
        scan_log,
    )
    schema_at = clean_log.find('"SchemaVersion"')
    object_at = clean_log.rfind("{", 0, schema_at)
    if schema_at < 0 or object_at < 0:
        raise ValueError("Security scan log has no native report")
    try:
        logged_report, _ = json.JSONDecoder().raw_decode(clean_log[object_at:])
    except json.JSONDecodeError as exc:
        raise ValueError("Security scan log has an incomplete native report") from exc
    if logged_report != report:
        raise ValueError("Security scan report differs from the complete retained log")
    results = report.get("Results")
    if not isinstance(results, list) or not results:
        raise ValueError("Complete native security scan results are required")
    python_results = [row for row in results if row.get("Type") == "python-pkg"]
    if not python_results or not any(row.get("Class") == "os-pkgs" for row in results):
        raise ValueError("Security scan must include operating system and Python packages")
    scanned = {}
    vulnerabilities = []
    for row in results:
        findings = row.get("Vulnerabilities", [])
        if not isinstance(findings, list):
            raise ValueError("Malformed security findings")
        vulnerabilities.extend(findings)
    for row in python_results:
        distributions = row.get("Packages")
        if not isinstance(distributions, list) or not distributions:
            raise ValueError("Security scan omits Python package inventory")
        for package in distributions:
            name = normalize(package["Name"])
            scanned.setdefault(name, set()).add(package["Version"])
    required = {
        key: lock[key]
        for key in ("torch", "transformers", "sentence_transformers", "peft")
        if key in lock
    }
    if isinstance(lock.get("runtime"), str) and "==" in lock["runtime"]:
        package, version = lock["runtime"].split("==", 1)
        required[package] = version
    if any(
        packages.get(normalize(name)) != version
        or version not in scanned.get(normalize(name), set())
        for name, version in required.items()
    ):
        raise ValueError("Installed or scanned model framework versions differ from lock")
    if lock.get("cuda_runtime") and inventory.get("cuda_runtime") != lock["cuda_runtime"]:
        raise ValueError("Actual CUDA runtime differs from frozen environment")
    return {
        "passed": not vulnerabilities,
        "audited_distributions": len(scanned),
        "vulnerabilities": len(vulnerabilities),
    }


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _vectors(value, count, spec, checkpoint=None):
    predictions = value["predictions"]
    if not isinstance(predictions, list) or len(predictions) != count:
        raise ValueError("Provider outputs omit admitted input rows")
    if spec.role == "entity_extractor":
        for row in predictions:
            if (
                not isinstance(row, dict)
                or not isinstance(row.get("content"), str)
                or not row["content"]
            ):
                raise ValueError("Complete M1 extraction output is required")
    elif spec.role == "entity_encoder":
        for index, row in enumerate(predictions):
            if checkpoint and index % 64 == 0:
                checkpoint("Checking complete provider vectors", index, count)
            vector = row["embedding"]
            if len(vector) != spec.metrics_summary["embedding_dimension"] or any(
                type(v) not in (float, int) or not math.isfinite(v) for v in vector
            ):
                raise ValueError("Provider vector dimensions or complete values changed")
    else:
        from training.m3.evaluation.runtime_quality import validate_result

        for index, row in enumerate(predictions):
            if checkpoint and index % 64 == 0:
                checkpoint("Checking complete provider decisions", index, count)
            if not isinstance(row, dict):
                raise ValueError("Complete M3 decisions are required")
            validate_result(row)


def _bound_response(read, descriptor, complete, spec, identity, checkpoint=None):
    request = _json(read, descriptor["request"])
    response = _json(read, descriptor["response"])
    uuid.UUID(request["request_id"])
    digest = hashlib.sha256(_canonical(complete)).hexdigest()
    body = response["body"]
    if (
        set(request) != {"request_id", "deployment_id", "rows"}
        or request["rows"] != complete["rows"]
        or request["deployment_id"] != identity["deployment_id"]
        or response.get("request_sha256") != hashlib.sha256(_canonical(request)).hexdigest()
        or response["status"] != 200
        or body.get("request_id") != request["request_id"]
        or body.get("deployment_id") != identity["deployment_id"]
        or body.get("model_version_id") != identity["model_version_id"]
        or ("input_sha256" in body and body["input_sha256"] != digest)
    ):
        raise ValueError(
            "Full-context response does not match the actual complete boundary request"
        )
    _vectors(body, len(complete["rows"]), spec, checkpoint)
    return body


def _provider_captures(read, descriptor, identity):
    from backend.modules.modeling.publication_footprint import require_execution_provider

    for name in ("provider_before", "provider_after"):
        require_execution_provider(_json(read, descriptor[name]), identity)


def full_context_evidence(read, descriptor, spec, identity, *, checkpoint=None):
    _provider_captures(read, descriptor, identity)
    if spec.role == "resolution_scorer":
        from backend.modules.modeling.publication_m3_context import m3_full_context_evidence

        return m3_full_context_evidence(read, descriptor, spec, identity, checkpoint=checkpoint)
    limit = spec.environment_lock.get("max_length") or spec.metrics_summary.get(
        "maximum_sequence_length"
    )
    if type(limit) is not int or limit <= 0:
        raise ValueError("Frozen complete-context limit is missing")
    maximum_input = limit - 8192 if spec.role == "entity_extractor" else limit
    if maximum_input <= 0:
        raise ValueError("M1 context must reserve its complete output window")
    complete = _json(read, descriptor["input"])
    reference = _json(read, descriptor["reference_tokenization"])
    actual = _json(read, descriptor["runtime_tokenization"])
    _bound_response(read, descriptor, complete, spec, identity, checkpoint)
    digest = hashlib.sha256(_canonical(complete)).hexdigest()
    for capture in (reference, actual):
        if (
            capture.get("schema") != "lodge.model.tokenization_capture.v1"
            or capture.get("identity") != identity
            or capture.get("input_sha256") != digest
        ):
            raise ValueError("Complete tokenizer evidence is not bound to the exact input/runtime")
    tokens = actual["input_ids"]
    if (
        tokens != reference["input_ids"]
        or len(tokens) != len(complete["rows"])
        or not tokens
        or any(
            not isinstance(row, list)
            or not row
            or len(row) > maximum_input
            or any(type(token) is not int or token < 0 for token in row)
            for row in tokens
        )
        or max(map(len, tokens)) != maximum_input
    ):
        raise ValueError("Boundary input was omitted, changed or truncated by the actual runtime")
    overflow_input = _json(read, descriptor["overflow_input"])
    overflow = _json(read, descriptor["overflow_tokenization"])
    refused = _json(read, descriptor["overflow_response"])
    request = _json(read, descriptor["overflow_request"])
    if (
        overflow.get("schema") != "lodge.model.tokenization_capture.v1"
        or overflow.get("identity") != identity
        or overflow.get("input_sha256") != hashlib.sha256(_canonical(overflow_input)).hexdigest()
        or len(overflow["input_ids"]) != len(overflow_input["rows"])
        or not overflow["input_ids"]
        or any(
            not isinstance(row, list)
            or not row
            or any(type(token) is not int or token < 0 for token in row)
            for row in overflow["input_ids"]
        )
        or not any(len(row) > maximum_input for row in overflow["input_ids"])
        or set(request) != {"request_id", "deployment_id", "rows"}
        or request["deployment_id"] != identity["deployment_id"]
        or request["rows"] != overflow_input["rows"]
        or refused.get("request_sha256") != hashlib.sha256(_canonical(request)).hexdigest()
        or refused["status"] not in (413, 422)
        or "predictions" in refused.get("body", {})
    ):
        raise ValueError("Overflow probe did not preserve input and refuse truncation")
    return {
        "passed": True,
        "boundary_rows": len(tokens),
        "maximum_tokens": maximum_input,
        "input_sha256": digest,
        "overflow_status": refused["status"],
    }


def provider_protocol_evidence(read, descriptor, spec, identity, *, checkpoint=None):
    _provider_captures(read, descriptor, identity)
    normal = _json(read, descriptor["normal"])
    cancelled = _json(read, descriptor["cancel"])
    response = normal["submission"]
    body = response["body"]
    if (
        response["status"] != 200
        or body.get("status") != "succeeded"
        or body.get("deployment_id") != identity["deployment_id"]
        or body.get("model_version_id") != identity["model_version_id"]
        or body.get("input_sha256") != hashlib.sha256(_canonical(normal["input"])).hexdigest()
    ):
        raise ValueError("Actual normal provider inference identity or full input differs")
    _vectors(body, len(normal["input"]["rows"]), spec, checkpoint)
    for name in ("same_key_replay", "saved_result"):
        saved = normal[name]
        if saved["status"] != 200 or saved["body"] != body:
            raise ValueError("Actual replay/result does not preserve the complete normal response")
    final = normal["final_status"]
    if (
        final["status"] != 200
        or final["body"].get("request_id") != body["request_id"]
        or final["body"].get("status") != "succeeded"
        or final["body"].get("deployment_id") != identity["deployment_id"]
        or final["body"].get("model_version_id") != identity["model_version_id"]
        or final["body"].get("input_sha256") != body["input_sha256"]
    ):
        raise ValueError("Actual normal status does not match the completed request")
    cancel = cancelled["cancel"]
    terminal = cancelled["final_status"]
    submission = cancelled["submission"]
    request = cancelled["request"]
    accepted = cancelled["accepted"]
    admitted = accepted["body"]
    if (
        set(cancelled["input"]) != {"rows"}
        or not isinstance(cancelled["input"]["rows"], list)
        or not cancelled["input"]["rows"]
        or any(not isinstance(row, dict) for row in cancelled["input"]["rows"])
    ):
        raise ValueError("Actual cancellation input is incomplete")
    try:
        normal_id = uuid.UUID(body["request_id"])
        cancelled_id = uuid.UUID(admitted["request_id"])
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ValueError("Actual inference request identifiers are invalid") from exc
    input_hash = hashlib.sha256(_canonical(cancelled["input"])).hexdigest()
    if (
        normal_id == cancelled_id
        or submission["status"] != 409
        or set(submission["body"]) != {"detail"}
        or submission["body"].get("detail", {}).get("code") != "inference_cancelled"
        or set(request) != {"deployment_id", "idempotency_key", "rows"}
        or request["deployment_id"] != identity["deployment_id"]
        or request["rows"] != cancelled["input"]["rows"]
        or not isinstance(request["idempotency_key"], str)
        or not 1 <= len(request["idempotency_key"]) <= 128
        or accepted.get("idempotency_key") != request["idempotency_key"]
        or accepted["status"] != 200
        or admitted.get("status") not in ("admitted", "running")
        or admitted.get("deployment_id") != identity["deployment_id"]
        or admitted.get("model_version_id") != identity["model_version_id"]
        or admitted.get("input_sha256") != input_hash
        or type(admitted.get("row_count")) is not int
        or admitted.get("row_count") != len(cancelled["input"]["rows"])
        or admitted.get("request_id") != cancel["body"].get("request_id")
        or cancel["status"] != 200
        or terminal["status"] != 200
        or cancel["body"].get("request_id") == body["request_id"]
        or cancel["body"].get("request_id") != terminal["body"].get("request_id")
        or terminal["body"].get("status") != "failed"
        or terminal["body"].get("phase") != "cancelled"
        or terminal["body"].get("cancel_requested") is not True
        or terminal["body"].get("error_code") != "inference_cancelled"
        or terminal["body"].get("deployment_id") != identity["deployment_id"]
        or terminal["body"].get("model_version_id") != identity["model_version_id"]
        or terminal["body"].get("input_sha256") != input_hash
        or cancel["body"] != terminal["body"]
    ):
        raise ValueError("Actual cancellation/terminal evidence is incomplete or contradictory")
    return {
        "passed": True,
        "normal_request_id": body["request_id"],
        "cancel_request_id": terminal["body"]["request_id"],
        "rows": len(body["predictions"]),
    }
