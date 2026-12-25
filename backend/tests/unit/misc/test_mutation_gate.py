"""Lodge's ``[tool.mutation-gate]`` configuration routes each file to the right suite.

The gate itself is the ``lodge_mutation_gate`` package and is tested there. What
is Lodge's own is the configuration in ``pyproject.toml``: which paths count as
source, which never get mutated, and the exact command each suite runs.
"""

from __future__ import annotations

from pathlib import Path

from lodge_mutation_gate import load_config
from lodge_mutation_gate.selection import build_test_command

REPO_ROOT = Path(__file__).resolve().parents[4]
CONFIG = load_config(REPO_ROOT)


def test_backend_modules_go_to_the_backend_suite_through_the_local_env_wrapper() -> None:
    suite = CONFIG.suite_for("backend/api/ontology/operation_detail_reads.py")

    assert suite is not None and suite.name == "backend"
    command, cwd = build_test_command(CONFIG, suite, ["backend/tests/api/test_example.py"])
    assert cwd == REPO_ROOT
    assert command.startswith("./scripts/dev-local-env.sh -- uv run")
    assert "--python 3.12" in command
    assert "--with-requirements backend/requirements.lock" in command
    assert command.endswith("python -m pytest -q backend/tests/api/test_example.py")


def test_frontend_sources_run_vitest_from_the_frontend_directory() -> None:
    suite = CONFIG.suite_for("frontend/src/modules/app-workspace/AppPreview.tsx")

    assert suite is not None and suite.name == "frontend"
    command, cwd = build_test_command(
        CONFIG, suite, ["frontend/src/modules/app-workspace/AppPreview.test.tsx"]
    )
    assert cwd == REPO_ROOT / "frontend"
    assert command == "npx vitest run src/modules/app-workspace/AppPreview.test.tsx"


def test_tests_and_files_outside_the_source_trees_are_never_mutated() -> None:
    for path in (
        "backend/tests/unit/misc/test_mutation_gate.py",
        "frontend/src/lib/i18n/format.test.ts",
        "scripts/agent-test-plan.py",
        "oss/lodge-egress/tests/test_fetch_policy.py",
        "frontend/src/styles.css",
    ):
        assert CONFIG.suite_for(path) is None, path


def test_open_source_package_sources_run_their_own_suite_from_the_package() -> None:
    for package in ("lodge-egress", "lodge-verbatim", "lodge-mutation-gate"):
        module = package.replace("-", "_")
        suite = CONFIG.suite_for(f"oss/{package}/src/{module}/__init__.py")

        assert suite is not None and suite.name == package
        command, cwd = build_test_command(CONFIG, suite, [f"oss/{package}/tests/test_x.py"])
        assert cwd == REPO_ROOT / "oss" / package
        assert command.endswith("python -m pytest -q -x tests/test_x.py")


def test_the_backend_suite_only_selects_pytest_test_modules() -> None:
    suite = CONFIG.suite_for("backend/core/sandbox/egress.py")

    assert suite is not None
    assert suite.test_file.search("backend/tests/core/sandbox/test_egress_authorization.py")
    baseline = "backend/tests/contracts/access/route_population_baseline.txt"
    assert not suite.test_file.search(baseline)
    assert not suite.test_file.search("backend/tests/api/pipelines/admin_managed_pipelines_helpers.py")
