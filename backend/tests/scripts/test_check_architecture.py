from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest


def _load_checker() -> ModuleType:
    module_path = Path(__file__).resolve().parents[3] / "scripts" / "check_architecture.py"
    spec = importlib.util.spec_from_file_location("check_architecture_under_test", module_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _configure_checker(monkeypatch, tmp_path: Path, baseline=()) -> ModuleType:
    checker = _load_checker()
    backend_root = tmp_path / "backend"
    backend_root.mkdir()
    monkeypatch.setattr(checker, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(checker, "BACKEND_ROOT", backend_root)
    monkeypatch.setattr(
        checker,
        "ARCHITECTURE_BASELINE",
        frozenset(checker.BaselineEntry(*entry) for entry in baseline),
    )
    return checker


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_blocks_new_core_import_from_api(monkeypatch, tmp_path):
    checker = _configure_checker(monkeypatch, tmp_path)
    _write(
        tmp_path / "backend/core/service.py",
        "from backend.api.deps import verify_project_access\n",
    )

    violations = checker.collect_violations()

    assert [(v.path, v.line, v.module, v.rule) for v in violations] == [
        (
            "backend/core/service.py",
            1,
            "backend.api.deps",
            "new-non-api-imports-api",
        )
    ]


def test_grandfathers_known_api_import_baseline(monkeypatch, tmp_path):
    checker = _configure_checker(
        monkeypatch,
        tmp_path,
        baseline=[("new-non-api-imports-api", "backend/core/service.py", "backend.api.deps")],
    )
    _write(
        tmp_path / "backend/core/service.py",
        "from backend.api.deps import verify_project_access\n",
    )

    assert checker.collect_violations() == []


def test_reports_stale_baseline_entries(monkeypatch, tmp_path):
    checker = _configure_checker(
        monkeypatch,
        tmp_path,
        baseline=[("new-non-api-imports-api", "backend/core/service.py", "backend.api.deps")],
    )
    _write(
        tmp_path / "backend/core/service.py",
        "from backend.models.projects.projects import Project\n",
    )

    violations = checker.collect_violations()

    assert len(violations) == 1
    assert violations[0].rule == "stale-baseline-entry:new-non-api-imports-api"
    assert violations[0].path == "backend/core/service.py"
    assert violations[0].module == "backend.api.deps"


def test_enterprise_baseline_is_stale_only_while_enterprise_exists(monkeypatch, tmp_path):
    checker = _configure_checker(
        monkeypatch,
        tmp_path,
        baseline=[("new-non-api-imports-api", "backend/enterprise/plan.py", "backend.api.auth")],
    )

    assert checker.collect_violations() == []

    _write(tmp_path / "backend/enterprise/plan.py", "VALUE = 1\n")

    assert [violation.rule for violation in checker.collect_violations()] == [
        "stale-baseline-entry:new-non-api-imports-api"
    ]


def test_allows_api_tests_and_main_composition_imports(monkeypatch, tmp_path):
    checker = _configure_checker(monkeypatch, tmp_path)
    _write(tmp_path / "backend/api/routes.py", "from backend.api.deps import get_session\n")
    _write(tmp_path / "backend/main.py", "from backend.api.projects import router\n")
    _write(
        tmp_path / "backend/tests/api/test_routes.py",
        "from backend.api.projects import router\n",
    )

    assert checker.collect_violations() == []


def test_models_never_import_api_even_with_baseline(monkeypatch, tmp_path):
    checker = _configure_checker(
        monkeypatch,
        tmp_path,
        baseline=[("new-non-api-imports-api", "backend/models/item.py", "backend.api.deps")],
    )
    _write(tmp_path / "backend/models/item.py", "from backend.api.deps import get_session\n")

    violations = checker.collect_violations()

    assert [(violation.module, violation.rule) for violation in violations] == [
        ("backend.api.deps", "models-must-not-import-api")
    ]


def test_models_cannot_add_new_application_service_imports(monkeypatch, tmp_path):
    checker = _configure_checker(monkeypatch, tmp_path)
    _write(tmp_path / "backend/models/item.py", "from backend.modules.assets import AssetKind\n")

    violations = checker.collect_violations()

    assert [(v.path, v.module, v.rule) for v in violations] == [
        (
            "backend/models/item.py",
            "backend.modules.assets",
            "models-must-not-import-application-services",
        )
    ]


def test_grandfathers_existing_model_application_service_imports(monkeypatch, tmp_path):
    checker = _configure_checker(
        monkeypatch,
        tmp_path,
        baseline=[
            (
                "models-must-not-import-application-services",
                "backend/models/item.py",
                "backend.modules.assets",
            )
        ],
    )
    _write(tmp_path / "backend/models/item.py", "from backend.modules.assets import AssetKind\n")

    assert checker.collect_violations() == []


def test_migrations_cannot_import_application_code(monkeypatch, tmp_path):
    checker = _configure_checker(monkeypatch, tmp_path)
    _write(
        tmp_path / "backend/migrations/versions/9999_bad.py",
        "from backend.models.projects.projects import Project\n",
    )

    violations = checker.collect_violations()

    assert [(v.path, v.module, v.rule) for v in violations] == [
        (
            "backend/migrations/versions/9999_bad.py",
            "backend.models.projects.projects",
            "migrations-must-not-import-application-code",
        )
    ]


def test_detects_from_backend_namespace_import_form(monkeypatch, tmp_path):
    checker = _configure_checker(monkeypatch, tmp_path)
    _write(tmp_path / "backend/modules/foo.py", "from backend import api\n")

    violations = checker.collect_violations()

    assert len(violations) == 1
    assert violations[0].path == "backend/modules/foo.py"
    assert violations[0].module == "backend.api"


def test_rejects_malformed_baseline_entry(tmp_path):
    checker = _load_checker()
    baseline_path = tmp_path / "architecture_import_baseline.txt"
    baseline_path.write_text("not-enough-columns\n", encoding="utf-8")

    with pytest.raises(ValueError, match="expected '<rule> <path> <module>'"):
        checker.load_baseline(baseline_path)
