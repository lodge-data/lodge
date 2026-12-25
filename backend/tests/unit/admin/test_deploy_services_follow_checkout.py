"""A deploy only manages services the checked-out release's compose file defines.

If the deploy loop took its service list from Main's tip while it converged a
previous release, a service added on Main would not exist in that release's
compose file. ``docker compose`` refuses the unknown service, and the loop would
restore the stack on every tick. These drive the shipped Bash with a stubbed
``docker``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

ROLLBACK_LIB = Path(__file__).resolve().parents[4] / "scripts" / "lib" / "deploy-rollback.sh"


def _services(tmp_path: Path, *, defined: list[str], runtime: list[str]) -> list[str]:
    docker = tmp_path / "docker"
    listing = "\\n".join(defined)
    docker.write_text(f"#!/usr/bin/env bash\nprintf '{listing}\\n'\n")
    docker.chmod(0o755)
    runtime_array = " ".join(runtime)
    script = (
        "set -euo pipefail\n"
        f"source {ROLLBACK_LIB}\n"
        f"RUNTIME_SERVICES=({runtime_array})\n"
        "deployment_services\n"
    )
    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        env={"PATH": f"{tmp_path}:/usr/bin:/bin"},
        check=True,
    )
    return result.stdout.split()


def test_a_service_the_release_does_not_define_is_skipped(tmp_path: Path) -> None:
    services = _services(
        tmp_path,
        defined=["api", "worker", "scheduler"],
        runtime=["api", "worker", "branch-worker", "scheduler"],
    )

    assert services == ["api", "worker", "scheduler"]


def test_the_runtime_set_still_narrows_the_compose_graph(tmp_path: Path) -> None:
    services = _services(
        tmp_path,
        defined=["api", "worker", "db", "redis", "branch-worker"],
        runtime=["api", "worker", "branch-worker"],
    )

    assert services == ["api", "worker", "branch-worker"]


def test_without_a_runtime_set_every_defined_service_is_managed(tmp_path: Path) -> None:
    services = _services(tmp_path, defined=["api", "worker", "db"], runtime=[])

    assert services == ["api", "worker", "db"]
