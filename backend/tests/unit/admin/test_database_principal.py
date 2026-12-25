"""The database principal names a project only for callers confined to one by their authority."""

from __future__ import annotations

import uuid

from backend.core.auth.base import AuthUser
from backend.core.auth.database_principal import database_principal
from backend.core.auth.viewer_principal import (
    anonymous_reader_principal,
    guest_principal,
    user_viewer_principal,
)
from backend.core.middleware.principal_context import AccessPrincipal

PROJECT = uuid.uuid4()
TENANT = uuid.uuid4()


def _person(**fields) -> AuthUser:
    return AuthUser(
        user_id=str(uuid.uuid4()),
        email="a@test.local",
        display_name="A",
        tenant_id=TENANT,
        **fields,
    )


def test_a_person_reading_as_themselves_names_no_project() -> None:
    person = _person()
    assert database_principal(person) == AccessPrincipal("user", person.user_id)


def test_a_project_scoped_key_names_no_project() -> None:
    # The key narrows what the person reads; membership still decides it.
    person = _person(granted_project_ids=[PROJECT])
    assert database_principal(person).viewer_project_id is None


def test_the_viewers_of_an_app_name_the_apps_project() -> None:
    guest = guest_principal(
        guest_id=uuid.uuid4(), project_id=PROJECT, tenant_id=TENANT, display_name="G"
    )
    anonymous = anonymous_reader_principal(
        publication_id=uuid.uuid4(), project_id=PROJECT, tenant_id=TENANT, display_name="App"
    )
    member = user_viewer_principal(
        user_id=uuid.uuid4(), project_id=PROJECT, tenant_id=TENANT, display_name="M"
    )
    for viewer, kind in ((guest, "guest"), (anonymous, "public_app"), (member, "user")):
        principal = database_principal(viewer)
        assert principal.kind == kind
        assert principal.principal_id == viewer.user_id
        assert principal.viewer_project_id == PROJECT


def test_a_view_as_caller_names_the_viewed_project() -> None:
    session = uuid.uuid4()
    for fields in (
        {"view_as_user_id": str(uuid.uuid4())},
        {"view_as_role_id": uuid.uuid4()},
        {"view_as_group_ids": (uuid.uuid4(),)},
    ):
        viewed = AuthUser(
            user_id=str(session),
            email="v@test.local",
            display_name="V",
            granted_project_ids=[PROJECT],
            **fields,
        )
        assert database_principal(viewed).viewer_project_id == PROJECT


def test_a_viewer_without_exactly_one_granted_project_names_none() -> None:
    viewer = user_viewer_principal(
        user_id=uuid.uuid4(), project_id=PROJECT, tenant_id=TENANT, display_name="M"
    )
    for allowlist in (None, [], [PROJECT, uuid.uuid4()]):
        assert (
            database_principal(
                viewer.model_copy(update={"granted_project_ids": allowlist})
            ).viewer_project_id
            is None
        )


def test_an_app_viewer_with_sources_names_its_own_project_and_the_publication() -> None:
    publication, source = uuid.uuid4(), uuid.uuid4()
    anonymous = anonymous_reader_principal(
        publication_id=publication,
        project_id=PROJECT,
        tenant_id=TENANT,
        display_name="App",
        source_project_ids=[source],
    )
    guest = guest_principal(
        guest_id=uuid.uuid4(),
        project_id=PROJECT,
        tenant_id=TENANT,
        display_name="G",
        publication_id=publication,
        source_project_ids=[source],
    )
    member = user_viewer_principal(
        user_id=uuid.uuid4(),
        project_id=PROJECT,
        tenant_id=TENANT,
        display_name="M",
        publication_id=publication,
        source_project_ids=[source],
    )
    for viewer in (anonymous, guest, member):
        # The allowlist the application checks and the stamp the database reads agree.
        assert viewer.granted_project_ids == [PROJECT, source]
        principal = database_principal(viewer)
        assert principal.viewer_project_id == PROJECT
        assert principal.viewer_publication_id == publication


def test_a_keys_allowlist_of_several_projects_names_neither_a_project_nor_a_publication() -> None:
    person = _person(granted_project_ids=[PROJECT, uuid.uuid4()])
    principal = database_principal(person)
    assert principal.viewer_project_id is None and principal.viewer_publication_id is None
    # Even a key that claims a publication is not confined: only the viewer factories confine.
    claiming = _person(
        granted_project_ids=[PROJECT, uuid.uuid4()], viewer_publication_id=uuid.uuid4()
    )
    assert database_principal(claiming).viewer_publication_id is None
    assert database_principal(claiming).viewer_project_id is None
