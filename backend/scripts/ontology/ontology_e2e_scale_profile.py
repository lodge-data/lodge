"""Run named ontology E2E scale profiles through the disposable DB harness."""

from __future__ import annotations

import argparse
import shlex
import subprocess
import sys
from collections.abc import Sequence

from backend.scripts.ontology.ontology_e2e_scale_profiles import (
    PROFILES as _PROFILES,
)
from backend.scripts.ontology.ontology_e2e_scale_profiles import (  # noqa: F401
    OntologyScaleProfile,
)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    if args.list_profiles:
        for profile in _PROFILES.values():
            print(f"{profile.name}\t{profile.description}")
        return 0
    profile = _PROFILES[args.profile]
    command = _profile_command(
        profile,
        database_name=args.database_name,
        database_url=args.database_url,
        admin_database_url=args.admin_database_url,
        keep_database=args.keep_database,
        keep_failed_database=args.keep_failed_database,
        skip_migrations=args.skip_migrations,
        extra_harness_args=args.extra_harness_args,
    )
    if args.dry_run:
        print(shlex.join(command))
        return 0
    return subprocess.run(command, check=False).returncode


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "profile",
        nargs="?",
        choices=sorted(_PROFILES),
        default="semantic-smoke",
    )
    parser.add_argument("--list-profiles", action="store_true")
    parser.add_argument("--database-name", default=None)
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--admin-database-url", default=None)
    parser.add_argument("--keep-database", action="store_true")
    parser.add_argument("--keep-failed-database", action="store_true")
    parser.add_argument("--skip-migrations", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args, extra_harness_args = parser.parse_known_args(list(argv))
    args.extra_harness_args = _normalize_extra_args(extra_harness_args)
    return args


def _profile_command(
    profile: OntologyScaleProfile,
    *,
    database_name: str | None,
    database_url: str | None,
    admin_database_url: str | None,
    keep_database: bool,
    keep_failed_database: bool,
    skip_migrations: bool,
    extra_harness_args: list[str],
) -> list[str]:
    command = [
        sys.executable,
        "-m",
        "backend.scripts.ontology.ontology_e2e_scale_disposable_db",
        "--skip-seed",
    ]
    if database_name:
        command.extend(["--database-name", database_name])
    if database_url:
        command.extend(["--database-url", database_url])
    if admin_database_url:
        command.extend(["--admin-database-url", admin_database_url])
    if keep_database:
        command.append("--keep-database")
    if keep_failed_database:
        command.append("--keep-failed-database")
    if skip_migrations:
        command.append("--skip-migrations")
    command.append("--")
    command.extend(profile.harness_args)
    command.extend(extra_harness_args)
    return command


def _normalize_extra_args(values: list[str]) -> list[str]:
    if values and values[0] == "--":
        return values[1:]
    return values


__all__ = [
    "OntologyScaleProfile",
    "_PROFILES",
    "_normalize_extra_args",
    "_parse_args",
    "_profile_command",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
