"""Sacred contract: an evidence file follows its record's access.

A field rep's role deliberately lacks ``asset.read.content`` so they cannot open
the project's raw files and tables. They still upload a shelf photo, cite it on
the shelf check they create, and see it; their manager, row-scoped to that rep
by canonical record requirements, sees it on the record they approve. Nobody else gains it: a
rep outside the scope, a reader the record is withheld from, and a reader
who does not hold a record restriction's key all get the same 404 a missing
file gets.
Citing a file you did not upload still needs project-wide content access, on
the entity write and on the generic citation route, because a citation is what
grants the entity's readers the file.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

import backend.core.auth.tokens as tokens
from backend.config import settings
from backend.core.authz.capabilities import KNOWN_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.entity_evidence import cite_entity_evidence_files
from backend.modules.permissions.role_definitions import create_role
from backend.modules.permissions.role_lookup import role_row_for_key
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
)

pytestmark = pytest.mark.contract

PHOTO = b"\xff\xd8\xff shelf photo"
REP_CAPABILITIES = [
    "project.read",
    "ontology.data.read",
    "ontology.data.write",
    "asset.read.metadata",
    "asset.write.content",
]


class World:
    def __init__(self, session: Session, project: Project, admin: User) -> None:
        self.session = session
        self.project = project
        self.admin = admin
        for name in ("shelf_check", "audit"):
            session.add(
                EntityTypeDefinition(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    name=name,
                    display_name=name.replace("_", " ").title(),
                    properties=[{"name": "rep_id", "type": "string", "temporal": False}],
                )
            )
        self.keys = define_dimension(session, project, "rep_access", ["r-1", "r-2", "r-9"])
        self.rep_role = self._scoped_role("field_rep", REP_CAPABILITIES)
        self.manager_role = self._scoped_role("rep_manager", ["project.read", "ontology.data.read"])
        self.rep = self.member("rep", self.rep_role.id, bound_to="r-1")
        self.other_rep = self.member("other-rep", self.rep_role.id, bound_to="r-2")
        self.manager = self.member("manager", self.manager_role.id, bound_to="r-1")
        self.withheld_reader = self.member("withheld", self.manager_role.id, bound_to="r-9")
        viewer = role_row_for_key(
            session, key="viewer", tenant_id=project.tenant_id, project_id=project.id
        )
        self.content_reader = self.member("viewer", viewer.id)
        session.commit()

    def _scoped_role(self, key: str, capabilities: list[str]):
        role = create_role(
            self.session,
            tenant_id=self.project.tenant_id,
            project_id=self.project.id,
            key=key,
            name=key.replace("_", " ").title(),
            capabilities=capabilities,
            actor_capabilities=frozenset(KNOWN_CAPABILITIES),
        )
        self.session.flush()
        return role

    def member(self, label: str, role_id: uuid.UUID, *, bound_to: str | None = None) -> User:
        user = User(
            tenant_id=self.project.tenant_id,
            email=f"{label}-{uuid.uuid4().hex[:8]}@evidence.test",
            display_name=label,
            hashed_password="x",
            is_active=True,
        )
        self.session.add(user)
        self.session.flush()
        self.session.add(
            ProjectMember(
                tenant_id=self.project.tenant_id,
                project_id=self.project.id,
                user_id=user.id,
                role_id=role_id,
                added_by=self.admin.id,
            )
        )
        if bound_to is not None:
            grant_principal(
                self.session, self.keys, AccessPrincipal("user", str(user.id)), bound_to
            )
        self.session.flush()
        return user


def _as(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens.issue_token_pair(user).access_token}"}


@pytest.fixture
def world(
    db_session: Session,
    project: Project,
    admin_user: User,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> World:
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    monkeypatch.setattr(
        "backend.modules.tenants.settings.get_effective_tenant_quota",
        lambda *_args, **_kwargs: None,
    )
    return World(db_session, project, admin_user)


def _upload(client: TestClient, world: World, user: User, name: str = "shelf.jpg") -> uuid.UUID:
    response = client.post(
        f"/api/projects/{world.project.id}/files/upload",
        files={"file": (name, PHOTO, "image/jpeg")},
        headers=_as(user),
    )
    assert response.status_code == 200, response.text
    return uuid.UUID(response.json()["id"])


def _create_shelf_check(
    client: TestClient, world: World, user: User, file_ids: list[uuid.UUID], rep_id: str = "R-1"
):
    response = client.post(
        "/api/ontology/entities",
        json={
            "project_id": str(world.project.id),
            "entity_type": "shelf_check",
            "canonical_name": f"Shelf check {uuid.uuid4().hex[:6]}",
            "properties": {"rep_id": rep_id},
            "evidence_file_ids": [str(file_id) for file_id in file_ids],
        },
        headers=_as(user),
    )
    if response.status_code == 201:
        restrict_entity(world.session, world.keys, uuid.UUID(response.json()["id"]), rep_id.lower())
        world.session.commit()
    return response


def _content(client: TestClient, world: World, user: User, file_id: uuid.UUID):
    return client.get(
        f"/api/projects/{world.project.id}/files/{file_id}/content", headers=_as(user)
    )


def _assert_hidden(response) -> None:
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "File not found"


def test_evidence_follows_the_record_it_is_cited_on(client: TestClient, world: World) -> None:
    photo = _upload(client, world, world.rep)

    # Before it is cited, only its uploader and content readers see it.
    assert _content(client, world, world.rep, photo).content == PHOTO
    _assert_hidden(_content(client, world, world.manager, photo))

    created = _create_shelf_check(client, world, world.rep, [photo])
    assert created.status_code == 201, created.text

    for reader in (world.rep, world.manager, world.content_reader):
        response = _content(client, world, reader, photo)
        assert response.status_code == 200, (reader.display_name, response.text)
        assert response.content == PHOTO
    _assert_hidden(_content(client, world, world.other_rep, photo))
    _assert_hidden(_content(client, world, world.withheld_reader, photo))

    # The render route follows the same rule as the download.
    render = client.get(
        f"/api/projects/{world.project.id}/files/{photo}/render",
        headers=_as(world.other_rep),
    )
    _assert_hidden(render)


def test_a_rep_cites_only_files_they_uploaded(client: TestClient, world: World) -> None:
    own = _upload(client, world, world.rep)
    theirs = _upload(client, world, world.admin, name="payroll.pdf")

    refused = _create_shelf_check(client, world, world.rep, [own, theirs])
    assert refused.status_code == 403
    assert "Reading project files" in refused.json()["detail"]
    _assert_hidden(_content(client, world, world.rep, theirs))

    # A file the rep "created" through a pipeline or agent is not their upload.
    derived = FileAsset(
        tenant_id=world.project.tenant_id,
        project_id=world.project.id,
        name="derived",
        filename="derived.csv",
        blob_key=f"files/{world.project.id}/derived.bin",
        created_by=world.rep.id,
        extra_metadata={"source": "function_output"},
    )
    world.session.add(derived)
    world.session.commit()
    assert _create_shelf_check(client, world, world.rep, [derived.id]).status_code == 403
    _assert_hidden(_content(client, world, world.rep, derived.id))

    # Nor can the generic citation routes graft someone else's file onto the
    # rep's record: not as a new citation, and not by repointing the rep's own.
    created = _create_shelf_check(client, world, world.rep, [own])
    assert created.status_code == 201, created.text
    entity_id = created.json()["id"]
    grafted = client.post(
        "/api/citations",
        json={
            "citing_asset": {"kind": "entity", "id": entity_id},
            "cited_asset": {"kind": "file", "id": str(theirs)},
            "edge_type": "evidence_for",
            "citing_locator": {"property": "media"},
        },
        headers=_as(world.rep),
    )
    assert grafted.status_code in (403, 404), grafted.text
    with owner_role(world.session):
        own_edge = world.session.exec(
            select(AssetEdge.id)
            .where(AssetEdge.downstream_id == uuid.UUID(entity_id))
            .where(AssetEdge.upstream_id == own)
        ).one()
    repointed = client.patch(
        f"/api/citations/{own_edge}",
        json={"cited_asset": {"kind": "file", "id": str(theirs)}},
        headers=_as(world.rep),
    )
    assert repointed.status_code == 403, repointed.text
    _assert_hidden(_content(client, world, world.manager, theirs))
    assert _content(client, world, world.manager, own).status_code == 200


def test_a_record_restriction_withholds_its_evidence(client: TestClient, world: World) -> None:
    photo = _upload(client, world, world.admin)
    restricted = Entity(
        tenant_id=world.project.tenant_id,
        project_id=world.project.id,
        entity_type="audit",
        canonical_name="Restricted audit",
        properties={},
    )
    world.session.add(restricted)
    world.session.flush()
    cite_entity_evidence_files(world.session, restricted, [photo], actor_id=world.admin.id)
    # A canonical record restriction: only holders of the ``auditor`` key read it.
    defined = define_dimension(world.session, world.project, "audit_access", ["auditor"])
    restrict_entity(world.session, defined, restricted.id, "auditor")
    world.session.commit()

    _assert_hidden(_content(client, world, world.manager, photo))
    assert _content(client, world, world.content_reader, photo).status_code == 200

    grant_principal(
        world.session, defined, AccessPrincipal("user", str(world.manager.id)), "auditor"
    )
    world.session.commit()
    cleared = _content(client, world, world.manager, photo)
    assert cleared.status_code == 200, cleared.text
    assert cleared.content == PHOTO


def test_raw_tables_stay_closed_to_the_scoped_rep(client: TestClient, world: World) -> None:
    table = DataTable(
        tenant_id=world.project.tenant_id,
        project_id=world.project.id,
        display_name="Order history",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "unit_cost", "type": "NUMERIC"}],
        row_count=1,
    )
    world.session.add(table)
    world.session.commit()

    for path in (
        f"/api/tables/{table.id}/preview",
        f"/api/tables/{table.id}/columns/unit_cost/stats",
        f"/api/tables/{table.id}/source-row?row_key=1",
        f"/api/tables/{table.id}/transactions/{uuid.uuid4()}/preview",
    ):
        response = client.get(path, headers=_as(world.rep))
        assert response.status_code == 404, (path, response.text)
