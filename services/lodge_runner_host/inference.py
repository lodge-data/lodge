"""Forward one fenced pure inference call and retain its complete input and output."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx

from .client import LodgeClient
from .errors import LeaseLost, LodgeUnavailable, ProtocolError
from .fsutil import remove_tree
from .inference_services import InferenceService


def _save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True)


def _input(service: InferenceService, rows: list[dict]) -> tuple[str, dict]:
    if service.identity["runtime_kind"] == "lodge_m1_extractor":
        if (
            len(rows) != 1
            or set(rows[0]) != {"messages"}
            or not isinstance(rows[0].get("messages"), list)
        ):
            raise ValueError("M1 inference requires one row with complete messages")
        return "/extract", {"messages": rows[0]["messages"]}
    if service.identity["runtime_kind"] == "lodge_m2_encoder":
        texts = [str(row.get("text") or "") for row in rows]
        if any(not text for text in texts):
            raise ValueError("Every M2 inference row requires non-empty text")
        return "/v1/embeddings", {"input": texts, "model": service.specification["served_model_id"]}
    pairs = []
    for row in rows:
        left, right = str(row.get("left_text") or ""), str(row.get("right_text") or "")
        if not left or not right:
            raise ValueError("Every M3 inference row requires left_text and right_text")
        pair = [left, right]
        evidence = row.get("identity_evidence")
        if evidence is not None:
            if not isinstance(evidence, str):
                raise ValueError("M3 identity_evidence must be text")
            pair.append(evidence)
        pairs.append(pair)
    return "/score", {"pairs": pairs}


async def _forward(service: InferenceService, claim: dict) -> tuple[str, dict]:
    started = time.monotonic()
    body = None
    try:
        path, payload = _input(service, claim["rows"])
    except ValueError as exc:
        return "failed", {
            "code": "runner_response_rejected",
            "status": 422,
            "response": {"detail": str(exc)},
        }
    try:
        async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
            response = await client.post(
                service.base_url + path,
                json=payload,
                headers={"Authorization": "Bearer " + service.token},
                timeout=max(
                    0.01,
                    (
                        datetime.fromisoformat(claim["deadline"]) - datetime.now(timezone.utc)
                    ).total_seconds(),
                ),
            )
        try:
            body = response.json()
        except ValueError:
            body = {"complete_response_base64": base64.b64encode(response.content).decode()}
        if response.status_code != 200:
            return "failed", {
                "code": "runner_response_rejected",
                "status": response.status_code,
                "response": body,
            }
        if service.identity["runtime_kind"] == "lodge_m1_extractor":
            if not isinstance(body.get("content"), str):
                raise ValueError("M1 inference response must contain text")
            predictions = [{"content": body["content"]}]
        elif service.identity["runtime_kind"] == "lodge_m2_encoder":
            predictions = [{"embedding": item["embedding"]} for item in body["data"]]
        else:
            predictions = body["results"]
        return "succeeded", {
            "request_id": claim["request_id"],
            "deployment_id": claim["deployment_id"],
            "model_version_id": claim["model_version_id"],
            "predictions": predictions,
            "provider_response": body,
            "telemetry": {
                "inference_ms": (time.monotonic() - started) * 1000,
                "model_load_ms": 0,
                "cold_start": False,
                **({"governed_pair_schema": "identity_evidence_v1"} if path == "/score" else {}),
            },
        }
    except httpx.ConnectError:
        return "unavailable", {"code": "runner_offline"}
    except httpx.TransportError:
        return "unavailable", {"code": "runner_transport_timeout"}
    except (ValueError, KeyError, TypeError) as exc:
        return "failed", {
            "code": "runner_input_or_response_invalid",
            "message": str(exc),
            "provider_response": body,
        }


async def _run(
    service: InferenceService, client: LodgeClient, claim: dict, shutdown: threading.Event
) -> tuple[str, dict] | None:
    token = {"lease_token": claim["lease_token"]}
    deadline = datetime.fromisoformat(claim["deadline"])
    task = asyncio.create_task(_forward(service, claim))
    try:
        while True:
            if shutdown.is_set() or datetime.now(timezone.utc) >= deadline:
                return "unavailable", {
                    "code": "runner_offline" if shutdown.is_set() else "runner_transport_timeout"
                }
            try:
                await asyncio.to_thread(
                    client.inference_request, claim["request_id"], "heartbeat", token
                )
            except LeaseLost:
                return ("late", task.result()[1]) if task.done() else None
            except LodgeUnavailable:
                # The local deadline bounds a network partition even when the control path is down.
                pass
            done, _ = await asyncio.wait({task}, timeout=1)
            if done:
                return task.result()
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def run_inference(
    claim: dict,
    services: list[InferenceService],
    client: LodgeClient,
    shutdown: threading.Event,
    workdir: Path,
    gpu_lock_file: Path | None = None,
) -> None:
    request_id = str(uuid.UUID(claim["request_id"]))
    service = next((item for item in services if item.identity == claim["identity"]), None)
    if service is None:
        raise ProtocolError("Lodge assigned an inference identity this host did not advertise")
    rows = claim["rows"]
    payload = json.dumps(
        {"rows": rows}, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()
    if hashlib.sha256(payload).hexdigest() != claim["input_sha256"]:
        raise ProtocolError("inference input did not match its admitted SHA-256")
    directory = workdir / "inference" / request_id
    _save(
        directory / "input.json",
        {key: value for key, value in claim.items() if key != "lease_token"},
    )
    capability = service.capability(gpu_lock_file)
    if (
        capability["available"]
        and len(rows) <= service.max_request_rows
        and len(payload) <= service.max_request_bytes
    ):
        outcome = asyncio.run(_run(service, client, claim, shutdown))
    else:
        reason = capability["unavailable_reason"] or "busy"
        outcome = (
            "failed" if reason == "identity_invalid" else "unavailable",
            {
                "code": "runner_identity_invalid"
                if reason == "identity_invalid"
                else f"runner_{reason}"
            },
        )
    if outcome is None:
        return
    status, response = outcome
    _save(directory / "output.json", {"outcome": status, "response": response})
    if status == "late":
        return
    try:
        client.inference_request(
            request_id,
            "complete",
            {
                "lease_token": claim["lease_token"],
                "input_sha256": claim["input_sha256"],
                "identity": claim["identity"],
                "outcome": status,
                "response": response,
            },
        )
        remove_tree(directory)
    except LeaseLost:
        # The complete output remains on disk; a revoked attempt cannot publish another result.
        return
