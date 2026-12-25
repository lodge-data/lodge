"""Build the documentation course world on a local Lodge stack.

Run on a freshly migrated and seeded local database (``rebuild-world.sh`` does
both). It creates the Northstar Components organization, the four course
personas, the Supply operations project from the self-serve starter
definition, and an invited outside guest. For the how-to videos on choosing
the AI Lodge uses, it also creates Northstar Labs, an organization that runs
every AI request on its own provider keys, with one administrator, and a
system administrator outside every organization. It then
writes ``.world.json`` next to
this file with the ids and the generated local test passwords that
``capture.mjs`` signs in with. ``.world.json`` is gitignored.

The script refuses any database that is not on this machine.
"""

from __future__ import annotations

import secrets
import sys
from contextlib import contextmanager
from typing import Iterator

from sqlmodel import Session, select
from world_file import WORLD_PATH, require_local, write_world

from backend.app_database import control_session_factory, engine
from backend.config import settings
from backend.core.auth.local import hash_password
from backend.core.db.session import set_control_session_factory
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.registry import register_models
from backend.models.tenants.tenants import Tenant
from backend.modules.guests import admin as guests
from backend.modules.metering.presets import STARTER_PRESET
from backend.modules.onboarding.tour import claim_auto_tour
from backend.modules.permissions.members import add_member
from backend.modules.permissions.tenant_roles import sync_tenant_admin_grant
from backend.modules.tenants.self_serve_starter import (
    load_starter_definition,
    provision_operations_starter,
)
from backend.modules.tenants.settings import parse_settings, update_settings

TENANT_SLUG = "default"
TENANT_NAME = "Northstar Components"
PROJECT_NAME = "Supply operations"
# backend.scripts.seeds.seed creates this project for every local stack. The course
# gives it a place in the story: it is what the publish walkthrough offers
# under Source projects.
BASE_SEED_PROJECT_NAME = "Default Project"
SECOND_PROJECT_NAME = "Carrier contracts"
# Hosts of the basemap rebuild-world.sh configures. A project's egress
# allowlist, not the environment, decides whether the map proxy serves them.
BASEMAP_HOSTS = ["tiles.openfreemap.org", "elevation-tiles-prod.s3.amazonaws.com"]

# key, email, display name, project role. The owner is also an organization
# administrator and holds admin on the project through ownership.
PERSONAS: tuple[tuple[str, str, str, str], ...] = (
    ("owner", "maya.chen@northstar.test", "Maya Chen", "admin"),
    ("editor", "theo.park@northstar.test", "Theo Park", "editor"),
    ("viewer", "rosa.diaz@northstar.test", "Rosa Diaz", "viewer"),
)
# The organization that brings its own AI: Lodge-funded AI is off, so its
# administrators see "Connect your AI" under Admin, AI.
CUSTOMER_AI_TENANT_SLUG = "northstar-labs"
CUSTOMER_AI_TENANT_NAME = "Northstar Labs"
# The people outside the course organization, each an administrator: the one
# administrator of Northstar Labs, and a system administrator, outside every
# organization as on a Lodge someone runs themselves, who alone opens System
# config, where embeddings are set. (key, email, name, organization slug or
# None)
OTHER_ADMINS: tuple[tuple[str, str, str, str | None], ...] = (
    ("ai_admin", "dana.okafor@northstarlabs.test", "Dana Okafor", CUSTOMER_AI_TENANT_SLUG),
    ("operator", "sam.ruiz@operator.test", "Sam Ruiz", None),
)
GUEST_EMAIL = "jordan.lee@carrier.test"
GUEST_NAME = "Jordan Lee"


def _require_local_database() -> None:
    require_local(
        settings.database_url.replace("+asyncpg", ""), "seed the course world on a database"
    )


@contextmanager
def _acting_as(tenant: Tenant, actor: User) -> Iterator[None]:
    with (
        tenant_scope(tenant.id),
        selected_branch_scope(None),
        principal_scope(AccessPrincipal("user", str(actor.id), system_admin=False)),
    ):
        yield


def project_with_members(session, tenant, people, personas, **fields) -> Project:
    """A project the owner persona owns, with every other persona a member in its role.

    Run inside ``_acting_as(tenant, owner)``. ``personas`` rows are
    ``(key, email, name, role)``; ``fields`` are the project's own columns.
    """
    owner = people["owner"]
    project = Project(owner_id=owner.id, tenant_id=tenant.id, **fields)
    session.add(project)
    session.flush()
    for key, _email, _name, role in personas:
        if key != "owner":
            add_member(
                session,
                project_id=project.id,
                user_id=people[key].id,
                role=role,
                added_by=owner.id,
                tenant_id=tenant.id,
            )
    return project


def _organization(session: Session) -> Tenant:
    tenant = session.exec(select(Tenant).where(Tenant.slug == TENANT_SLUG)).first()
    if tenant is None:
        sys.exit("The default tenant is missing. Run backend.scripts.seeds.seed first.")
    tenant.name = TENANT_NAME
    tenant.display_name = TENANT_NAME
    session.add(tenant)
    project = session.exec(
        select(Project).where(
            Project.tenant_id == tenant.id, Project.name == BASE_SEED_PROJECT_NAME
        )
    ).first()
    if project is None:
        sys.exit(
            (
                f"The base seed's {BASE_SEED_PROJECT_NAME!r} is "
                f"missing. Run backend.scripts.seeds.seed first."
            )
        )
    project.name = SECOND_PROJECT_NAME
    project.description = "Rate sheets and service terms from the carriers Northstar ships with."
    session.add(project)
    session.flush()
    return tenant


def _person(
    session: Session, *, tenant: Tenant | None, email: str, name: str, admin: bool, password: str
) -> User:
    """A local account. An administrator with no organization is a system administrator."""
    if session.exec(select(User).where(User.email == email)).first() is not None:
        sys.exit(f"{email} already exists. Rebuild the course database with rebuild-world.sh.")
    user = User(
        email=email,
        display_name=name,
        hashed_password=hash_password(password),
        auth_provider="local",
        is_active=True,
        is_admin=admin,
        force_password_change=False,
        tenant_id=tenant.id if tenant else None,
    )
    session.add(user)
    session.flush()
    sync_tenant_admin_grant(session, user)
    return user


def _customer_ai_organization(session: Session) -> Tenant:
    if session.exec(select(Tenant).where(Tenant.slug == CUSTOMER_AI_TENANT_SLUG)).first():
        sys.exit(f"{CUSTOMER_AI_TENANT_NAME} already exists. Rebuild with rebuild-world.sh.")
    tenant = Tenant(
        name=CUSTOMER_AI_TENANT_NAME,
        slug=CUSTOMER_AI_TENANT_SLUG,
        display_name=CUSTOMER_AI_TENANT_NAME,
        status="active",
    )
    session.add(tenant)
    session.flush()
    # The self-serve Starter plan's policy: every AI request on the
    # organization's own provider keys.
    current = parse_settings(tenant.settings_json)
    update_settings(
        session,
        tenant.id,
        settings=current.model_copy(update={"ai_funding": STARTER_PRESET.ai_funding}),
    )
    return tenant


def build_world() -> dict[str, object]:
    _require_local_database()
    register_models()
    # Metering opens its own control session, as it does inside the API.
    set_control_session_factory(control_session_factory)
    accounts = [(key, email) for key, email, *_ in (*PERSONAS, *OTHER_ADMINS)]
    passwords = {key: secrets.token_urlsafe(18) for key, _email in accounts}
    with Session(engine) as session:
        tenant = _organization(session)
        people: dict[str, User] = {}
        for key, email, name, _role in PERSONAS:
            people[key] = _person(
                session,
                tenant=tenant,
                email=email,
                name=name,
                admin=key == "owner",
                password=passwords[key],
            )
        organizations = {CUSTOMER_AI_TENANT_SLUG: _customer_ai_organization(session), None: None}
        for key, email, name, slug in OTHER_ADMINS:
            people[key] = _person(
                session,
                tenant=organizations[slug],
                email=email,
                name=name,
                admin=True,
                password=passwords[key],
            )
        owner = people["owner"]
        # Every persona is a returning user: the first-visit tour must not
        # cover the screens being documented.
        for user in people.values():
            claim_auto_tour(session, user_id=user.id)
        session.commit()

        with _acting_as(tenant, owner):
            project = project_with_members(
                session,
                tenant,
                people,
                PERSONAS,
                name=PROJECT_NAME,
                description="Inbound supply for the Reno and El Paso plants.",
                egress_allowed_hosts=BASEMAP_HOSTS,
            )
            session.commit()

            app = provision_operations_starter(
                session,
                project=project,
                actor_id=owner.id,
                definition=load_starter_definition(),
            )
            guests.invite_guest(
                session,
                email=GUEST_EMAIL,
                display_name=GUEST_NAME,
                is_minor=False,
                created_by=owner.id,
            )
            session.commit()

            return {
                "projectId": str(project.id),
                "appWorkspaceId": str(app.id),
                "personas": {
                    key: {"email": email, "password": passwords[key]} for key, email in accounts
                },
            }


def main() -> None:
    world = build_world()
    write_world(world)
    print(f"Course world ready: project {world['projectId']}, app {world['appWorkspaceId']}")
    print(f"Wrote {WORLD_PATH}")


if __name__ == "__main__":
    main()
