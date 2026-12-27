"""Regression checks for the self-hostable open-core Compose profile."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

CORE_COMPOSE_PATH = Path(__file__).resolve().parents[4] / "docker-compose.core.yml"


def _load_core_compose() -> dict:
    return yaml.safe_load(CORE_COMPOSE_PATH.read_text())


def test_core_compose_has_no_private_registry_dependencies() -> None:
    text = CORE_COMPOSE_PATH.read_text()
    assert "azurecr.io" not in text
    assert "lodge-collabora" not in text


def test_core_compose_runs_community_edition_on_minimal_topology() -> None:
    data = _load_core_compose()
    services = data["services"]
    assert set(services.keys()) == {
        "db",
        "redis",
        "migrate",
        "api",
        "worker",
        "scheduler",
        "sandbox-runner",
        "realtime",
    }

    for svc_name in ("migrate", "api", "worker", "scheduler"):
        env = services[svc_name]["environment"]
        assert env["LODGE_EDITION"] == "community"
        assert env["LODGE_DATABASE_POOL_SIZE"].startswith("${LODGE_DATABASE_POOL_SIZE:-")
        assert services[svc_name]["logging"]["driver"] == "json-file"

    sandbox = services["sandbox-runner"]
    assert sandbox["network_mode"] == "none"
    assert "sandbox_socket:/run/lodge-sandbox" in sandbox["volumes"]
    assert "sandbox_jobs:/sandbox-jobs" in sandbox["volumes"]
    for svc_name in ("migrate", "api", "sandbox-runner"):
        assert services[svc_name]["build"]["target"] == "community"

    for svc_name in ("db", "migrate", "api", "worker", "scheduler", "sandbox-runner", "realtime"):
        assert services[svc_name]["pull_policy"] == "missing"
        assert "ghcr.io/lodge-data/" in services[svc_name]["image"]

    for svc_name in ("api", "worker", "scheduler"):
        assert "sandbox_socket:/run/lodge-sandbox" in services[svc_name]["volumes"]
        assert "sandbox_jobs:/sandbox-jobs" in services[svc_name]["volumes"]
        assert "lodge_app:" in services[svc_name]["environment"]["LODGE_DATABASE_URL"]
        assert "LODGE_INITIAL_ADMIN_PASSWORD" not in services[svc_name]["environment"]

    migrate_cmd = " ".join(services["migrate"]["command"])
    assert "LODGE_CORE_SEED:-false" in migrate_cmd
    assert "backend.scripts.ops.bootstrap_initial_admin" in migrate_cmd
    assert "LODGE_INITIAL_ADMIN_EMAIL" in services["migrate"]["environment"]
    assert "LODGE_INITIAL_ADMIN_PASSWORD" in services["migrate"]["environment"]


def test_core_compose_links_point_at_the_published_port() -> None:
    """Published-app links fall back to the first origin, which must be this install."""
    for service in ("api", "worker", "scheduler"):
        origins = _load_core_compose()["services"][service]["environment"]["LODGE_CORS_ORIGINS"]
        default = origins.removeprefix("${LODGE_CORS_ORIGINS:-").removesuffix("}")
        assert json.loads(default.replace("${LODGE_PORT:-8000}", "8000")) == [
            "http://127.0.0.1:8000",
            "http://localhost:8000",
        ]


def test_core_compose_generates_its_secret_key_and_shares_it_with_lodge_services_only() -> None:
    text = CORE_COMPOSE_PATH.read_text()
    assert "rotate-before-production-use" not in text
    services = _load_core_compose()["services"]
    mount = "secrets:/var/lib/lodge-secrets"
    for svc_name in ("migrate", "api", "worker", "scheduler"):
        env = services[svc_name]["environment"]
        for name in ("LODGE_SECRET_KEY", "LODGE_SECRET_KEY_FILE", "LODGE_SECRET_KEY_REF"):
            assert env[name] == f"${{{name}:-}}", svc_name
        assert env["LODGE_SECRET_KEY_DEFAULT_FILE"] == "/var/lib/lodge-secrets/secret_key"
        assert env["LODGE_METRICS_ENABLED"] == "${LODGE_METRICS_ENABLED:-false}"
        expected = mount if svc_name == "migrate" else f"{mount}:ro"
        assert expected in services[svc_name]["volumes"], svc_name
    command = services["migrate"]["command"][-1]
    assert command.index("ops.ensure_secret_key") < command.index("alembic")
    # The sandbox runs project code, so it never sees the key.
    for svc_name in ("db", "redis", "sandbox-runner", "realtime"):
        assert "lodge-secrets" not in str(services[svc_name]), svc_name


def test_core_compose_serves_live_editing_on_the_api_port() -> None:
    services = _load_core_compose()["services"]
    realtime = services["realtime"]
    assert "ports" not in realtime
    assert realtime["image"] == services["api"]["image"]

    env = services["api"]["environment"]
    assert env["LODGE_REALTIME_HOCUSPOCUS_WS_URL"].endswith(":-same-origin}")
    assert env["LODGE_REALTIME_PROXY_URL"] == "ws://realtime:1234"

    token = "/var/lib/lodge-realtime/token"
    assert env["LODGE_REALTIME_SERVICE_TOKEN_DEFAULT_FILE"] == token
    assert realtime["environment"]["REALTIME_SERVICE_TOKEN_FILE"] == token
    mount = "realtime_token:/var/lib/lodge-realtime"
    assert mount in services["migrate"]["volumes"]
    for svc_name in ("api", "worker", "scheduler", "realtime"):
        assert f"{mount}:ro" in services[svc_name]["volumes"], svc_name
    assert "lodge-realtime" not in str(services["sandbox-runner"])


def test_env_example_keeps_core_stack_defaults_that_work_on_plain_http() -> None:
    assigned = {
        line.partition("=")[0]
        for line in (CORE_COMPOSE_PATH.parent / ".env.example").read_text().splitlines()
        if line and not line.startswith("#")
    }
    assert "LODGE_COOKIE_SECURE" not in assigned
    assert "LODGE_METRICS_ENABLED" not in assigned


def test_core_compose_keeps_datastores_internal_and_binds_api_to_loopback() -> None:
    services = _load_core_compose()["services"]
    assert "ports" not in services["db"]
    assert "ports" not in services["redis"]
    api_ports = services["api"]["ports"]
    assert len(api_ports) == 1
    assert api_ports[0].startswith("127.0.0.1:")


def test_community_dockerfiles_never_copy_enterprise_into_community_layers() -> None:
    repo_root = CORE_COMPOSE_PATH.parent
    for rel, base_stage in (
        ("Dockerfile", "backend-base"),
        ("docker/sandbox-runner/Dockerfile", "runtime-base"),
    ):
        text = (repo_root / rel).read_text()
        assert "AS community-backend-src" in text, rel
        assert f"FROM {base_stage} AS community" in text, rel
        assert "FROM backend AS community" not in text, rel
        assert "FROM runtime AS community" not in text, rel
        community_stage = text.split(f"FROM {base_stage} AS community", 1)[1]
        assert "--from=community-backend-src" in community_stage, rel


def test_sandbox_runner_defaults_to_runtime_stage_and_prod_pins_target() -> None:
    repo_root = CORE_COMPOSE_PATH.parent
    sandbox_df = (repo_root / "docker/sandbox-runner/Dockerfile").read_text()
    stages = [
        line.split(" AS ", 1)[1].strip()
        for line in sandbox_df.splitlines()
        if line.startswith("FROM ") and " AS " in line
    ]
    assert stages[-1] == "runtime"

    full_compose = yaml.safe_load((repo_root / "docker-compose.yml").read_text())
    assert full_compose["services"]["sandbox-runner"]["build"]["target"] == "runtime"

    community_override = yaml.safe_load((repo_root / "docker-compose.community.yml").read_text())
    for svc_name in (
        "api",
        "worker",
        "agent-worker",
        "branch-worker",
        "general-worker",
        "summary-worker",
        "resolution-worker",
        "scheduler",
        "machine-intake",
        "frontend-sync",
        "sandbox-runner",
    ):
        svc = community_override["services"][svc_name]
        assert svc["build"]["target"] == "community", svc_name
        assert "LODGE_EDITION=community" in svc["environment"], svc_name

    pg_df = (repo_root / "docker/postgres/Dockerfile").read_text()
    assert "@sha256:" in pg_df
