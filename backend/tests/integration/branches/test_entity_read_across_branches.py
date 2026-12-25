"""A record id stays readable when the operator switches branches.

Copy-on-write gives a forked entity a new id on the branch. A workspace tab
holds whichever id it was opened with, and the record page reads it with only
the project and branch headers, never a ``project_id`` parameter. The single
read must therefore answer any id of the record (Main's, or any branch's
working copy) with the version the selected scope shows, and say plainly when
the selected scope has no version of it at all.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.project_branches.copy_on_write import ensure_working_copy

pytestmark = pytest.mark.integration


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"branch-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def _main_entity(session: Session, project: Project) -> uuid.UUID:
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="opportunity",
        canonical_name="Robinson named 2026 winner",
    )
    session.add(entity)
    session.commit()
    return entity.id


def _fork(session: Session, branch: ProjectBranch, main_id: uuid.UUID) -> uuid.UUID:
    with selected_branch_scope(branch.id):
        main = session.get(Entity, main_id)
        assert main is not None
        copy = ensure_working_copy(
            session, main, resource_kind="entity", display_name=main.canonical_name
        )
        session.commit()
        assert copy.id != main_id
        return copy.id


def _read(client: TestClient, entity_id: uuid.UUID, branch: ProjectBranch | None):
    headers = {"X-Lodge-Branch-Id": str(branch.id)} if branch is not None else {}
    return client.get(f"/api/ontology/entities/{entity_id}", headers=headers)


def test_main_id_reads_the_branch_copy_without_a_project_parameter(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    main_id = _main_entity(db_session, project)
    branch = _branch(db_session, project)
    copy_id = _fork(db_session, branch, main_id)

    response = _read(admin_client, main_id, branch)

    assert response.status_code == 200, response.text
    assert response.json()["id"] == str(copy_id)


def test_branch_copy_id_reads_the_main_record_on_main(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    main_id = _main_entity(db_session, project)
    branch = _branch(db_session, project)
    copy_id = _fork(db_session, branch, main_id)

    response = _read(admin_client, copy_id, None)

    assert response.status_code == 200, response.text
    assert response.json()["id"] == str(main_id)


def test_another_branch_copy_id_reads_this_branch_version(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    main_id = _main_entity(db_session, project)
    first = _branch(db_session, project)
    second = _branch(db_session, project)
    third = _branch(db_session, project)
    first_copy = _fork(db_session, first, main_id)
    second_copy = _fork(db_session, second, main_id)

    forked = _read(admin_client, first_copy, second)
    unforked = _read(admin_client, first_copy, third)

    assert forked.status_code == 200, forked.text
    assert forked.json()["id"] == str(second_copy)
    assert unforked.status_code == 200, unforked.text
    assert unforked.json()["id"] == str(main_id)


def test_record_created_on_a_branch_is_not_on_main(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    branch = _branch(db_session, project)
    with selected_branch_scope(branch.id):
        created = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            project_branch_id=branch.id,
            entity_type="opportunity",
            canonical_name="Branch-only lead",
        )
        db_session.add(created)
        db_session.commit()
        created_id = created.id

    on_branch = _read(admin_client, created_id, branch)
    on_main = _read(admin_client, created_id, None)

    assert on_branch.status_code == 200, on_branch.text
    assert on_main.status_code == 404
    assert on_main.json()["detail"] == {
        "code": "entity_not_on_branch",
        "message": "Entity is not on this branch",
    }


def test_branch_only_record_is_a_plain_not_found_without_branch_read(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.api.ontology import entity_ref_reads

    branch = _branch(db_session, project)
    with selected_branch_scope(branch.id):
        created = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            project_branch_id=branch.id,
            entity_type="opportunity",
            canonical_name="Branch-only lead",
        )
        db_session.add(created)
        db_session.commit()
        created_id = created.id
    granted = entity_ref_reads.has_capability
    monkeypatch.setattr(
        entity_ref_reads,
        "has_capability",
        lambda session, project_id, user, capability: (
            capability != "branch.read" and granted(session, project_id, user, capability)
        ),
    )

    response = _read(admin_client, created_id, None)

    assert response.status_code == 404
    assert response.json()["detail"] == "Entity not found"


def test_unknown_id_is_a_plain_not_found(admin_client: TestClient, project: Project) -> None:
    response = _read(admin_client, uuid.uuid4(), None)

    assert response.status_code == 404
    assert response.json()["detail"] == "Entity not found"
