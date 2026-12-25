"""Seed the database with default local users and a project.

Usage:
    python -m backend.scripts.seeds.seed

Idempotent -- safe to run repeatedly in local/dev databases.

New accounts get the passwords in ``LODGE_SEED_ADMIN_PASSWORD`` (the admin) and
``LODGE_SEED_USER_PASSWORD`` (everyone else). Each one left unset is generated
and printed, so no stack has a published password by accident. An account that
already exists keeps its password.
"""

import os
import secrets
import sys
from typing import Optional, TypedDict

from sqlmodel import Session, create_engine, select

from backend.config import settings
from backend.core.auth.local import hash_password
from backend.models.access.groups import Group
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.permissions.groups import add_group_member, create_group, grant_group_role
from backend.modules.permissions.members import MemberRoleMismatchError, add_member

ADMIN_EMAIL = "admin@lodge.local"
ADMIN_DISPLAY_NAME = "Admin"
DEFAULT_TENANT_NAME = "Default Tenant"
DEFAULT_TENANT_SLUG = "default"
DEFAULT_PROJECT_NAME = "Default Project"


class DevUserSpec(TypedDict):
    email: str
    display_name: str
    is_admin: bool
    is_active: bool
    force_password_change: bool


DEV_USERS: tuple[DevUserSpec, ...] = (
    {
        "email": "analyst@lodge.local",
        "display_name": "Alex Analyst",
        "is_admin": False,
        "is_active": True,
        "force_password_change": False,
    },
    {
        "email": "steward@lodge.local",
        "display_name": "Sam Steward",
        "is_admin": False,
        "is_active": True,
        "force_password_change": True,
    },
    {
        "email": "auditor@lodge.local",
        "display_name": "Avery Auditor",
        "is_admin": False,
        "is_active": True,
        "force_password_change": False,
    },
    {
        "email": "inactive@lodge.local",
        "display_name": "Inactive User",
        "is_admin": False,
        "is_active": False,
        "force_password_change": False,
    },
)


def _get_or_create_user(
    session: Session,
    *,
    email: str,
    display_name: str,
    is_admin: bool,
    is_active: bool = True,
    force_password_change: bool = False,
    password: str,
    tenant_id=None,
) -> User:
    existing = session.exec(select(User).where(User.email == email)).first()
    if existing is not None:
        changed = False
        for field, value in {
            "display_name": display_name,
            "is_admin": is_admin,
            "is_active": is_active,
            "auth_provider": "local",
            "force_password_change": force_password_change,
            "tenant_id": tenant_id,
        }.items():
            if getattr(existing, field) != value:
                setattr(existing, field, value)
                changed = True
        if existing.hashed_password is None:
            existing.hashed_password = hash_password(password)
            changed = True
        if changed:
            session.add(existing)
            session.flush()
        return existing

    user = User(
        email=email,
        display_name=display_name,
        hashed_password=hash_password(password),
        auth_provider="local",
        is_active=is_active,
        is_admin=is_admin,
        force_password_change=force_password_change,
        tenant_id=tenant_id,
    )
    session.add(user)
    session.flush()
    return user


def _get_or_create_project(
    session: Session,
    *,
    name: str,
    owner: User,
    tenant_id,
) -> Project:
    existing = session.exec(select(Project).where(Project.name == name)).first()
    if existing is not None:
        if existing.tenant_id != tenant_id:
            existing.tenant_id = tenant_id
            session.add(existing)
            session.flush()
        return existing
    project = Project(
        name=name,
        description="Default project created by seed script.",
        owner_id=owner.id,
        tenant_id=tenant_id,
    )
    session.add(project)
    session.flush()
    return project


def _get_or_create_group(
    session: Session,
    *,
    name: str,
    description: Optional[str],
    created_by,
    tenant_id,
) -> Group:
    existing = session.exec(
        select(Group).where(Group.name == name, Group.tenant_id == tenant_id)
    ).first()
    if existing is not None:
        return existing
    return create_group(
        session,
        name=name,
        description=description,
        created_by=created_by,
        tenant_id=tenant_id,
    )


def _get_or_create_tenant(session: Session) -> Tenant:
    existing = session.exec(select(Tenant).where(Tenant.slug == DEFAULT_TENANT_SLUG)).first()
    if existing is not None:
        return existing
    tenant = Tenant(
        name=DEFAULT_TENANT_NAME,
        slug=DEFAULT_TENANT_SLUG,
        display_name=DEFAULT_TENANT_NAME,
        status="active",
        settings_json={"description": "Default tenant for local development."},
    )
    session.add(tenant)
    session.flush()
    return tenant


def _add_project_member_if_possible(
    session: Session,
    *,
    project: Project,
    user: User,
    role: str,
    added_by,
) -> None:
    try:
        add_member(
            session,
            project_id=project.id,
            user_id=user.id,
            role=role,
            added_by=added_by,
            tenant_id=project.tenant_id,
        )
    except MemberRoleMismatchError:
        return


def seed() -> None:
    sync_url = settings.database_url.replace("+asyncpg", "")
    engine = create_engine(sync_url, echo=settings.database_echo)

    admin_password = os.environ.get("LODGE_SEED_ADMIN_PASSWORD") or secrets.token_urlsafe(18)
    user_password = os.environ.get("LODGE_SEED_USER_PASSWORD") or secrets.token_urlsafe(18)

    with Session(engine) as session:
        seeded_before = (
            session.exec(select(User.id).where(User.email == ADMIN_EMAIL)).first() is not None
        )
        tenant = _get_or_create_tenant(session)
        admin = _get_or_create_user(
            session,
            email=ADMIN_EMAIL,
            display_name=ADMIN_DISPLAY_NAME,
            is_admin=True,
            password=admin_password,
            tenant_id=None,
        )

        project = _get_or_create_project(
            session,
            name=DEFAULT_PROJECT_NAME,
            owner=admin,
            tenant_id=tenant.id,
        )

        users: dict[str, User] = {}
        for spec in DEV_USERS:
            users[spec["email"]] = _get_or_create_user(
                session, **spec, password=user_password, tenant_id=tenant.id
            )

        stewards = _get_or_create_group(
            session,
            name="Data Stewards",
            description="Can curate shared project data through group access.",
            created_by=admin.id,
            tenant_id=tenant.id,
        )
        auditors = _get_or_create_group(
            session,
            name="Compliance Reviewers",
            description="Can review controlled or sensitive project work.",
            created_by=admin.id,
            tenant_id=tenant.id,
        )

        add_group_member(
            session,
            group_id=stewards.id,
            user_id=users["analyst@lodge.local"].id,
            added_by=admin.id,
            tenant_id=tenant.id,
        )
        add_group_member(
            session,
            group_id=stewards.id,
            user_id=users["steward@lodge.local"].id,
            added_by=admin.id,
            tenant_id=tenant.id,
        )
        add_group_member(
            session,
            group_id=auditors.id,
            user_id=users["auditor@lodge.local"].id,
            added_by=admin.id,
            tenant_id=tenant.id,
        )

        grant_group_role(
            session,
            project_id=project.id,
            group_id=stewards.id,
            role="editor",
            added_by=admin.id,
            tenant_id=tenant.id,
        )
        _add_project_member_if_possible(
            session,
            project=project,
            user=users["auditor@lodge.local"],
            role="viewer",
            added_by=admin.id,
        )
        session.commit()

        print("Seed complete.")
        print(f"  Admin email:    {ADMIN_EMAIL}")
        if seeded_before:
            print("  Passwords:      unchanged (the accounts already existed)")
        else:
            print(f"  Admin password: {admin_password}")
            print(f"  Dev password:   {user_password}")
        print(f"  Project:        {DEFAULT_PROJECT_NAME} (id={project.id})")
        print(f"  Tenant:         {DEFAULT_TENANT_NAME} (id={tenant.id})")
        print("  Dev users:      analyst@lodge.local, steward@lodge.local, auditor@lodge.local")
        print("  Dev groups:     Data Stewards, Compliance Reviewers")


if __name__ == "__main__":
    seed()
    sys.exit(0)
