"""A sheet stays confirmed until something it is trusted for changes.

Acme, Dec 2026: a sheet gained columns every few weeks and its access rules
were renamed and edited. Each of those ended every confirmation, refreshes were
refused, and a person had to notice and confirm the same sheet again.

These tests pin what keeps a confirmation (a column the mapping does not read,
a pause, a rule edit that reads the same content or one more property the sheet
cannot write), what still ends it (a
mapping that writes something else, a rule that reads something else, a
withdrawal, an unreviewed change to a record), and that a sheet which does need
confirming is listed before anything stops.
"""

from __future__ import annotations

import importlib
import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.async_runs import fail_run
from backend.modules.ontology.projection.materialization_deterministic_failure import (
    DETERMINISTIC_FAILURE_OPTION,
    UNAPPROVED_ACCESS_INPUT,
    deterministic_failure_hold,
    note_access_refusal,
    refused_access_rule,
    released_by_input_approval,
)
from backend.modules.ontology.projection.materialization_semantics import (
    stamp_relationship_semantics,
)
from backend.modules.ontology.tabular_mapping.materialization import schema_repair
from backend.modules.permissions.data_access.admin_writes import authorize_admin_read
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.input_approvals import (
    approve_mapping_inputs,
    current_approvals,
    revoke_input_approval,
)
from backend.modules.permissions.data_access.rule_store import get_rule, update_rule
from backend.modules.permissions.data_access.rules import (
    FieldPredicate,
    FieldValues,
    GrantScope,
    RecordIdentity,
    RelatedValues,
    RelationshipStep,
)
from backend.modules.permissions.data_access.source_trust import confirm_sheet, waiting_sources
from backend.tests.integration.access.test_access_change_sets import (
    world as world,
)
from backend.tests.integration.access.test_access_mapping_approval_syncs import (
    _admitted,
    _approve_coach,
    _next_sync,
)
from backend.tests.integration.access.test_access_source_trust import (
    _governed_people,
    _held,
    _sheet,
    _sync,
)
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration

NEW_SCHEMA = "d" * 64


@contextmanager
def _as_owner(engine, f: AccessFixture):
    """A request-role session acting as the project's owner, as the API runs it."""
    owner = uuid.UUID(f.principal.principal_id)
    with (
        tenant_scope(f.tenant),
        principal_scope(AccessPrincipal("user", str(owner))),
        Session(engine) as session,
    ):
        authorize_admin_read(session, f.project, owner)
        yield session, Actor(owner, administrator=True)


def _save(engine, f: AccessFixture, rule_id: uuid.UUID, **changes):
    with _as_owner(engine, f) as (session, actor):
        current = get_rule(session, f.project, rule_id)
        saved = update_rule(
            session, f.project, actor, rule_id, expected_version=current.version, **changes
        )
        session.commit()
        return saved


def _current(owner_engine, f: AccessFixture, rule_id: uuid.UUID) -> dict[uuid.UUID, str]:
    with Session(owner_engine) as session:
        ids = current_approvals(session, get_rule(session, f.project, rule_id))
        return {
            row.id: row.source_kind
            for row in session.execute(
                text("SELECT id,source_kind FROM access_input_approvals WHERE id=ANY(:ids)"),
                {"ids": ids},
            )
        }


def _grants(owner_engine, f: AccessFixture, rule_id: uuid.UUID) -> set[tuple[str, uuid.UUID]]:
    with Session(owner_engine) as session:
        return {
            (row.principal_id, row.key_id)
            for row in session.execute(
                text(
                    "SELECT principal_id,key_id FROM access_principal_grants "
                    "WHERE project_id=:p AND source_id=:r"
                ),
                {"p": f.project, "r": rule_id},
            )
        }


def _repin(owner_engine, mapping_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch) -> None:
    """A sync added columns the mapping does not read; Lodge re-pins it in place."""
    monkeypatch.setattr(schema_repair, "schema_fingerprint", lambda table: NEW_SCHEMA)
    monkeypatch.setattr(schema_repair, "schema_drift_is_compatible", lambda *a, **k: True)
    with Session(owner_engine) as session:
        mapping = session.get(TabularOntologyMapping, mapping_id)
        table = session.get(DataTable, mapping.datatable_id)
        repin = schema_repair.refresh_compatible_schema_fingerprint(
            session, mapping=mapping, datatable=table, tenant_id=mapping.tenant_id
        )
        session.commit()
    assert repin is not None and repin["schema_fingerprint"] == NEW_SCHEMA


def _refuse(owner_engine, f: AccessFixture, mapping_id, run_id) -> uuid.UUID | None:
    """The automatic run writes a link the rule reads; the database refuses it.

    Records the failure as the worker does and hands it to the refusal follow-up.
    Returns the rule the refusal named.
    """
    with Session(owner_engine) as session:
        coach, athlete = session.execute(
            text(
                "SELECT (SELECT id FROM entities WHERE project_id=:p AND entity_type='coach'),"
                "(SELECT id FROM entities WHERE project_id=:p AND entity_type='athlete' "
                "ORDER BY canonical_name DESC LIMIT 1)"
            ),
            {"p": f.project},
        ).one()
        with pytest.raises(DBAPIError) as refused:
            session.execute(
                text(
                    "INSERT INTO entity_relationships(id,tenant_id,project_id,from_entity_id,"
                    "to_entity_id,relationship_type,created_at,updated_at) "
                    "VALUES(gen_random_uuid(),:t,:p,:c,:a,'manages',now(),now())"
                ),
                {"t": f.tenant, "p": f.project, "c": coach, "a": athlete},
            )
        session.rollback()
        # Every enqueued run carries the mapping semantics it was started with.
        run = session.get(TabularOntologyMaterializationRun, run_id)
        run.execution_options = stamp_relationship_semantics(
            run.execution_options, session.get(TabularOntologyMapping, mapping_id)
        )
        lease = run.lease_token
        session.commit()
    rule = refused_access_rule(refused.value)
    fail_run(
        lambda: Session(owner_engine),
        run_id=run_id,
        lease_token=lease,
        message="refused",
        deterministic_failure=UNAPPROVED_ACCESS_INPUT,
    )
    note_access_refusal(lambda: Session(owner_engine), run_id=run_id, rule_id=rule)
    return rule


def _waiting(engine, f: AccessFixture) -> dict:
    with _as_owner(engine, f) as (session, actor):
        return waiting_sources(session, f.project, actor)


def _confirm(engine, owner_engine, f: AccessFixture, key: str) -> dict:
    with _as_owner(engine, f) as (session, actor):
        result = confirm_sheet(session, f.project, actor, key)
        session.commit()
    drain(lambda: Session(owner_engine))
    return result


def _write_something_else(owner_engine, mapping_id: uuid.UUID) -> None:
    """Someone changes, in place, how the sheet's rows become records."""
    with Session(owner_engine) as session:
        mapping = session.get(TabularOntologyMapping, mapping_id)
        mapping.mapping_config = {
            **mapping.mapping_config,
            "relationship_mappings": [
                {"relationship_type": "manages", "source_column": "assistant_id"}
            ],
        }
        session.add(mapping)
        session.commit()


def test_a_new_column_keeps_the_sheet_confirmed_and_everyones_access(
    owner_engine, world, monkeypatch
):
    f, ids, engine = world
    mapping_id, rule_id, approval_id = _approve_coach(engine, owner_engine, f, ids)
    before = _grants(owner_engine, f, rule_id)
    assert before

    _repin(owner_engine, mapping_id, monkeypatch)

    # Not even until the next refresh of everyone's access.
    assert _grants(owner_engine, f, rule_id) == before
    materialization_id, run_id = _next_sync(owner_engine, f, mapping_id)
    result = _admitted(owner_engine, f, mapping_id, rule_id, materialization_id, run_id)
    assert result["admission"] == (approval_id,)
    assert result["guard"] == approval_id
    assert _waiting(engine, f)["sheets"] == []


def test_pausing_a_sheet_keeps_it_confirmed(owner_engine, world):
    f, ids, engine = world
    mapping_id, rule_id, approval_id = _approve_coach(engine, owner_engine, f, ids)
    with Session(owner_engine) as session:
        session.get(TabularOntologyMapping, mapping_id).automatic_refresh_paused_at = utcnow()
        session.commit()
    assert approval_id in _current(owner_engine, f, rule_id)


def test_renaming_a_rule_changes_nothing_it_trusts_or_gives(owner_engine, world):
    f, ids, engine = world
    _, rule_id, approval_id = _approve_coach(engine, owner_engine, f, ids)
    before, trusted = _grants(owner_engine, f, rule_id), _current(owner_engine, f, rule_id)
    with Session(owner_engine) as session:
        version = get_rule(session, f.project, rule_id).version

    saved = _save(engine, f, rule_id, name="Coaches see their athletes")

    assert (saved.name, saved.version) == ("Coaches see their athletes", version)
    assert before and _grants(owner_engine, f, rule_id) == before
    assert approval_id in trusted and _current(owner_engine, f, rule_id) == trusted


def _off_and_on(engine, owner_engine, f: AccessFixture, rule_id: uuid.UUID):
    """Two saves that leave the rule reading exactly what it read before."""
    _save(engine, f, rule_id, enabled=False)
    drain(lambda: Session(owner_engine))
    return _save(engine, f, rule_id, enabled=True)


def test_turning_a_rule_off_and_on_keeps_what_it_trusts(owner_engine, world):
    f, ids, engine = world
    mapping_id, rule_id, _ = _approve_coach(engine, owner_engine, f, ids)
    before = _grants(owner_engine, f, rule_id)
    kinds = sorted(_current(owner_engine, f, rule_id).values())
    assert before and "mapping" in kinds and "existing" in kinds

    saved = _off_and_on(engine, owner_engine, f, rule_id)

    assert sorted(_current(owner_engine, f, rule_id).values()) == kinds
    drain(lambda: Session(owner_engine))
    assert _grants(owner_engine, f, rule_id) == before
    materialization_id, run_id = _next_sync(owner_engine, f, mapping_id)
    assert _admitted(owner_engine, f, mapping_id, rule_id, materialization_id, run_id)["guard"]
    assert _waiting(engine, f)["sheets"] == []
    with Session(owner_engine) as session:
        rows = session.execute(
            text(
                "SELECT actor_user_id,details FROM audit_log WHERE "
                "event_type='access.inputs.approval_carried' AND target_id=:r"
            ),
            {"r": str(rule_id)},
        ).all()
    assert len(rows) == len(kinds)
    for row in rows:
        assert str(row.actor_user_id) == f.principal.principal_id
        assert row.details["version"] == saved.version
        assert row.details["replaces_approval_ids"]


def test_a_rule_that_follows_another_link_asks_again_before_anything_stops(owner_engine, world):
    f, ids, engine = world
    mapping_id, rule_id, _ = _approve_coach(engine, owner_engine, f, ids)
    with Session(owner_engine) as session:
        rule = get_rule(session, f.project, rule_id).rule
    advises = RelatedValues(
        path=(RelationshipStep(relationship_type="advises", direction="outgoing"),),
        value=RecordIdentity(),
    )

    _save(
        engine,
        f,
        rule_id,
        rule=rule.model_copy(
            update={
                "scopes": (*rule.scopes, GrantScope(dimension_id=f.dimension, values=advises)),
            }
        ),
    )
    drain(lambda: Session(owner_engine))

    assert _current(owner_engine, f, rule_id) == {}
    # No record is held and no refresh was refused, yet the sheet is listed.
    waiting = _waiting(engine, f)
    assert waiting["hidden"] == 0
    [sheet] = waiting["sheets"]
    assert sheet["mapping_id"] == str(mapping_id)
    assert (sheet["state"], sheet["can_confirm"]) == ("needs_confirmation", True)
    assert sheet["updates_paused"] is False
    assert _confirm(engine, owner_engine, f, sheet["key"])["confirmed"] == 1
    assert _waiting(engine, f)["sheets"] == []


def _second_sheet(owner_engine, f: AccessFixture, mapping_id: uuid.UUID, writes: str):
    """Another synced sheet of the same table shape, making records of type ``writes``."""
    with Session(owner_engine) as session:
        first = session.get(TabularOntologyMapping, mapping_id)
        table = DataTable(
            project_id=f.project,
            tenant_id=f.tenant,
            display_name="Clubs",
            pg_table_name=f"clubs_{uuid.uuid4().hex}",
        )
        session.add(table)
        session.flush()
        revision = _sync(session, f, table.id)
        second = TabularOntologyMapping(
            project_id=f.project,
            tenant_id=f.tenant,
            datatable_id=table.id,
            name="Clubs",
            status="active",
            schema_fingerprint=first.schema_fingerprint,
            mapping_config={"entity_type": writes, "property_mappings": []},
        )
        session.add(second)
        session.commit()
        return second.id, revision


def test_reading_one_more_property_asks_only_for_the_sheets_that_can_write_it(
    engine, owner_engine, access_fixture
):
    """One added property used to end every sheet's confirmation, 28 at once."""
    f = access_fixture
    _, people, revision = _sheet(owner_engine, f)
    rule_id = _governed_people(owner_engine, f, people, revision)
    clubs, clubs_revision = _second_sheet(owner_engine, f, people, "club")
    plays = RelatedValues(
        path=(RelationshipStep(relationship_type="plays_for", direction="outgoing"),),
        value=FieldValues(path=("properties", "team")),
    )

    def read_also(*values):
        with Session(owner_engine) as session:
            rule = get_rule(session, f.project, rule_id).rule
        scope = rule.scopes[0]
        _save(
            engine,
            f,
            rule_id,
            rule=rule.model_copy(
                update={
                    "scopes": (
                        *rule.scopes,
                        *(scope.model_copy(update={"values": value}) for value in values),
                    )
                }
            ),
        )
        drain(lambda: Session(owner_engine))

    def trusted() -> set[uuid.UUID]:
        with Session(owner_engine) as session:
            ids = current_approvals(session, get_rule(session, f.project, rule_id))
            return set(
                session.scalars(
                    text(
                        "SELECT mapping_id FROM access_input_approvals "
                        "WHERE id=ANY(:ids) AND mapping_id IS NOT NULL"
                    ),
                    {"ids": ids},
                )
            )

    read_also(plays)
    with _as_owner(engine, f) as (session, actor):
        stored = get_rule(session, f.project, rule_id)
        for sheet in ((people, revision), (clubs, clubs_revision)):
            approve_mapping_inputs(session, f.project, actor, stored, *sheet)
        session.commit()
    drain(lambda: Session(owner_engine))
    assert trusted() == {people, clubs}

    read_also(FieldValues(path=("properties", "region")))
    assert trusted() == {clubs}
    assert [sheet["mapping_id"] for sheet in _waiting(engine, f)["sheets"]] == [str(people)]

    # Another link can read what any sheet writes: every sheet is asked for.
    read_also(plays.model_copy(update={"value": RecordIdentity()}))
    assert trusted() == set()


def _confirm_twice(owner_engine, approval_id: uuid.UUID) -> uuid.UUID:
    """A second confirmation of the same sheet, whose first one had lapsed."""
    second = uuid.uuid4()
    with Session(owner_engine) as session:
        session.execute(text("SET LOCAL session_replication_role = replica"))
        session.execute(
            text(
                "INSERT INTO access_input_approvals SELECT (jsonb_populate_record("
                "a, jsonb_build_object('id', CAST(:new AS text), 'created_at', now()))).* "
                "FROM access_input_approvals a WHERE a.id=:old"
            ),
            {"new": str(second), "old": approval_id},
        )
        session.execute(
            text(
                "UPDATE access_input_approvals SET source_snapshot=jsonb_set(source_snapshot,"
                "'{mapping,schema_fingerprint}','\"earlier\"') WHERE id=:old"
            ),
            {"old": approval_id},
        )
        session.commit()
    return second


def test_a_withdrawn_confirmation_is_not_carried_and_not_asked_for(owner_engine, world):
    f, ids, engine = world
    _, rule_id, approval_id = _approve_coach(engine, owner_engine, f, ids)
    second = _confirm_twice(owner_engine, approval_id)
    with _as_owner(engine, f) as (session, actor):
        stored = get_rule(session, f.project, rule_id)
        assert revoke_input_approval(session, f.project, actor, stored, second)
        session.commit()
    # Withdrawing the sheet leaves no older confirmation of it behind.
    assert "mapping" not in _current(owner_engine, f, rule_id).values()

    _off_and_on(engine, owner_engine, f, rule_id)

    assert "mapping" not in _current(owner_engine, f, rule_id).values()
    assert _waiting(engine, f)["sheets"] == []


def test_the_upgrade_does_not_bring_back_a_withdrawn_sheet(owner_engine, world):
    """Before it, withdrawing ended the newest confirmation and left lapsed ones."""
    f, ids, engine = world
    _, rule_id, approval_id = _approve_coach(engine, owner_engine, f, ids)
    second = _confirm_twice(owner_engine, approval_id)
    migration = importlib.import_module("backend.migrations.versions.0973_durable_input_trust")
    with Session(owner_engine) as session:
        session.execute(text("SET LOCAL session_replication_role = replica"))
        session.execute(
            text("UPDATE access_input_approvals SET revoked_at=now() WHERE id=:id"), {"id": second}
        )
        session.commit()
    assert approval_id in _current(owner_engine, f, rule_id)
    given = _grants(owner_engine, f, rule_id)

    with Session(owner_engine) as session:
        for statement in migration._WITHDRAW_LAPSED:
            session.execute(text(statement))
        session.commit()

    assert "mapping" not in _current(owner_engine, f, rule_id).values()
    # It counted for nothing before the upgrade, so nobody's access is withdrawn.
    assert given and _grants(owner_engine, f, rule_id) == given


def test_a_rule_edit_does_not_confirm_a_sheet_that_now_writes_something_else(owner_engine, world):
    f, ids, engine = world
    mapping_id, rule_id, _ = _approve_coach(engine, owner_engine, f, ids)
    _write_something_else(owner_engine, mapping_id)

    _off_and_on(engine, owner_engine, f, rule_id)

    assert "mapping" not in _current(owner_engine, f, rule_id).values()
    [sheet] = _waiting(engine, f)["sheets"]
    assert sheet["mapping_id"] == str(mapping_id)


def test_a_rule_edit_does_not_confirm_a_record_changed_since(engine, owner_engine, access_fixture):
    """The digest a record was confirmed with travels, not a fresh look at the record."""
    f = access_fixture
    _, mapping, revision = _sheet(owner_engine, f)
    rule_id = _governed_people(owner_engine, f, mapping, revision)
    [sheet] = _waiting(engine, f)["sheets"]
    _confirm(engine, owner_engine, f, sheet["key"])
    assert _held(owner_engine, f) == 0
    # An unaccountable write: no person and no confirmed run vouches for it.
    with Session(owner_engine) as session:
        session.execute(text("SET LOCAL session_replication_role = replica"))
        session.execute(
            text(
                'UPDATE entities SET properties=\'{"team":"blue"}\' '
                "WHERE project_id=:p AND canonical_name='Ada'"
            ),
            {"p": f.project},
        )
        session.commit()

    _off_and_on(engine, owner_engine, f, rule_id)
    drain(lambda: Session(owner_engine))

    with Session(owner_engine) as session:
        held = session.scalars(
            text(
                "SELECT e.canonical_name FROM lodge_private.access_record_holds h "
                "JOIN entities e ON e.id=h.target_id WHERE h.project_id=:p"
            ),
            {"p": f.project},
        ).all()
    assert held == ["Ada"]


def test_someone_who_may_not_confirm_a_rule_carries_nothing_by_saving_it(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    _, mapping, revision = _sheet(owner_engine, f)
    rule_id = _governed_people(owner_engine, f, mapping, revision)
    [sheet] = _waiting(engine, f)["sheets"]
    _confirm(engine, owner_engine, f, sheet["key"])
    _save(engine, f, rule_id, enabled=False)
    drain(lambda: Session(owner_engine))
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE access_key_authorities SET may_remove=false WHERE project_id=:p"),
            {"p": f.project},
        )
        session.commit()

    owner = uuid.UUID(f.principal.principal_id)
    with _as_owner(engine, f) as (session, _):
        current = get_rule(session, f.project, rule_id)
        update_rule(
            session,
            f.project,
            Actor(owner, administrator=False),
            rule_id,
            expected_version=current.version,
            enabled=True,
        )
        session.commit()

    assert _current(owner_engine, f, rule_id) == {}


def test_confirming_the_waiting_sheet_releases_the_held_refresh(owner_engine, world):
    f, ids, engine = world
    mapping_id, rule_id, _ = _approve_coach(engine, owner_engine, f, ids)
    _write_something_else(owner_engine, mapping_id)
    _, run_id = _next_sync(owner_engine, f, mapping_id)
    assert _refuse(owner_engine, f, mapping_id, run_id) == rule_id
    [sheet] = _waiting(engine, f)["sheets"]
    assert sheet["updates_paused"] is True
    assert [rule["id"] for rule in sheet["rules"]] == [str(rule_id)]

    assert _confirm(engine, owner_engine, f, sheet["key"]) == {
        "confirmed": 1,
        "not_allowed": [],
        "failed": [],
    }

    with Session(owner_engine) as session:
        run = session.get(TabularOntologyMaterializationRun, run_id)
        mapping = session.get(TabularOntologyMapping, mapping_id)
        assert DETERMINISTIC_FAILURE_OPTION not in run.execution_options
        assert deterministic_failure_hold(run, mapping) is None
        # The sweep refreshes it now rather than after the failure backoff.
        assert released_by_input_approval(run)
    assert _waiting(engine, f)["sheets"] == []


def test_the_upgrade_releases_refreshes_only_the_old_comparison_refused(
    owner_engine, world, monkeypatch
):
    f, ids, engine = world
    mapping_id, rule_id, _ = _approve_coach(engine, owner_engine, f, ids)
    _repin(owner_engine, mapping_id, monkeypatch)
    _, run_id = _next_sync(owner_engine, f, mapping_id)
    with Session(owner_engine) as session:
        run = session.get(TabularOntologyMaterializationRun, run_id)
        run.status = "failed"
        run.execution_options = {
            DETERMINISTIC_FAILURE_OPTION: {
                "kind": UNAPPROVED_ACCESS_INPUT,
                "rule_id": str(rule_id),
            }
        }
        session.commit()
    migration = importlib.import_module("backend.migrations.versions.0973_durable_input_trust")

    with Session(owner_engine) as session:
        for statement in (migration._RESTORED, migration._RELEASE_REFUSED, migration._REAPPLY):
            session.execute(text(statement))
        session.commit()

    with Session(owner_engine) as session:
        assert released_by_input_approval(session.get(TabularOntologyMaterializationRun, run_id))
        assert session.scalar(
            text(
                "SELECT count(*) FROM access_work WHERE rule_id=:r AND kind='rule_apply' "
                "AND status='queued'"
            ),
            {"r": rule_id},
        )


def test_a_rule_reads_the_same_when_only_its_decision_changes(owner_engine, access_fixture):
    from backend.modules.permissions.data_access.rule_trust import reads_of

    rule_id = _governed_people(owner_engine, access_fixture, None, None)
    with Session(owner_engine) as session:
        rule = get_rule(session, access_fixture.project, rule_id).rule

    def chosen(path: tuple[str, ...], value: str):
        condition = FieldPredicate(path=path, operator="equals", values=(value,))
        return rule.model_copy(
            update={"selector": rule.selector.model_copy(update={"conditions": (condition,)})}
        )

    status = ("properties", "status")
    assert reads_of(rule.model_copy(update={"operations": frozenset({"read"})})) == reads_of(rule)
    assert reads_of(chosen(status, "active")) == reads_of(chosen(status, "closed"))
    assert reads_of(chosen(status, "active")) != reads_of(rule)
    assert reads_of(chosen(("entity_type",), "a")) != reads_of(chosen(("entity_type",), "b"))
    region = rule.scopes[0].model_copy(
        update={"values": FieldValues(path=("properties", "region"))}
    )
    assert reads_of(rule.model_copy(update={"scopes": (region,)})) != reads_of(rule)


def test_leaving_out_more_record_types_keeps_every_sheet_confirmed(
    engine, owner_engine, access_fixture
):
    """Approving a change that named two more types asked for 25 sheets again."""
    f = access_fixture
    _, people, revision = _sheet(owner_engine, f)
    rule_id = _governed_people(owner_engine, f, people, revision)

    def leave_out(*types: str) -> None:
        with Session(owner_engine) as session:
            rule = get_rule(session, f.project, rule_id).rule
        condition = FieldPredicate(path=("entity_type",), operator="not_in", values=types)
        selector = rule.selector.model_copy(update={"entity_types": (), "conditions": (condition,)})
        _save(engine, f, rule_id, rule=rule.model_copy(update={"selector": selector}))
        drain(lambda: Session(owner_engine))

    leave_out("invoice")
    with _as_owner(engine, f) as (session, actor):
        stored = get_rule(session, f.project, rule_id)
        approve_mapping_inputs(session, f.project, actor, stored, people, revision)
        session.commit()
    drain(lambda: Session(owner_engine))
    assert "mapping" in _current(owner_engine, f, rule_id).values()

    leave_out("invoice", "touchpoint")
    assert "mapping" in _current(owner_engine, f, rule_id).values()
    assert _waiting(engine, f)["sheets"] == []

    # Taking a type back in reads records nobody confirmed for this rule.
    leave_out("touchpoint")
    assert "mapping" not in _current(owner_engine, f, rule_id).values()
    assert [sheet["mapping_id"] for sheet in _waiting(engine, f)["sheets"]] == [str(people)]
