"""Run the ontology scale harness inside a disposable Postgres database."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url

from backend.scripts.ontology.ontology_e2e_scale_harness import (
    _disk_preflight,
    _effective_min_free_disk_mib,
)
from backend.scripts.ontology.ontology_e2e_scale_harness import (
    _parse_args as _parse_harness_args,
)

_ROOT = Path(__file__).resolve().parents[3]
_DISPOSABLE_DB_PREFIX = "lodge_ontology_scale_"
_SAFE_DATABASE_NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")


@dataclass(frozen=True)
class DisposableScaleRunConfig:
    target_url: str
    admin_url: str
    database_name: str
    project_id: str | None
    harness_args: list[str]
    keep_database: bool
    keep_failed_database: bool
    skip_migrations: bool
    skip_seed: bool


def main(argv: Sequence[str] | None = None) -> int:
    config = _parse_config(sys.argv[1:] if argv is None else argv)
    disk_preflight = _disposable_disk_preflight(config)
    if disk_preflight["status"] == "fail":
        print(json.dumps({"gate_status": "fail", "gate_failures": [disk_preflight["message"]]}))
        return 2
    runtime_preflight = _disposable_runtime_preflight(config)
    if runtime_preflight["status"] == "fail":
        print(json.dumps({"gate_status": "fail", "gate_failures": runtime_preflight["failures"]}))
        return 2
    created_database = False
    run_failed = False
    try:
        _create_database(config)
        created_database = True
        _create_required_extensions(config.target_url)
        if not config.skip_migrations:
            _run_command(
                ["-m", "alembic", "-c", "backend/alembic.ini", "upgrade", "head"],
                config,
                stdout_to_stderr=True,
            )
        if not config.skip_seed:
            _run_command(
                ["-m", "backend.scripts.seeds.seed"],
                config,
                stdout_to_stderr=True,
            )
        exit_code = _run_command(
            [
                "-m",
                "backend.scripts.ontology.ontology_e2e_scale_harness",
                *_harness_project_args(config),
                *config.harness_args,
            ],
            config,
            check=False,
        )
        run_failed = exit_code != 0
        return exit_code
    except Exception as exc:
        run_failed = True
        print(f"disposable ontology scale run failed: {exc}", file=sys.stderr)
        return 2
    finally:
        if created_database and not config.keep_database:
            if not (run_failed and config.keep_failed_database):
                _drop_database(config)


def _parse_config(argv: Sequence[str]) -> DisposableScaleRunConfig:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-name", default=None)
    parser.add_argument("--database-url", default=os.environ.get("LODGE_DATABASE_URL"))
    parser.add_argument(
        "--admin-database-url",
        default=os.environ.get("LODGE_LOCAL_ADMIN_DATABASE_URL"),
    )
    parser.add_argument("--project-id", default=None)
    parser.add_argument("--keep-database", action="store_true")
    parser.add_argument("--keep-failed-database", action="store_true")
    parser.add_argument("--skip-migrations", action="store_true")
    parser.add_argument("--skip-seed", action="store_true")
    args, harness_args = parser.parse_known_args(list(argv))

    if not args.database_url:
        raise SystemExit(
            "LODGE_DATABASE_URL or --database-url is required so credentials/host can be reused"
        )
    base_url = make_url(args.database_url.replace("+asyncpg", ""))
    _validate_postgres_url(base_url)
    database_name = _safe_disposable_database_name(args.database_name)
    target_url = _database_url_for_name(base_url, database_name)
    admin_url = args.admin_database_url or _admin_url_for_target(base_url)
    _validate_postgres_url(make_url(admin_url.replace("+asyncpg", "")))
    return DisposableScaleRunConfig(
        target_url=target_url,
        admin_url=admin_url,
        database_name=database_name,
        project_id=args.project_id,
        harness_args=_normalize_harness_args(harness_args),
        keep_database=args.keep_database,
        keep_failed_database=args.keep_failed_database,
        skip_migrations=args.skip_migrations,
        skip_seed=args.skip_seed,
    )


def _validate_postgres_url(url: URL) -> None:
    if not url.drivername.startswith(("postgresql", "postgres")):
        raise SystemExit(f"expected a Postgres database URL, got {url.drivername!r}")


def _safe_disposable_database_name(value: str | None = None) -> str:
    if value is None:
        suffix = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
        value = f"{_DISPOSABLE_DB_PREFIX}{suffix}_{uuid.uuid4().hex[:8]}"
    if not value.startswith(_DISPOSABLE_DB_PREFIX):
        raise SystemExit(
            f"disposable database name must start with {_DISPOSABLE_DB_PREFIX!r}: {value!r}"
        )
    if not _SAFE_DATABASE_NAME.fullmatch(value):
        raise SystemExit(
            "disposable database name must contain only lowercase letters, numbers, "
            "and underscores, and must be at most 63 characters"
        )
    return value


def _database_url_for_name(base_url: URL, database_name: str) -> str:
    return base_url.set(database=database_name).render_as_string(hide_password=False)


def _admin_url_for_target(target_url: URL) -> str:
    return target_url.set(database="postgres").render_as_string(hide_password=False)


def _normalize_harness_args(values: list[str]) -> list[str]:
    if values and values[0] == "--":
        return values[1:]
    return values


def _harness_project_args(config: DisposableScaleRunConfig) -> list[str]:
    if config.project_id is not None:
        return ["--project-id", config.project_id]
    if config.skip_seed:
        return ["--create-project"]
    return ["--project-id", _discover_seeded_project_id(config.target_url)]


def _disposable_disk_preflight(config: DisposableScaleRunConfig) -> dict[str, object]:
    harness_args = _parse_harness_args(["--create-project", *config.harness_args])
    return _disk_preflight(_effective_min_free_disk_mib(harness_args))


def _disposable_runtime_preflight(config: DisposableScaleRunConfig) -> dict[str, object]:
    failures: list[str] = []
    if config.skip_migrations:
        failures.append(
            "Disposable ontology scale runs create a fresh database, so migrations "
            "cannot be skipped. Remove --skip-migrations so the schema is created "
            "before the harness runs."
        )
    return {
        "status": "fail" if failures else "pass",
        "failures": failures,
    }


def _create_database(config: DisposableScaleRunConfig) -> None:
    engine = create_engine(config.admin_url, isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    with engine.connect() as connection:
        exists = connection.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :name"),
            {"name": config.database_name},
        ).first()
        if exists is not None:
            raise RuntimeError(f"database already exists: {config.database_name}")
        connection.execute(text(f'CREATE DATABASE "{config.database_name}"'))
    engine.dispose()
    print(f"created disposable database {config.database_name}", file=sys.stderr)


def _create_required_extensions(target_url: str) -> None:
    engine = create_engine(target_url, isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    with engine.connect() as connection:
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
    engine.dispose()


def _run_command(
    python_args: list[str],
    config: DisposableScaleRunConfig,
    *,
    check: bool = True,
    stdout_to_stderr: bool = False,
) -> int:
    command = [sys.executable, *python_args]
    result = subprocess.run(
        command,
        cwd=_ROOT,
        env=_command_env(config),
        check=check,
        stdout=sys.stderr if stdout_to_stderr else None,
    )
    return result.returncode


def _command_env(config: DisposableScaleRunConfig) -> dict[str, str]:
    env = os.environ.copy()
    pythonpath = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(_ROOT) if not pythonpath else f"{_ROOT}{os.pathsep}{pythonpath}"
    env["LODGE_DATABASE_URL"] = config.target_url
    env["LODGE_PGVECTOR_CONNECTION_STRING"] = config.target_url
    return env


def _discover_seeded_project_id(target_url: str) -> str:
    engine = create_engine(target_url, pool_pre_ping=True)
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT id FROM projects ORDER BY created_at ASC, id ASC LIMIT 1")
        ).first()
    engine.dispose()
    if row is None:
        raise RuntimeError("no project found; pass --project-id or allow seed to run")
    return str(row[0])


def _drop_database(config: DisposableScaleRunConfig) -> None:
    engine = create_engine(config.admin_url, isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    with engine.connect() as connection:
        try:
            connection.execute(text(f'DROP DATABASE "{config.database_name}" WITH (FORCE)'))
        except Exception:
            connection.execute(
                text(
                    """
                    SELECT pg_terminate_backend(pid)
                    FROM pg_stat_activity
                    WHERE datname = :name AND pid <> pg_backend_pid()
                    """
                ),
                {"name": config.database_name},
            )
            connection.execute(text(f'DROP DATABASE "{config.database_name}"'))
    engine.dispose()
    print(f"dropped disposable database {config.database_name}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
