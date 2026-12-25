from __future__ import annotations

import os

import pytest
from sqlalchemy.engine import make_url

from backend.scripts.ontology.ontology_e2e_scale_disposable_db import (
    _DISPOSABLE_DB_PREFIX,
    _ROOT,
    DisposableScaleRunConfig,
    _admin_url_for_target,
    _command_env,
    _database_url_for_name,
    _disposable_disk_preflight,
    _disposable_runtime_preflight,
    _harness_project_args,
    _normalize_harness_args,
    _parse_config,
    _safe_disposable_database_name,
    main,
)


def test_disposable_scale_runner_generates_safe_database_name() -> None:
    database_name = _safe_disposable_database_name()

    assert database_name.startswith(_DISPOSABLE_DB_PREFIX)
    assert len(database_name) <= 63
    assert database_name.lower() == database_name


def test_disposable_scale_runner_rejects_non_disposable_database_name() -> None:
    with pytest.raises(SystemExit):
        _safe_disposable_database_name("lodge_lodge_oss")


def test_disposable_scale_runner_rejects_unsafe_database_name() -> None:
    with pytest.raises(SystemExit):
        _safe_disposable_database_name(f"{_DISPOSABLE_DB_PREFIX}bad-name")


def test_disposable_scale_runner_derives_target_and_admin_urls() -> None:
    base_url = make_url("postgresql://user:pass@127.0.0.1:5432/lodge_lodge_oss")

    target_url = _database_url_for_name(base_url, f"{_DISPOSABLE_DB_PREFIX}abc")
    admin_url = _admin_url_for_target(base_url)

    assert target_url == "postgresql://user:pass@127.0.0.1:5432/lodge_ontology_scale_abc"
    assert admin_url == "postgresql://user:pass@127.0.0.1:5432/postgres"


def test_disposable_scale_runner_normalizes_harness_separator() -> None:
    assert _normalize_harness_args(["--", "--json", "--rollback"]) == ["--json", "--rollback"]
    assert _normalize_harness_args(["--json"]) == ["--json"]


def test_disposable_scale_runner_parses_known_options_and_forwards_harness_args(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "LODGE_DATABASE_URL",
        "postgresql://user:pass@127.0.0.1:5432/lodge_lodge_oss",
    )

    config = _parse_config(
        [
            "--database-name",
            "lodge_ontology_scale_contract_run",
            "--project-id",
            "11111111-1111-1111-1111-111111111111",
            "--",
            "--json",
            "--author-groups",
            "10",
        ]
    )

    assert config.database_name == "lodge_ontology_scale_contract_run"
    assert config.project_id == "11111111-1111-1111-1111-111111111111"
    assert config.harness_args == ["--json", "--author-groups", "10"]
    assert config.target_url.endswith("/lodge_ontology_scale_contract_run")
    assert config.admin_url.endswith("/postgres")


def test_disposable_scale_runner_rejects_non_postgres_url() -> None:
    with pytest.raises(SystemExit):
        _parse_config(["--database-url", "sqlite:///tmp/lodge.db"])


def test_disposable_scale_runner_rejects_non_postgres_admin_url() -> None:
    with pytest.raises(SystemExit):
        _parse_config(
            [
                "--database-url",
                "postgresql://127.0.0.1:5432/lodge_lodge_oss",
                "--admin-database-url",
                "sqlite:///tmp/lodge.db",
            ]
        )


def test_disposable_scale_runner_command_env_targets_disposable_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PYTHONPATH", "/existing/path")
    config = DisposableScaleRunConfig(
        target_url="postgresql://127.0.0.1:5432/lodge_ontology_scale_env",
        admin_url="postgresql://127.0.0.1:5432/postgres",
        database_name="lodge_ontology_scale_env",
        project_id=None,
        harness_args=[],
        keep_database=False,
        keep_failed_database=False,
        skip_migrations=False,
        skip_seed=False,
    )

    env = _command_env(config)

    assert env["LODGE_DATABASE_URL"] == config.target_url
    assert env["LODGE_PGVECTOR_CONNECTION_STRING"] == config.target_url
    assert env["PYTHONPATH"].split(os.pathsep)[0] == str(_ROOT)


def test_disposable_scale_runner_uses_create_project_when_seed_is_skipped() -> None:
    config = DisposableScaleRunConfig(
        target_url="postgresql://127.0.0.1:5432/lodge_ontology_scale_env",
        admin_url="postgresql://127.0.0.1:5432/postgres",
        database_name="lodge_ontology_scale_env",
        project_id=None,
        harness_args=[],
        keep_database=False,
        keep_failed_database=False,
        skip_migrations=False,
        skip_seed=True,
    )

    assert _harness_project_args(config) == ["--create-project"]


def test_disposable_scale_runner_prefers_explicit_project_id() -> None:
    config = DisposableScaleRunConfig(
        target_url="postgresql://127.0.0.1:5432/lodge_ontology_scale_env",
        admin_url="postgresql://127.0.0.1:5432/postgres",
        database_name="lodge_ontology_scale_env",
        project_id="11111111-1111-1111-1111-111111111111",
        harness_args=[],
        keep_database=False,
        keep_failed_database=False,
        skip_migrations=False,
        skip_seed=True,
    )

    assert _harness_project_args(config) == [
        "--project-id",
        "11111111-1111-1111-1111-111111111111",
    ]


def test_disposable_scale_runner_preflights_forwarded_harness_disk_policy() -> None:
    config = DisposableScaleRunConfig(
        target_url="postgresql://127.0.0.1:5432/lodge_ontology_scale_preflight",
        admin_url="postgresql://127.0.0.1:5432/postgres",
        database_name="lodge_ontology_scale_preflight",
        project_id=None,
        harness_args=["--min-free-disk-mib", "999999999", "--json"],
        keep_database=False,
        keep_failed_database=False,
        skip_migrations=False,
        skip_seed=True,
    )

    preflight = _disposable_disk_preflight(config)

    assert preflight["status"] == "fail"
    assert preflight["min_free_mib"] == 999999999.0
    assert "free disk" in str(preflight["message"])


def test_disposable_scale_runner_fails_disk_preflight_before_database_creation(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv(
        "LODGE_DATABASE_URL",
        "postgresql://127.0.0.1:5432/lodge_lodge_oss",
    )
    created: list[str] = []
    dropped: list[str] = []

    monkeypatch.setattr(
        "backend.scripts.ontology.ontology_e2e_scale_disposable_db._create_database",
        lambda cfg: created.append(cfg.database_name),
    )
    monkeypatch.setattr(
        "backend.scripts.ontology.ontology_e2e_scale_disposable_db._drop_database",
        lambda cfg: dropped.append(cfg.database_name),
    )

    exit_code = main(
        [
            "--database-name",
            "lodge_ontology_scale_disk_gate",
            "--skip-seed",
            "--",
            "--min-free-disk-mib",
            "999999999",
            "--json",
        ]
    )

    output = capsys.readouterr().out
    assert exit_code == 2
    assert '"gate_status": "fail"' in output
    assert "free disk" in output
    assert created == []
    assert dropped == []


def test_disposable_scale_runner_preflights_skip_migrations() -> None:
    config = DisposableScaleRunConfig(
        target_url="postgresql://127.0.0.1:5432/lodge_ontology_scale_preflight",
        admin_url="postgresql://127.0.0.1:5432/postgres",
        database_name="lodge_ontology_scale_preflight",
        project_id=None,
        harness_args=["--json"],
        keep_database=False,
        keep_failed_database=False,
        skip_migrations=True,
        skip_seed=True,
    )

    preflight = _disposable_runtime_preflight(config)

    assert preflight["status"] == "fail"
    assert "migrations cannot be skipped" in str(preflight["failures"][0])


def test_disposable_scale_runner_fails_skip_migrations_before_database_creation(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv(
        "LODGE_DATABASE_URL",
        "postgresql://127.0.0.1:5432/lodge_lodge_oss",
    )
    created: list[str] = []
    dropped: list[str] = []

    monkeypatch.setattr(
        "backend.scripts.ontology.ontology_e2e_scale_disposable_db._create_database",
        lambda cfg: created.append(cfg.database_name),
    )
    monkeypatch.setattr(
        "backend.scripts.ontology.ontology_e2e_scale_disposable_db._drop_database",
        lambda cfg: dropped.append(cfg.database_name),
    )
    monkeypatch.setattr(
        "backend.scripts.ontology.ontology_e2e_scale_disposable_db._disposable_disk_preflight",
        lambda cfg: {"status": "pass"},
    )

    exit_code = main(
        [
            "--database-name",
            "lodge_ontology_scale_skip_migrations_gate",
            "--skip-migrations",
            "--skip-seed",
            "--",
            "--json",
        ]
    )

    output = capsys.readouterr().out
    assert exit_code == 2
    assert '"gate_status": "fail"' in output
    assert "migrations cannot be skipped" in output
    assert created == []
    assert dropped == []


def test_disposable_scale_runner_keeps_failed_harness_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = DisposableScaleRunConfig(
        target_url="postgresql://127.0.0.1:5432/lodge_ontology_scale_failed",
        admin_url="postgresql://127.0.0.1:5432/postgres",
        database_name="lodge_ontology_scale_failed",
        project_id="11111111-1111-1111-1111-111111111111",
        harness_args=[],
        keep_database=False,
        keep_failed_database=True,
        skip_migrations=False,
        skip_seed=True,
    )
    dropped: list[str] = []

    monkeypatch.setattr(
        "backend.scripts.ontology.ontology_e2e_scale_disposable_db._parse_config",
        lambda _: config,
    )
    monkeypatch.setattr(
        "backend.scripts.ontology.ontology_e2e_scale_disposable_db._disposable_disk_preflight",
        lambda cfg: {"status": "pass"},
    )
    monkeypatch.setattr(
        "backend.scripts.ontology.ontology_e2e_scale_disposable_db._create_database",
        lambda _: None,
    )
    monkeypatch.setattr(
        "backend.scripts.ontology.ontology_e2e_scale_disposable_db._create_required_extensions",
        lambda _: None,
    )
    monkeypatch.setattr(
        "backend.scripts.ontology.ontology_e2e_scale_disposable_db._run_command",
        lambda *_, **__: 7,
    )
    monkeypatch.setattr(
        "backend.scripts.ontology.ontology_e2e_scale_disposable_db._drop_database",
        lambda cfg: dropped.append(cfg.database_name),
    )

    assert main([]) == 7
    assert dropped == []
