"""A tenant with several projects, vocabulary, grants and records for vocabulary tests.

Everything is created with statements that work both before and after the
tenant-vocabulary migration, so a test can build the world at the old revision,
migrate, and compare what each person can see.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field

from sqlalchemy import insert, text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement

PEOPLE = ("alice", "bob", "carol")


@dataclass
class World:
    tenant: uuid.UUID
    owner: uuid.UUID
    projects: dict[str, uuid.UUID] = field(default_factory=dict)
    people: dict[str, AccessPrincipal] = field(default_factory=dict)
    dimensions: dict[str, uuid.UUID] = field(default_factory=dict)
    keys: dict[str, uuid.UUID] = field(default_factory=dict)
    documents: dict[str, uuid.UUID] = field(default_factory=dict)
    tuples: dict[str, uuid.UUID] = field(default_factory=dict)


def _user(session: Session, tenant: uuid.UUID | None, label: str) -> uuid.UUID:
    identifier = uuid.uuid4()
    session.execute(
        insert(User.__table__).values(
            id=identifier,
            tenant_id=tenant,
            email=f"{label}-{uuid.uuid4().hex}@example.test",
            display_name=label,
        )
    )
    return identifier


def add_dimension(
    session: Session,
    world: World,
    project: str,
    name: str,
    kind: str,
    keys: dict[str, bool],
) -> None:
    """Dimension `name` of `project`; `keys` maps each key value to whether it is sealed."""
    dimension = uuid.uuid4()
    session.execute(
        text(
            "INSERT INTO access_dimensions(id, tenant_id, project_id, kind, key, name) "
            "VALUES (:id, :tenant, :project, :kind, :key, :key)"
        ),
        {
            "id": dimension,
            "tenant": world.tenant,
            "project": world.projects[project],
            "kind": kind,
            "key": name,
        },
    )
    world.dimensions[f"{project}.{name}"] = dimension
    for value, sealed in keys.items():
        key = uuid.uuid4()
        session.execute(
            text(
                "INSERT INTO access_keys(id, tenant_id, project_id, dimension_id, value, name, "
                "sealed) VALUES (:id, :tenant, :project, :dimension, :value, :value, :sealed)"
            ),
            {
                "id": key,
                "tenant": world.tenant,
                "project": world.projects[project],
                "dimension": dimension,
                "value": value,
                "sealed": sealed,
            },
        )
        world.keys[f"{project}.{name}.{value}"] = key


def require(
    session: Session,
    world: World,
    project: str,
    label: str,
    *,
    scope: tuple[str, str] | None = None,
    marking: str | None = None,
) -> None:
    """A record of `project` requiring one scope key (`dimension`, `value`) and/or a marking."""
    scopes = frozenset()
    if scope is not None:
        dimension, value = scope
        scopes = frozenset(
            {
                ScopeRequirement(
                    world.dimensions[f"{project}.{dimension}"],
                    frozenset({world.keys[f"{project}.{dimension}.{value}"]}),
                )
            }
        )
    markings = frozenset({world.keys[f"{project}.{marking}"]}) if marking else frozenset()
    tuple_id = intern_requirements(
        session, world.projects[project], AccessRequirements(scopes, markings)
    )
    world.tuples[label] = tuple_id
    document = Document(
        project_id=world.projects[project],
        tenant_id=world.tenant,
        title=label,
        source_path=f"{label}.txt",
    )
    session.add(document)
    session.flush()
    session.execute(
        text("UPDATE documents SET own_access_tuple_id=:tuple WHERE id=:id"),
        {"tuple": tuple_id, "id": document.id},
    )
    world.documents[label] = document.id


def grant(
    session: Session,
    world: World,
    person: str,
    project: str,
    *,
    keys: tuple[str, ...] = (),
    dimensions: tuple[str, ...] = (),
) -> None:
    replace_principal_grants(
        session,
        world.projects[project],
        world.people[person],
        source_kind="direct",
        source_id=uuid.uuid4(),
        key_ids=[world.keys[f"{project}.{key}"] for key in keys],
        dimension_ids=[world.dimensions[f"{project}.{name}"] for name in dimensions],
    )


def build_world(owner_engine: Engine, projects: tuple[str, ...] = ("p1", "p2", "p3")) -> World:
    """Projects with an open record each, and three people who hold nothing yet."""
    tenant = uuid.uuid4()
    with Session(owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO tenants(id,name,slug,status,settings_json,created_at,updated_at) "
                "VALUES (:id,:slug,:slug,'active','{}',now(),now())"
            ),
            {"id": tenant, "slug": f"vocabulary-{tenant.hex}"},
        )
        owner = _user(session, tenant, "owner")
        world = World(tenant=tenant, owner=owner)
        for name in projects:
            project = Project(name=f"Vocabulary {name}", owner_id=owner, tenant_id=tenant)
            session.add(project)
            session.flush()
            world.projects[name] = project.id
            document = Document(
                project_id=project.id,
                tenant_id=tenant,
                title=f"{name}-open",
                source_path=f"{name}-open.txt",
            )
            session.add(document)
            session.flush()
            world.documents[f"{name}-open"] = document.id
        for person in PEOPLE:
            world.people[person] = AccessPrincipal("user", str(_user(session, tenant, person)))
        session.commit()
    return world


def visible_documents(owner_engine: Engine, world: World, person: str) -> frozenset[str]:
    """Labels of the records `person` may read according to the visibility cache.

    The record policy admits a row when it has no tuple or its tuple is in the
    person's cached set; this applies that rule directly, so the check does not
    depend on project membership.
    """
    labels = {identifier: label for label, identifier in world.documents.items()}
    principal = world.people[person]
    with Session(owner_engine) as session:
        found = session.scalars(
            text(
                "SELECT d.id FROM documents d WHERE d.project_id = ANY(:projects) AND ("
                "d.access_tuple_id IS NULL OR EXISTS (SELECT 1 FROM principal_visible_tuples v "
                "WHERE v.tuple_id = d.access_tuple_id AND v.principal_kind = :kind "
                "AND v.principal_id = :principal))"
            ),
            {
                "projects": list(world.projects.values()),
                "kind": principal.kind,
                "principal": principal.principal_id,
            },
        )
        return frozenset(labels[identifier] for identifier in found)


def modelled_documents(owner_engine: Engine, world: World, person: str) -> frozenset[str]:
    """What the access rules say `person` may read, computed from the rows alone.

    A record needs, for every scope clause, the whole dimension or one acceptable key,
    and every marking: the definition, independent of the visibility cache.
    """
    principal = world.people[person]
    labels = {identifier: label for label, identifier in world.documents.items()}
    with Session(owner_engine) as session:
        held_keys = set(
            session.scalars(
                text(
                    "SELECT key_id FROM access_principal_grants WHERE principal_kind=:k "
                    "AND principal_id=:i AND key_id IS NOT NULL"
                ),
                {"k": principal.kind, "i": principal.principal_id},
            )
        )
        held_dimensions = set(
            session.scalars(
                text(
                    "SELECT dimension_id FROM access_principal_grants WHERE principal_kind=:k "
                    "AND principal_id=:i AND dimension_id IS NOT NULL"
                ),
                {"k": principal.kind, "i": principal.principal_id},
            )
        )
        rows = session.execute(
            text(
                "SELECT d.id, t.scope_requirements, t.markings FROM documents d "
                "LEFT JOIN access_tuples t ON t.id = d.access_tuple_id "
                "WHERE d.project_id = ANY(:projects)"
            ),
            {"projects": list(world.projects.values())},
        ).all()
    visible = set()
    for identifier, scopes, markings in rows:
        scopes = json.loads(scopes) if isinstance(scopes, str) else (scopes or [])
        permitted = (
            all(
                uuid.UUID(clause["dimension_id"]) in held_dimensions
                or any(uuid.UUID(key) in held_keys for key in clause["acceptable_keys"])
                for clause in scopes
            )
            and set(markings or []) <= held_keys
        )
        if permitted:
            visible.add(labels[identifier])
    return frozenset(visible)


def everyone_sees(engine: Engine, world: World) -> dict[str, frozenset[str]]:
    return {person: visible_documents(engine, world, person) for person in PEOPLE}


def clean(owner_engine: Engine, world: World) -> None:
    """Remove the world: documents, grants and vocabulary, then projects and people."""
    projects = list(world.projects.values())
    with owner_engine.begin() as connection:
        for statement in (
            "DELETE FROM documents WHERE project_id = ANY(:p)",
            "DELETE FROM principal_visible_tuples WHERE tuple_id IN "
            "(SELECT id FROM access_tuples WHERE project_id = ANY(:p))",
            "DELETE FROM access_principal_grants WHERE project_id = ANY(:p)",
            "DELETE FROM lodge_private.sealed_requirements WHERE project_id = ANY(:p)",
            "DELETE FROM access_key_authorities WHERE project_id = ANY(:p)",
            "DELETE FROM access_tuples WHERE project_id = ANY(:p)",
            "DELETE FROM access_keys WHERE project_id = ANY(:p)",
            "DELETE FROM access_dimensions WHERE project_id = ANY(:p)",
            "DELETE FROM projects WHERE id = ANY(:p)",
        ):
            connection.execute(text(statement), {"p": projects})
        connection.execute(text("DELETE FROM users WHERE tenant_id = :t"), {"t": world.tenant})
        connection.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": world.tenant})


UNIFY_FUNCTION = (
    "SELECT to_regprocedure('public.lodge_unify_access_dimensions(uuid,uuid[],text,text)')"
)


def act_as(session: Session, tenant: uuid.UUID, principal: AccessPrincipal | None = None) -> None:
    """Make the session's database settings those of a request from ``tenant`` (and a person)."""
    session.execute(text("SELECT set_config('lodge.tenant_id', :t, true)"), {"t": str(tenant)})
    if principal is not None:
        session.execute(text("SELECT set_config('lodge.principal_kind', 'user', true)"))
        session.execute(
            text("SELECT set_config('lodge.principal_id', :i, true)"), {"i": principal.principal_id}
        )
