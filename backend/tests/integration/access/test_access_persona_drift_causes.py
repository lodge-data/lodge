"""A persona check names the change that moved access, traced to the sync, row or link.

Uses the coaching world of ``test_access_persona_checks``: Theo is linked to
Coach T, who manages Athlete 1, so Theo's persona opens Athlete 1. A sync of
the coaching sheet then drops the row that made that link.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ops.audit_log import record_event
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.permissions.access_changes import operations as ops
from backend.modules.permissions.access_changes.model import Person
from backend.modules.permissions.data_access.admin_writes import authorize_admin_transaction
from backend.modules.permissions.data_access.rule_store import StoredRule, definition_of
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    ClassificationScope,
    RecordIdentity,
    RecordSelector,
    RelatedValues,
    RelationshipStep,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.permissions.view_as import (
    checks,
    drift_causes,
    drift_evidence,
    drift_paths,
    holds,
)
from backend.tests.integration.access.test_access_change_sets import (
    _as_person,
    _decide,
    _draft,
    _preview,
    _run,
)
from backend.tests.integration.access.test_access_change_sets import world as world  # noqa: F401
from backend.tests.integration.access.test_access_persona_checks import (
    _admin,
    _check,
    _link_second_athlete,
    _state,
)
from backend.tests.integration.access.test_access_persona_checks import (  # noqa: F401
    ask_about_every_change as ask_about_every_change,
)
from backend.tests.integration.access.test_access_persona_checks import (  # noqa: F401
    checked as checked,
)
from backend.tests.integration.access.test_access_persona_checks import (  # noqa: F401
    confirm_at_once as confirm_at_once,
)
from backend.tests.integration.access.test_access_rules_engine import _review_rule_inputs
from backend.tests.integration.access.test_access_view_as import coached as coached  # noqa: F401
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401

ROW = "42"


def _sync(owner_engine, f) -> tuple[uuid.UUID, uuid.UUID]:
    """The coaching sheet, its mapping, and the run that is syncing it now."""
    with Session(owner_engine) as session:
        table = DataTable(
            project_id=f.project,
            tenant_id=f.tenant,
            display_name="Coaching roster",
            pg_table_name=f"t_{uuid.uuid4().hex}",
        )
        session.add(table)
        session.flush()
        mapping = TabularOntologyMapping(
            project_id=f.project,
            tenant_id=f.tenant,
            datatable_id=table.id,
            version=1,
            status="active",
            name="Coach (Coaching roster)",
            schema_fingerprint="roster",
            mapping_config={
                "entity_type": "coach",
                "relationship_mappings": [{"relationship_type": "manages"}],
            },
        )
        session.add(mapping)
        session.flush()
        now = utcnow()
        run = TabularOntologyMaterializationRun(
            project_id=f.project,
            tenant_id=f.tenant,
            datatable_id=table.id,
            mapping_id=mapping.id,
            schema_fingerprint="roster",
            status="completed",
            started_at=now - timedelta(seconds=30),
            completed_at=now + timedelta(minutes=5),
        )
        session.add(run)
        session.commit()
        return mapping.id, run.id


def _manages_link(owner_engine, f, ids, athlete: int = 0) -> uuid.UUID:
    with Session(owner_engine) as session:
        return session.execute(
            text(
                "SELECT id FROM entity_relationships WHERE project_id=:p "
                "AND from_entity_id=:c AND to_entity_id=:a AND relationship_type='manages'"
            ),
            {"p": f.project, "c": ids["coach"], "a": ids["athletes"][athlete]},
        ).scalar_one()


def _as_sync(engine, f, links: list[uuid.UUID], statement: str, params: dict) -> None:
    """Write links the way an authorized sync does."""
    with _as_person(engine, f) as session:
        authorize_admin_transaction(
            session,
            f.project,
            _admin(f),
            operation="grant_inputs",
            targets=[f"relationship:{link}" for link in links],
        )
        session.execute(text(statement), {"id": links[0], **params})
        session.commit()


def _sheet_drops_row(engine, owner_engine, f, ids, mapping_id: uuid.UUID) -> None:
    """The link carries the row that made it; the sync then deletes it with the row."""
    link = _manages_link(owner_engine, f, ids)
    _as_sync(
        engine,
        f,
        [link],
        "UPDATE entity_relationships SET properties = CAST(:props AS json) WHERE id=:id",
        {"props": f'{{"_tabular": {{"mapping_id": "{mapping_id}", "row_key": "{ROW}"}}}}'},
    )
    _run(owner_engine)
    _as_sync(engine, f, [link], "DELETE FROM entity_relationships WHERE id=:id", {})
    _run(owner_engine)


def _now(owner_engine):
    with Session(owner_engine) as session:
        return session.execute(text("SELECT clock_timestamp()")).scalar_one()


def _evidence(owner_engine, f, change: str, since=None) -> list:
    """Evidence of one kind, written after ``since`` when given.

    The fixtures' own role setup withdraws and re-grants rule grants, which is
    recorded too, so a test names the moment its own action starts.
    """
    with Session(owner_engine) as session:
        return session.execute(
            text(
                "SELECT * FROM lodge_private.access_change_evidence WHERE project_id=:p "
                "AND change=:c AND (CAST(:since AS timestamptz) IS NULL OR observed_at > :since) "
                "ORDER BY observed_at"
            ),
            {"p": f.project, "c": change, "since": since},
        ).all()


def test_a_sync_that_drops_a_link_is_named_as_why_access_was_lost(engine, owner_engine, checked):
    f, ids, named = checked
    mapping_id, run_id = _sync(owner_engine, f)

    _sheet_drops_row(engine, owner_engine, f, ids, mapping_id)

    state = _state(owner_engine, f)
    [moved] = state.result["drift"]
    athlete = ids["athletes"][0]
    assert moved["persona_id"] == named["coach"] and moved["lost"] == [athlete]
    explained = moved["explanations"][athlete]
    cause = explained["cause"]
    assert cause["kind"] == "link_removed", explained
    assert cause["by"] == "Sync of Coaching roster"
    assert cause["text"] == f"Removed the link Coach T manages Athlete 1 (row {ROW})"
    assert cause["source"]["run_id"] == str(run_id)
    assert cause["source"]["row_key"] == ROW
    # What opens the athlete, in words, what the coach manages, and the gap.
    wanted = [item for group in explained["requires"] for item in group["any_of"]]
    assert {"kind": "relation", "text": "People who manage Athlete 1"} in wanted, wanted
    holds = explained["holds"]
    assert [group["verb"] for group in holds["held"]] == ["manages"], holds
    assert "Athlete 1" not in holds["held"][0]["names"], holds
    assert {"kind": "miss", "text": "Doesn't manage Athlete 1", "record_id": None} in holds[
        "lines"
    ], holds
    # The baseline was accepted after the ledger began, so the window is fully recorded.
    assert explained["recorded_from"] is None


def test_a_check_finishes_when_a_field_a_rule_reads_was_also_written(
    engine, owner_engine, checked, monkeypatch
):
    f, ids, _ = checked
    mapping_id, _ = _sync(owner_engine, f)
    athlete = ids["athletes"][0]
    monkeypatch.setattr(drift_causes, "rule_fields", lambda _rules: {"school"})
    read = drift_evidence.values_written
    written: list[drift_evidence.Evidence] = []

    def values_written(*args):
        found = read(*args)
        written.extend(found)
        return found

    monkeypatch.setattr(drift_evidence, "values_written", values_written)
    with Session(owner_engine) as session:
        session.add(
            OntologyPropertyProvenance(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_id=uuid.UUID(athlete),
                property_name="school",
                value_fingerprint="0" * 64,
                value_type="string",
                source_kind="tabular",
                source_id=mapping_id,
                mapping_id=mapping_id,
                # Later than the passing check that accepts access again below.
                created_at=utcnow() + timedelta(minutes=1),
                updated_at=utcnow() + timedelta(minutes=1),
            )
        )
        session.commit()

    _sheet_drops_row(engine, owner_engine, f, ids, mapping_id)

    assert {item.name for item in written} == {"school"}
    [moved] = _state(owner_engine, f).result["drift"]
    assert moved["lost"] == [athlete]
    assert moved["explanations"][athlete]["cause"]["kind"] == "link_removed"


def test_a_sync_rewriting_a_value_is_not_reported_as_changing_it(owner_engine, checked):
    f, ids, _ = checked
    mapping_id, _ = _sync(owner_engine, f)
    athlete = uuid.UUID(ids["athletes"][0])
    since = utcnow()

    def written(session: Session) -> set[str | None]:
        found = drift_evidence.values_written(
            session, f.project, {athlete}, {"school", "region", "sport", "tier"}, since
        )
        return {item.name for item in found}

    with Session(owner_engine) as session:
        later = since + timedelta(minutes=1)
        for name, mapping, created, changed in (
            ("school", mapping_id, since - timedelta(days=30), None),
            ("region", mapping_id, later, None),
            ("sport", mapping_id, since - timedelta(days=30), later),
            ("tier", None, since - timedelta(days=30), None),
        ):
            session.add(
                OntologyPropertyProvenance(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    entity_id=athlete,
                    property_name=name,
                    value_fingerprint="0" * 64,
                    value_type="string",
                    source_kind="tabular" if mapping else "user",
                    source_id=mapping or uuid.uuid4(),
                    mapping_id=mapping,
                    created_at=created,
                    value_changed_at=changed,
                    updated_at=since + timedelta(minutes=1),
                )
            )
        session.commit()
        # Rewritten by a later run: nothing says it changed. Newly given, given
        # another value, or written by a person: it did.
        assert written(session) == {"region", "sport", "tier"}


def _rule_following(relationship_type: str) -> StoredRule:
    now = utcnow()
    return StoredRule(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        kind="classification",
        name="Agreements open to the person's manager",
        enabled=True,
        rule=ClassificationRule(
            selector=RecordSelector(asset_kinds=frozenset({"entity"})),
            scopes=(
                ClassificationScope(
                    dimension_id=uuid.uuid4(),
                    values=RelatedValues(
                        path=(
                            RelationshipStep(
                                relationship_type=relationship_type, direction="outgoing"
                            ),
                        ),
                        value=RecordIdentity(),
                    ),
                ),
            ),
        ),
        managed_for=None,
        version=1,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


@pytest.mark.parametrize(
    ("followed", "named"),
    [("agreement_for_person", "link_removed"), ("manages", "value_changed")],
)
def test_the_change_the_rules_read_is_named_before_another(followed: str, named: str) -> None:
    now = utcnow()
    record, person = uuid.uuid4(), uuid.uuid4()
    link = drift_evidence.Evidence(
        change="link_removed",
        at=now,
        record_ids=(record, person),
        relationship_type="agreement_for_person",
        from_id=record,
        to_id=person,
    )
    value = drift_evidence.Evidence(
        change="value_changed", at=now, record_ids=(record,), name="vertical"
    )
    rule = _rule_following(followed)
    context = drift_causes.Context(
        names=None,  # type: ignore[arg-type]
        rules={rule.id: rule},
        key_records={},
        found=drift_evidence.Found(since=now, ended=[link], values=[value]),
        record_names={},
    )
    subject = drift_causes.Subject(
        name="Lena",
        person=Person(kind="persona", principal_id="lena", name="Lena"),
        principal=None,
        linked=frozenset(),
    )

    # Nothing says for sure that either moved it, so it is only the likeliest.
    assert drift_causes.explain_lost(str(record), subject, None, context) == (None, [])
    cause = drift_causes.guess(str(record), subject, None, False, context)

    assert cause is not None
    assert cause.change == named


def test_the_ended_link_and_grant_are_kept_as_evidence(engine, owner_engine, checked):
    f, ids, _ = checked
    mapping_id, _ = _sync(owner_engine, f)
    start = _now(owner_engine)

    _sheet_drops_row(engine, owner_engine, f, ids, mapping_id)

    [link] = _evidence(owner_engine, f, "link_removed")
    assert (link.from_id, link.to_id) == (ids["coach"], uuid.UUID(ids["athletes"][0]))
    assert link.relationship_type == "manages"
    assert link.source == {"mapping_id": str(mapping_id), "row_key": ROW}
    removed = _evidence(owner_engine, f, "grant_removed", start)
    assert [row.principal for row in removed] == [f"user:{ids['theo']}"]


def test_refreshing_unchanged_grants_records_no_removal(owner_engine, checked):
    f, ids, _ = checked
    start = _now(owner_engine)
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE entities SET canonical_name = 'Coach Taylor' WHERE id=:id"),
            {"id": ids["coach"]},
        )
        session.commit()

    _run(owner_engine)

    assert _evidence(owner_engine, f, "grant_removed", start) == []


def test_a_new_link_is_named_as_why_access_was_gained(engine, owner_engine, checked):
    f, ids, _ = checked

    _link_second_athlete(engine, f, ids)
    _run(owner_engine)

    [moved] = _state(owner_engine, f).result["drift"]
    cause = moved["explanations"][ids["athletes"][1]]["cause"]
    assert cause["kind"] == "link_added", cause
    assert cause["text"] == "Linked Coach T manages Athlete 2"


def test_a_bundled_link_that_a_row_no_longer_lists_is_kept_as_evidence(
    engine, owner_engine, checked
):
    f, ids, _ = checked
    mapping_id, _ = _sync(owner_engine, f)
    kept, dropped = uuid.uuid4(), uuid.uuid4()
    first, second = (uuid.UUID(value) for value in ids["athletes"][:2])
    key = {"m": mapping_id, "r": ROW}
    _as_sync(
        engine,
        f,
        [kept, dropped],
        "INSERT INTO tabular_relationship_bundles (branch_scope_id, bundle_id, "
        "created_at, updated_at, tenant_id, project_id, mapping_id, source_entity_id, "
        "row_key, chunk_ordinal, relationship_ids, target_entity_ids, evidence_ids, "
        "mapping_ordinals, valid_from_values, valid_to_values) VALUES ("
        "'00000000-0000-0000-0000-000000000000', gen_random_uuid(), now(), now(), :t, "
        ":p, :m, :c, :r, 0, ARRAY[CAST(:k AS uuid), CAST(:d AS uuid)], "
        "ARRAY[CAST(:a1 AS uuid), CAST(:a2 AS uuid)], "
        "ARRAY[gen_random_uuid(), gen_random_uuid()], ARRAY[0, 0]::smallint[], "
        "ARRAY[NULL, NULL]::timestamptz[], ARRAY[NULL, NULL]::timestamptz[])",
        {
            **key,
            "t": f.tenant,
            "p": f.project,
            "c": ids["coach"],
            "k": kept,
            "d": dropped,
            "a1": first,
            "a2": second,
        },
    )
    _as_sync(
        engine,
        f,
        [kept, dropped],
        "UPDATE tabular_relationship_bundles SET relationship_ids = ARRAY[CAST(:k AS uuid)], "
        "target_entity_ids = ARRAY[CAST(:a1 AS uuid)], evidence_ids = "
        "ARRAY[gen_random_uuid()], mapping_ordinals = ARRAY[0]::smallint[], "
        "valid_from_values = ARRAY[NULL]::timestamptz[], "
        "valid_to_values = ARRAY[NULL]::timestamptz[] WHERE mapping_id=:m AND row_key=:r",
        {**key, "k": kept, "a1": first},
    )
    after_update = _evidence(owner_engine, f, "link_removed")
    _as_sync(
        engine,
        f,
        [kept],
        "DELETE FROM tabular_relationship_bundles WHERE mapping_id=:m AND row_key=:r",
        key,
    )
    after_delete = _evidence(owner_engine, f, "link_removed")

    assert [(row.relationship_id, row.to_id) for row in after_update] == [(dropped, second)]
    assert after_update[0].relationship_type == "manages"
    assert after_update[0].source == {"mapping_id": str(mapping_id), "row_key": ROW}
    assert [row.relationship_id for row in after_delete] == [dropped, kept]


@pytest.fixture
def held(monkeypatch):
    """Records the check finds on hold, as while an input their rule reads is not confirmed."""
    ids: set[str] = set()
    real = checks.database_visible

    def visible(*args):
        found = real(*args)
        found.held.update(ids)
        return found

    monkeypatch.setattr(checks, "database_visible", visible)
    return ids


def test_a_change_made_while_a_record_was_held_is_still_named(engine, owner_engine, checked, held):
    """Checks that pass while a record is held must not move the search past what changed it."""
    f, ids, _ = checked
    athlete = ids["athletes"][1]
    held.add(athlete)
    _link_second_athlete(engine, f, ids)
    _run(owner_engine)
    for _ in range(2):
        assert _check(owner_engine, f).result["drift"] == []

    held.clear()
    [moved] = _check(owner_engine, f).result["drift"]

    assert moved["gained"] == [athlete]
    explained = moved["explanations"][athlete]
    assert explained["cause"] is not None, explained
    assert explained["cause"]["text"] == "Linked Coach T manages Athlete 2"
    assert explained["moved_by_data"]


def _entity(owner_engine, f, kind: str, name: str) -> uuid.UUID:
    with Session(owner_engine) as session:
        entity = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type=kind, canonical_name=name
        )
        session.add(entity)
        session.commit()
        return entity.id


def _link(engine, f, start: uuid.UUID, end: uuid.UUID, kind: str) -> uuid.UUID:
    link = uuid.uuid4()
    _as_sync(
        engine,
        f,
        [link],
        "INSERT INTO entity_relationships (id, project_id, tenant_id, from_entity_id, "
        "to_entity_id, relationship_type, properties, review_status, created_at, updated_at) "
        "VALUES (:id, :p, :t, :a, :b, :kind, '{}', 'accepted', now(), now())",
        {"p": f.project, "t": f.tenant, "a": start, "b": end, "kind": kind},
    )
    return link


def test_a_record_made_since_is_named_as_new(engine, owner_engine, checked):
    f, ids, named = checked
    athlete = _entity(owner_engine, f, "athlete", "Athlete 4")
    _run(owner_engine)

    drifted = {item["persona_id"]: item for item in _state(owner_engine, f).result["drift"]}
    # Theo, who opened some athletes, is not asked about a new one they do not open.
    assert named["coach"] not in drifted, drifted
    for item in drifted.values():
        cause = item["explanations"][str(athlete)]["cause"]
        assert (cause["kind"], cause["text"]) == ("record_added", "Added Athlete 4 (athlete)")


PATH = (
    RelationshipStep(relationship_type="billed_to", direction="incoming"),
    RelationshipStep(relationship_type="invoice_for", direction="outgoing"),
)


def _followed(owner_engine, f, record: uuid.UUID, since) -> drift_paths.FollowedLinks:
    with Session(owner_engine) as session:
        return drift_paths.follow(session, f.project, [PATH], {record}, since)


def test_a_link_through_another_record_is_found(engine, owner_engine, checked):
    """An organization opens to an athlete's managers through the invoice between them."""
    f, ids, _ = checked
    athlete = uuid.UUID(ids["athletes"][0])
    company = _entity(owner_engine, f, "organization", "Cafe")
    invoice = _entity(owner_engine, f, "invoice", "Invoice 7")
    billed = _link(engine, f, invoice, company, "billed_to")
    start = _now(owner_engine)
    _link(engine, f, invoice, athlete, "invoice_for")

    made = _followed(owner_engine, f, company, start)
    assert made.reached(company) == {company, invoice, athlete}
    moved = made.moved(company, athlete, ended=False, certain=True)
    assert moved is not None and (moved.from_id, moved.to_id) == (invoice, athlete)
    # Neither what was there before, nor another athlete.
    assert made.moved(company, athlete, ended=True) is None
    assert made.moved(company, uuid.UUID(ids["athletes"][1]), ended=False) is None

    start = _now(owner_engine)
    _as_sync(engine, f, [billed], "DELETE FROM entity_relationships WHERE id=:id", {})
    ended = _followed(owner_engine, f, company, start)
    moved = ended.moved(company, athlete, ended=True)
    assert moved is not None and (moved.from_id, moved.to_id) == (invoice, company)

    # Made again: a sync rewrote it, so nothing ended and nothing is new.
    _link(engine, f, invoice, company, "billed_to")
    rewritten = _followed(owner_engine, f, company, start)
    assert rewritten.moved(company, athlete, ended=True) is None
    assert rewritten.moved(company, athlete, ended=False) is None


def test_an_archived_record_on_the_way_is_found() -> None:
    company, invoice, athlete = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    now = utcnow()

    def link(start: uuid.UUID, reaches: uuid.UUID) -> drift_paths.Link:
        standing = drift_evidence.Evidence("link_added", now - timedelta(days=30))
        return drift_paths.Link(start, reaches, standing, moved=False)

    archived = drift_evidence.Evidence("record_archived", now, (invoice,), name="Invoice 7")
    billed, billed_for = ("billed_to", "incoming"), ("invoice_for", "outgoing")
    followed = drift_paths.FollowedLinks(
        paths=((billed, billed_for),),
        links={
            billed: {company: [link(company, invoice)]},
            billed_for: {invoice: [link(invoice, athlete)]},
        },
        archived={invoice: archived},
    )

    assert followed.moved(company, athlete, ended=True) is archived
    assert followed.within(now, None).moved(company, athlete, ended=True) is None


def _subject(keys: tuple[uuid.UUID, ...] = ()) -> drift_causes.Subject:
    return drift_causes.Subject(
        name="Lena",
        person=Person(
            kind="persona", principal_id="lena", name="Lena", keys=dict.fromkeys(keys, "")
        ),
        principal=None,
        linked=frozenset(),
    )


def _requires(*keys: uuid.UUID) -> AccessRequirements:
    return AccessRequirements(frozenset({ScopeRequirement(uuid.UUID(int=1), frozenset(keys))}))


def test_only_an_earlier_change_that_flipped_this_persona_explains_it() -> None:
    record, basketball, finance = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    now = utcnow()

    def changed(days: int, before: AccessRequirements) -> drift_evidence.Evidence:
        return drift_evidence.Evidence(
            "requirement_changed", now - timedelta(days=days), (record,), before=before
        )

    flip = changed(5, _requires(basketball, finance))
    later = changed(2, _requires(finance))
    lena, closed = _subject((basketball,)), _requires(finance)

    assert drift_causes.flipped(lena, closed, False, [flip, later]) is flip
    # It made no difference to somebody who never held the key, or who still opens it.
    assert drift_causes.flipped(_subject(), closed, False, [flip, later]) is None
    assert drift_causes.flipped(lena, _requires(basketball), False, [flip, later]) is None


def test_what_changed_a_requirement_is_named_instead_of_the_requirement() -> None:
    record, basketball, finance = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    now = utcnow()
    changed = drift_evidence.Evidence(
        "requirement_changed", now, (record,), before=_requires(basketball)
    )
    value = drift_evidence.Evidence(
        "value_changed", now - timedelta(minutes=5), (record,), name="vertical"
    )
    after = drift_evidence.Evidence(
        "value_changed", now + timedelta(hours=1), (record,), name="stage"
    )

    def cause(**found):
        context = drift_causes.Context(
            names=None,  # type: ignore[arg-type]
            rules={},
            key_records={},
            found=drift_evidence.Found(since=now - timedelta(days=1), ended=[changed], **found),
            record_names={},
        )
        subject = _subject((basketball,))
        return drift_causes.explain_lost(str(record), subject, _requires(finance), context)[0]

    # What was written after the requirement changed cannot have changed it.
    assert cause(values=[value, after]) is value
    assert cause(values=[after]) is changed


def test_a_later_rule_edit_is_named_before_an_earlier_value() -> None:
    record, basketball = uuid.uuid4(), uuid.uuid4()
    now = utcnow()
    before = _requires(basketball)
    changed = drift_evidence.Evidence("requirement_changed", now, (record,), before=before)
    value = drift_evidence.Evidence("value_changed", now - timedelta(hours=2), (record,))
    edit = drift_evidence.Evidence("updated", now - timedelta(hours=1))
    found = drift_evidence.Found(
        since=now - timedelta(days=1), ended=[changed], values=[value], rule_edits=[edit]
    )
    context = drift_causes.Context(None, {}, {}, found, {})  # type: ignore[arg-type]

    lost = drift_causes.explain_lost(str(record), _subject((basketball,)), _requires(), context)
    assert lost[0] is edit


def test_a_new_record_is_named_as_new_until_something_happens_to_it() -> None:
    record, basketball = uuid.uuid4(), uuid.uuid4()
    now = utcnow()
    made = drift_evidence.Evidence("record_added", now - timedelta(hours=3), (record,))
    first = drift_evidence.Evidence(
        "requirement_changed", now - timedelta(hours=2), (record,), before=_requires(basketball)
    )
    value = drift_evidence.Evidence("value_changed", now - timedelta(hours=2), (record,))

    def cause(**found):
        evidence = drift_evidence.Found(
            since=now - timedelta(days=1), added=[made], ended=[first], **found
        )
        context = drift_causes.Context(None, {}, {}, evidence, {})  # type: ignore[arg-type]
        subject = _subject((basketball,))
        return drift_causes.explain_lost(str(record), subject, _requires(), context)[0]

    assert cause() is made
    assert cause(values=[value]) is value


def test_a_link_made_before_the_window_and_written_again_in_it_is_not_certain() -> None:
    company, invoice = uuid.uuid4(), uuid.uuid4()
    now = utcnow()
    step = ("billed_to", "incoming")
    written = drift_evidence.Evidence("link_added", now, (invoice, company), rewritten=True)
    made = now - timedelta(days=2)
    link = drift_paths.Link(company, invoice, written, moved=True, created=made)
    links = drift_paths.FollowedLinks(((step,),), {step: {company: [link]}})

    whole = links.within(now - timedelta(days=3), None).moved(company, None, False, certain=True)
    assert whole is not None and whole.at == made
    narrow = links.within(now - timedelta(days=1), None)
    assert narrow.moved(company, None, False, certain=True) is None
    assert narrow.moved(company, None, False) is written


def test_each_held_record_keeps_the_start_its_search_had() -> None:
    first = {"as_of": "2026-01-01"}
    second = {"as_of": "2026-01-02", "held_from": holds.held_from(first, {"a"})}
    third = {"as_of": "2026-01-03", "held_from": holds.held_from(second, {"a", "b"})}
    starts = [holds.start_of(third, rid) for rid in "abc"]
    assert starts == ["2026-01-01", "2026-01-02", "2026-01-03"]
    assert holds.held_from(third, set()) == {}
    many = {"a", *(str(n) for n in range(holds.MOST_HELD))}
    whole = {"as_of": "2026-01-04", "held_from": holds.held_from(third, many)}
    assert len(whole["held_from"]) == 1 and holds.start_of(whole, "c") == "2026-01-01"


def test_a_renamed_persona_is_not_an_edit_of_who_it_stands_for(owner_engine, checked) -> None:
    f, ids, named = checked
    start = _now(owner_engine)
    coach = named["coach"]
    with Session(owner_engine) as session:
        for name, stands_for in (("Coach", "a"), ("Coach T", "a"), ("Coach T", "b")):
            record_event(
                session=session,
                event_type="access.persona.updated",
                target_type="access_persona",
                target_id=coach,
                details={"project_id": str(f.project), "name": name, "subject_id": stands_for},
            )
            session.commit()
        edits = drift_evidence.persona_edits(session, f.project, start)
    # The first on record, which nothing can be compared with, and the last.
    assert [str(edit.source_id) for edit in edits] == [coach, coach]


def test_a_company_opened_through_a_new_invoice_names_the_invoice(engine, owner_engine, checked):
    """The whole check, with a rule that reads a company's athletes through its invoices."""
    f, ids, named = checked
    companies = [_entity(owner_engine, f, "organization", name) for name in ("Cafe", "Other")]
    invoices = [_entity(owner_engine, f, "invoice", name) for name in ("Invoice 7", "Invoice 8")]
    first, second = (uuid.UUID(value) for value in ids["athletes"][:2])
    _link(engine, f, invoices[0], companies[0], "billed_to")
    _link(engine, f, invoices[1], companies[1], "billed_to")
    _link(engine, f, invoices[0], second, "invoice_for")
    _link(engine, f, invoices[1], first, "invoice_for")
    rule = ClassificationRule(
        selector=RecordSelector(
            asset_kinds=frozenset({"entity"}), entity_types=frozenset({"organization"})
        ),
        scopes=(
            ClassificationScope(
                dimension_id=f.dimension, values=RelatedValues(path=PATH, value=RecordIdentity())
            ),
        ),
    )
    create = ops.CreateRule(name="Companies open to managers", definition=definition_of(rule))
    change_id, _ = _draft(engine, f, [create], key="companies", title="Companies")
    _preview(owner_engine, f, change_id)
    _decide(engine, owner_engine, f, change_id, "approve")
    _run(owner_engine)
    athletes, companies_open = (
        _check(owner_engine, f).baseline[named["coach"]][f"entity:{kind}"]["ids"]
        for kind in ("athlete", "organization")
    )
    assert (athletes, companies_open) == ([str(first)], [str(companies[1])])

    start = _now(owner_engine)
    # Nobody has confirmed the new invoice, so the company is held and nothing moves yet.
    invoice = _entity(owner_engine, f, "invoice", "Invoice 9")
    _link(engine, f, invoice, companies[0], "billed_to")
    _link(engine, f, invoice, first, "invoice_for")
    _run(owner_engine)
    for _ in range(2):
        state = _check(owner_engine, f)
        assert state.result["records_on_hold"] == 1 and state.result["drift"] == []

    with Session(owner_engine) as session:
        for rule_id in session.scalars(
            text("SELECT id FROM access_rules WHERE project_id=:p AND kind='classification'"),
            {"p": f.project},
        ).all():
            _review_rule_inputs(session, f, rule_id)
        session.commit()
    _run(owner_engine)

    # What the pass did to the company is recorded, though it set the column through a trigger.
    [changed] = [
        row
        for row in _evidence(owner_engine, f, "requirement_changed", start)
        if row.record_ids == [companies[0]]
    ]
    assert len(changed.before_requirement["scopes"][0]["acceptable_keys"]) == 1

    [moved] = _check(owner_engine, f).result["drift"]
    assert moved["gained"] == [str(companies[0])]
    explained = moved["explanations"][str(companies[0])]
    assert explained["cause"]["text"] == "Linked Invoice 9 is invoice for Athlete 1", explained
    assert explained["moved_by_data"]
    # Without the start the search had before the hold, only when it moved is left to name.
    with Session(owner_engine) as session:
        state = checks._state(session, f.project, lock=True)
        snapshot = state.baseline[named["coach"]]["entity:organization"]
        assert snapshot["held_from"][str(companies[0])] < snapshot["as_of"]
        confirmed = drift_evidence.inputs_confirmed(session, f.project, {companies[0]}, start)
        # Once for each rule whose inputs were confirmed.
        assert {(item.record_ids, item.actor) for item in confirmed} == {
            ((companies[0],), f"user:{_admin(f)}")
        }
        narrow = {**snapshot, "held_from": {}}
        mine = {**state.baseline[named["coach"]], "entity:organization": narrow}
        state.baseline = {**state.baseline, named["coach"]: mine}
        session.commit()
    [moved] = _check(owner_engine, f).result["drift"]
    explained = moved["explanations"][str(companies[0])]
    assert explained["cause"]["text"] == "Cafe changed what opens it: Athlete 1 (athlete)"
    assert not explained["moved_by_data"]
