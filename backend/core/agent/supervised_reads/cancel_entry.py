"""Terminate database sessions belonging to one isolated reader."""

from __future__ import annotations

import json
import sys

import psycopg2
from sqlalchemy.engine import make_url


def main() -> None:
    request = json.load(sys.stdin)
    name = request["application_name"]
    prefixes = ("lodge-sheet-", "lodge-sql-")
    prefix = next((value for value in prefixes if name.startswith(value)), None)
    token = name[len(prefix) :] if prefix is not None else ""
    if len(token) != 32 or any(character not in "0123456789abcdef" for character in token):
        raise ValueError("Invalid reader identity")
    # The reader's URL is SQLAlchemy's: libpq rejects its "+driver" suffix and escapes.
    url = make_url(request["database_url"])
    connection = psycopg2.connect(
        **url.translate_connect_args(username="user", database="dbname"),
        **{
            **url.query,
            "connect_timeout": 3,
            "application_name": "lodge-sheet-cancel",
        },
    )
    try:
        connection.autocommit = True
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pid FROM pg_stat_activity WHERE application_name = %s "
                "AND datname = current_database() AND usename = session_user "
                "AND pid <> pg_backend_pid()",
                (name,),
            )
            pids = [row[0] for row in cursor.fetchall()]
            for pid in pids:
                cursor.execute("SELECT pg_terminate_backend(%s, 3000)", (pid,))
                if not cursor.fetchone()[0]:
                    raise RuntimeError("Reader database session did not terminate")
    finally:
        connection.close()
    sys.stdout.write("terminated")


if __name__ == "__main__":
    main()
