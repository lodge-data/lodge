"""Seed Lodge with a representative enterprise dataset.

Usage:
    python -m backend.scripts.seeds.seed_enterprise

Idempotent — every step skips if the row already exists. Safe to
re-run after schema changes.

What this script seeds:

  * **Multi-tenant** — adds a "Demo Enterprise" tenant alongside the
    instance-default tenant from ``seed.py``.
  * **Multi-user** — admin + member user in each tenant so role-aware
    flows have something to render.
  * **Projects** — one active and one archived-document project per
    tenant so include_archived UI flows have data.
  * **Documents** — three documents in the active project, one of
    which is archived. Exercises the document-list filters and the
    archive-restore admin flows.
  * **Compliance** — records audit events for tenant create / user
    invite / project create through ``record_event`` so the audit
    chain has demo-ready entries.

What this script does NOT seed (deferred to follow-up scripts):

  * **Connectors** with credentials. Seeding encrypted credentials
    requires the runtime ``Fernet`` key, which isn't available at
    seed time without loading the full settings stack. Use the
    admin "Add connector" UI after seeding.
  * **Transforms** with realistic source code. The transform model
    requires versioning + lock metadata that's awkward to fabricate
    by hand; use the transform editor.
  * **Publications** with snapshot bytes. Publish from a workspace
    seeded here.
  * **Realtime collaboration state**. Yjs documents are created
    lazily on first edit; the seeded documents above will get
    fresh Yjs state when an admin opens them in the workspace.
"""

from __future__ import annotations

import sys
import uuid
from datetime import datetime, timezone

from sqlmodel import Session, create_engine, select

from backend.config import settings
from backend.core.auth.local import hash_password
from backend.core.ops.audit_log import record_event
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.scripts.seeds.seed import seed as seed_admin

DEMO_TENANT_SLUG = "demo-enterprise"
DEMO_TENANT_NAME = "Demo Enterprise"
DEMO_TENANT_DISPLAY = "Demo Enterprise (seeded)"

DEMO_ADMIN_EMAIL = "demo-admin@lodge.local"
DEMO_MEMBER_EMAIL = "demo-member@lodge.local"
DEMO_PASSWORD = "demo"  # local-only seed; never used outside dev

ACTIVE_PROJECT_NAME = "Active research project"
ARCHIVED_PROJECT_NAME = "Wrapped pilot study"

ACTIVE_DOCUMENT_TITLES = [
    "Field interview — site A",
    "Field interview — site B",
]
ARCHIVED_DOCUMENT_TITLE = "Pilot interview (archived)"


def _ensure_tenant(session: Session) -> Tenant:
    statement = select(Tenant).where(Tenant.slug == DEMO_TENANT_SLUG)
    existing = session.exec(statement).first()
    if existing is not None:
        print(f"  tenant {DEMO_TENANT_SLUG!r} already exists")
        return existing
    tenant = Tenant(
        name=DEMO_TENANT_NAME,
        slug=DEMO_TENANT_SLUG,
        display_name=DEMO_TENANT_DISPLAY,
        status="active",
        settings_json={},
    )
    session.add(tenant)
    session.flush()
    print(f"  + tenant {tenant.slug!r}")
    return tenant


def _ensure_user(
    session: Session,
    *,
    email: str,
    display_name: str,
    is_admin: bool,
    tenant_id: uuid.UUID,
) -> User:
    statement = select(User).where(User.email == email)
    existing = session.exec(statement).first()
    if existing is not None:
        print(f"  user {email!r} already exists")
        return existing
    user = User(
        email=email,
        display_name=display_name,
        hashed_password=hash_password(DEMO_PASSWORD),
        auth_provider="local",
        is_active=True,
        is_admin=is_admin,
        tenant_id=tenant_id,
    )
    session.add(user)
    session.flush()
    print(f"  + user {user.email!r} (admin={is_admin})")
    return user


def _ensure_project(
    session: Session,
    *,
    name: str,
    owner_id: uuid.UUID,
    tenant_id: uuid.UUID,
) -> Project:
    statement = select(Project).where(Project.name == name, Project.tenant_id == tenant_id)
    existing = session.exec(statement).first()
    if existing is not None:
        print(f"  project {name!r} already exists")
        return existing
    project = Project(
        name=name,
        description=f"Seeded by seed_enterprise.py for {DEMO_TENANT_NAME}.",
        owner_id=owner_id,
        tenant_id=tenant_id,
    )
    session.add(project)
    session.flush()
    print(f"  + project {project.name!r}")
    return project


def _ensure_document(
    session: Session,
    *,
    title: str,
    project: Project,
    archived: bool,
) -> Document:
    statement = select(Document).where(
        Document.title == title,
        Document.project_id == project.id,
    )
    existing = session.exec(statement).first()
    if existing is not None:
        print(f"  document {title!r} already exists")
        return existing
    document = Document(
        title=title,
        source_path=f"seed://{project.id}/{title}",
        mime_type="text/plain",
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    if archived:
        document.archived_at = datetime.now(timezone.utc)
    session.add(document)
    session.flush()
    print(f"  + document {document.title!r} (archived={archived})")
    return document


def _record_seed_audit(
    session: Session,
    *,
    actor_email: str,
    event_type: str,
    target_type: str,
    target_id: str,
) -> None:
    record_event(
        session=session,
        event_type=event_type,
        actor_email=actor_email,
        target_type=target_type,
        target_id=target_id,
        details={"source": "seed_enterprise"},
    )
    print(f"  + audit {event_type} -> {target_type}:{target_id}")


def seed_enterprise() -> None:
    seed_admin()

    sync_url = settings.database_url.replace("+asyncpg", "")
    engine = create_engine(sync_url, echo=settings.debug)

    with Session(engine) as session:
        print("[1/4] tenant + users")
        tenant = _ensure_tenant(session)
        admin = _ensure_user(
            session,
            email=DEMO_ADMIN_EMAIL,
            display_name="Demo Admin",
            is_admin=True,
            tenant_id=tenant.id,
        )
        _ensure_user(
            session,
            email=DEMO_MEMBER_EMAIL,
            display_name="Demo Member",
            is_admin=False,
            tenant_id=tenant.id,
        )

        print("[2/4] projects (active + archived-style)")
        active_project = _ensure_project(
            session,
            name=ACTIVE_PROJECT_NAME,
            owner_id=admin.id,
            tenant_id=tenant.id,
        )
        wrapped_project = _ensure_project(
            session,
            name=ARCHIVED_PROJECT_NAME,
            owner_id=admin.id,
            tenant_id=tenant.id,
        )

        print("[3/4] documents (one archived)")
        for title in ACTIVE_DOCUMENT_TITLES:
            _ensure_document(session, title=title, project=active_project, archived=False)
        _ensure_document(
            session,
            title=ARCHIVED_DOCUMENT_TITLE,
            project=wrapped_project,
            archived=True,
        )

        print("[4/4] audit events")
        _record_seed_audit(
            session,
            actor_email=DEMO_ADMIN_EMAIL,
            event_type="admin.tenant.create",
            target_type="tenant",
            target_id=str(tenant.id),
        )
        _record_seed_audit(
            session,
            actor_email=DEMO_ADMIN_EMAIL,
            event_type="admin.user.invite",
            target_type="user",
            target_id=DEMO_MEMBER_EMAIL,
        )
        _record_seed_audit(
            session,
            actor_email=DEMO_ADMIN_EMAIL,
            event_type="project.create",
            target_type="project",
            target_id=str(active_project.id),
        )

        session.commit()

    print()
    print("Enterprise seed complete.")
    print(f"  Demo tenant:  {DEMO_TENANT_NAME} (slug={DEMO_TENANT_SLUG})")
    print(f"  Demo admin:   {DEMO_ADMIN_EMAIL} / {DEMO_PASSWORD}")
    print(f"  Demo member:  {DEMO_MEMBER_EMAIL} / {DEMO_PASSWORD}")


if __name__ == "__main__":
    seed_enterprise()
    sys.exit(0)
