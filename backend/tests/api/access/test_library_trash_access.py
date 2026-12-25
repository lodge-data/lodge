"""Trash, restore and delete never reach content the caller cannot see or change,
and never drop a folder's requirement from what comes back."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.library import operations as library
from backend.modules.library.operations import FOLDER, ItemRef
from backend.modules.permissions import add_member
from backend.tests.conftest import _token_for
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
    restrict_operation,
    restrict_record,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def editor(db_session: Session, project: Project, normal_user: User) -> dict[str, str]:
    """Headers of an editor on ``project`` with no admin capability."""
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    db_session.flush()
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="editor",
        added_by=project.owner_id,
    )
    db_session.commit()
    return {"Authorization": f"Bearer {_token_for(normal_user)}"}


@pytest.fixture
def departments(db_session: Session, project: Project) -> AthleteKeys:
    defined = define_dimension(db_session, project, "department", ["general", "legal", "hr"])
    db_session.commit()
    return defined


def _base(project: Project) -> str:
    return f"/api/projects/{project.id}/library"


def _document(db_session: Session, project: Project, title: str) -> uuid.UUID:
    row = Document(
        project_id=project.id,
        tenant_id=project.tenant_id,
        title=title,
        source_path=f"/library/{uuid.uuid4()}",
    )
    db_session.add(row)
    db_session.commit()
    # Run the commit-time placement trigger inside the shared test transaction.
    db_session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db_session.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    return row.id


def _grant(db_session: Session, defined: AthleteKeys, user: User, *values: str) -> None:
    grant_principal(db_session, defined, AccessPrincipal("user", str(user.id)), *values)
    db_session.commit()


def _folder(db_session: Session, project: Project, name: str, parent=None) -> uuid.UUID:
    with owner_role(db_session):
        folder = library.create_folder(db_session, project.id, parent, name)
    db_session.commit()
    return folder


def _move(db_session: Session, project: Project, doc: uuid.UUID, folder: uuid.UUID) -> None:
    with owner_role(db_session):
        library.move_items(db_session, project.id, [ItemRef("document", doc)], folder)
    db_session.commit()


def _document_state(db_session: Session, doc: uuid.UUID):
    with owner_role(db_session):
        return db_session.execute(
            text(
                "SELECT d.archived_at, d.deleted_at, t.scope_requirements, t.markings, "
                "p.folder_id, p.trashed_at FROM documents d "
                "LEFT JOIN access_tuples t ON t.id = d.access_tuple_id "
                "JOIN asset_folder_placements p ON p.project_id = d.project_id "
                "AND p.asset_kind = 'document' AND p.logical_asset_id = d.id WHERE d.id = :d"
            ),
            {"d": doc},
        ).one()


def _required_keys(scopes) -> set[str]:
    return {key for clause in scopes or [] for key in clause["acceptable_keys"]}


@pytest.fixture
def mixed_folder(db_session: Session, project: Project, departments: AthleteKeys, request):
    """Folder F holds an open document and one the editor must not change."""
    folder = _folder(db_session, project, "Contracts")
    visible = _document(db_session, project, "Visible memo")
    guarded = _document(db_session, project, "Guarded contract")
    _move(db_session, project, visible, folder)
    _move(db_session, project, guarded, folder)
    if request.param == "hidden":
        restrict_record(db_session, departments, "documents", guarded, "legal")
    else:
        restrict_operation(db_session, departments, "document", guarded, "write", "legal")
    db_session.commit()
    return folder, visible, guarded


@pytest.mark.parametrize("mixed_folder", ["hidden", "write_denied"], indirect=True)
def test_trashing_a_folder_refuses_contents_the_caller_cannot_change(
    client: TestClient, db_session: Session, project: Project, editor, mixed_folder
) -> None:
    folder, visible, guarded = mixed_folder
    listed = client.get(f"{_base(project)}/folders/{folder}/children", headers=editor)
    assert listed.status_code == 200, listed.text
    assert "Visible memo" in listed.text

    refused = client.post(
        f"{_base(project)}/trash",
        json={"items": [{"type": FOLDER, "id": str(folder)}]},
        headers=editor,
    )
    assert refused.status_code == 403, refused.text
    assert "permission to change" in refused.text
    assert "Guarded" not in refused.text
    db_session.rollback()
    assert _document_state(db_session, guarded).archived_at is None
    assert _document_state(db_session, visible).archived_at is None

    destination = _folder(db_session, project, "Archive")
    moved = client.post(
        f"{_base(project)}/move",
        json={"items": [{"type": FOLDER, "id": str(folder)}], "destination_id": str(destination)},
        headers=editor,
    )
    assert moved.status_code == 403, moved.text
    db_session.rollback()


@pytest.mark.parametrize("mixed_folder", ["hidden", "write_denied"], indirect=True)
def test_emptying_or_deleting_trash_skips_contents_the_caller_cannot_change(
    client: TestClient, db_session: Session, project: Project, editor, mixed_folder
) -> None:
    folder, visible, guarded = mixed_folder
    loose = _document(db_session, project, "Loose draft")
    with owner_role(db_session):
        [trashed] = library.trash_items(db_session, project.id, [ItemRef(FOLDER, folder)])
    db_session.commit()
    own = client.post(
        f"{_base(project)}/trash",
        json={"items": [{"type": "document", "id": str(loose)}]},
        headers=editor,
    )
    assert own.status_code == 200, own.text

    deleted = client.post(
        f"{_base(project)}/trash/delete",
        json={"trash_ids": [str(trashed.trash_id)]},
        headers=editor,
    )
    assert deleted.status_code == 403, deleted.text
    db_session.rollback()
    restored = client.post(
        f"{_base(project)}/trash/restore",
        json={"trash_ids": [str(trashed.trash_id)]},
        headers=editor,
    )
    assert restored.status_code == 403, restored.text
    db_session.rollback()

    emptied = client.post(f"{_base(project)}/trash/empty", headers=editor)
    assert emptied.status_code == 200, emptied.text
    assert emptied.json() == {"deleted": 1}
    assert _document_state(db_session, loose).deleted_at is not None
    guarded_state = _document_state(db_session, guarded)
    assert guarded_state.deleted_at is None
    assert guarded_state.trashed_at is not None
    assert _document_state(db_session, visible).deleted_at is None


def test_restoring_an_item_whose_folder_is_trashed_keeps_the_folder_requirement(
    client: TestClient,
    db_session: Session,
    project: Project,
    editor,
    normal_user: User,
    departments: AthleteKeys,
) -> None:
    _grant(db_session, departments, normal_user, "hr")
    hr = _folder(db_session, project, "HR")
    with owner_role(db_session):
        library.set_folder_access(
            db_session,
            project.id,
            hr,
            scopes=[
                {
                    "dimension_id": str(departments.dimension),
                    "acceptable_keys": [str(departments.keys["hr"])],
                }
            ],
            markings=[],
        )
    db_session.commit()
    review = _document(db_session, project, "Performance review")
    _move(db_session, project, review, hr)
    hr_key = str(departments.keys["hr"])
    assert _required_keys(_document_state(db_session, review).scope_requirements) == {hr_key}

    item = client.post(
        f"{_base(project)}/trash",
        json={"items": [{"type": "document", "id": str(review)}]},
        headers=editor,
    )
    assert item.status_code == 200, item.text
    container = client.post(
        f"{_base(project)}/trash", json={"items": [{"type": FOLDER, "id": str(hr)}]}, headers=editor
    )
    assert container.status_code == 200, container.text
    restored = client.post(
        f"{_base(project)}/trash/restore",
        json={"trash_ids": [item.json()["trashed"][0]["trash_id"]]},
        headers=editor,
    )
    assert restored.status_code == 200, restored.text
    state = _document_state(db_session, review)
    with owner_role(db_session):
        root = library.project_root(db_session, project.id)
    assert state.folder_id == root and state.archived_at is None
    assert _required_keys(state.scope_requirements) == {hr_key}


def test_restoring_a_folder_whose_parent_is_trashed_keeps_the_parent_requirement(
    client: TestClient,
    db_session: Session,
    project: Project,
    editor,
    normal_user: User,
    departments: AthleteKeys,
) -> None:
    _grant(db_session, departments, normal_user, "hr")
    hr = _folder(db_session, project, "HR")
    with owner_role(db_session):
        library.set_folder_access(
            db_session,
            project.id,
            hr,
            scopes=[
                {
                    "dimension_id": str(departments.dimension),
                    "acceptable_keys": [str(departments.keys["hr"])],
                }
            ],
            markings=[],
        )
    db_session.commit()
    reviews = _folder(db_session, project, "Reviews", hr)
    review = _document(db_session, project, "Annual review")
    _move(db_session, project, review, reviews)
    hr_key = str(departments.keys["hr"])

    inner = client.post(
        f"{_base(project)}/trash",
        json={"items": [{"type": FOLDER, "id": str(reviews)}]},
        headers=editor,
    )
    assert inner.status_code == 200, inner.text
    outer = client.post(
        f"{_base(project)}/trash", json={"items": [{"type": FOLDER, "id": str(hr)}]}, headers=editor
    )
    assert outer.status_code == 200, outer.text
    restored = client.post(
        f"{_base(project)}/trash/restore",
        json={"trash_ids": [inner.json()["trashed"][0]["trash_id"]]},
        headers=editor,
    )
    assert restored.status_code == 200, restored.text
    state = _document_state(db_session, review)
    assert state.folder_id == reviews and state.archived_at is None
    assert _required_keys(state.scope_requirements) == {hr_key}
    later = _document(db_session, project, "Filed after restore")
    _move(db_session, project, later, reviews)
    assert _required_keys(_document_state(db_session, later).scope_requirements) == {hr_key}


def test_unarchiving_outside_the_library_keeps_the_trashed_folder_requirement(
    db_session: Session, project: Project, departments: AthleteKeys
) -> None:
    hr = _folder(db_session, project, "HR")
    with owner_role(db_session):
        library.set_folder_access(
            db_session,
            project.id,
            hr,
            scopes=[
                {
                    "dimension_id": str(departments.dimension),
                    "acceptable_keys": [str(departments.keys["hr"])],
                }
            ],
            markings=[],
        )
    db_session.commit()
    synced = _document(db_session, project, "Synced handbook")
    _move(db_session, project, synced, hr)
    with owner_role(db_session):
        library.trash_items(db_session, project.id, [ItemRef(FOLDER, hr)])
        # A connector sync finds the file again and unarchives the row directly.
        db_session.execute(
            text("UPDATE documents SET archived_at = NULL WHERE id = :d"), {"d": synced}
        )
        root = library.project_root(db_session, project.id)
    db_session.commit()
    state = _document_state(db_session, synced)
    assert state.folder_id == root and state.trashed_at is None
    assert _required_keys(state.scope_requirements) == {str(departments.keys["hr"])}


def test_folder_rows_are_tenant_policed_for_raw_reads(
    db_session: Session, project: Project
) -> None:
    from backend.core.db.tenant_policies import tenant_tables

    _folder(db_session, project, "Tenant private folder")
    with owner_role(db_session):
        tables = {table.name: table for table in tenant_tables(db_session.connection())}
    assert tables["asset_folders"].reads_policed, tables["asset_folders"].read_blockers

    def visible_names(tenant: uuid.UUID) -> list[str]:
        db_session.execute(
            text(
                "SELECT set_config('lodge.tenant_id', :tenant, true), "
                "set_config('lodge.principal_kind', 'user', true), "
                "set_config('lodge.principal_id', :principal, true)"
            ),
            {"tenant": str(tenant), "principal": str(uuid.uuid4())},
        )
        return list(
            db_session.execute(
                text("SELECT name FROM asset_folders WHERE project_id = :p"), {"p": project.id}
            ).scalars()
        )

    assert "Tenant private folder" in visible_names(project.tenant_id)
    assert visible_names(uuid.uuid4()) == []


def test_a_placement_follows_its_asset_requirement_when_classification_changes(
    db_session: Session, project: Project, departments: AthleteKeys
) -> None:
    doc = _document(db_session, project, "Reclassified")
    restrict_record(db_session, departments, "documents", doc, "legal")
    db_session.commit()
    with owner_role(db_session):
        asset, placement = db_session.execute(
            text(
                "SELECT d.access_tuple_id, p.access_tuple_id FROM documents d "
                "JOIN asset_folder_placements p ON p.project_id = d.project_id "
                "AND p.asset_kind = 'document' AND p.logical_asset_id = d.id WHERE d.id = :d"
            ),
            {"d": doc},
        ).one()
    assert asset is not None
    assert placement == asset


def test_vocabulary_names_only_records_the_reader_can_open(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    with owner_role(db_session):
        visible = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="athlete",
            canonical_name="Tamsin Sorrell",
        )
        hidden = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="athlete",
            canonical_name="Private Athlete",
        )
        db_session.add_all([visible, hidden])
        db_session.flush()
        visible_value, hidden_value = str(visible.id), str(hidden.id)
    defined = define_dimension(db_session, project, "athlete", [visible_value, hidden_value])
    restrict_entity(db_session, defined, hidden.id, hidden_value)
    db_session.commit()

    response = admin_client.get(f"{_base(project)}/access/vocabulary")

    assert response.status_code == 200, response.text
    dimension = next(
        row for row in response.json()["dimensions"] if row["id"] == str(defined.dimension)
    )
    assert {key["value"]: key for key in dimension["keys"]} == {
        visible_value: {
            "id": str(defined.keys[visible_value]),
            "value": visible_value,
            "name": "Tamsin Sorrell (athlete)",
        },
        hidden_value: {
            "id": str(defined.keys[hidden_value]),
            "value": hidden_value,
            "name": f"Hidden or deleted record {uuid.UUID(hidden_value).hex[:8]}",
        },
    }
