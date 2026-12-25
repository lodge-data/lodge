"""Prepare schema before rollout; activate enforcement after runtime convergence."""

import argparse
from pathlib import Path

from alembic import command
from alembic.config import Config

from backend.core.db.urls import owner_database_url
from backend.migrations.release import preparation_target


def migration_config() -> Config:
    directory = Path(__file__).resolve().parents[2]
    config = Config(str(directory / "alembic.ini"))
    config.set_main_option("script_location", str(directory / "migrations"))
    config.set_main_option("sqlalchemy.url", owner_database_url().replace("%", "%%"))
    return config


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "activate", "pending"))
    args = parser.parse_args()
    config = migration_config()
    target = preparation_target(config)
    if args.phase == "pending":
        print("pending" if target != "head" else "ready")
        return 0
    command.upgrade(config, target if args.phase == "prepare" else "head")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
