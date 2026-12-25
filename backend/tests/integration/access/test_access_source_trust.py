"""A sheet whose content decides access is confirmed per sheet, in one step.

The project classifies people by the team a sheet ("Roster") writes on them.
Nobody has confirmed that sheet, so its records are hidden. The tests pin that
Lodge names the sheet holding them, that one confirmation releases them, and
that changing the sheet keeps it confirmed when the person changing it could
have confirmed it themselves.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.assets.materializations import AssetMaterialization
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    tabular_relationship_projector_id,
)
from backend.modules.permissions.data_access.admin_writes import authorize_admin_read
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.input_approvals import (
    current_approvals,
    listed_approvals,
)
from backend.modules.permissions.data_access.revision_trust import carry_trust_forward
from backend.modules.permissions.data_access.rule_store import create_rule, get_rule
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    ClassificationScope,
    FieldValues,
    RecordSelector,
    RelatedValues,
    RelationshipStep,
)
from backend.modules.permissions.data_access.source_trust import (
    confirm_sheet,
    held_items,
    waiting_sources,
)
from backend.modules.permissions.data_access.work import enqueue_rule_reapply
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration

RULE = "People by team"


def _run(owner_engine) -> None:
    drain(lambda: Session(owner_engine))


def _owner(f: AccessFixture) -> Actor:
    return Actor(uuid.UUID(f.principal.principal_id), administrator=False)


@contextmanager
def _as(engine, f: AccessFixture, user_id: uuid.UUID):
    """A request-role session acting as one person, as the API runs it."""
    with (
        tenant_scope(f.tenant),
        principal_scope(AccessPrincipal("user", str(user_id))),
        Session(engine) as session,
    ):
        authorize_admin_read(session, f.project, user_id)
        yield session


def _sync(session: Session, f: AccessFixture, table: uuid.UUID) -> uuid.UUID:
    """One synced revision of the sheet: a committed snapshot and its materialization."""
    transaction = DataTableTransaction(
        datatable_id=table,
        tenant_id=f.tenant,
        transaction_type="snapshot",
        parquet_object_key=f"test/roster-{uuid.uuid4().hex}.parquet",
        idempotency_key=uuid.uuid4().hex,
        committed_at=utcnow(),
        committed_by=uuid.UUID(f.principal.principal_id),
    )
    session.add(transaction)
    session.flush()
    revision = AssetMaterialization(
        project_id=f.project,
        tenant_id=f.tenant,
        asset_kind="datatable",
        asset_id=table,
        metadata_json={"transaction_id": str(transaction.id)},
    )
    session.add(revision)
    session.flush()
    return revision.id


def _sheet(owner_engine, f: AccessFixture) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """The Roster sheet, its mapping and one synced revision."""
    with Session(owner_engine) as session:
        table = DataTable(
            project_id=f.project,
            tenant_id=f.tenant,
            display_name="Roster",
            pg_table_name=f"roster_{uuid.uuid4().hex}",
        )
        session.add(table)
        session.flush()
        revision = _sync(session, f, table.id)
        mapping = TabularOntologyMapping(
            project_id=f.project,
            tenant_id=f.tenant,
            datatable_id=table.id,
            name="People from Roster",
            status="active",
            schema_fingerprint="c" * 64,
            mapping_config={"entity_type": "person", "property_mappings": [{"column": "team"}]},
        )
        session.add(mapping)
        session.commit()
        return table.id, mapping.id, revision


def _governed_people(
    owner_engine, f: AccessFixture, mapping: uuid.UUID | None, revision: uuid.UUID | None
):
    """Two people the sheet wrote (or Lodge, without one), and a rule classifying them by team."""
    with Session(owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,"
                "holder_kind,holder_id,may_grant,may_assign,may_remove) "
                "VALUES(:t,:p,:d,'user',:u,true,true,true) ON CONFLICT DO NOTHING"
            ),
            {"t": f.tenant, "p": f.project, "d": f.dimension, "u": f.principal.principal_id},
        )
        session.add_all(
            [
                Entity(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    entity_type="person",
                    canonical_name=name,
                    properties={"team": team},
                    source_mapping_id=mapping,
                    source_materialization_id=revision,
                )
                for name, team in (("Ada", "red"), ("Bo", "blue"))
            ]
        )
        rule = create_rule(
            session,
            f.project,
            Actor(uuid.UUID(f.principal.principal_id), administrator=True),
            name=RULE,
            rule=ClassificationRule(
                selector=RecordSelector(
                    asset_kinds=frozenset({AssetKind.ENTITY}),
                    entity_types=frozenset({"person"}),
                ),
                scopes=(
                    ClassificationScope(
                        dimension_id=f.dimension, values=FieldValues(path=("properties", "team"))
                    ),
                ),
            ),
        )
        session.commit()
        rule_id = rule.id
    _run(owner_engine)
    return rule_id


def _held(owner_engine, f: AccessFixture) -> int:
    with Session(owner_engine) as session:
        return session.scalar(
            text(
                "SELECT count(DISTINCT target_id) FROM lodge_private.access_record_holds "
                "WHERE project_id=:p"
            ),
            {"p": f.project},
        )


def test_hidden_records_name_their_sheet_and_one_confirmation_releases_them(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    _, mapping, revision = _sheet(owner_engine, f)
    rule_id = _governed_people(owner_engine, f, mapping, revision)
    assert _held(owner_engine, f) == 2

    owner = uuid.UUID(f.principal.principal_id)
    with _as(engine, f, owner) as session:
        waiting = waiting_sources(session, f.project, _owner(f))
    assert waiting["hidden"] == 2
    [sheet] = waiting["sheets"]
    assert sheet["name"] == "Roster"
    assert sheet["makes"] == "person"
    assert sheet["mapping_id"] == str(mapping)
    assert sheet["records"] == 2
    assert sheet["state"] == "needs_confirmation"
    assert sheet["can_confirm"] is True
    assert [rule["name"] for rule in sheet["rules"]] == [RULE]
    with Session(owner_engine) as session:
        people = list(
            session.scalars(
                text("SELECT id FROM entities WHERE project_id=:p ORDER BY id"), {"p": f.project}
            )
        )
    stranger = uuid.uuid4()
    with _as(engine, f, owner) as session:
        # Pages say "hidden until confirmed" for these instead of "not found".
        assert (
            sorted(held_items(session, f.project, AssetKind.ENTITY, [*people, stranger])) == people
        )

    # Someone who may read access but not change it is told to ask.
    with _as(engine, f, owner) as session:
        assert waiting_sources(session, f.project, None)["sheets"][0]["can_confirm"] is False

    with _as(engine, f, owner) as session:
        result = confirm_sheet(session, f.project, _owner(f), sheet["key"])
        session.commit()
    assert result == {"confirmed": 1, "not_allowed": [], "failed": []}

    # A second press while it is being confirmed asks for nothing more.
    with _as(engine, f, owner) as session:
        assert waiting_sources(session, f.project, _owner(f))["sheets"][0]["state"] == "confirming"
        assert confirm_sheet(session, f.project, _owner(f), sheet["key"])["confirmed"] == 0
        session.rollback()

    _run(owner_engine)
    assert _held(owner_engine, f) == 0
    with _as(engine, f, owner) as session:
        assert waiting_sources(session, f.project, _owner(f)) == {
            "hidden": 0,
            "checking": 0,
            "sheets": [],
        }
    with Session(owner_engine) as session:
        assert current_approvals(session, get_rule(session, f.project, rule_id))
    with _as(engine, f, owner) as session:
        assert held_items(session, f.project, AssetKind.ENTITY, people) == []


def test_the_person_who_may_confirm_a_sheet_sees_which_records_it_holds(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    _, mapping, revision = _sheet(owner_engine, f)
    _governed_people(owner_engine, f, mapping, revision)
    with Session(owner_engine) as session:
        ada = session.scalar(
            text("SELECT id FROM entities WHERE project_id=:p AND canonical_name='Ada'"),
            {"p": f.project},
        )
        team = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="team",
            canonical_name="Red team",
        )
        session.add(team)
        session.flush()
        session.add(
            EntityRelationship(
                tenant_id=f.tenant,
                project_id=f.project,
                from_entity_id=ada,
                to_entity_id=team.id,
                relationship_type="member_of",
            )
        )
        session.commit()

    owner = uuid.UUID(f.principal.principal_id)
    with _as(engine, f, owner) as session:
        [sheet] = waiting_sources(session, f.project, _owner(f))["sheets"]
    held = sorted(sheet["held"], key=lambda record: record["name"])
    assert [(r["name"], r["kind"], r["type"]) for r in held] == [
        ("Ada", "entity", "person"),
        ("Bo", "entity", "person"),
    ]
    assert all(r["added_at"] and r["changed_at"] for r in held)
    # Whose record it is: the linked record the person may read is named.
    assert (held[0]["linked"], held[0]["linked_total"]) == (["Red team"], 1)
    assert (held[1]["linked"], held[1]["linked_total"]) == ([], 0)

    # Someone who may not confirm it learns how many, never which.
    with _as(engine, f, owner) as session:
        [sheet] = waiting_sources(session, f.project, None)["sheets"]
    assert sheet["records"] == 2
    assert sheet["held"] is None


def test_confirming_a_sheet_releases_records_its_earlier_syncs_wrote(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    table, mapping, first = _sheet(owner_engine, f)
    _governed_people(owner_engine, f, mapping, first)
    # The sheet synced again since; the people still carry the first sync.
    with Session(owner_engine) as session:
        latest = _sync(session, f, table)
        session.commit()
    assert latest != first
    owner = uuid.UUID(f.principal.principal_id)
    with _as(engine, f, owner) as session:
        key = waiting_sources(session, f.project, _owner(f))["sheets"][0]["key"]
        assert confirm_sheet(session, f.project, _owner(f), key)["confirmed"] == 1
        session.commit()
    with Session(owner_engine) as session:
        # The confirmation names the latest sync, which wrote none of them.
        assert (
            session.scalar(
                text("SELECT materialization_id FROM access_input_approvals WHERE mapping_id=:m"),
                {"m": mapping},
            )
            == latest
        )
    _run(owner_engine)
    assert _held(owner_engine, f) == 0


def _confirmed_but_held(engine, owner_engine, f: AccessFixture):
    """A completed sheet approval whose records lack evidence and stay held.

    That is what a confirmation that attested a single sync left behind.
    """
    _, mapping, revision = _sheet(owner_engine, f)
    rule_id = _governed_people(owner_engine, f, mapping, revision)
    owner = uuid.UUID(f.principal.principal_id)
    with _as(engine, f, owner) as session:
        key = waiting_sources(session, f.project, _owner(f))["sheets"][0]["key"]
        confirm_sheet(session, f.project, _owner(f), key)
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        approval, completed = session.execute(
            text("SELECT id,completed_at FROM access_input_approvals WHERE mapping_id=:m"),
            {"m": mapping},
        ).one()
        session.execute(
            text("DELETE FROM lodge_private.access_input_evidence WHERE rule_id=:r"),
            {"r": rule_id},
        )
        stored = get_rule(session, f.project, rule_id)
        enqueue_rule_reapply(session, f.project, rule_id, owner, stored.kind)
        session.commit()
    _run(owner_engine)
    assert _held(owner_engine, f) == 2
    return approval, completed


def _migration(name: str) -> str:
    return (Path(__file__).resolve().parents[3] / "migrations/sql" / name).read_text()


def _rechecks(owner_engine, approval: uuid.UUID) -> list:
    with Session(owner_engine) as session:
        return session.execute(
            text(
                "SELECT status,result FROM access_work WHERE kind='input_approve' "
                "AND payload->>'approval_id'=:a AND payload ? 'reattest' ORDER BY created_at"
            ),
            {"a": str(approval)},
        ).all()


def test_sheets_confirmed_before_whole_sheet_attestation_are_rechecked(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    approval, completed = _confirmed_but_held(engine, owner_engine, f)
    with Session(owner_engine) as session:
        session.execute(text(_migration("0893_access_reattest_sheets.sql")))
        # A second run while one is queued adds nothing.
        session.execute(text(_migration("0893_access_reattest_sheets.sql")))
        session.commit()
    _run(owner_engine)
    assert _held(owner_engine, f) == 0
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text("SELECT completed_at FROM access_input_approvals WHERE id=:a"),
                {"a": approval},
            )
            == completed
        )
    [job] = _rechecks(owner_engine, approval)
    assert job.status == "succeeded"
    assert job.result["reattested"] is True


def test_a_recheck_an_older_worker_skipped_runs_again(engine, owner_engine, access_fixture):
    f = access_fixture
    approval, _ = _confirmed_but_held(engine, owner_engine, f)
    with Session(owner_engine) as session:
        # What a worker without re-checks returned: done, nothing attested.
        session.execute(
            text(
                "INSERT INTO access_work(tenant_id,project_id,kind,payload,requested_by,"
                "status,result,finished_at) SELECT tenant_id,project_id,'input_approve',"
                "jsonb_build_object('approval_id',id,'reattest',true),actor_id,'succeeded',"
                "jsonb_build_object('approved',true,'scanned',0),now() "
                "FROM access_input_approvals WHERE id=:a"
            ),
            {"a": approval},
        )
        session.execute(text(_migration("0894_access_reattest_rerun.sql")))
        session.commit()
    _run(owner_engine)
    assert _held(owner_engine, f) == 0
    assert [job.result.get("reattested") for job in _rechecks(owner_engine, approval)] == [
        None,
        True,
    ]
    with Session(owner_engine) as session:
        # Once re-checked by the current worker, it is not queued again.
        session.execute(text(_migration("0894_access_reattest_rerun.sql")))
        session.commit()
    assert len(_rechecks(owner_engine, approval)) == 2


def _people_by_sheet_team(owner_engine, f: AccessFixture, mapping: uuid.UUID, revision):
    """A person and a team the sheet wrote, the sheet's join between them, and a
    rule classifying people by their team's name through that join."""
    projector = tabular_relationship_projector_id(mapping)
    with Session(owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,"
                "holder_kind,holder_id,may_grant,may_assign,may_remove) "
                "VALUES(:t,:p,:d,'user',:u,true,true,true) ON CONFLICT DO NOTHING"
            ),
            {"t": f.tenant, "p": f.project, "d": f.dimension, "u": f.principal.principal_id},
        )
        person, team = (
            Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type=kind,
                canonical_name=name,
                source_mapping_id=mapping,
                source_materialization_id=revision,
            )
            for kind, name in (("person", "Ada"), ("team", "red"))
        )
        session.add_all([person, team])
        session.flush()
        edge = EntityRelationship(
            tenant_id=f.tenant,
            project_id=f.project,
            from_entity_id=person.id,
            to_entity_id=team.id,
            relationship_type="member_of",
        )
        run = OntologyProjectionRun(
            tenant_id=f.tenant,
            project_id=f.project,
            source_asset_kind="datatable",
            source_asset_id=session.get(TabularOntologyMapping, mapping).datatable_id,
            projector_id=projector,
            write_scope=projector,
            metadata_json={"mapping_id": str(mapping)},
        )
        session.add_all([edge, run])
        session.flush()
        session.add(
            OntologyRelationshipContribution(
                tenant_id=f.tenant,
                project_id=f.project,
                source_asset_kind="datatable",
                source_asset_id=run.source_asset_id,
                contribution_key=f"row-{edge.id}",
                relationship_type="member_of",
                from_entity_id=person.id,
                to_entity_id=team.id,
                relationship_id=edge.id,
                projection_run_id=run.id,
                projector_id=projector,
                write_scope=projector,
            )
        )
        rule = create_rule(
            session,
            f.project,
            Actor(uuid.UUID(f.principal.principal_id), administrator=True),
            name="People by their team",
            rule=ClassificationRule(
                selector=RecordSelector(
                    asset_kinds=frozenset({AssetKind.ENTITY}),
                    entity_types=frozenset({"person"}),
                ),
                scopes=(
                    ClassificationScope(
                        dimension_id=f.dimension,
                        values=RelatedValues(
                            path=(
                                RelationshipStep(
                                    relationship_type="member_of", direction="outgoing"
                                ),
                            ),
                            value=FieldValues(path=("canonical_name",)),
                        ),
                    ),
                ),
            ),
        )
        session.commit()
        return rule.id, edge.id


def test_sheets_confirmed_before_they_vouched_for_their_links_are_rechecked(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    _, mapping, revision = _sheet(owner_engine, f)
    rule_id, edge = _people_by_sheet_team(owner_engine, f, mapping, revision)
    _run(owner_engine)
    owner = uuid.UUID(f.principal.principal_id)
    with _as(engine, f, owner) as session:
        key = waiting_sources(session, f.project, _owner(f))["sheets"][0]["key"]
        confirm_sheet(session, f.project, _owner(f), key)
        session.commit()
    _run(owner_engine)
    assert _held(owner_engine, f) == 0
    with Session(owner_engine) as session:
        approval = session.scalar(
            text("SELECT id FROM access_input_approvals WHERE mapping_id=:m"), {"m": mapping}
        )
        # What a confirmation left before it vouched for links: the person and
        # team carry evidence, the sheet's join does not, so the person is held.
        session.execute(
            text(
                "DELETE FROM lodge_private.access_input_evidence WHERE rule_id=:r "
                "AND target_kind='relationship' AND target_id=:e"
            ),
            {"r": rule_id, "e": edge},
        )
        # An earlier re-check by an older worker finished without scanning links.
        session.execute(
            text(
                "INSERT INTO access_work(tenant_id,project_id,kind,payload,requested_by,"
                "status,result,finished_at) SELECT tenant_id,project_id,'input_approve',"
                "jsonb_build_object('approval_id',id,'reattest',true),actor_id,'succeeded',"
                "jsonb_build_object('reattested',true),now() "
                "FROM access_input_approvals WHERE id=:a"
            ),
            {"a": approval},
        )
        stored = get_rule(session, f.project, rule_id)
        enqueue_rule_reapply(session, f.project, rule_id, owner, stored.kind)
        session.commit()
    _run(owner_engine)
    assert _held(owner_engine, f) == 1

    with Session(owner_engine) as session:
        session.execute(text(_migration("0896_access_reattest_links.sql")))
        # A second run while one is queued adds nothing.
        session.execute(text(_migration("0896_access_reattest_links.sql")))
        session.commit()
    assert [job.status for job in _rechecks(owner_engine, approval)] == ["succeeded", "queued"]
    _run(owner_engine)
    assert _held(owner_engine, f) == 0
    with Session(owner_engine) as session:
        assert session.scalar(
            text(
                "SELECT count(*) FROM lodge_private.access_input_evidence WHERE rule_id=:r "
                "AND target_kind='relationship' AND target_id=:e"
            ),
            {"r": rule_id, "e": edge},
        )
        # A rule that reads no relationships is not re-checked.
        session.execute(
            text("UPDATE access_rules SET watch_kinds=ARRAY['entity'] WHERE id=:r"),
            {"r": rule_id},
        )
        session.execute(text(_migration("0896_access_reattest_links.sql")))
        session.commit()
    assert len(_rechecks(owner_engine, approval)) == 2


def test_a_recheck_leaves_a_withdrawn_confirmation_alone(engine, owner_engine, access_fixture):
    f = access_fixture
    _, mapping, revision = _sheet(owner_engine, f)
    _governed_people(owner_engine, f, mapping, revision)
    owner = uuid.UUID(f.principal.principal_id)
    with _as(engine, f, owner) as session:
        key = waiting_sources(session, f.project, _owner(f))["sheets"][0]["key"]
        confirm_sheet(session, f.project, _owner(f), key)
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        session.execute(text(_migration("0893_access_reattest_sheets.sql")))
        session.execute(
            text("UPDATE access_input_approvals SET revoked_at=now() WHERE mapping_id=:m"),
            {"m": mapping},
        )
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        status, result = session.execute(
            text(
                "SELECT status,result FROM access_work WHERE kind='input_approve' "
                "AND payload ? 'reattest'"
                " AND project_id=:p"
            ),
            {"p": f.project},
        ).one()
    assert status == "succeeded"
    assert result == {"stale": True, "scanned": 0}


def test_records_held_before_sheets_were_recorded_are_rechecked_and_named(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    _, mapping, revision = _sheet(owner_engine, f)
    _governed_people(owner_engine, f, mapping, revision)
    with Session(owner_engine) as session:
        # Holds as migration 0890 found them: no sheet recorded.
        session.execute(
            text("DELETE FROM lodge_private.access_hold_sources WHERE project_id=:p"),
            {"p": f.project},
        )
        session.commit()
    owner = uuid.UUID(f.principal.principal_id)
    with _as(engine, f, owner) as session:
        assert waiting_sources(session, f.project, _owner(f))["sheets"] == []
    with Session(owner_engine) as session:
        session.execute(text(_migration("0892_access_hold_sheet_backfill.sql")))
        # Running it twice queues nothing more.
        session.execute(text(_migration("0892_access_hold_sheet_backfill.sql")))
        session.commit()
        queued = session.scalar(
            text(
                "SELECT count(*) FROM access_work WHERE project_id=:p AND kind='record' "
                "AND status='queued'"
            ),
            {"p": f.project},
        )
    assert queued == 2
    _run(owner_engine)
    assert _held(owner_engine, f) == 2
    with _as(engine, f, owner) as session:
        waiting = waiting_sources(session, f.project, _owner(f))
    assert waiting["checking"] == 0
    assert [sheet["mapping_id"] for sheet in waiting["sheets"]] == [str(mapping)]


def test_records_added_in_lodge_after_a_confirmation_ask_for_a_new_one(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    _governed_people(owner_engine, f, None, None)
    owner = uuid.UUID(f.principal.principal_id)
    with _as(engine, f, owner) as session:
        [sheet] = waiting_sources(session, f.project, _owner(f))["sheets"]
        assert sheet["edited_in_lodge"] is True
        assert sheet["types"] == [{"type": "person", "records": 2}]
        assert confirm_sheet(session, f.project, _owner(f), sheet["key"])["confirmed"] == 1
        session.commit()
    _run(owner_engine)
    assert _held(owner_engine, f) == 0

    # Someone adds a person in Lodge after that confirmation.
    with Session(owner_engine) as session:
        session.add(
            Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="person",
                canonical_name="Cy",
                properties={"team": "red"},
            )
        )
        session.commit()
    _run(owner_engine)
    assert _held(owner_engine, f) == 1
    with _as(engine, f, owner) as session:
        [sheet] = waiting_sources(session, f.project, _owner(f))["sheets"]
        # The earlier confirmation still counts, but it never covered this
        # person, so the card asks again rather than saying it is releasing.
        assert sheet["state"] == "needs_confirmation"
        assert sheet["can_confirm"] is True
        assert sheet["types"] == [{"type": "person", "records": 1}]
        assert confirm_sheet(session, f.project, _owner(f), sheet["key"])["confirmed"] == 1
        session.commit()
    with _as(engine, f, owner) as session:
        assert waiting_sources(session, f.project, _owner(f))["sheets"][0]["state"] == "confirming"
    _run(owner_engine)
    assert _held(owner_engine, f) == 0


def test_confirming_a_sheet_does_not_wait_for_a_running_rule_pass(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    _, mapping, revision = _sheet(owner_engine, f)
    rule_id = _governed_people(owner_engine, f, mapping, revision)
    owner = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as pass_session:
        # What a rule pass holds for its whole run.
        pass_session.execute(
            text("SELECT 1 FROM access_rules WHERE id=:r FOR UPDATE"), {"r": rule_id}
        )
        with _as(engine, f, owner) as session:
            session.execute(text("SET LOCAL lock_timeout = '2s'"))
            waiting = waiting_sources(session, f.project, _owner(f))
            result = confirm_sheet(session, f.project, _owner(f), waiting["sheets"][0]["key"])
            session.commit()
        pass_session.rollback()
    assert result["confirmed"] == 1


def _new_version(owner_engine, f: AccessFixture, table: uuid.UUID, old: uuid.UUID) -> uuid.UUID:
    """Someone changed the sheet's mapping: the old row is retired and a new one is active."""
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE tabular_ontology_mappings SET status='superseded' WHERE id=:m"),
            {"m": old},
        )
        mapping = TabularOntologyMapping(
            project_id=f.project,
            tenant_id=f.tenant,
            datatable_id=table,
            name="People from Roster",
            status="active",
            version=2,
            schema_fingerprint="c" * 64,
            mapping_config={
                "entity_type": "person",
                "property_mappings": [{"column": "team"}, {"column": "nickname"}],
            },
        )
        session.add(mapping)
        session.commit()
        return mapping.id


def test_changing_a_sheet_keeps_it_confirmed_when_the_editor_could_confirm_it(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    table, mapping, revision = _sheet(owner_engine, f)
    rule_id = _governed_people(owner_engine, f, mapping, revision)
    owner = uuid.UUID(f.principal.principal_id)
    with _as(engine, f, owner) as session:
        key = waiting_sources(session, f.project, _owner(f))["sheets"][0]["key"]
        confirm_sheet(session, f.project, _owner(f), key)
        session.commit()
    _run(owner_engine)

    successor = _new_version(owner_engine, f, table, mapping)
    with _as(engine, f, owner) as session:
        carried = carry_trust_forward(
            session, f.project, Actor(owner, administrator=True), successor, [mapping]
        )
        session.commit()
    assert carried == {"carried": 1, "waiting": 0}
    _run(owner_engine)
    with Session(owner_engine) as session:
        approvals = current_approvals(session, get_rule(session, f.project, rule_id))
        sheets = session.scalars(
            text("SELECT mapping_id FROM access_input_approvals WHERE id=ANY(:ids)"),
            {"ids": approvals},
        ).all()
        listed = {
            row["mapping_id"]: row["sheet_changed"]
            for row in listed_approvals(session, f.project, rule_id)
        }
    assert successor in sheets
    # The rule's page says the old confirmation no longer counts.
    assert listed == {mapping: True, successor: False}


def test_an_editor_who_cannot_confirm_leaves_the_changed_sheet_waiting(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    table, mapping, revision = _sheet(owner_engine, f)
    _governed_people(owner_engine, f, mapping, revision)
    owner = uuid.UUID(f.principal.principal_id)
    with _as(engine, f, owner) as session:
        key = waiting_sources(session, f.project, _owner(f))["sheets"][0]["key"]
        confirm_sheet(session, f.project, _owner(f), key)
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        editor = User(
            tenant_id=f.tenant, email=f"{uuid.uuid4().hex}@example.test", display_name="Ed"
        )
        session.add(editor)
        session.commit()
        editor_id = editor.id

    successor = _new_version(owner_engine, f, table, mapping)
    with _as(engine, f, editor_id) as session:
        carried = carry_trust_forward(
            session, f.project, Actor(editor_id, administrator=False), successor, [mapping]
        )
        session.commit()
    assert carried == {"carried": 0, "waiting": 0}
    with Session(owner_engine) as session:
        assert not session.scalar(
            text("SELECT count(*) FROM access_input_approvals WHERE mapping_id=:m"),
            {"m": successor},
        )


class _HoldGauges(NamedTuple):
    held: float
    oldest: float
    review_held: float
    review_oldest: float


def _hold_gauges(owner_engine) -> _HoldGauges:
    """One hold-loop pass; the worker-wait and review-wait gauges it exports."""
    from backend.workers import access_hold_loop

    assert access_hold_loop.run_pass(owner_engine, lambda: True)
    return _HoldGauges(
        access_hold_loop.HELD_RECORDS._value.get(),
        access_hold_loop.OLDEST_HOLD_SECONDS._value.get(),
        access_hold_loop.REVIEW_HELD_RECORDS._value.get(),
        access_hold_loop.OLDEST_REVIEW_HOLD_SECONDS._value.get(),
    )


FOUR_DAYS = 345600


def test_records_waiting_on_a_sheet_review_are_not_reported_as_waiting_on_a_worker(
    engine, owner_engine, access_fixture
):
    """Changed sheets that hold records must not page "stuck worker".

    Classification kept those holds on purpose, so the worker-stuck gauges
    leave them out and their own gauges say a person has to re-approve the
    sheet. Once a re-approval is being applied, a worker owes the release and
    the records page again if it stalls. The gauges cover every tenant, so
    the test compares passes, not totals.
    """
    f = access_fixture
    _, mapping, revision = _sheet(owner_engine, f)
    rule_id = _governed_people(owner_engine, f, mapping, revision)
    owner = uuid.UUID(f.principal.principal_id)
    with _as(engine, f, owner) as session:
        [sheet] = waiting_sources(session, f.project, _owner(f))["sheets"]
    assert sheet["records"] == 2 and sheet["state"] == "needs_confirmation"
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE lodge_private.access_record_holds "
                f"SET created_at = now() - interval '{FOUR_DAYS} seconds' WHERE project_id=:p"
            ),
            {"p": f.project},
        )

    # Arrange done: nothing but a person can release these.
    waiting = _hold_gauges(owner_engine)
    assert waiting.review_held >= 2
    assert waiting.review_oldest >= FOUR_DAYS
    assert waiting.oldest < FOUR_DAYS

    # An approver's re-approval queues the rule's pass: a worker owes the release now.
    with Session(owner_engine) as session:
        enqueue_rule_reapply(
            session, f.project, rule_id, owner, get_rule(session, f.project, rule_id).kind
        )
        session.commit()
    releasing = _hold_gauges(owner_engine)
    assert releasing.held == waiting.held + 2
    assert releasing.review_held == waiting.review_held - 2
    assert releasing.oldest >= FOUR_DAYS

    # The pass runs and the records stay held (nobody re-approved): back to review-wait.
    _run(owner_engine)
    assert _held(owner_engine, f) == 2
    settled = _hold_gauges(owner_engine)
    assert settled.held == waiting.held
    assert settled.review_held == waiting.review_held
