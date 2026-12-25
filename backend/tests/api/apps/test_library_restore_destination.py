"""Dragging from Trash restores into its destination without flattening folders."""

import uuid

from backend.tests.api.apps.test_library_api import _authenticate, _base, _document


def test_restore_folder_into_destination_keeps_its_children(
    client, db_session, project, admin_user
):
    _authenticate(client, admin_user)
    base = _base(project)
    folder = client.post(f"{base}/folders", json={"name": "Reports"}).json()["id"]
    destination = client.post(f"{base}/folders", json={"name": "Restored"}).json()["id"]
    document = _document(db_session, project, "Nested report")
    moved = client.post(
        f"{base}/move",
        json={
            "items": [{"type": "document", "id": str(document.id)}],
            "destination_id": folder,
        },
    )
    assert moved.status_code == 200, moved.text
    trashed = client.post(f"{base}/trash", json={"items": [{"type": "folder", "id": folder}]})
    assert trashed.status_code == 200, trashed.text
    restored = client.post(
        f"{base}/trash/restore",
        json={
            "trash_ids": [trashed.json()["trashed"][0]["trash_id"]],
            "destination_id": destination,
        },
    )
    assert restored.status_code == 200, restored.text
    assert [
        i["id"] for i in client.get(f"{base}/folders/{destination}/children").json()["items"]
    ] == [folder]
    assert [i["name"] for i in client.get(f"{base}/folders/{folder}/children").json()["items"]] == [
        "Nested report"
    ]


def test_invalid_restore_destination_leaves_the_original_in_trash(
    client, db_session, project, admin_user
):
    _authenticate(client, admin_user)
    base = _base(project)
    document = _document(db_session, project, "Keep trashed")
    trashed = client.post(
        f"{base}/trash", json={"items": [{"type": "document", "id": str(document.id)}]}
    ).json()["trashed"][0]
    response = client.post(
        f"{base}/trash/restore",
        json={
            "trash_ids": [trashed["trash_id"]],
            "destination_id": str(uuid.uuid4()),
        },
    )
    assert response.status_code == 404, response.text
    assert [i["trash_id"] for i in client.get(f"{base}/trash").json()["items"]] == [
        trashed["trash_id"]
    ]


def test_breadcrumb_reads_only_the_requested_ancestor_chain(
    client, db_session, project, admin_user
):
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.modules.library.paths import FolderIndex

    _authenticate(client, admin_user)
    base = _base(project)
    parent = client.post(f"{base}/folders", json={"name": "Parent"}).json()["id"]
    child = client.post(f"{base}/folders", json={"name": "Child", "parent_id": parent}).json()["id"]
    for index in range(12):
        assert (
            client.post(f"{base}/folders", json={"name": f"Unrelated {index}"}).status_code == 201
        )
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        paths = FolderIndex.load(db_session, project.id, [uuid.UUID(child)])
        path = paths.path_of(uuid.UUID(child))
        assert [part.name for part in path.segments][-2:] == ["Parent", "Child"]
        assert len(paths._folders) == 3
