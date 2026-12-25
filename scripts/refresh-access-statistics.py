#!/usr/bin/env python3
"""Review or apply the same focused statistics refresh used by migration 0690a."""

import argparse
from collections import deque
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from backend.config import settings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply", action="store_true", help="Run as the configured migration owner"
    )
    args = parser.parse_args()
    source = Path(__file__).resolve().parents[1] / "backend/migrations/sql"
    statement = (source / "0690a_refresh_access_statistics.sql").read_text()
    if not args.apply:
        print(statement)
        return
    engine = create_engine(
        settings.database_migration_url or settings.database_url, poolclass=NullPool
    )
    try:
        with engine.begin() as connection:
            raw = connection.connection.dbapi_connection
            if raw is None:
                raise RuntimeError("statistics refresh lost its database connection")
            notices: deque[str] = deque()
            # psycopg's default notice list keeps only the last 50 messages.
            previous_notices = raw.notices
            raw.notices = notices
            try:
                cursor = raw.cursor()
                try:
                    cursor.execute(statement)
                finally:
                    cursor.close()
            finally:
                raw.notices = previous_notices
            for notice in notices:
                print(notice.rstrip())
        print("Access-column statistics refreshed.")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
