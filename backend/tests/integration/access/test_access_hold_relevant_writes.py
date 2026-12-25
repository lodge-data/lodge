"""A write holds a record only under the rules whose result for it can change (0925).

A held record is hidden from every reader but its writer until the governance
pass classifies it. Connector syncs rewrite each table's column statistics, so
a constant "source tables are for administrators" rule hid every source table
on every sync. These tests pin that such writes stay visible, and that every
write that can change a requirement (a read field, a selector condition, the
record's type, archival, a new record) is still held.
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    ClassificationScope,
    ConstantValues,
    FieldPredicate,
    FieldValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
    RecordSelector,
)
from backend.tests.integration.access.test_access_new_record_holds import (
    _actor,
    _authorized,
    _entity,
    _run,
)
from backend.tests.integration.access.test_access_new_record_holds import _holds as _held_ids
from backend.tests.integration.access.test_access_rules_engine import _review_rule_inputs
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def _classify(
    session: Session,
    f: AccessFixture,
    name: str,
    kind: AssetKind,
    *,
    entity_types: frozenset[str] = frozenset(),
    conditions: tuple[FieldPredicate, ...] = (),
    values: ConstantValues | FieldValues = ConstantValues(values=("finance",)),
) -> uuid.UUID:
    rule = create_rule(
        session,
        f.project,
        _actor(f),
        name=name,
        rule=ClassificationRule(
            selector=RecordSelector(
                asset_kinds=frozenset({kind}), entity_types=entity_types, conditions=conditions
            ),
            scopes=(ClassificationScope(dimension_id=f.dimension, values=values),),
        ),
    )
    _review_rule_inputs(session, f, rule.id)
    return rule.id


def _grant_finance(session: Session, f: AccessFixture) -> None:
    """The fixture principal holds the `finance` key, so it can read finance records."""
    create_rule(
        session,
        f.project,
        _actor(f),
        name="Finance reader",
        rule=GrantRule(
            selector=PrincipalSelector(
                source="direct", principal_kind="user", principal_id=f.principal.principal_id
            ),
            scopes=(
                GrantScope(dimension_id=f.dimension, values=ConstantValues(values=("finance",))),
            ),
        ),
    )


def _table(f: AccessFixture, name: str) -> DataTable:
    return DataTable(
        project_id=f.project,
        tenant_id=f.tenant,
        display_name=name,
        pg_table_name=f"t_{uuid.uuid4().hex}",
    )


def _holds(session: Session, f: AccessFixture) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """(target, rule) for every hold in the project."""
    return sorted(
        session.execute(
            text(
                "SELECT target_id, rule_id FROM lodge_private.access_record_holds "
                "WHERE project_id=:p"
            ),
            {"p": f.project},
        ).all()
    )


def _visible_tables(engine, f: AccessFixture) -> set[str]:
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        return set(
            session.execute(
                text(
                    "SELECT display_name FROM data_tables "
                    "WHERE project_id=:p AND archived_at IS NULL"
                ),
                {"p": f.project},
            ).scalars()
        )


def _update(session: Session, table: str, record: uuid.UUID, assignments: str, **values) -> None:
    session.execute(
        text(f"UPDATE {table} SET {assignments} WHERE id=:id"), {"id": record, **values}
    )


_KINDS = {"data_tables": "datatable", "entities": "entity"}


def _protected_update(
    session: Session, f: AccessFixture, table: str, record: uuid.UUID, assignments: str
) -> None:
    """Change a rule input, as a writer holding authority over the dimension."""
    with _authorized(session, f, _KINDS[table], [record]):
        _update(session, table, record, assignments)


def _new_transaction(session: Session, f: AccessFixture, table: uuid.UUID) -> uuid.UUID:
    """A committed snapshot of `table`, as each sync writes."""
    transaction = DataTableTransaction(
        datatable_id=table,
        tenant_id=f.tenant,
        transaction_type="snapshot",
        parquet_object_key=f"test/{uuid.uuid4().hex}.parquet",
        idempotency_key=uuid.uuid4().hex,
        committed_at=utcnow(),
        committed_by=uuid.UUID(f.principal.principal_id),
    )
    session.add(transaction)
    session.flush()
    return transaction.id


@pytest.fixture
def source_tables(engine, owner_engine, access_fixture):
    """Two classified tables under a constant "source tables are for finance" rule."""
    f = access_fixture
    with Session(owner_engine) as session:
        tables = [_table(f, "Roster"), _table(f, "Payments")]
        session.add_all(tables)
        session.commit()
        ids = [table.id for table in tables]
        rule = _classify(session, f, "Source tables are for finance", AssetKind.DATATABLE)
        _grant_finance(session, f)
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        assert _holds(session, f) == []
    assert _visible_tables(engine, f) == {"Roster", "Payments"}
    return f, ids, rule


def test_sync_rewrites_under_a_constant_rule_hold_nothing(engine, owner_engine, source_tables):
    """A routine sync: column statistics and the live transaction change, access cannot."""
    f, (roster, payments), _ = source_tables
    with Session(owner_engine) as session:
        for table in (roster, payments):
            _update(
                session,
                "data_tables",
                table,
                "columns=CAST(:columns AS json), updated_at=now()",
                columns=json.dumps([{"name": "athlete", "distinct": 412}]),
            )
            _update(
                session,
                "data_tables",
                table,
                "live_transaction_id=:live",
                live=_new_transaction(session, f, table),
            )
            _update(session, "data_tables", table, "row_count=552, content_hash=md5(id::text)")
        # A rename is content too: the constant rule reads none of it.
        _update(session, "data_tables", roster, "display_name='Roster v2'")
        session.commit()
        assert _holds(session, f) == []
    # Readable right after the commit, before any governance pass.
    assert _visible_tables(engine, f) == {"Roster v2", "Payments"}


def test_new_archived_and_moved_tables_are_still_held(engine, owner_engine, source_tables):
    f, (roster, payments), rule = source_tables
    with Session(owner_engine) as session:
        new = _table(f, "Invoices")
        session.add(new)
        session.flush()
        _protected_update(session, f, "data_tables", roster, "archived_at=now()")
        session.commit()
        assert _holds(session, f) == sorted([(new.id, rule), (roster, rule)])
    _run(owner_engine)
    with Session(owner_engine) as session:
        assert _holds(session, f) == []
    assert _visible_tables(engine, f) == {"Invoices", "Payments"}


def test_a_field_the_rule_reads_still_holds(owner_engine, source_tables):
    """A rule keyed by a table's source path re-holds when the path changes, and only then."""
    f, (roster, _), _ = source_tables
    with Session(owner_engine) as session:
        _update(session, "data_tables", roster, "source_path='sheets/roster'")
        session.commit()
        rule = _classify(
            session,
            f,
            "Tables follow their source",
            AssetKind.DATATABLE,
            values=FieldValues(path=("source_path",), key_prefix="source:"),
        )
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        assert _holds(session, f) == []
        _update(session, "data_tables", roster, "columns=CAST('[]' AS json)")
        session.commit()
        assert _holds(session, f) == []
        _protected_update(session, f, "data_tables", roster, "source_path='sheets/payroll'")
        session.commit()
        assert _holds(session, f) == [(roster, rule)]


def test_selector_conditions_hold_only_when_the_record_enters_or_leaves(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        payroll, other = _table(f, "Payroll"), _table(f, "Other")
        session.add_all([payroll, other])
        session.commit()
        rule = _classify(
            session,
            f,
            "Payroll is for finance",
            AssetKind.DATATABLE,
            conditions=(
                FieldPredicate(path=("display_name",), operator="equals", values=("Payroll",)),
            ),
        )
        session.commit()
        payroll_id, other_id = payroll.id, other.id
    _run(owner_engine)
    with Session(owner_engine) as session:
        assert _holds(session, f) == []
        # Neither side matches: the rule gave no requirement and gives none.
        _protected_update(session, f, "data_tables", other_id, "display_name='Other 2'")
        session.commit()
        assert _holds(session, f) == []
        # Entering the selection.
        _protected_update(session, f, "data_tables", other_id, "display_name='Payroll'")
        # Leaving it: the old requirement must be withdrawn first.
        _protected_update(session, f, "data_tables", payroll_id, "display_name='Payroll (old)'")
        session.commit()
        assert _holds(session, f) == sorted([(other_id, rule), (payroll_id, rule)])
        # A new table only holds when it may match.
        matching = _table(f, "Payroll")
        session.add_all([_table(f, "Unrelated"), matching])
        session.commit()
        assert matching.id in _held_ids(session, f)
        assert len(_held_ids(session, f)) == 3


def test_entity_conditions_skip_rules_that_cannot_select_the_record(owner_engine, access_fixture):
    """Two shapes: a type exclusion list and a source-table condition."""
    f = access_fixture
    raw_source = uuid.uuid4()
    with Session(owner_engine) as session:
        others = _classify(
            session,
            f,
            "Other kinds of records are for finance",
            AssetKind.ENTITY,
            conditions=(
                FieldPredicate(
                    path=("entity_type",), operator="not_in", values=("athlete_record", "person")
                ),
            ),
        )
        raw = _classify(
            session,
            f,
            "Restrict imported raw touchpoints",
            AssetKind.ENTITY,
            entity_types=frozenset({"touchpoint"}),
            conditions=(
                FieldPredicate(path=("source_asset_id",), operator="in", values=(str(raw_source),)),
            ),
        )
        by_property = _classify(
            session,
            f,
            "Rows of the private sheet",
            AssetKind.ENTITY,
            conditions=(
                FieldPredicate(
                    path=("properties", "sheet"), operator="equals", values=("private",)
                ),
            ),
        )
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        athlete = _entity(f, "athlete_record", "A1")
        imported = _entity(f, "touchpoint", "T1", source_asset_id=raw_source)
        manual = _entity(f, "touchpoint", "T2", source_asset_id=uuid.uuid4())
        session.add_all([athlete, imported, manual])
        session.commit()
        # Property conditions are decided by the worker (restricted values are
        # not in the row), so every new record waits for that rule.
        assert _holds(session, f) == sorted(
            [
                (athlete.id, by_property),
                (imported.id, others),
                (imported.id, raw),
                (imported.id, by_property),
                (manual.id, others),
                (manual.id, by_property),
            ]
        )


def test_a_type_change_holds_under_the_old_types_rule(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        rule = _classify(
            session,
            f,
            "Payments are for finance",
            AssetKind.ENTITY,
            entity_types=frozenset({"payment"}),
        )
        payment = _entity(f, "payment", "P1")
        session.add(payment)
        session.commit()
        payment_id = payment.id
    _run(owner_engine)
    with Session(owner_engine) as session:
        assert _holds(session, f) == []
        _protected_update(session, f, "entities", payment_id, "entity_type='note'")
        session.commit()
        assert _holds(session, f) == [(payment_id, rule)]


def test_per_record_rules_hold_only_the_records_they_name(owner_engine, access_fixture):
    """F5Bot's shape: one exact-id rule per record. A write holds one row, a new record none."""
    f = access_fixture
    with Session(owner_engine) as session:
        mentions = [_entity(f, "mention", f"M{index}") for index in range(40)]
        session.add_all(mentions)
        session.commit()
        rules = {
            mention.id: _classify(
                session,
                f,
                f"Subject scope {index}",
                AssetKind.ENTITY,
                entity_types=frozenset({"mention"}),
                conditions=(
                    FieldPredicate(path=("id",), operator="in", values=(str(mention.id),)),
                ),
                values=FieldValues(path=("properties", "url"), key_prefix="subject:"),
            )
            for index, mention in enumerate(mentions)
        }
        session.commit()
        first = mentions[0].id
    _run(owner_engine)
    with Session(owner_engine) as session:
        assert _holds(session, f) == []
        session.add(_entity(f, "mention", "New"))
        session.commit()
        assert _holds(session, f) == []
        _protected_update(
            session,
            f,
            "entities",
            first,
            "properties=jsonb_build_object('url','https://example.test/a')",
        )
        session.commit()
        assert _holds(session, f) == [(first, rules[first])]
