"""What the admin explanations say about protected fields for a sports agency.

The single-person check lists each protected field of a record with whether
the person sees it, and the persona comparison counts, per protected field, the
records each persona opens and how many of those it reads. Both must match what
row security gives the same people.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.view_as import AccessPersona
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.explain import explain_access
from backend.modules.permissions.data_access.governance_rules import Progress
from backend.modules.permissions.data_access.work import WorkItem
from backend.modules.permissions.view_as.compare import compare_personas
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.field_access_world import (
    PROTECTED_ATHLETE_FIELDS,
    FieldAccessWorld,
    build_field_access_world,
    remove_field_access_world,
)


@pytest.fixture
def world(owner_engine, access_fixture) -> Iterator[FieldAccessWorld]:
    built = build_field_access_world(owner_engine, access_fixture)
    yield built
    with owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM access_personas WHERE project_id=:p"), {"p": built.fixture.project}
        )
    remove_field_access_world(owner_engine, built)


def _explained_fields(owner_engine, world: FieldAccessWorld, who, athlete: str) -> dict:
    with Session(owner_engine) as session:
        answer = explain_access(
            session,
            world.fixture.project,
            who.kind,
            who.principal_id,
            AssetKind.ENTITY,
            world.athletes[athlete],
        )
    return {item["name"]: item for item in answer["properties"]}


def test_check_shows_the_manager_every_protected_field_of_their_athlete(owner_engine, world):
    fields = _explained_fields(owner_engine, world, world.manager, "Avery Stone")

    assert set(fields) == PROTECTED_ATHLETE_FIELDS
    assert all(item["visible"] for item in fields.values())
    assert all(item["rules"] for item in fields.values())


def test_check_shows_brand_partnerships_the_protected_fields_as_hidden(owner_engine, world):
    fields = _explained_fields(owner_engine, world, world.brand_member, "Avery Stone")

    assert set(fields) == PROTECTED_ATHLETE_FIELDS
    assert not any(item["visible"] for item in fields.values())


def test_check_hides_every_field_of_a_record_the_person_cannot_open(owner_engine, world):
    fields = _explained_fields(owner_engine, world, world.manager, "Blake Rivers")

    assert set(fields) == PROTECTED_ATHLETE_FIELDS
    assert not any(item["visible"] for item in fields.values())


def _persona(session: Session, world: FieldAccessWorld, name: str, **subject) -> uuid.UUID:
    row = AccessPersona(
        tenant_id=world.fixture.tenant,
        project_id=world.fixture.project,
        name=name,
        created_by_user_id=uuid.UUID(world.fixture.principal.principal_id),
        **subject,
    )
    session.add(row)
    session.flush()
    return row.id


def _compare(owner_engine, world: FieldAccessWorld) -> dict:
    with Session(owner_engine) as session:
        ids = [
            _persona(
                session,
                world,
                "Manager",
                subject_kind="user",
                subject_id=world.manager.principal_id,
            ),
            _persona(
                session,
                world,
                "Brand member",
                subject_kind="user",
                subject_id=world.brand_member.principal_id,
            ),
            _persona(
                session,
                world,
                "Any brand hire",
                subject_kind="hypothetical_member",
                role_id=world.brand_role,
            ),
        ]
        session.commit()
        item = WorkItem(
            id=uuid.uuid4(),
            tenant_id=world.fixture.tenant,
            project_id=world.fixture.project,
            kind="check_access",
            asset_kind=None,
            target_id=None,
            principal_kind=None,
            rule_id=None,
            payload={"persona_ids": [str(value) for value in ids]},
            processed=0,
            total=None,
            cursor=None,
            attempts=1,
            requested_by=None,
        )
        return compare_personas(session, item, Progress(lambda _n: True, lambda: None))


def _athlete_field_counts(result: dict) -> dict[str, dict[str, dict]]:
    """Persona name -> protected athlete field -> its counts."""
    columns = [
        (index, field["name"])
        for index, field in enumerate(result["fields"])
        if field["name"] in PROTECTED_ATHLETE_FIELDS
    ]
    return {
        persona["name"]: {name: persona["fields"][index] for index, name in columns}
        for persona in result["personas"]
    }


def test_compare_counts_each_protected_field_per_persona(owner_engine, world):
    result = _compare(owner_engine, world)
    counts = _athlete_field_counts(result)

    carried = {field["name"]: field["records"] for field in result["fields"]}
    assert {name: carried[name] for name in PROTECTED_ATHLETE_FIELDS} == {
        name: 3 for name in PROTECTED_ATHLETE_FIELDS
    }
    assert counts["Manager"] == {
        name: {"opened": 1, "readable": 1} for name in PROTECTED_ATHLETE_FIELDS
    }
    for persona in ("Brand member", "Any brand hire"):
        assert counts[persona] == {
            name: {"opened": 3, "readable": 0} for name in PROTECTED_ATHLETE_FIELDS
        }
