"""Input selection completes before writes and remains deterministic across retries."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pyarrow as pa
import pytest

from backend.core.tables.storage.tiered_read import TieredRowStream
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import input_plan, selected_source
from backend.modules.ontology.tabular_mapping.materialization.keys import _safe_row_key


class Changes:
    def __init__(self, *, before=(), after=(), pure_append=False):
        self.before = list(before)
        self.after = list(after)
        self.pure_append = pure_append
        self.inserted_rows = len(after)
        self.deleted_rows = len(before)
        self.downloaded_bytes = 20
        self.decoded_data_rows = len(before) + len(after)
        self.schema_acquisition_bytes = 0
        self.arrow_schema = pa.schema([("identity", pa.string()), ("value", pa.int64())])

    def iter_batches(self):
        for kind, rows in (("delete", self.before), ("insert", self.after)):
            if rows:
                yield SimpleNamespace(kind=kind, rows=rows)


@pytest.fixture
def plan(monkeypatch):
    # Exercise real SQLite/Parquet selection; isolate its admission allocator,
    # which has its own disk-pressure tests, from this planner unit suite.
    monkeypatch.setattr(
        selected_source,
        "reserve_scratch",
        lambda *_a, **_k: SimpleNamespace(
            limit_bytes=64 * 1024 * 1024,
            release=lambda: None,
        ),
    )
    monkeypatch.setattr(input_plan, "ExactChanges", Changes)
    session = MagicMock()
    session.get_bind.return_value.dialect.name = "postgresql"
    mapping = SimpleNamespace(
        id=uuid.uuid4(), project_id=uuid.uuid4(), tenant_id=uuid.uuid4(), project_branch_id=None
    )
    table = SimpleNamespace(id=uuid.uuid4(), storage_format=STORAGE_FORMAT_ICEBERG)
    baseline = SimpleNamespace(id=uuid.uuid4(), source_transaction_id=uuid.uuid4())
    run = SimpleNamespace(id=uuid.uuid4(), source_transaction_id=uuid.uuid4(), execution_options={})
    validation = MappingValidation(
        entity_type="example",
        identity_columns=["identity"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
        aggregation="row_per_entity",
    )
    state = SimpleNamespace(
        changes=Changes(), current=[], full_opens=0, change_opens=0, prior=False, checks=0
    )
    monkeypatch.setattr(input_plan, "certified_incremental_baseline", lambda *_a, **_k: baseline)
    monkeypatch.setattr(input_plan, "_has_prior_identities", lambda *_a: state.prior)

    @contextmanager
    def changes(*_a, **_k):
        state.change_opens += 1
        yield state.changes

    @contextmanager
    def full(*_a, **kwargs):
        assert kwargs["transaction_id"] == run.source_transaction_id
        state.full_opens += 1
        table = pa.Table.from_pylist(state.current, schema=state.changes.arrow_schema)
        yield TieredRowStream(
            columns=table.column_names,
            source="test",
            row_count=len(state.current),
            iter_batches=lambda: iter([state.current]),
            iter_arrow_columns=lambda columns: iter([table.select(columns)]),
        )

    monkeypatch.setattr(input_plan, "open_transaction_changes", changes)
    monkeypatch.setattr(input_plan, "open_row_stream", full)

    def check():
        state.checks += 1

    def open_plan():
        return input_plan.open_materialization_input(
            session,
            run=run,
            mapping=mapping,
            datatable=table,
            validation=validation,
            check=check,
            include_inferred_relationships=False,
        )

    def key(identity):
        return _safe_row_key(
            datatable_id=table.id, validation=validation, row={"identity": identity}
        )

    return SimpleNamespace(state=state, run=run, baseline=baseline, open=open_plan, key=key)


def rows(stream):
    return [row for batch in stream.iter_batches() for row in batch]


def test_identity_update_selects_before_and_after_groups_and_seeds_deleted_keys(plan):
    plan.state.changes = Changes(
        before=[{"identity": "old", "value": 1}], after=[{"identity": "new", "value": 2}]
    )
    plan.state.current = [
        {"identity": "old", "value": 9},
        {"identity": "new", "value": 2},
        {"identity": "unaffected", "value": 3},
    ]
    with plan.open() as chosen:
        assert rows(chosen.stream) == plan.state.current[:2]
        scratch = MagicMock(run_id=uuid.uuid4(), generation=uuid.uuid4())
        chosen.seed_scope(scratch)
        keys = {key for call in scratch.write_keys.call_args_list for key in call.args[1]}
        assert keys == {plan.key("old"), plan.key("new")}
    assert plan.state.full_opens == 1
    assert plan.run.execution_options["input_delta"]["selection_mode"] == "affected_identities"


def test_new_identity_append_never_opens_full_snapshot(plan):
    plan.state.changes = Changes(
        after=[{"identity": "new", "value": 1}, {"identity": "new", "value": 2}], pure_append=True
    )
    with plan.open() as chosen:
        assert rows(chosen.stream) == plan.state.changes.after
        assert chosen.stream.row_count == 2
    assert plan.state.full_opens == 0
    assert plan.run.execution_options["input_delta"]["selection_mode"] == "new_identities"
    assert plan.state.checks > 0


def test_append_to_existing_identity_includes_all_current_observations(plan):
    plan.state.prior = True
    plan.state.changes = Changes(after=[{"identity": "same", "value": 2}], pure_append=True)
    plan.state.current = [
        {"identity": "same", "value": 1},
        {"identity": "other", "value": 8},
        {"identity": "same", "value": 2},
    ]
    with plan.open() as chosen:
        assert rows(chosen.stream) == [plan.state.current[0], plan.state.current[2]]
    assert plan.state.full_opens == 1


def test_deleted_identity_with_no_survivors_remains_in_affected_scope(plan):
    plan.state.changes = Changes(before=[{"identity": "deleted", "value": 1}])
    plan.state.current = [{"identity": "unaffected", "value": 2}]
    with plan.open() as chosen:
        assert rows(chosen.stream) == []
        assert list(chosen.selected.key_batches()) == [[plan.key("deleted")]]
    assert plan.run.execution_options["input_delta"]["deleted_source_rows"] == 1


@pytest.mark.parametrize("identity", [None, ""])
def test_blank_identity_falls_back_before_yielding_any_selected_input(plan, identity):
    plan.state.changes = Changes(after=[{"identity": identity, "value": 1}], pure_append=True)
    plan.state.current = plan.state.changes.after
    with plan.open() as chosen:
        assert chosen.selected is None
        assert rows(chosen.stream) == plan.state.current
    assert plan.state.full_opens == 1
    assert plan.run.execution_options["input_delta"]["reason"] == "changed_row_has_invalid_identity"


def test_consumer_capacity_failure_propagates_without_full_fallback(plan):
    plan.state.changes = Changes(after=[{"identity": "new", "value": 1}], pure_append=True)
    with pytest.raises(selected_source.SelectedSourceCapacityError, match="consumer failed"):
        with plan.open() as chosen:
            assert rows(chosen.stream) == plan.state.changes.after
            raise selected_source.SelectedSourceCapacityError("consumer failed")
    assert plan.state.full_opens == 0
    assert plan.run.execution_options["input_delta"]["selection_mode"] == "new_identities"


@pytest.mark.parametrize("mode,prior", [("new_identities", True), ("affected_identities", False)])
def test_retry_preserves_saved_selection_mode_despite_changed_prior_output(plan, mode, prior):
    plan.state.prior = prior
    plan.state.changes = Changes(after=[{"identity": "same", "value": 2}], pure_append=True)
    plan.state.current = [{"identity": "same", "value": 1}, {"identity": "same", "value": 2}]
    plan.run.execution_options = {
        "input_delta": {
            "baseline_run_id": str(plan.baseline.id),
            "from_transaction_id": str(plan.baseline.source_transaction_id),
            "to_transaction_id": str(plan.run.source_transaction_id),
            "selection_mode": mode,
        }
    }
    with plan.open() as chosen:
        assert rows(chosen.stream) == (
            plan.state.changes.after if mode == "new_identities" else plan.state.current
        )
    assert plan.run.execution_options["input_delta"]["selection_mode"] == mode
    assert plan.state.full_opens == (0 if mode == "new_identities" else 1)


def test_retry_preserves_saved_full_reconciliation_without_reselecting_delta(plan):
    plan.state.changes = Changes(after=[{"identity": "new", "value": 1}], pure_append=True)
    plan.state.current = [{"identity": "old", "value": 0}, *plan.state.changes.after]
    plan.run.execution_options = {
        "input_delta": {
            "selection_mode": "full",
            "reason": "affected_input_exceeds_scratch_capacity",
        }
    }
    with plan.open() as chosen:
        assert chosen.selected is None
        assert rows(chosen.stream) == plan.state.current
    assert plan.state.change_opens == 0
    assert plan.state.full_opens == 1


def test_change_quota_failure_falls_back_before_consumer_runs(plan, monkeypatch):
    @contextmanager
    def unavailable(*_args, **_kwargs):
        raise input_plan.ScratchReservationCapacityError("quota exhausted")
        yield  # pragma: no cover

    monkeypatch.setattr(input_plan, "open_transaction_changes", unavailable)
    plan.state.current = [{"identity": "existing", "value": 1}]
    with plan.open() as chosen:
        assert chosen.selected is None
        assert rows(chosen.stream) == plan.state.current
    assert plan.state.full_opens == 1
    assert plan.run.execution_options["input_delta"]["selection_mode"] == "full"
    assert (
        plan.run.execution_options["input_delta"]["reason"]
        == "change_evidence_exceeds_scratch_capacity"
    )


@pytest.mark.parametrize("mode", ["new_identities", "affected_identities"])
def test_retry_preserves_cleanup_certificate_until_recapture_and_loss_requires_full(
    plan, monkeypatch, mode
):
    certificate = {
        "capture_generation": str(uuid.uuid4()),
        "entity_count": 2,
        "ref_count": 3,
    }
    plan.run.execution_options = {
        "input_delta": {
            "baseline_run_id": str(plan.baseline.id),
            "to_transaction_id": str(plan.run.source_transaction_id),
            "selection_mode": mode,
            "cleanup_scope": certificate,
        }
    }
    plan.state.changes = Changes(after=[{"identity": "new", "value": 1}], pure_append=True)
    plan.state.current = [{"identity": "old", "value": 0}, *plan.state.changes.after]
    intact = [True]

    def verify_scope(_session, run):
        # Planning checkpoints may commit before capture runs. Every attempt
        # must retain the earlier certificate through that crash window.
        assert run.execution_options["input_delta"]["cleanup_scope"] == certificate
        return intact[0]

    monkeypatch.setattr(input_plan, "cleanup_scope_intact", verify_scope)
    with plan.open() as chosen:
        assert chosen.selected is not None
        assert plan.run.execution_options["input_delta"]["cleanup_scope"] == certificate
    intact[0] = False
    changes_before = plan.state.change_opens
    with plan.open() as chosen:
        assert chosen.selected is None
        assert rows(chosen.stream) == plan.state.current
    assert plan.state.change_opens == changes_before
    assert plan.run.execution_options["input_delta"] == {
        "selection_mode": "full",
        "reason": "lost_cleanup_scope",
    }
