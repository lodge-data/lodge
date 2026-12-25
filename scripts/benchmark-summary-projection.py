#!/usr/bin/env python3
"""Measure a generic ontology summary projection cold read and warm read.

The request body is supplied by the caller so this benchmark cannot encode an
application, tenant, or project. It records the actual HTTP payload and the
compact projection returned by the existing batch API.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import httpx


def _run(
    client: httpx.Client,
    url: str,
    body: dict[str, Any],
    headers: dict[str, str],
) -> dict[str, Any]:
    started = time.perf_counter()
    response = client.post(url, json=body, headers=headers)
    elapsed_ms = (time.perf_counter() - started) * 1000
    payload = response.content
    record: dict[str, Any] = {
        "status": response.status_code,
        "elapsed_ms": round(elapsed_ms, 2),
        "payload_bytes": len(payload),
    }
    try:
        decoded = response.json()
    except ValueError:
        decoded = None
    if isinstance(decoded, dict):
        record["items"] = len(decoded.get("items") or [])
        record["summary_index"] = decoded.get("summary_index")
        record["summary_projection"] = decoded.get("summary_projection")
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True, help="Lodge API origin")
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--request", required=True, type=Path, help="JSON body for the batch read")
    parser.add_argument("--api-key", required=True)
    parser.add_argument("--tenant-id")
    parser.add_argument("--branch-id")
    args = parser.parse_args()

    body = json.loads(args.request.read_text())
    if not isinstance(body, dict):
        raise SystemExit("--request must contain a JSON object")
    url = (
        f"{args.base_url.rstrip('/')}/ontology/entities/timeseries-snapshot/batch"
        f"?project_id={args.project_id}"
    )
    headers = {"authorization": f"Bearer {args.api_key}"}
    if args.tenant_id:
        headers["x-tenant-id"] = args.tenant_id
    if args.branch_id:
        headers["x-lodge-branch-id"] = args.branch_id
    with httpx.Client(timeout=120.0) as client:
        cold = _run(client, url, body, headers)
        warm = _run(client, url, body, headers)
    print(json.dumps({"request": str(args.request), "cold": cold, "warm": warm}, indent=2))


if __name__ == "__main__":
    main()
