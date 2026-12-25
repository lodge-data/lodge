"""Keys made from record ids read as the record they stand for, never as an id.

A rule that gives one key per athlete stores the athlete's id as the key. These
tests pin how such keys are named everywhere an admin reads them: after the
record's current name and kind, marked archived, named after the record a
merged record went into, described without a name when the record is gone, and
left alone when a person renamed the key.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityMergeHistory
from backend.modules.permissions.data_access.record_keys import key_names, record_keys
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def _entity(session: Session, f: AccessFixture, name: str, kind: str = "athlete") -> Entity:
    entity = Entity(project_id=f.project, tenant_id=f.tenant, entity_type=kind, canonical_name=name)
    session.add(entity)
    session.flush()
    return entity


def _key(session: Session, f: AccessFixture, value: str, name: str | None = None) -> uuid.UUID:
    key_id = uuid.uuid4()
    session.execute(
        text(
            "INSERT INTO access_keys(id, tenant_id, project_id, dimension_id, value, name) "
            "VALUES (:id, :tenant, :project, :dimension, :value, :name)"
        ),
        {
            "id": key_id,
            "tenant": f.tenant,
            "project": f.project,
            "dimension": f.dimension,
            "value": value,
            "name": name if name is not None else value,
        },
    )
    return key_id


def test_record_keys_name_the_record_as_it_reads_today(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        marisela = _entity(session, f, "Marisela Durevinius")
        archived = _entity(session, f, "Old Walk-on")
        archived.archived_at = utcnow()
        coach = _entity(session, f, "Theo Harlan", kind="head_coach")
        retired_id = uuid.uuid4()
        session.add(
            EntityMergeHistory(
                tenant_id=f.tenant,
                project_id=f.project,
                entity_type_name="athlete",
                keeper_entity_id=marisela.id,
                retired_entity_id=retired_id,
                retired_entity_snapshot_before={"canonical_name": "M. Durevinius"},
                merged_at=utcnow(),
            )
        )
        hidden_id = uuid.uuid4()
        session.add(
            EntityMergeHistory(
                tenant_id=f.tenant,
                project_id=f.project,
                entity_type_name="athlete",
                keeper_entity_id=None,
                retired_entity_id=hidden_id,
                retired_entity_snapshot_before={"canonical_name": "Secret Recruit"},
                merged_at=utcnow(),
            )
        )
        session.flush()
        keys = {
            "current": _key(session, f, str(marisela.id)),
            "archived": _key(session, f, str(archived.id)),
            "kind": _key(session, f, str(coach.id)),
            "merged": _key(session, f, str(retired_id)),
            "gone": _key(session, f, str(uuid.uuid4())),
            "hidden_keeper": _key(session, f, str(hidden_id)),
            "renamed": _key(session, f, str(uuid.uuid4()), name="Walk-ons"),
        }
        session.flush()
        rows = session.execute(
            text("SELECT id, value, name FROM access_keys WHERE id = ANY(:ids)"),
            {"ids": list(keys.values())},
        ).all()
        named = record_keys(session, f.project, ((r[0], r[1], r[2]) for r in rows))
        labels = key_names(session, f.project)
        session.rollback()

    assert named[keys["current"]].label == "Marisela Durevinius (athlete)"
    assert named[keys["current"]].state == "current"
    assert named[keys["archived"]].label == "Old Walk-on (athlete), archived"
    assert named[keys["archived"]].state == "archived"
    assert named[keys["kind"]].label == "Theo Harlan (head coach)"
    merged = named[keys["merged"]]
    assert merged.label == "M. Durevinius (athlete), merged into Marisela Durevinius (athlete)"
    assert merged.state == "merged"
    assert merged.merged_into == marisela.id
    gone = named[keys["gone"]]
    assert gone.label == f"Hidden or deleted record {gone.record_id.hex[:8]}"
    assert named[keys["gone"]].state == "unavailable"
    # A merge whose keeper the reader cannot open never shows the old name.
    hidden = named[keys["hidden_keeper"]]
    assert hidden.label == f"Hidden or deleted record {hidden.record_id.hex[:8]}"
    assert hidden.state == "unavailable"
    assert "Secret" not in named[keys["hidden_keeper"]].label
    assert keys["renamed"] not in named
    assert labels[keys["renamed"]] == "Walk-ons"
    assert labels[keys["current"]] == "Marisela Durevinius (athlete)"
    assert labels[f.first] == "first"
    for label in labels.values():
        with pytest.raises(ValueError):
            uuid.UUID(label)
