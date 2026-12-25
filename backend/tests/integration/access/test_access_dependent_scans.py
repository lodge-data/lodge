"""A data change re-checks only the records it reaches, and hides none of them.

Each reached record keeps serving its committed requirement until its
reclassification commits (migration 0888).
"""

import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access import dependent_scans, governance_worker, work
from backend.modules.permissions.data_access.dependent_scans import drain_dependent_scans
from backend.modules.permissions.data_access.grant_inputs import grant_input_writer
from backend.modules.permissions.data_access.operation_requirements import (
    assert_complete_operations,
)
from backend.modules.permissions.data_access.record_holds import classification_still_applying
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.tests.integration.access.test_access_classification_admission import _grant
from backend.tests.integration.access.test_access_rules_engine import (
    _actor,
    _review_rule_inputs,
    _run,
    _visible,
)
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import (
    at_access_revision,
    insert_at_revision,
    migration_config,
    resolvers_before_the_tenant_vocabulary,
)


def _entity(session: Session, f: AccessFixture, entity_type: str, name: str, **props) -> uuid.UUID:
    entity = Entity(
        project_id=f.project,
        tenant_id=f.tenant,
        entity_type=entity_type,
        canonical_name=name,
        properties=props,
    )
    insert_at_revision(session, entity)
    return entity.id


def _member_of(
    session: Session, f: AccessFixture, athlete: uuid.UUID, team: uuid.UUID
) -> uuid.UUID:
    link = EntityRelationship(
        project_id=f.project,
        tenant_id=f.tenant,
        from_entity_id=athlete,
        to_entity_id=team,
        relationship_type="member_of",
    )
    insert_at_revision(session, link)
    return link.id


def _team_rule(session: Session, f: AccessFixture):
    """Athletes need the access key named by their team's `team` field."""
    return create_rule(
        session,
        f.project,
        _actor(f),
        name="Athletes follow their team",
        rule=ClassificationRule.model_validate(
            {
                "selector": {"asset_kinds": ["entity"], "entity_types": ["athlete"]},
                "scopes": [
                    {
                        "dimension_id": f.dimension,
                        "values": {
                            "source": "related",
                            "path": [{"relationship_type": "member_of", "direction": "outgoing"}],
                            "value": {"source": "field", "path": ["properties", "team"]},
                        },
                    }
                ],
            }
        ),
    )


def _classified_teams(owner_engine, f: AccessFixture) -> dict:
    """Two athletes on two teams, both teams 'first', and an unrelated note."""
    with Session(owner_engine) as session:
        first_team = _entity(session, f, "team", "Team One", team="first")
        other_team = _entity(session, f, "team", "Team Two", team="first")
        one = _entity(session, f, "athlete", "Athlete One")
        two = _entity(session, f, "athlete", "Athlete Two")
        _entity(session, f, "note", "Note")
        _member_of(session, f, one, first_team)
        link = _member_of(session, f, two, other_team)
        session.commit()
        rule = _team_rule(session, f)
        _review_rule_inputs(session, f, rule.id)
        _grant(session, f, f.first)
        session.commit()
    return {"f": f, "rule": rule.id, "team": first_team, "one": one, "two": two, "link": link}


@pytest.fixture
def teams(engine, owner_engine, access_fixture):
    world = _classified_teams(owner_engine, access_fixture)
    _run(owner_engine)
    assert {"Athlete One", "Athlete Two", "Note"} <= _visible(engine, access_fixture)
    return world


def _scans(owner_engine, rule_id: uuid.UUID) -> int:
    with Session(owner_engine) as session:
        return session.execute(
            text("SELECT count(*) FROM lodge_private.access_dependent_scans WHERE rule_id = :r"),
            {"r": rule_id},
        ).scalar_one()


def _rule_state(owner_engine, rule_id: uuid.UUID) -> tuple[int, int, int]:
    """(version, applied_version, queued or running reapplies) of the rule."""
    with Session(owner_engine) as session:
        return tuple(
            session.execute(
                text(
                    "SELECT version, applied_version, (SELECT count(*) FROM access_work w "
                    "WHERE w.rule_id = r.id AND w.kind = 'rule_apply' "
                    "AND w.status IN ('queued', 'running')) FROM access_rules r WHERE id = :r"
                ),
                {"r": rule_id},
            ).one()
        )


def _as_reviewer(session: Session, f: AccessFixture, kind: str, target: uuid.UUID):
    """Write a protected input with the authority the fixture already granted.

    Rewriting the authority row itself would count as an authority change,
    which holds every input of the rule, and hide what this file measures.
    """
    return grant_input_writer(
        session, f.project, uuid.UUID(f.principal.principal_id), kind=kind, target_ids=[target]
    )


def _move_team(owner_engine, f: AccessFixture, team: uuid.UUID, value: str) -> None:
    with Session(owner_engine) as session:
        with _as_reviewer(session, f, "entity", team):
            session.execute(
                text(
                    "UPDATE entities SET properties = jsonb_build_object('team', CAST(:v AS text)) "
                    "WHERE id = :id"
                ),
                {"v": value, "id": team},
            )
        session.commit()


def _held(owner_engine, record: uuid.UUID) -> bool:
    with Session(owner_engine) as session:
        return session.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM lodge_private.access_record_holds "
                "WHERE :id IN (instance_id, target_id))"
            ),
            {"id": record},
        ).scalar_one()


def test_changing_a_related_record_keeps_its_dependents_readable_until_reclassified(
    engine, owner_engine, teams
):
    f = teams["f"]
    everyone = {"Athlete One", "Athlete Two", "Team One", "Team Two", "Note"}
    _move_team(owner_engine, f, teams["team"], "second")
    version, applied, reapplies = _rule_state(owner_engine, teams["rule"])
    assert applied == version and reapplies == 0, "a data change must not reset the rule"
    assert _scans(owner_engine, teams["rule"]) == 1
    assert everyone <= _visible(engine, f), "an open scan hides nothing"

    drain_dependent_scans(lambda: Session(owner_engine))

    assert _scans(owner_engine, teams["rule"]) == 0
    assert not _held(owner_engine, teams["one"]), "a reached record is queued, not held"
    assert everyone <= _visible(engine, f), "the reached athlete keeps its committed requirement"

    _run(owner_engine)
    assert "Athlete One" not in _visible(engine, f), "its team now requires the second key"
    with Session(owner_engine) as session:
        _grant(session, f, f.first, f.second)
        session.commit()
    assert {"Athlete One", "Athlete Two", "Note"} <= _visible(engine, f)
    assert _rule_state(owner_engine, teams["rule"])[2] == 0


def test_a_copy_of_a_reached_record_waits_for_its_re_check(engine, owner_engine, teams):
    """A copy freezes the requirement it reads, so it waits while a read would not."""
    f = teams["f"]
    _move_team(owner_engine, f, teams["team"], "second")
    drain_dependent_scans(lambda: Session(owner_engine))
    assert "Athlete One" in _visible(engine, f)

    def copy_floor() -> None:
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            assert_complete_operations(session, f.project, AssetKind.ENTITY, teams["one"])

    with pytest.raises(DBAPIError) as refused:
        copy_floor()
    assert classification_still_applying(refused.value)
    _run(owner_engine)
    with Session(owner_engine) as session:
        _grant(session, f, f.first, f.second)
        session.commit()
    copy_floor()


def test_a_reached_record_whose_refresh_gives_up_is_hidden(engine, owner_engine, teams):
    """Serving the committed requirement is safe only while the re-check will run."""
    f = teams["f"]
    _move_team(owner_engine, f, teams["team"], "second")
    drain_dependent_scans(lambda: Session(owner_engine))
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE access_work SET attempts = :last WHERE project_id = :p "
                "AND kind = 'record' AND target_id = :t AND status = 'queued'"
            ),
            {"p": f.project, "t": str(teams["one"]), "last": work.MAX_ATTEMPTS - 1},
        )
        session.commit()
        for item in work.claim(session, 200):
            work.fail(session, item, "refresh crashed")
        session.commit()

    assert _held(owner_engine, teams["one"])
    assert "Athlete One" not in _visible(engine, f)
    assert "Athlete Two" in _visible(engine, f), "a refresh that will retry hides nothing"


def test_removing_a_relationship_keeps_both_of_its_ends_readable(engine, owner_engine, teams):
    f = teams["f"]
    with Session(owner_engine) as session:
        with _as_reviewer(session, f, "relationship", teams["link"]):
            session.execute(
                text("DELETE FROM entity_relationships WHERE id = :id"), {"id": teams["link"]}
            )
        session.commit()
    assert _scans(owner_engine, teams["rule"]) >= 1
    drain_dependent_scans(lambda: Session(owner_engine))
    assert not _held(owner_engine, teams["two"])
    assert {"Athlete One", "Athlete Two", "Note"} <= _visible(engine, f)
    _run(owner_engine)
    version, applied, reapplies = _rule_state(owner_engine, teams["rule"])
    assert applied == version and reapplies == 0


def test_a_reach_too_large_to_queue_reapplies_the_rule(engine, owner_engine, teams, monkeypatch):
    f = teams["f"]
    monkeypatch.setattr(dependent_scans, "NEIGHBORHOOD_LIMIT", 1)
    _move_team(owner_engine, f, teams["team"], "second")
    drain_dependent_scans(lambda: Session(owner_engine))
    version, applied, reapplies = _rule_state(owner_engine, teams["rule"])
    assert applied != version and reapplies == 1
    assert _scans(owner_engine, teams["rule"]) == 0
    assert {"Athlete One", "Athlete Two", "Note"} <= _visible(engine, f), (
        "the project stays readable under its committed requirements while the rule reapplies"
    )
    _run(owner_engine)
    assert {"Athlete Two", "Note"} <= _visible(engine, f)
    assert "Athlete One" not in _visible(engine, f)


def test_a_failed_scan_reapplies_the_rule(engine, owner_engine, teams, monkeypatch):
    f = teams["f"]

    def broken(*_args, **_kwargs):
        raise RuntimeError("neighborhood query failed")

    monkeypatch.setattr(dependent_scans, "_reach", broken)
    _move_team(owner_engine, f, teams["team"], "second")
    drain_dependent_scans(lambda: Session(owner_engine))
    assert _scans(owner_engine, teams["rule"]) == 0
    version, applied, reapplies = _rule_state(owner_engine, teams["rule"])
    assert applied != version and reapplies == 1


def test_a_caller_that_names_no_record_still_reapplies(owner_engine, teams):
    f = teams["f"]
    with Session(owner_engine) as session:
        session.execute(
            text("SELECT lodge_private.invalidate_rule_dependents(:p, 'entity')"),
            {"p": f.project},
        )
        session.commit()
    version, applied, reapplies = _rule_state(owner_engine, teams["rule"])
    assert applied != version and reapplies == 1
    assert _scans(owner_engine, teams["rule"]) == 0


def test_a_caller_that_names_records_scans_them(owner_engine, teams):
    f = teams["f"]
    with Session(owner_engine) as session:
        session.execute(
            text(
                "SELECT lodge_private.invalidate_rule_dependents(:p, 'entity', "
                "jsonb_build_array(jsonb_build_object('kind', 'entity', 'id', CAST(:id AS text))))"
            ),
            {"p": f.project, "id": teams["team"]},
        )
        session.commit()
    version, applied, reapplies = _rule_state(owner_engine, teams["rule"])
    assert applied == version and reapplies == 0
    assert _scans(owner_engine, teams["rule"]) == 1


@at_access_revision("0823")
def test_downgrade_turns_open_scans_into_reapplies_and_upgrade_restores_scans(
    owner_engine, access_fixture
):
    f = access_fixture
    with resolvers_before_the_tenant_vocabulary(owner_engine):
        teams = _classified_teams(owner_engine, f)
        # The whole drain also schedules persona checks, which this revision has no table for.
        governance_worker._drain_batches(lambda: Session(owner_engine), 400)
        _move_team(owner_engine, f, teams["team"], "second")
    assert _scans(owner_engine, teams["rule"]) == 1
    config = migration_config(owner_engine)
    command.downgrade(config, "0822")
    version, applied, reapplies = _rule_state(owner_engine, teams["rule"])
    assert applied != version and reapplies == 1, "an open scan must not be dropped"
    command.upgrade(config, "head")
    _run(owner_engine)
    version, applied, reapplies = _rule_state(owner_engine, teams["rule"])
    assert applied == version and reapplies == 0
    _move_team(owner_engine, f, teams["team"], "first")
    assert _scans(owner_engine, teams["rule"]) == 1, "the upgraded triggers scan again"


def test_a_scan_opened_during_a_drain_closes_before_its_next_batch(
    engine, owner_engine, teams, monkeypatch
):
    """A long drain must not leave a write's dependents unqueued until it ends."""
    f = teams["f"]
    real_run_batch = governance_worker._run_batch
    open_at_batch: list[int] = []

    def run_batch(open_session, items):
        open_at_batch.append(_scans(owner_engine, teams["rule"]))
        real_run_batch(open_session, items)
        if len(open_at_batch) == 1:
            _move_team(owner_engine, f, teams["team"], "third")
            assert _scans(owner_engine, teams["rule"]) == 1

    monkeypatch.setattr(governance_worker, "BATCH", 1)
    monkeypatch.setattr(governance_worker, "_run_batch", run_batch)
    _move_team(owner_engine, f, teams["team"], "second")

    governance_worker._drain_batches(lambda: Session(owner_engine), 2)

    assert open_at_batch == [0, 0]
    assert _scans(owner_engine, teams["rule"]) == 0
