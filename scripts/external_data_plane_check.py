#!/usr/bin/env python3
"""Fail closed when the external-data-plane topology would use local heavy state."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.core.ops.external_data_plane import validate_external_environment  # noqa: E402

COMPOSE_FILES = (ROOT / "docker-compose.yml", ROOT / "docker-compose.external.yml")


def _render_compose() -> dict[str, object]:
    command = ["docker", "compose"]
    for compose_file in COMPOSE_FILES:
        command.extend(("-f", str(compose_file)))
    command.extend(("config", "--format", "json"))
    result = subprocess.run(
        command,
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        detail = result.stderr.strip().splitlines()
        message = detail[-1] if detail else "docker compose config failed"
        raise RuntimeError(message)
    return json.loads(result.stdout)


def main() -> int:
    try:
        rendered = _render_compose()
    except (OSError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"external data-plane check failed: {exc}", file=sys.stderr)
        return 1

    services = rendered.get("services")
    if not isinstance(services, dict):
        print("external data-plane check failed: rendered services are missing", file=sys.stderr)
        return 1

    all_errors: list[str] = []
    expected_dependencies = {
        "api": {"sandbox-runner"},
        "worker": {"sandbox-runner", "uno"},
        "scheduler": set(),
    }
    reference: dict[str, str] | None = None
    shared_keys = (
        "LODGE_DATABASE_URL",
        "LODGE_PGVECTOR_CONNECTION_STRING",
        "LODGE_REDIS_URL",
        "LODGE_OBJECT_STORAGE_BACKEND",
    )
    for service_name, allowed_dependencies in expected_dependencies.items():
        service = services.get(service_name)
        if not isinstance(service, dict):
            all_errors.append(f"{service_name}: service is missing")
            continue
        environment = service.get("environment")
        if not isinstance(environment, dict):
            all_errors.append(f"{service_name}: environment is missing")
            continue
        normalized = {str(key): str(value) for key, value in environment.items()}
        all_errors.extend(
            f"{service_name}: {error}"
            for error in validate_external_environment(normalized)
        )
        shared = {key: normalized.get(key, "") for key in shared_keys}
        if reference is None:
            reference = shared
        elif shared != reference:
            all_errors.append(f"{service_name}: shared data-plane settings differ from api")
        dependencies = set((service.get("depends_on") or {}).keys())
        unexpected = dependencies - allowed_dependencies
        if unexpected:
            all_errors.append(
                f"{service_name}: local dependency still enabled: {', '.join(sorted(unexpected))}"
            )

    if all_errors:
        print("external data-plane check failed:", file=sys.stderr)
        for error in all_errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print(
        "external data-plane check passed: cloud object storage, external PostgreSQL/pgvector, "
        "external Redis, and split worker topology are configured"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
