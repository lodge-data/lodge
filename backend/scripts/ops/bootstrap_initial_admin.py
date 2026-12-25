"""Headless initial-admin bootstrap driven by environment variables.

Usage:
    python -m backend.scripts.ops.bootstrap_initial_admin

Environment variables:
    LODGE_INITIAL_ADMIN_EMAIL      Initial admin email (optional; pairs with password)
    LODGE_INITIAL_ADMIN_PASSWORD   Initial admin password (min 8 chars; pairs with email)
    LODGE_INITIAL_ADMIN_NAME       Display name (default: "Admin")
    LODGE_INITIAL_ORG_NAME         Organization name (default: "My Organization")
    LODGE_INITIAL_PROJECT_NAME     Starter project name (default: "Default Project")

If neither email nor password is set, exits 0 without creating any user so the
web UI presents the first-run ``/setup`` screen. Idempotent once any user exists.
"""

from __future__ import annotations

import os
import sys

from sqlmodel import Session, create_engine

from backend.config import settings
from backend.core.auth.initial_setup import (
    DEFAULT_ORGANIZATION_NAME,
    DEFAULT_PROJECT_NAME,
    SetupAlreadyCompletedError,
    SetupValidationError,
    bootstrap_initial_admin,
)
from backend.core.auth.password_setup import PasswordPolicyError


def bootstrap_from_env(session: Session) -> bool:
    """Create the initial admin when env vars are provided.

    Returns True if a new admin was created, False when skipped cleanly.
    Raises ValueError on partial or invalid configuration.
    """
    email = os.environ.get("LODGE_INITIAL_ADMIN_EMAIL", "").strip()
    password = os.environ.get("LODGE_INITIAL_ADMIN_PASSWORD", "")
    if not email and not password:
        print(
            "No initial admin env vars set. If this install has no account yet, "
            "open the setup link in the api log."
        )
        return False
    if not email or not password:
        raise SetupValidationError(
            "Both LODGE_INITIAL_ADMIN_EMAIL and LODGE_INITIAL_ADMIN_PASSWORD must be set together."
        )

    display_name = os.environ.get("LODGE_INITIAL_ADMIN_NAME", "").strip() or "Admin"
    org_name = os.environ.get("LODGE_INITIAL_ORG_NAME", "").strip() or DEFAULT_ORGANIZATION_NAME
    project_name = os.environ.get("LODGE_INITIAL_PROJECT_NAME", "").strip() or DEFAULT_PROJECT_NAME

    try:
        admin, tenant, project = bootstrap_initial_admin(
            session,
            email=email,
            password=password,
            display_name=display_name,
            organization_name=org_name,
            project_name=project_name,
        )
    except SetupAlreadyCompletedError:
        print("Users already exist; skipping initial admin bootstrap.")
        return False

    session.commit()
    print(
        f"Initial admin created for {admin.email} "
        f"(organization={tenant.name}, project={project.name})."
    )
    return True


def main() -> int:
    sync_url = settings.database_url.replace("+asyncpg", "")
    engine = create_engine(sync_url, echo=settings.database_echo)
    try:
        with Session(engine) as session:
            bootstrap_from_env(session)
    except (PasswordPolicyError, SetupValidationError) as exc:
        print(f"Initial admin bootstrap failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
