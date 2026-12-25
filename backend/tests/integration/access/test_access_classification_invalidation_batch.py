"""Withdrawing a classification approval holds the rule's records in one pass.

Superseding a mapping withdraws the approvals pinned to it. Every record is
still held and queued before the writer commits, and the worker still restores
them, but the work no longer grows a statement per record.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.tests.integration.access.test_access_classification_admission import (
    _field_rule,
    _grant,
)
from backend.tests.integration.access.test_access_input_change_grants import _new_approval
from backend.tests.integration.access.test_access_rules_engine import (
    _review_rule_inputs,
    _run,
    _visible,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
)
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration

RECORDS = 30


def _people(session: Session, f: AccessFixture) -> set[uuid.UUID]:
    people = [
        Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="person",
            canonical_name=f"Person {index}",
            properties={"team": "first"},
        )
        for index in range(RECORDS)
    ]
    session.add_all(people)
    session.flush()
    return {person.id for person in people}


def _approved_mapping(session: Session, f: AccessFixture, *rule_ids: uuid.UUID) -> uuid.UUID:
    project = session.get(Project, f.project)
    assert project is not None
    table = _datatable(session, project, name="People", columns=_columns("email", "team"))
    mapping = _mapping(
        session, table, entity_type="person", identity_columns=["email"], name_column=None
    )
    for rule_id in rule_ids:
        approval = _new_approval(
            session, f, rule_id, mapping_id=mapping.id, materialization_id=uuid.uuid4()
        )
        session.execute(
            text("UPDATE access_input_approvals SET completed_at=now() WHERE id=:a"),
            {"a": approval},
        )
    return mapping.id


def _clock(session: Session, f: AccessFixture) -> int:
    return session.scalar(
        text("SELECT count(*) FROM lodge_private.network_analysis_changes WHERE project_id=:p"),
        {"p": f.project},
    )


def test_superseding_an_approved_mapping_requeues_every_record_in_one_pass(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        people = _people(session, f)
        # Two rules approved from one mapping classify the same records.
        rules = [_field_rule(session, f, name=name).id for name in ("Team", "Team review")]
        for rule in rules:
            _review_rule_inputs(session, f, rule)
        mapping = _approved_mapping(session, f, *rules)
        _grant(session, f, f.first)
        session.commit()
    _run(owner_engine)
    assert len(_visible(engine, f)) == RECORDS

    with Session(owner_engine) as session:
        before = _clock(session, f)
        session.execute(
            text("UPDATE tabular_ontology_mappings SET status='superseded' WHERE id=:m"),
            {"m": mapping},
        )
        held = {
            (row.rule_id, row.instance_id, tuple(row.operations))
            for row in session.execute(
                text(
                    "SELECT rule_id, instance_id, operations "
                    "FROM lodge_private.access_record_holds WHERE project_id=:p"
                ),
                {"p": f.project},
            )
        }
        queued = session.execute(
            text(
                "SELECT target_id FROM access_work WHERE project_id=:p AND kind='record' "
                "AND asset_kind='entity' AND status='queued'"
            ),
            {"p": f.project},
        ).scalars()
        # Each statement appends one clock row per project. A per-record loop
        # appended at least one per held record, and did so for OLD and NEW.
        appended = _clock(session, f) - before
        session.commit()

    # Every record is queued for a recheck in one statement, and none is hidden
    # meanwhile: each keeps the classification it already had.
    assert held == set()
    assert sorted(queued) == sorted(str(person) for person in people)
    assert appended < 5, appended
    assert len(_visible(engine, f)) == RECORDS

    # Each rule's own reviewed inputs still admit every record, so the refresh
    # keeps them all visible and leaves no hold behind.
    _run(owner_engine)
    assert len(_visible(engine, f)) == RECORDS
    with Session(owner_engine) as session:
        assert not session.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM lodge_private.access_record_holds WHERE project_id=:p)"
            ),
            {"p": f.project},
        )
