"""The Library routes: browse, create, move, trash and restore through the API."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def _authenticate(client: TestClient, user: User) -> None:
    from backend.core.auth.tokens import issue_token_pair
    from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

    client.headers.update(
        {
            "Authorization": f"Bearer {issue_token_pair(user).access_token}",
            "X-Tenant-Id": str(DEFAULT_TEST_TENANT_ID),
        }
    )


def _document(db_session: Session, project: Project, title: str) -> Document:
    row = Document(
        project_id=project.id,
        tenant_id=project.tenant_id,
        title=title,
        source_path=f"/library/{title}",
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    # The test session never commits its outer transaction, so run the triggers a
    # commit would run: a new asset is placed in its folder at commit time.
    db_session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db_session.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    return row


def _base(project: Project) -> str:
    return f"/api/projects/{project.id}/library"


def test_new_documents_show_in_the_root_and_move_into_folders(
    client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    _authenticate(client, admin_user)
    first = _document(db_session, project, "Alpha")
    _document(db_session, project, "Beta")

    root = client.get(f"{_base(project)}/folders/root/children")
    assert root.status_code == 200, root.text
    page = root.json()
    assert [item["name"] for item in page["items"]] == ["Alpha", "Beta"]
    assert page["folder"]["is_root"] is True

    created = client.post(f"{_base(project)}/folders", json={"name": "Reports"})
    assert created.status_code == 201, created.text
    folder_id = created.json()["id"]

    moved = client.post(
        f"{_base(project)}/move",
        json={"items": [{"type": "document", "id": str(first.id)}], "destination_id": folder_id},
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["moved"][0]["from_folder_id"] == page["folder"]["id"]

    inside = client.get(f"{_base(project)}/folders/{folder_id}/children").json()
    assert [item["name"] for item in inside["items"]] == ["Alpha"]
    assert inside["folder"]["path"]["segments"][-1]["name"] == "Reports"
    after = client.get(f"{_base(project)}/folders/root/children").json()
    assert [item["name"] for item in after["items"]] == ["Reports", "Beta"]
    counts = client.get(f"{_base(project)}/folders/root/counts").json()
    assert counts == {"folders": 1, "items": 1}


def test_folder_load_reads_only_placed_kinds_and_reuses_the_visible_root(
    client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    _authenticate(client, admin_user)
    _document(db_session, project, "Only placed document")
    folder = client.post(f"{_base(project)}/folders", json={"name": "Empty"}).json()["id"]
    statements: list[str] = []

    def record(connection, cursor, statement, parameters, context, many):
        statements.append(statement)

    connection = db_session.get_bind()
    event.listen(connection, "before_cursor_execute", record)
    try:
        page = client.get(f"{_base(project)}/folders/root/children")
        assert page.status_code == 200, page.text
        assert [item["name"] for item in page.json()["items"]] == ["Empty", "Only placed document"]
        candidates = [statement for statement in statements if "workspace_candidates" in statement]
        assert len(candidates) == 1
        assert "FROM documents" in candidates[0] and "entities" not in candidates[0]
        assert not any("lodge_library_root(" in statement for statement in statements)
        assert not any("lodge_authorize_library_call(" in statement for statement in statements)
        statements.clear()
        page = client.get(f"{_base(project)}/folders/{folder}/children")
        assert page.status_code == 200, page.text
        assert page.json()["items"] == [] and page.json()["has_more"] is False
        assert not any("workspace_candidates" in statement for statement in statements)
    finally:
        event.remove(connection, "before_cursor_execute", record)


def test_trash_hides_items_and_restore_returns_them(
    client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    _authenticate(client, admin_user)
    doc = _document(db_session, project, "Gamma")
    trashed = client.post(
        f"{_base(project)}/trash", json={"items": [{"type": "document", "id": str(doc.id)}]}
    )
    assert trashed.status_code == 200, trashed.text
    trash_id = trashed.json()["trashed"][0]["trash_id"]
    assert client.get(f"{_base(project)}/folders/root/children").json()["items"] == []
    listed = client.get(f"{_base(project)}/trash").json()["items"]
    assert [item["name"] for item in listed] == ["Gamma"]
    assert listed[0]["days_remaining"] == 30

    restored = client.post(f"{_base(project)}/trash/restore", json={"trash_ids": [trash_id]})
    assert restored.status_code == 200, restored.text
    again = client.get(f"{_base(project)}/folders/root/children").json()["items"]
    assert [item["name"] for item in again] == ["Gamma"]


def test_search_reports_each_result_with_its_folder_path(
    client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    _authenticate(client, admin_user)
    doc = _document(db_session, project, "Quarterly review")
    folder = client.post(f"{_base(project)}/folders", json={"name": "Finance"}).json()["id"]
    client.post(
        f"{_base(project)}/move",
        json={"items": [{"type": "document", "id": str(doc.id)}], "destination_id": folder},
    )
    found = client.get(f"{_base(project)}/search", params={"q": "quarterly"})
    assert found.status_code == 200, found.text
    [item] = found.json()["items"]
    assert item["name"] == "Quarterly review"
    assert [s["name"] for s in item["path"]["segments"]] == ["Library", "Finance"]


def test_access_confirmation_must_match_the_current_move_and_folder_population(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    import uuid

    from backend.core.middleware.library_context import library_folder_scope
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.modules.permissions.data_access.store import replace_principal_grants
    from backend.tests.support.database_roles import owner_role

    _authenticate(client, admin_user)
    dimension, first, second = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with owner_role(db_session):
        db_session.execute(
            text(
                "INSERT INTO access_dimensions(id,tenant_id,project_id,kind,key,name) "
                "VALUES(:id,:t,:p,'scope','department','Department')"
            ),
            {"id": dimension, "t": project.tenant_id, "p": project.id},
        )
        for key, value in [(first, "first"), (second, "second")]:
            db_session.execute(
                text(
                    "INSERT INTO access_keys(id,tenant_id,project_id,dimension_id,value,name) "
                    "VALUES(:id,:t,:p,:d,:v,:v)"
                ),
                {"id": key, "t": project.tenant_id, "p": project.id, "d": dimension, "v": value},
            )
        replace_principal_grants(
            db_session,
            project.id,
            AccessPrincipal("user", str(admin_user.id)),
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[first, second],
        )
    document = _document(db_session, project, "Confirmation source")
    folder = client.post(f"{_base(project)}/folders", json={"name": "Restricted"}).json()["id"]

    def settings(key):
        return {"scopes": [{"dimension_id": str(dimension), "key_ids": [str(key)]}], "markings": []}

    assert (
        client.put(f"{_base(project)}/folders/{folder}/access", json=settings(first)).status_code
        == 200
    )
    move = {"items": [{"type": "document", "id": str(document.id)}], "destination_id": folder}
    reviewed = client.post(f"{_base(project)}/move/preview", json=move)
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["access_changed_count"] == 1
    assert (
        client.put(f"{_base(project)}/folders/{folder}/access", json=settings(second)).status_code
        == 200
    )
    stale = client.post(
        f"{_base(project)}/move",
        json={**move, "confirmation_token": reviewed.json()["confirmation_token"]},
    )
    assert stale.status_code == 409, stale.text
    fresh = stale.json()["detail"]["preview"]
    assert fresh["confirmation_token"] != reviewed.json()["confirmation_token"]
    applied = client.post(
        f"{_base(project)}/move", json={**move, "confirmation_token": fresh["confirmation_token"]}
    )
    assert applied.status_code == 200, applied.text

    access = client.post(f"{_base(project)}/folders/{folder}/access/preview", json=settings(first))
    assert access.status_code == 200, access.text
    assert access.json()["changed_count"] == 1
    # Creating into a restricted folder needs a principal that can see it.
    with (
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
        library_folder_scope(uuid.UUID(folder)),
    ):
        _document(db_session, project, "Newly affected source")
    rejected = client.put(
        f"{_base(project)}/folders/{folder}/access",
        json={**settings(first), "confirmation_token": access.json()["confirmation_token"]},
    )
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["detail"]["preview"]["changed_count"] == 2
    applied = client.put(
        f"{_base(project)}/folders/{folder}/access",
        json={
            **settings(first),
            "confirmation_token": rejected.json()["detail"]["preview"]["confirmation_token"],
        },
    )
    assert applied.status_code == 200, applied.text


def test_undo_move_restores_multiple_parents_and_refuses_a_stale_replay_atomically(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    _authenticate(client, admin_user)
    docs = [_document(db_session, project, title) for title in ["First moved", "Second moved"]]
    folders = [
        client.post(f"{_base(project)}/folders", json={"name": name}).json()["id"]
        for name in ["First", "Second", "Together"]
    ]
    for doc, folder in zip(docs, folders[:2], strict=True):
        assert (
            client.post(
                f"{_base(project)}/move",
                json={"items": [{"type": "document", "id": str(doc.id)}], "destination_id": folder},
            ).status_code
            == 200
        )
    moved = client.post(
        f"{_base(project)}/move",
        json={
            "items": [{"type": "document", "id": str(doc.id)} for doc in docs],
            "destination_id": folders[2],
        },
    )
    assert moved.status_code == 200, moved.text
    positions = [
        {
            "type": item["type"],
            "id": item["id"],
            "expected_folder_id": folders[2],
            "restore_folder_id": item["from_folder_id"],
        }
        for item in moved.json()["moved"]
    ]
    restored = client.post(f"{_base(project)}/move/undo", json={"positions": positions})
    assert restored.status_code == 204, restored.text
    assert (
        client.post(
            f"{_base(project)}/move",
            json={
                "items": [{"type": "document", "id": str(docs[0].id)}],
                "destination_id": folders[2],
            },
        ).status_code
        == 200
    )
    stale = client.post(f"{_base(project)}/move/undo", json={"positions": positions})
    assert stale.status_code == 409, stale.text
    together = client.get(f"{_base(project)}/folders/{folders[2]}/children").json()["items"]
    assert [item["name"] for item in together] == ["First moved"]
    second = client.get(f"{_base(project)}/folders/{folders[1]}/children").json()["items"]
    assert [item["name"] for item in second] == ["Second moved"]


def test_rename_undo_refuses_to_replace_a_newer_name(
    client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    _authenticate(client, admin_user)
    doc = _document(db_session, project, "Original")
    folder = client.post(f"{_base(project)}/folders", json={"name": "Original folder"}).json()["id"]
    shortcut = client.post(
        f"{_base(project)}/shortcuts",
        json={"folder_id": folder, "target": {"type": "document", "id": str(doc.id)}},
    )
    assert shortcut.status_code == 201, shortcut.text
    for path, original in [
        (f"{_base(project)}/folders/{folder}", "Original folder"),
        (f"/api/assets/document/{doc.id}/name", "Original"),
        (f"{_base(project)}/shortcuts/{shortcut.json()['id']}", None),
    ]:
        first = client.patch(path, json={"name": "My change", "expected_name": original})
        assert first.status_code == 200, first.text
        newer = client.patch(
            path, json={"name": "Someone else's change", "expected_name": "My change"}
        )
        assert newer.status_code == 200, newer.text
        undo = client.patch(
            path, json={"name": original or "Original shortcut", "expected_name": "My change"}
        )
        assert undo.status_code == 409, undo.text
        fresh = client.patch(
            path, json={"name": "Current final", "expected_name": "Someone else's change"}
        )
        assert fresh.status_code == 200, fresh.text


def test_global_admin_without_a_selected_tenant_can_browse_and_organize_the_project(
    client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    from backend.tests.support.database_roles import owner_role

    _document(db_session, project, "Global administration")
    with owner_role(db_session):
        db_session.execute(
            text("UPDATE users SET tenant_id=NULL WHERE id=:id"), {"id": admin_user.id}
        )
        db_session.commit()
    db_session.refresh(admin_user)
    _authenticate(client, admin_user)
    client.headers.pop("X-Tenant-Id", None)
    page = client.get(f"{_base(project)}/folders/root/children")
    assert page.status_code == 200, page.text
    assert [item["name"] for item in page.json()["items"]] == ["Global administration"]
    folder = client.post(f"{_base(project)}/folders", json={"name": "Global admin folder"})
    assert folder.status_code == 201, folder.text
    renamed = client.patch(
        f"{_base(project)}/folders/{folder.json()['id']}",
        json={"name": "Renamed globally", "expected_name": "Global admin folder"},
    )
    assert renamed.status_code == 200, renamed.text


def test_personal_recent_and_star_state_works_under_the_runtime_role(
    client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    _authenticate(client, admin_user)
    doc = _document(db_session, project, "Recently opened")
    folder = client.post(f"{_base(project)}/folders", json={"name": "Recent folder"}).json()["id"]
    for ref in [{"type": "document", "id": str(doc.id)}, {"type": "folder", "id": folder}]:
        seen = client.post(f"{_base(project)}/recents", json={"item": ref})
        assert seen.status_code == 204, seen.text
        starred = client.post(f"{_base(project)}/stars", json={"items": [ref], "starred": True})
        assert starred.status_code == 200, starred.text
    assert {item["name"] for item in client.get(f"{_base(project)}/recent").json()["items"]} == {
        "Recently opened",
        "Recent folder",
    }
    assert {item["name"] for item in client.get(f"{_base(project)}/starred").json()["items"]} == {
        "Recently opened",
        "Recent folder",
    }


def test_undo_new_folder_cannot_trash_items_added_after_creation(
    client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    import uuid

    from backend.core.middleware.library_context import library_folder_scope

    _authenticate(client, admin_user)
    folder = client.post(f"{_base(project)}/folders", json={"name": "New shared folder"}).json()[
        "id"
    ]
    with library_folder_scope(uuid.UUID(folder)):
        _document(db_session, project, "Added afterward")
    db_session.commit()
    undo = client.post(
        f"{_base(project)}/trash",
        json={"items": [{"type": "folder", "id": folder}], "empty_folders_only": True},
    )
    assert undo.status_code == 409, undo.text
    # Requests share this fixture session; release the failed request's savepoint.
    db_session.rollback()
    listed = client.get(f"{_base(project)}/folders/{folder}/children")
    assert listed.status_code == 200, listed.text
    assert [item["name"] for item in listed.json()["items"]] == ["Added afterward"]
    empty = client.post(f"{_base(project)}/folders", json={"name": "Still empty"}).json()["id"]
    allowed = client.post(
        f"{_base(project)}/trash",
        json={"items": [{"type": "folder", "id": empty}], "empty_folders_only": True},
    )
    assert allowed.status_code == 200, allowed.text


def test_sharing_details_load_for_folders_and_the_items_inside_them(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """The Share dialog reads a folder chain; it must load, restricted or open."""
    import uuid

    from backend.core.middleware.library_context import library_folder_scope
    from backend.core.middleware.principal_context import AccessPrincipal
    from backend.modules.permissions.data_access.store import replace_principal_grants
    from backend.tests.support.database_roles import owner_role

    _authenticate(client, admin_user)
    dimension, key = uuid.uuid4(), uuid.uuid4()
    with owner_role(db_session):
        db_session.execute(
            text(
                "INSERT INTO access_dimensions(id,tenant_id,project_id,kind,key,name) "
                "VALUES(:id,:t,:p,'scope','department','Department')"
            ),
            {"id": dimension, "t": project.tenant_id, "p": project.id},
        )
        db_session.execute(
            text(
                "INSERT INTO access_keys(id,tenant_id,project_id,dimension_id,value,name) "
                "VALUES(:id,:t,:p,:d,'finance','Finance')"
            ),
            {"id": key, "t": project.tenant_id, "p": project.id, "d": dimension},
        )
        replace_principal_grants(
            db_session,
            project.id,
            AccessPrincipal("user", str(admin_user.id)),
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[key],
        )
    folder = client.post(f"{_base(project)}/folders", json={"name": "Finance"}).json()["id"]
    with library_folder_scope(uuid.UUID(folder)):
        # Kept as an id: once restricted, the test's own session cannot reload it.
        document_id = _document(db_session, project, "Budget").id

    for target in [f"folder/{folder}", f"document/{document_id}"]:
        open_view = client.get(f"{_base(project)}/items/{target}/access")
        assert open_view.status_code == 200, open_view.text

    restricted = {
        "scopes": [{"dimension_id": str(dimension), "key_ids": [str(key)]}],
        "markings": [],
    }
    # The folder holds an item, so the change needs its reviewed confirmation.
    preview = client.post(f"{_base(project)}/folders/{folder}/access/preview", json=restricted)
    assert preview.status_code == 200, preview.text
    applied = client.put(
        f"{_base(project)}/folders/{folder}/access",
        json={**restricted, "confirmation_token": preview.json()["confirmation_token"]},
    )
    assert applied.status_code == 200, applied.text
    for target in [f"folder/{folder}", f"document/{document_id}"]:
        view = client.get(f"{_base(project)}/items/{target}/access")
        assert view.status_code == 200, view.text
        # The folder that decides the requirement is named as its source.
        assert "Inherited from the Finance folder" in view.text, view.text


def test_sharing_dialog_lists_people_without_a_tenant_header(
    client: TestClient,
    project: Project,
    admin_user: User,
) -> None:
    """The Share dialog's people list is scoped by the project, not the caller's tenant.

    A system administrator browsing a tenant's Library sends no tenant header, and
    the dialog must still list the project tenant's people to check access for.
    """
    _authenticate(client, admin_user)
    client.headers.pop("X-Tenant-Id")

    response = client.get(f"{_base(project)}/access/principals")

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"users", "guests", "service_accounts"}
    assert str(admin_user.id) in {person["id"] for person in body["users"]}


def test_folder_restrict_picker_leaves_lodge_managed_dimensions_alone(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """Sharing and Former members dimensions are Lodge's, never a restriction people pick."""
    import uuid

    from backend.core.middleware.principal_context import AccessPrincipal
    from backend.modules.permissions.data_access import vocabulary
    from backend.modules.permissions.data_access.store import replace_principal_grants
    from backend.tests.support.database_roles import owner_role

    _authenticate(client, admin_user)
    rows = {
        "department": ("Department", "finance", "Finance"),
        "sharing_0123456789abcdef0123456789abcdef": ("Shared recipients", "x", "Shared recipient"),
        "sharing_edit_0123456789abcdef0123456789abcdef": ("Item editors", "x", "Item editor"),
        "library_former_members": ("Former members", "admitted", "Project administrators"),
    }
    ids: dict[str, tuple[uuid.UUID, uuid.UUID]] = {}
    with owner_role(db_session):
        for key, (name, value, key_name) in rows.items():
            dimension, access_key = uuid.uuid4(), uuid.uuid4()
            ids[key] = (dimension, access_key)
            db_session.execute(
                text(
                    "INSERT INTO access_dimensions(id,tenant_id,project_id,kind,key,name) "
                    "VALUES(:id,:t,:p,'scope',:key,:name)"
                ),
                {
                    "id": dimension,
                    "t": project.tenant_id,
                    "p": project.id,
                    "key": key,
                    "name": name,
                },
            )
            db_session.execute(
                text(
                    "INSERT INTO access_keys(id,tenant_id,project_id,dimension_id,value,name) "
                    "VALUES(:id,:t,:p,:d,:value,:name)"
                ),
                {
                    "id": access_key,
                    "t": project.tenant_id,
                    "p": project.id,
                    "d": dimension,
                    "value": value,
                    "name": key_name,
                },
            )
        replace_principal_grants(
            db_session,
            project.id,
            AccessPrincipal("user", str(admin_user.id)),
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[access_key for _, access_key in ids.values()],
        )
        listed = {d.key for d in vocabulary.list_dimensions(db_session, project.id)}
    assert listed == {"department"}
    # Requests share this fixture session; refused requests roll it back.
    db_session.commit()

    choices = client.get(f"{_base(project)}/access/vocabulary")
    assert choices.status_code == 200, choices.text
    assert [d["key"] for d in choices.json()["dimensions"]] == ["department"]

    def clause(key: str) -> dict:
        dimension, access_key = ids[key]
        return {"dimension_id": str(dimension), "key_ids": [str(access_key)]}

    def preview(folder: str, scopes: list[dict]):
        return client.post(
            f"{_base(project)}/folders/{folder}/access/preview",
            json={"scopes": scopes, "markings": []},
        )

    plain = client.post(f"{_base(project)}/folders", json={"name": "Plain"}).json()["id"]
    for key in ("sharing_0123456789abcdef0123456789abcdef", "library_former_members"):
        refused = preview(plain, [clause(key)])
        assert refused.status_code == 422, refused.text
        assert "Lodge manages" in refused.text
        db_session.rollback()

    managed = client.post(f"{_base(project)}/folders", json={"name": "Managed"}).json()["id"]
    former, admitted = ids["library_former_members"]
    with owner_role(db_session):
        db_session.execute(
            text(
                "UPDATE asset_folders SET scope_requirements = jsonb_build_array("
                "jsonb_build_object('dimension_id', CAST(:d AS uuid), "
                "'acceptable_keys', jsonb_build_array(CAST(:k AS uuid)))) WHERE id = :f"
            ),
            {"d": former, "k": admitted, "f": managed},
        )
    db_session.commit()
    for scopes in ([], [clause("department")]):
        removed = preview(managed, scopes)
        assert removed.status_code == 422, removed.text
        assert "Lodge manages" in removed.text
        db_session.rollback()
    kept = [clause("library_former_members"), clause("department")]
    allowed = preview(managed, kept)
    assert allowed.status_code == 200, allowed.text
    applied = client.put(
        f"{_base(project)}/folders/{managed}/access",
        json={
            "scopes": kept,
            "markings": [],
            "confirmation_token": allowed.json()["confirmation_token"],
        },
    )
    assert applied.status_code == 200, applied.text


def test_lodge_managed_dimension_keys_are_reserved(db_session: Session, project: Project) -> None:
    from backend.modules.permissions.data_access import vocabulary
    from backend.tests.support.database_roles import owner_role

    with owner_role(db_session):
        for key in ("lodge_system", "library_former_members", "Sharing_abc", "sharing_edit_abc"):
            with pytest.raises(vocabulary.VocabularyError, match="reserved for Lodge"):
                vocabulary.create_dimension(db_session, project.id, kind="scope", key=key, name="X")
        created = vocabulary.create_dimension(
            db_session, project.id, kind="scope", key="sharingregion", name="Region"
        )
    assert created.key == "sharingregion"


def test_listings_carry_each_assets_tags_and_full_note(
    client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    _authenticate(client, admin_user)
    tagged = _document(db_session, project, "Roster export")
    _document(db_session, project, "Plain memo")
    note = "Raw roster tab.\nFeeds the entities table.\n" + ("detail " * 400)
    for label, color in (("feeds ontology", "#2563eb"), ("client data", None)):
        body = {"asset_kind": "document", "asset_id": str(tagged.id), "label": label}
        if color:
            body["color"] = color
        assert client.post(f"/api/projects/{project.id}/tags", json=body).status_code == 201
    saved = client.put(
        f"/api/projects/{project.id}/notes",
        json={"asset_kind": "document", "asset_id": str(tagged.id), "body": note},
    )
    assert saved.status_code == 200, saved.text

    for listed in (
        client.get(f"{_base(project)}/folders/root/children").json()["items"],
        client.get(f"{_base(project)}/search", params={"q": "roster"}).json()["items"],
    ):
        rows = {item["name"]: item for item in listed}
        assert rows["Roster export"]["asset"]["tags"] == [
            {"label": "client data", "color": None},
            {"label": "feeds ontology", "color": "#2563eb"},
        ]
        assert rows["Roster export"]["note"] == note
        if "Plain memo" in rows:
            assert rows["Plain memo"]["asset"]["tags"] == []
            assert rows["Plain memo"]["note"] is None
