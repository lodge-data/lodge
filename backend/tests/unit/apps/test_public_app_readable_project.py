"""The one project a public read runs against: the app's own, or an approved source."""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from backend.api.public_apps.scope import PublicAppRequest, readable_project
from backend.modules.public_apps import PublicAppScope

PROJECT = uuid.uuid4()
SOURCE = uuid.uuid4()


def _app() -> PublicAppRequest:
    scope = PublicAppScope(
        publication_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=PROJECT,
        display_name="App",
        source_project_ids=(SOURCE,),
    )
    return PublicAppRequest(scope=scope, token="exapp_x")


@pytest.mark.parametrize(
    "named", [None, "", "00000000-0000-0000-0000-000000000000", uuid.UUID(int=0)]
)
def test_naming_no_project_or_the_placeholder_is_the_publications_own(named: object) -> None:
    assert readable_project(_app(), named) == PROJECT


@pytest.mark.parametrize("named", [PROJECT, str(PROJECT), SOURCE, str(SOURCE), str(SOURCE).upper()])
def test_the_publications_project_and_its_approved_sources_are_readable(named: object) -> None:
    expected = SOURCE if str(named).lower() == str(SOURCE) else PROJECT
    assert readable_project(_app(), named) == expected


@pytest.mark.parametrize(
    "named",
    [uuid.uuid4(), str(uuid.uuid4()), "not-a-project", "current", 7, " "],
)
def test_anything_else_is_refused_as_a_missing_project_is(named: object) -> None:
    with pytest.raises(HTTPException) as refused:
        readable_project(_app(), named)
    assert refused.value.status_code == 404
    assert refused.value.detail == "Not found"
    assert (
        refused.value.headers is not None and refused.value.headers["Cache-Control"] == "no-store"
    )


def test_a_publication_with_no_sources_reads_only_its_own_project() -> None:
    scope = PublicAppScope(
        publication_id=uuid.uuid4(), tenant_id=None, project_id=PROJECT, display_name="App"
    )
    app = PublicAppRequest(scope=scope, token="exapp_x")
    assert scope.source_project_ids == ()
    with pytest.raises(HTTPException):
        readable_project(app, SOURCE)
