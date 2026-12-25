"""Delete checks list the projects that link to a deleted record, by project.

A person reviewing a branch sees each linking project with its link count,
named only when that person can read it. The verdict a system worker stores
for everyone carries counts only.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.project_branches.foreign_link_checks import inbound_link_check
from backend.tests.integration.access.test_cross_project_link_access import Links, _as
from backend.tests.support.project_read_world import ProjectReadWorld

pytest_plugins = ("backend.tests.integration.access.test_cross_project_link_access",)
pytestmark = pytest.mark.integration


def _target(owner_engine: Engine, links: Links):
    with owner_engine.connect() as connection:
        return connection.execute(
            text("SELECT to_entity_id FROM entity_relationships WHERE id = :id"),
            {"id": links.b_to_a},
        ).scalar_one()


def _project_b_name(owner_engine: Engine, world: ProjectReadWorld) -> str:
    with owner_engine.connect() as connection:
        return connection.execute(
            text("SELECT name FROM projects WHERE id = :id"), {"id": world.project_b}
        ).scalar_one()


def test_a_review_names_each_readable_linking_project_with_its_count(
    owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    target = _target(owner_engine, links)
    with Session(owner_engine) as session:
        result = inbound_link_check(
            session, SimpleNamespace(id=None), [target], include_details=True
        )

    name = _project_b_name(owner_engine, world)
    assert result["projects"] == [
        {"project_id": str(world.project_b), "project_name": name, "links": 1, "entities": 1}
    ]
    assert f"{name} (1 link)" in result["detail"]


def test_a_reader_of_the_owner_only_sees_restricted_projects(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    target = _target(owner_engine, links)
    with Session(engine) as session, tenant_scope(world.tenant), principal_scope(_as(world.member)):
        result = inbound_link_check(
            session, SimpleNamespace(id=None), [target], include_details=True
        )

    assert result["projects"] == [
        {"project_id": None, "project_name": "Restricted projects", "links": 1, "entities": 1}
    ]
    assert _project_b_name(owner_engine, world) not in str(result)


def test_the_stored_verdict_carries_counts_only(
    owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    target = _target(owner_engine, links)
    with Session(owner_engine) as session:
        result = inbound_link_check(session, SimpleNamespace(id=None), [target])

    assert result["count"] == 1
    assert "projects" not in result
    assert _project_b_name(owner_engine, world) not in str(result)
