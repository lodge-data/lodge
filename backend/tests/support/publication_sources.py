"""A live publication of one project with sources to declare, for the tests of source projects."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.engine import Engine

from backend.tests.support.project_read_world import ProjectReadWorld, add_member, add_user


@dataclass
class App:
    publisher: uuid.UUID
    publication: uuid.UUID
    workspace: uuid.UUID
    home: uuid.UUID
    source: uuid.UUID
    unreadable: uuid.UUID
    foreign: uuid.UUID
    undeclared: uuid.UUID
    rows: dict[uuid.UUID, uuid.UUID]  # project -> an open entity in it
    #: ``hosted`` (``publication`` is a publication id) or ``external`` (an external app's id).
    kind: str = "hosted"


@contextmanager
def published_app(owner_engine: Engine, w: ProjectReadWorld, kind: str = "hosted") -> Iterator[App]:
    """A live app of project C (hosted publication or external registration), and a
    publisher who reads C and project A only."""
    publisher, publication, workspace = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    made = App(
        publisher=publisher,
        publication=publication,
        workspace=workspace,
        home=w.project_c,
        source=w.project_a,
        unreadable=w.project_b,
        foreign=w.foreign,
        undeclared=w.legacy,
        rows={},
        kind=kind,
    )
    with owner_engine.begin() as connection:
        add_user(connection, publisher, w.tenant)
        add_member(connection, w.project_c, publisher, w.viewer_role, w.tenant)
        add_member(connection, w.project_a, publisher, w.viewer_role, w.tenant)
        if kind == "hosted":
            connection.execute(
                text(
                    "INSERT INTO app_workspaces (id, tenant_id, project_id, name, source_files, "
                    "source_directories, dependencies, revision, created_at, updated_at) "
                    "VALUES (:id, :t, :p, 'App', '{}', '[]', '{}', 1, now(), now())"
                ),
                {"id": workspace, "t": w.tenant, "p": w.project_c},
            )
            connection.execute(
                text(
                    "INSERT INTO public_app_publications (id, tenant_id, project_id, "
                    "app_workspace_id, token_hash, token_nonce, display_name, revision, "
                    "bundle_sha256, published_by, published_at, created_at, updated_at) "
                    "VALUES (:id, :t, :p, :w, :hash, 'n', 'App', 1, :sha, :by, now(), now(), now())"
                ),
                {
                    "id": publication,
                    "t": w.tenant,
                    "p": w.project_c,
                    "w": workspace,
                    "hash": uuid.uuid4().hex + uuid.uuid4().hex,
                    "sha": "0" * 64,
                    "by": publisher,
                },
            )
        else:
            connection.execute(
                text(
                    "INSERT INTO external_apps (id, tenant_id, project_id, name, app_id, "
                    "allowed_origins, created_by, created_at, updated_at) VALUES (:id, :t, :p, "
                    "'External', :app, '[]'::jsonb, :by, now(), now())"
                ),
                {
                    "id": publication,
                    "t": w.tenant,
                    "p": w.project_c,
                    "app": "lapp_" + uuid.uuid4().hex,
                    "by": publisher,
                },
            )
        for project in (w.project_a, w.project_b, w.project_c, w.legacy, w.foreign):
            entity = uuid.uuid4()
            made.rows[project] = entity
            connection.execute(
                text(
                    "INSERT INTO entities (id, project_id, tenant_id, entity_type, canonical_name, "
                    "created_at, updated_at) VALUES (:id, :p, :t, 'person', 'N', now(), now())"
                ),
                {
                    "id": entity,
                    "p": project,
                    "t": {w.foreign: w.other_tenant, w.legacy: None}.get(project, w.tenant),
                },
            )
    try:
        yield made
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM public_app_publications WHERE id = :id"), {"id": publication}
            )
            connection.execute(
                text("DELETE FROM external_apps WHERE id = :id"), {"id": publication}
            )
            connection.execute(text("DELETE FROM app_workspaces WHERE id = :id"), {"id": workspace})
            connection.execute(
                text("DELETE FROM project_members WHERE user_id = :u"), {"u": publisher}
            )
            connection.execute(text("DELETE FROM users WHERE id = :u"), {"u": publisher})


def declare(
    owner_engine: Engine,
    w: ProjectReadWorld,
    a: App,
    project: uuid.UUID,
    status: str = "approved",
    tenant: uuid.UUID | None = None,
) -> uuid.UUID:
    """A source row written as the schema owner, in the given status."""
    row = uuid.uuid4()
    column = "publication_id" if a.kind == "hosted" else "external_app_id"
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                f"INSERT INTO publication_source_projects (id, tenant_id, {column}, "
                "source_project_id, status, added_by, approved_at, revoked_at, created_at, "
                "updated_at) VALUES (:id, :t, :pub, :src, :status, :by, "
                "CASE WHEN :status = 'approved' THEN now() END, "
                "CASE WHEN :status = 'revoked' THEN now() END, now(), now())"
            ),
            {
                "id": row,
                "t": tenant or w.tenant,
                "pub": a.publication,
                "src": project,
                "status": status,
                "by": a.publisher,
            },
        )
    return row
