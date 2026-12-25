#!/usr/bin/env python3
"""Run the platform guide evals against the real Lodge chat agent.

Each case in backend/core/agent/platform_guide/evals.json is sent, phrased as a
naive operator would, to /api/research/stream on a running Lodge stack. The run
is graded from the assistant message Lodge persisted (its research_events),
which is exactly what the production signal scan reads, so a passing case
proves the guidance and its detectors on the real path.

Credentials come only from LODGE_EVAL_EMAIL and LODGE_EVAL_PASSWORD (a test
account on a local or staging stack). Each case runs in a new project that is
deleted afterwards unless --keep-projects is passed. Full stream bodies and
graded transcripts are written to --out.

    ./scripts/dev-local-env.sh -- uv run python scripts/run-platform-guide-evals.py \\
        --base-url http://localhost:8000 --model-id openai:<codex model> --out .eval-runs
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.core.agent.platform_guide.grading import grade_case  # noqa: E402
from backend.core.agent.platform_guide.model import load_guide  # noqa: E402

# The in-app chat agent is tested on Codex models only (AGENTS.md, Lodge Chat
# Agent Provider Policy); Codex models are served by the openai provider.
ALLOWED_PROVIDER = "openai"
STREAM_TIMEOUT_SECONDS = 1800.0
APP_SOURCE = {
    "src/App.tsx": (
        "export default function App() {\n"
        "  return <main><h1>Accounts</h1><p>Open accounts appear here.</p></main>;\n"
        "}\n"
    )
}


def _check(response: httpx.Response, what: str) -> Any:
    if response.status_code >= 400:
        raise RuntimeError(f"{what} failed: HTTP {response.status_code}: {response.text}")
    return response.json() if response.content else None


def create_fixture(client: httpx.Client, case: dict[str, Any], run_id: str) -> str:
    name = f"Platform guide eval {case['id']} {run_id}"
    project = _check(client.post("/api/projects", json={"name": name}), "create project")
    if case["setup"] == "app":
        _check(
            client.post(
                "/api/app-workspaces",
                json={"project_id": project["id"], "name": "Accounts", "source_files": APP_SOURCE},
            ),
            "create app",
        )
    return project["id"]


def stream_case(
    client: httpx.Client, project_id: str, prompt: str, model_id: str, body_path: Path
) -> str:
    """Stream one turn to completion, keeping the whole body; return its conversation id."""

    payload = {
        "question": prompt,
        "project_id": project_id,
        "permission_mode": "auto",
        "model_id": model_id,
    }
    conversation_id = None
    with client.stream(
        "POST", "/api/research/stream", json=payload, timeout=STREAM_TIMEOUT_SECONDS
    ) as response:
        if response.status_code >= 400:
            response.read()
            raise RuntimeError(f"stream failed: HTTP {response.status_code}: {response.text}")
        with body_path.open("w", encoding="utf-8") as body:
            for line in response.iter_lines():
                body.write(line + "\n")
                if (
                    conversation_id is None
                    and line.startswith("data:")
                    and "conversation_id" in line
                ):
                    conversation_id = json.loads(line.removeprefix("data:").strip())[
                        "conversation_id"
                    ]
    if conversation_id is None:
        raise RuntimeError(f"stream never announced a conversation; see {body_path}")
    return conversation_id


def persisted_events(client: httpx.Client, conversation_id: str) -> list[dict[str, Any]]:
    messages = _check(
        client.get(f"/api/research/conversations/{conversation_id}"), "read transcript"
    )
    assistant = [message for message in messages if message["role"] == "assistant"]
    if not assistant:
        raise RuntimeError(f"conversation {conversation_id} has no assistant message")
    metadata = assistant[-1].get("metadata_json") or {}
    if metadata.get("turn_in_progress"):
        raise RuntimeError(f"conversation {conversation_id} turn did not finish")
    return metadata.get("research_events") or []


_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _require_safe_base_url(base_url: str) -> None:
    """The test account's password is posted to this URL, so it must be encrypted off-box."""

    parts = urlsplit(base_url)
    if parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in _LOCAL_HOSTS):
        return
    raise SystemExit("--base-url must be https, or http only for localhost")


def run(args: argparse.Namespace) -> int:
    _require_safe_base_url(args.base_url)
    email, password = os.environ.get("LODGE_EVAL_EMAIL"), os.environ.get("LODGE_EVAL_PASSWORD")
    if not email or not password:
        raise SystemExit("Set LODGE_EVAL_EMAIL and LODGE_EVAL_PASSWORD to a test account")
    if args.model_id.split(":", 1)[0] != ALLOWED_PROVIDER:
        raise SystemExit(f"--model-id must be an {ALLOWED_PROVIDER}:<codex model> choice")
    guide = load_guide()
    cases = [case for case in guide.evals if not args.case or case["id"] in args.case]
    missing = set(args.case or []) - {case["id"] for case in cases}
    if missing:
        raise SystemExit(f"Unknown eval cases: {sorted(missing)}")
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    out = Path(args.out) / run_id
    out.mkdir(parents=True)
    headers = {"X-Tenant-Id": args.tenant_id} if args.tenant_id else {}
    results = []
    with httpx.Client(base_url=args.base_url, headers=headers, timeout=60.0) as client:
        _check(client.post("/api/auth/login", json={"email": email, "password": password}), "login")
        for case in cases:
            for replicate in range(1, args.replicates + 1):
                label = f"{case['id']}-{replicate}"
                project_id = create_fixture(client, case, run_id)
                try:
                    conversation_id = stream_case(
                        client, project_id, case["prompt"], args.model_id, out / f"{label}.sse"
                    )
                    events = persisted_events(client, conversation_id)
                    failures = grade_case(guide, case, events)
                    (out / f"{label}.events.json").write_text(json.dumps(events, indent=2))
                finally:
                    if not args.keep_projects:
                        _check(client.delete(f"/api/projects/{project_id}"), "delete project")
                results.append(
                    {
                        "case": case["id"],
                        "replicate": replicate,
                        "project_id": project_id,
                        "conversation_id": conversation_id,
                        "passed": not failures,
                        "failures": failures,
                    }
                )
                print(f"{'PASS' if not failures else 'FAIL'} {label}", *failures, sep="\n  ")
    report = {"run_id": run_id, "model_id": args.model_id, "results": results}
    (out / "report.json").write_text(json.dumps(report, indent=2))
    failed = [result for result in results if not result["passed"]]
    print(f"{len(results) - len(failed)}/{len(results)} passed; report: {out / 'report.json'}")
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--model-id", required=True, help="provider:model, a Codex model")
    parser.add_argument("--out", required=True, help="directory for stream bodies and reports")
    parser.add_argument("--case", action="append", help="run only this case id (repeatable)")
    parser.add_argument("--replicates", type=int, default=3)
    parser.add_argument("--tenant-id")
    parser.add_argument("--keep-projects", action="store_true")
    return run(parser.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
