"""Retained payload bindings are checked without source reads or output writes."""

from copy import deepcopy

import pytest
from sqlmodel import select

from backend.models.tables.tabular_materialization_scratch import (
    TabularMaterializationPreparedRow,
    TabularMaterializationRunEntity,
)
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.projection.materialization_baseline import _as_utc
from backend.modules.ontology.tabular_mapping.bounded_recovery_plan import enqueue_bounded_recovery
from backend.modules.ontology.tabular_mapping.materialization.keys import _identity_filter_key
from backend.modules.ontology.tabular_mapping.materialization.recovery_checkpoint import (
    read_retained_binding_page,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_store import (
    PREPARED_TIME_SERIES_SHADOWS,
)
from backend.tests.integration.pipelines.test_bounded_recovery_admission import seed

pytestmark = pytest.mark.integration


def prepared(session, project, monkeypatch):
    args, checkpoint, preparation = seed(session, project, monkeypatch)
    run = enqueue_bounded_recovery(session, **args)
    plan = run.execution_options["bounded_recovery"]
    contribution = session.exec(
        select(EntityTabularContribution).where(
            EntityTabularContribution.mapping_id == args["mapping"].id
        )
    ).one()
    contribution.source_columns = dict(contribution.identity_values)
    contribution.source_transaction_id = args["table"].live_transaction_id
    payload = TabularMaterializationPreparedRow(
        run_id=checkpoint.id,
        generation=preparation.generation,
        ordinal=0,
        payload={**contribution.source_columns, PREPARED_TIME_SERIES_SHADOWS: {"score": 3}},
    )
    ledger = TabularMaterializationRunEntity(
        run_id=checkpoint.id,
        generation=plan["scratch_generation"],
        ordinal=0,
        entity_id=contribution.entity_id,
        contribution_id=contribution.id,
        row_key=contribution.row_key,
        identity_filter=contribution.identity_values,
        identity_filter_key=_identity_filter_key(contribution.identity_values),
        is_new=False,
        changed=False,
        property_purged=False,
        compiled_existing=True,
    )
    session.add_all([contribution, payload, ledger])
    session.commit()
    session.refresh(contribution)
    session.refresh(payload)
    session.refresh(ledger)
    return (
        dict(
            mapping=args["mapping"],
            table=args["table"],
            plan=plan,
            start_ordinal=0,
            check_cancel=lambda: None,
        ),
        contribution,
        payload,
        ledger,
    )


def test_page_preserves_outputs_and_handles_terminal_cursor(db_session, project, monkeypatch):
    args, contribution, _, _ = prepared(db_session, project, monkeypatch)
    before = deepcopy(contribution.model_dump())
    page = read_retained_binding_page(db_session, **args)
    assert page.complete and page.next_ordinal == 1 and len(page.rows) == 1
    assert _as_utc(page.rows[0]["contribution_revision"]) == _as_utc(contribution.updated_at)
    assert contribution.model_dump() == before
    assert not db_session.dirty
    final = read_retained_binding_page(db_session, **{**args, "start_ordinal": 1})
    assert final.complete and final.rows == ()


@pytest.mark.parametrize(
    "damage",
    [
        "payload",
        "source_values",
        "missing_payload",
        "missing_ledger",
        "extra_payload",
        "extra_ledger",
        "changed",
        "identity_key",
        "source",
        "generation",
        "scope",
    ],
)
def test_page_rejects_incomplete_or_changed_retained_output(
    db_session, project, monkeypatch, damage
):
    args, contribution, payload, ledger = prepared(db_session, project, monkeypatch)
    if damage == "payload":
        payload.payload = contribution.source_columns
        db_session.add(payload)
    elif damage == "source_values":
        contribution.source_columns = {"changed": 1}
        db_session.add(contribution)
    elif damage.startswith("missing_"):
        db_session.delete(payload if damage == "missing_payload" else ledger)
    elif damage.startswith("extra_"):
        obj = payload if damage == "extra_payload" else ledger
        db_session.add(type(obj)(**{**obj.model_dump(), "ordinal": 1}))
    elif damage == "changed":
        ledger.changed = True
        db_session.add(ledger)
    elif damage == "identity_key":
        ledger.identity_filter_key = "wrong"
        db_session.add(ledger)
    elif damage == "source":
        args["table"].live_transaction_id = None
        db_session.add(args["table"])
    elif damage == "generation":
        args["plan"] = {**args["plan"], "prepared_generation": str(contribution.id)}
    elif damage == "scope":
        contribution.tenant_id = None
        db_session.add(contribution)
    db_session.commit()
    with pytest.raises(ValueError):
        read_retained_binding_page(db_session, **args)


def test_cancel_before_any_database_read(db_session):
    def cancel():
        raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        read_retained_binding_page(
            db_session, mapping=None, table=None, plan={}, start_ordinal=0, check_cancel=cancel
        )


def test_page_refreshes_source_changed_by_another_transaction(db_session, project, monkeypatch):
    from sqlalchemy import text
    from sqlmodel import Session

    args, _, _, _ = prepared(db_session, project, monkeypatch)
    table = args["table"]
    old_source = table.live_transaction_id
    with Session(db_session.get_bind()) as other:
        other.execute(
            text("UPDATE data_tables SET live_transaction_id=NULL WHERE id=:id"), {"id": table.id}
        )
        other.commit()
    assert table.live_transaction_id == old_source
    with pytest.raises(ValueError, match="inputs differ"):
        read_retained_binding_page(db_session, **args)


@pytest.mark.parametrize(
    "argument,value",
    [
        ("page_size", 0),
        ("page_size", 2001),
        ("page_size", True),
        ("start_ordinal", -1),
        ("check_cancel", None),
    ],
)
def test_invalid_bounds_fail_before_database_read(db_session, argument, value):
    args = dict(mapping=None, table=None, plan={}, start_ordinal=0, check_cancel=lambda: None)
    args[argument] = value
    with pytest.raises(ValueError, match="bounded page"):
        read_retained_binding_page(db_session, **args)


def test_duplicate_entity_in_later_page_is_rejected(db_session, project, monkeypatch):
    from backend.models.tables.tabular_ontology import (
        TabularMaterializationPreparationCursor,
        TabularMaterializationRunCursor,
    )

    args, _, payload, ledger = prepared(db_session, project, monkeypatch)
    preparation = db_session.get(TabularMaterializationPreparationCursor, ledger.run_id)
    cursor = db_session.get(TabularMaterializationRunCursor, ledger.run_id)
    preparation.prepared_row_count = cursor.rows_committed = 2
    db_session.add_all(
        [
            preparation,
            cursor,
            TabularMaterializationPreparedRow(**{**payload.model_dump(), "ordinal": 1}),
            TabularMaterializationRunEntity(**{**ledger.model_dump(), "ordinal": 1}),
        ]
    )
    db_session.commit()
    args["plan"] = {**args["plan"], "prepared_rows": 2}
    first = read_retained_binding_page(db_session, **args, page_size=1)
    assert first.next_ordinal == 1 and not first.complete
    with pytest.raises(ValueError, match="ordinal 1"):
        read_retained_binding_page(db_session, **{**args, "start_ordinal": 1}, page_size=1)
