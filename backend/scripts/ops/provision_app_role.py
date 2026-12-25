"""Create or update the non-owner runtime database role.

Run as the schema owner (the role migrations use), after migrations:

    LODGE_APP_DB_PASSWORD=... python -m backend.scripts.ops.provision_app_role

It connects with ``LODGE_DATABASE_MIGRATION_URL`` (falling back to
``LODGE_DATABASE_URL``), creates or updates the login role, and grants it row
privileges on every schema the owner owns plus default privileges for objects
later migrations create. Re-running it is safe and rotates the password.

When the owner lacks ``CREATEROLE`` (managed Postgres, where the server admin
holds it), pass ``--role-admin-url-env`` naming a variable that holds the
admin's URL; the admin then creates the role and the owner still grants:

    LODGE_DATABASE_ROLE_ADMIN_URL=postgresql://<admin>@host/db \
    LODGE_APP_DB_PASSWORD=... python -m backend.scripts.ops.provision_app_role \
        --role-admin-url-env LODGE_DATABASE_ROLE_ADMIN_URL

Then point the runtime at the new role and keep migrations on the owner:

    LODGE_DATABASE_MIGRATION_URL=postgresql://<owner>@host/db
    LODGE_DATABASE_URL=postgresql://lodge_app:<password>@host/db
"""

from __future__ import annotations

import argparse
import os
import sys

from sqlalchemy.pool import NullPool
from sqlmodel import create_engine

from backend.core.db.app_role import DEFAULT_APP_ROLE, provision_app_role
from backend.core.db.urls import owner_database_url


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--role", default=DEFAULT_APP_ROLE)
    parser.add_argument(
        "--password-env",
        default="LODGE_APP_DB_PASSWORD",
        help="environment variable holding the role's login password",
    )
    parser.add_argument(
        "--role-admin-url-env",
        default=None,
        help="environment variable holding the URL of a CREATEROLE role, if the owner lacks it",
    )
    args = parser.parse_args(argv)

    password = os.environ.get(args.password_env)
    if not password:
        print(f"{args.password_env} is empty; refusing to create a role without a password")
        return 2

    role_admin_engine = None
    if args.role_admin_url_env:
        admin_url = os.environ.get(args.role_admin_url_env)
        if not admin_url:
            print(f"{args.role_admin_url_env} is empty; refusing to guess the role admin")
            return 2
        role_admin_engine = create_engine(admin_url.replace("+asyncpg", ""), poolclass=NullPool)
    engine = create_engine(owner_database_url(), poolclass=NullPool)
    try:
        schemas = provision_app_role(
            engine, args.role, password, role_admin_engine=role_admin_engine
        )
    finally:
        engine.dispose()
        if role_admin_engine is not None:
            role_admin_engine.dispose()
    print(f"provisioned role {args.role}; granted schemas: {', '.join(schemas)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
