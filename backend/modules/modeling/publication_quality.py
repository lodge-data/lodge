"""Recompute native frozen quality/parity gates from full admitted artifacts."""

from __future__ import annotations

import hashlib
import json
import math
import tempfile
from pathlib import Path
from typing import Any


def _payload(read, descriptor: dict) -> bytes:
    from backend.modules.modeling.publication_certification import EvidenceReference

    reference = EvidenceReference.model_validate(descriptor)
    value = read(reference)
    if hashlib.sha256(value).hexdigest() != reference.sha256:
        raise ValueError("Complete quality artifact hash changed")
    return value


def _json(read, descriptor):
    return json.loads(_payload(read, descriptor))


def _m2(read, descriptor: dict, spec, identity: dict, checkpoint=None) -> dict:
    from backend.modules.modeling.publication_execution import execution_capture, execution_rows
    from training.m2.serving.benchmark import cosine, decode_vector, workload_sha256

    benchmark = _json(read, descriptor["benchmark"])
    reference = _json(read, descriptor["reference"])
    candidate = _json(read, descriptor["candidate"])
    workload = [
        json.loads(line)
        for line in _payload(read, descriptor["workload"]).splitlines()
        if line.strip()
    ]
    texts = [row["text"] for row in workload]
    if not texts or any(not isinstance(value, str) or not value for value in texts):
        raise ValueError("Complete nonempty M2 workload is required")
    digest = workload_sha256(texts)
    if (
        benchmark.get("schema") != "lodge.training.m2.serving_benchmark.v1"
        or reference.get("schema") != "lodge.training.m2.serving_reference.v1"
        or candidate.get("schema") != "lodge.training.m2.serving_reference.v1"
        or benchmark["workload"]["sha256"] != digest
        or reference.get("workload_sha256") != digest
        or candidate.get("workload_sha256") != digest
        or benchmark["workload"]["rows"] != len(texts)
        or reference.get("server", {}).get("artifact_sha256") != spec.runtime_identity_sha256
        or candidate.get("server", {}).get("artifact_sha256") != spec.runtime_identity_sha256
    ):
        raise ValueError("M2 benchmark/reference workload or artifact identity differs")
    server = candidate["server"]
    versions = {
        name.replace("_", "-"): spec.environment_lock[name]
        for name in ("torch", "transformers", "sentence_transformers")
    }
    if (
        server.get("runtime_versions") != versions
        or server.get("dimension") != spec.metrics_summary["embedding_dimension"]
        or server.get("max_length") != spec.metrics_summary["maximum_sequence_length"]
    ):
        raise ValueError("M2 native environment, dimension or full-context limit changed")
    expected = [decode_vector(value) for value in reference["vectors_base64"]]
    actual = [decode_vector(value) for value in candidate["vectors_base64"]]
    captured = execution_capture(read, descriptor["execution"], identity)
    input_rows, output_rows = execution_rows(captured, identity)
    if (
        input_rows != [{"text": text} for text in texts]
        or output_rows != [{"embedding": vector} for vector in actual]
        or benchmark["server"] != candidate["server"]
        or captured["runtime"] != candidate["server"]
    ):
        raise ValueError("M2 native candidate differs from the actual complete provider execution")
    dimension = spec.metrics_summary["embedding_dimension"]
    if len(expected) != len(actual) or len(actual) != len(texts):
        raise ValueError("Complete frozen M2 vector rows are required, including their reference")
    for index, vector in enumerate(expected + actual):
        if checkpoint and index % 64 == 0:
            checkpoint("Checking complete M2 vectors", index, len(expected) + len(actual))
        if len(vector) != dimension or any(not math.isfinite(value) for value in vector):
            raise ValueError("M2 qualification contains incomplete or nonfinite vectors")
    similarities = [cosine(left, right) for left, right in zip(expected, actual)]
    required = benchmark["quality_evidence"]["required_minimum_cosine"]
    # Existing native benchmark default; this is runtime parity, not a new semantic-quality bar.
    if type(required) not in (int, float) or not math.isfinite(required) or required < 0.99999:
        raise ValueError("Frozen M2 parity policy is missing or weaker than the native default")
    norm_error = max(
        abs(math.sqrt(sum(value * value for value in vector)) - 1) for vector in actual
    )
    minimum = min(similarities)
    if (
        not math.isclose(benchmark["quality_evidence"]["minimum_cosine"], minimum, abs_tol=1e-12)
        or not math.isclose(benchmark["vectors"]["max_unit_norm_error"], norm_error, abs_tol=1e-12)
        or benchmark["vectors"]["sample_count"] != len(actual)
        or benchmark["vectors"]["dimension"] != dimension
    ):
        raise ValueError("Reported M2 parity metrics contradict the complete vectors")
    passed = minimum >= required
    if benchmark["quality_evidence"].get("pass") is not passed:
        raise ValueError("Reported M2 parity flag contradicts the computed gate")
    return {
        "passed": passed,
        "kind": "artifact_vector_parity",
        "rows": len(actual),
        "workload_sha256": digest,
        "minimum_cosine": minimum,
        "max_unit_norm_error": norm_error,
    }


def accepted_precision_shortfall(reasons: list[str]) -> bool:
    """Only the two frozen automatic-precision targets may be explicitly accepted."""
    return bool(reasons) and set(reasons) <= {
        "fixed_frozen_automatic_precision_failed",
        "live_frozen_automatic_precision_failed",
    }


def _m3(
    read,
    descriptor: dict,
    spec,
    identity: dict,
    checkpoint=None,
    *,
    accept_precision_shortfall=False,
) -> dict:
    from backend.modules.modeling.publication_calibration import calibration_projection
    from backend.modules.modeling.publication_execution import execution_capture, execution_rows
    from training.m3.evaluation.runtime_quality import (
        assess_dataset,
        compare_reference,
        quality_gate,
        validate_result,
    )
    from training.m3.shared.reranker_prompt import derive_identity_evidence, render_snapshot
    from training.orchestration.runtime_certification_inputs import read_jsonl, validate_inputs

    manifest = _json(read, descriptor["manifest"])
    metadata_payload = _payload(read, descriptor["metadata"])
    if hashlib.sha256(metadata_payload).hexdigest() != spec.runtime_identity_sha256:
        raise ValueError("Frozen M3 metadata is not the registered runtime identity")
    metadata = json.loads(metadata_payload)
    calibration = calibration_projection(metadata_payload, spec)
    state = manifest.get("state")
    if manifest.get("schema") != "lodge.training.m3.runtime_certification.v1" or state not in {
        "complete",
        "not_promotable",
    }:
        raise ValueError("Complete native M3 certification manifest required")
    artifacts = manifest.get("artifacts")
    if state == "not_promotable":
        # The native runner retains the artifact index separately when a
        # completed evaluation fails its promotion gate. Admit its original
        # bytes rather than changing the terminal manifest or report.
        artifacts = _json(read, descriptor["artifacts"])
    if not isinstance(artifacts, dict) or not artifacts:
        raise ValueError("Complete native M3 certification artifacts required")
    wanted_files = {
        row["path"]: (row["sha256"], row["size_bytes"]) for row in spec.manifest["files"]
    }
    model_directory = Path(manifest["model"]["directory"])
    actual_files = {
        str(Path(row["path"]).relative_to(model_directory)): (row["sha256"], row["size_bytes"])
        for row in manifest["model"]["files"]
    }
    if len(actual_files) != len(manifest["model"]["files"]):
        raise ValueError("M3 native model inventory contains duplicate paths")
    if actual_files != wanted_files or manifest["model"].get("metadata") != metadata:
        raise ValueError("M3 native certification belongs to another complete model artifact")
    files = descriptor.get("files")
    if not isinstance(files, dict) or not files:
        raise ValueError("Every original native certification artifact must be admitted")
    with tempfile.TemporaryDirectory(prefix="lodge-publication-quality-") as temporary:
        directory = Path(temporary)
        mapping: dict[str, tuple[Path, str]] = {}
        for original, reference in files.items():
            payload = _payload(read, reference)
            target = directory / str(len(mapping))
            target.write_bytes(payload)
            target.chmod(0o600)
            mapping[original] = (target, hashlib.sha256(payload).hexdigest())

        def derived(record):
            # Rewrite only an already hash-verified native record into an owned temp path.
            # Original FileAsset bytes, report hashes, policy values and datasets stay unchanged.
            if isinstance(record, list):
                return [derived(value) for value in record]
            if not isinstance(record, dict):
                return record
            if "path" in record:
                original = record["path"]
                if (
                    not isinstance(original, str)
                    or original not in mapping
                    or mapping[original][1] != record.get("sha256")
                ):
                    raise ValueError("Native artifact is missing or its original SHA changed")
                target = mapping[original][0]
                if "bytes" in record and record["bytes"] != target.stat().st_size:
                    raise ValueError("Native artifact byte count changed")
                return {**record, "path": str(target)}
            return {key: derived(value) for key, value in record.items()}

        inputs = derived(manifest["inputs"])
        if not isinstance(inputs.get("training_inputs"), list) or not inputs["training_inputs"]:
            raise ValueError("Complete original M3 training input manifests are required")
        if checkpoint:
            checkpoint("Admitting frozen M3 datasets", 0, len(inputs["datasets"]))
        admission = validate_inputs(inputs)
        policy_record = derived(manifest["quality_policy"])
        policy = json.loads(Path(policy_record["path"]).read_bytes())
        reports = {}
        for name, records in inputs["datasets"].items():
            rows = read_jsonl(Path(records["data"]["path"]))
            score_record = derived(artifacts[name + "-complete-scores.jsonl"])
            captured = read_jsonl(Path(score_record["path"]))
            if len(captured) != len(rows):
                raise ValueError("Native M3 scores omit frozen input rows")
            results = []
            for index, (row, scored) in enumerate(zip(rows, captured)):
                if checkpoint and index % 64 == 0:
                    checkpoint("Checking complete " + name + " M3 rows", index, len(rows))
                rendered = [
                    render_snapshot(row[side], render_version=metadata["render_version"])
                    for side in ("left", "right")
                ]
                rendered.append(derive_identity_evidence(row["left"], row["right"]))
                if (
                    scored.get("index") != index
                    or scored.get("pair_key") != row["pair_key"]
                    or scored.get("input") != row
                    or scored.get("rendered_pair") != rendered
                ):
                    raise ValueError("M3 frozen input/order/full rendered context changed")
                validate_result(scored["result"])
                results.append(scored["result"])
            report = assess_dataset(rows, results, metadata)
            report["input_sha256"] = records["data"]["sha256"]
            if records.get("baseline"):
                report["reference"] = compare_reference(
                    rows, results, read_jsonl(Path(records["baseline"]["path"])), metadata
                )
            reports[name] = report
        computed = quality_gate(reports, policy, spec.runtime_identity_sha256)
        original_gate = derived(artifacts["gate.json"])
        reported = json.loads(Path(original_gate["path"]).read_bytes())
        if state == "not_promotable":
            live_gate = derived(artifacts["live_blocked_gate.json"])
            live_reported = json.loads(Path(live_gate["path"]).read_bytes())
            if (
                reported.get("SERVABLE") is not False
                or live_reported.get("SERVABLE") is not False
                or reported != manifest.get("m3_gate")
                or live_reported != manifest.get("m3_live_blocked_gate")
                or live_reported.get("reasons") != computed["reasons"]
            ):
                raise ValueError("M3 terminal quality reports contradict the complete artifacts")
        if reported.get("SERVABLE") is not computed["SERVABLE"]:
            raise ValueError("M3 reported eligibility contradicts full frozen results")
        for name in ("fixed", "live"):
            if reported["reports"][name]["frozen_policy"] != reports[name]["frozen_policy"]:
                raise ValueError("M3 reported precision/counts contradict full frozen rows")
        if computed["SERVABLE"] or (
            accept_precision_shortfall and accepted_precision_shortfall(computed["reasons"])
        ):
            runtime_lock = derived(manifest["runtime_lock"])
            lock = json.loads(Path(runtime_lock["path"]).read_bytes())
            runtime = manifest["runtime"]
            required_packages = {
                name: spec.environment_lock[name] for name in ("torch", "transformers")
            }
            package, pinned = spec.environment_lock["runtime"].split("==", 1)
            required_packages[package] = pinned
            python_pin = str(spec.environment_lock["python"]).split(".")
            lock_python = str(lock.get("python") or "").split(".")
            if (
                not lock.get("packages")
                or runtime.get("packages") != lock["packages"]
                or any(
                    lock["packages"].get(name) != value for name, value in required_packages.items()
                )
                or not all(part.isdigit() for part in python_pin + lock_python)
                or lock_python[: len(python_pin)] != python_pin
                or runtime.get("python", "").split(".")[: len(lock_python)] != lock_python
            ):
                raise ValueError("M3 complete runtime inventory differs from the frozen lock")
            capture = execution_capture(read, descriptor["execution"], identity)
            if capture["runtime"] != runtime:
                raise ValueError("M3 native candidate was run under a different provider runtime")
            if "source" in manifest:
                import re

                source = manifest["source"]
                if (
                    not isinstance(source, dict)
                    or not source
                    or any(
                        not isinstance(name, str)
                        or not isinstance(digest, str)
                        or re.fullmatch(r"[0-9a-f]{64}", digest) is None
                        for name, digest in source.items()
                    )
                    or capture.get("source") != source
                ):
                    raise ValueError(
                        "M3 native source records differ from captured provider sources"
                    )
            for name in inputs["datasets"]:
                record = derived(artifacts[name + "-complete-scores.jsonl"])
                full_scores = read_jsonl(Path(record["path"]))
                rows, predictions = execution_rows(capture, identity, dataset=name)
                expected_rows = [
                    {
                        "left_text": value["rendered_pair"][0],
                        "right_text": value["rendered_pair"][1],
                        "identity_evidence": value["rendered_pair"][2],
                    }
                    for value in full_scores
                ]
                if rows != expected_rows or predictions != [
                    value["result"] for value in full_scores
                ]:
                    raise ValueError("M3 native scores differ from the complete provider execution")
        return {
            "passed": computed["SERVABLE"],
            "kind": computed["schema"],
            "reasons": computed["reasons"],
            "admission": admission,
            "calibration": calibration,
            "datasets": {
                name: {
                    "rows": value["rows"],
                    "input_sha256": value["input_sha256"],
                    "frozen_policy": value["frozen_policy"],
                }
                for name, value in reports.items()
            },
            "artifact_files": [
                {"file_id": item["file_id"], "sha256": item["sha256"]} for item in files.values()
            ],
        }


def _m1(read, descriptor: dict, spec, identity: dict) -> dict:
    """Bind the operator-reviewed M1 sample to the actual provider execution."""
    from backend.modules.modeling.publication_execution import execution_capture, execution_rows

    workload = _json(read, descriptor["workload"])
    reference = _json(read, descriptor["reference"])
    metadata = _payload(read, descriptor["metadata"])
    if hashlib.sha256(metadata).hexdigest() != spec.runtime_identity_sha256:
        raise ValueError("M1 metadata differs from the registered artifact")
    rows = workload.get("rows")
    predictions = reference.get("predictions")
    if not isinstance(rows, list) or not rows or not isinstance(predictions, list):
        raise ValueError("Complete M1 inputs and outputs are required")
    actual_inputs, actual_outputs = execution_rows(
        execution_capture(read, descriptor["execution"], identity), identity
    )
    if actual_inputs != rows or actual_outputs != predictions or len(predictions) != len(rows):
        raise ValueError("M1 provider execution differs from the retained sample")
    if any(
        not isinstance(row, dict) or not isinstance(row.get("content"), str) or not row["content"]
        for row in predictions
    ):
        raise ValueError("Complete M1 outputs are required")
    return {"passed": True, "kind": "operator_reviewed_m1_execution", "rows": len(rows)}


def verify_native_quality(
    read,
    descriptor: dict[str, Any],
    spec,
    *,
    identity: dict,
    checkpoint=None,
    accept_precision_shortfall: bool = False,
) -> dict:
    if spec.role == "entity_extractor":
        return _m1(read, descriptor, spec, identity)
    if spec.role == "entity_encoder":
        return _m2(read, descriptor, spec, identity, checkpoint)
    return _m3(
        read,
        descriptor,
        spec,
        identity,
        checkpoint,
        accept_precision_shortfall=accept_precision_shortfall,
    )
