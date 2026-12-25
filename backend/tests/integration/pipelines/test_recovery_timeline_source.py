"""Timeline proof reads logical rows without rewriting persisted outputs."""
# ruff: noqa: F811

from dataclasses import replace
from uuid import uuid4

import pyarrow as pa
import pytest

from backend.core.tables.duckdb.arrow_stream import open_datatable_arrow_stream
from backend.core.tables.storage.row_scan import filter_arrow_table
from backend.modules.ontology.tabular_mapping.materialization.recovery_source import (
    RecoveryReadLimit,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_source import (
    _delete_batch,
    iter_timeline_source_batches,
)
from backend.tests.integration.ontology.test_certified_identity_delta import _row, native_case  # noqa: F401

pytestmark = pytest.mark.integration


def arguments(table, tmp_path):
    return dict(
        table=table,
        transaction_id=table.live_transaction_id,
        columns=["record_id", "account_id", "region", "active"],
        row_predicates={"active": lambda value: value is False},
        check_cancel=lambda: None,
        audit={},
        limits=RecoveryReadLimit(),
        local_file=tmp_path / "timeline.parquet",
        max_local_bytes=64 * 1024**2,
    )


def test_position_deletes_and_filter_preserve_only_current_values(
    native_case, db_session, tmp_path
):
    commit, _, _, table = native_case
    commit("snapshot", [_row("one", "A", active=False), _row("two", "B", active=False)])
    commit("upsert", [_row("one", "C", region="EU", active=False)])
    commit("upsert", [_row("one", "D", active=True)])
    args = arguments(table, tmp_path)
    rows = [
        row
        for batch in iter_timeline_source_batches(db_session, **args)
        for row in batch.to_pylist()
    ]
    with open_datatable_arrow_stream(
        db_session, table, transaction_id=table.live_transaction_id
    ) as normal:
        normal_rows = [
            row
            for batch in normal.iter_batches(columns=args["columns"])
            for row in filter_arrow_table(batch, args["row_predicates"]).to_pylist()
        ]
    assert rows == normal_rows
    assert rows == [dict(record_id="two", account_id="B", region="NA", active=False)]
    assert args["audit"]["complete"]
    assert args["audit"]["logical_rows"] == 2
    assert args["audit"]["matching_rows"] == 1
    assert any(f.get("fully_deleted") for f in args["audit"]["files"])
    assert not args["local_file"].exists()
    assert not db_session.dirty


@pytest.mark.parametrize("interruption", ["close", "source", "schema", "cancel", "rows", "bytes"])
def test_incomplete_read_never_certifies(native_case, db_session, tmp_path, interruption):
    commit, _, _, table = native_case
    commit("snapshot", [_row("one", "A", active=False), _row("two", "B", active=False)])
    args = arguments(table, tmp_path)
    if interruption in {"rows", "bytes"}:
        args["limits"] = replace(
            args["limits"], **{"decoded_rows" if interruption == "rows" else "downloaded_bytes": 1}
        )
        with pytest.raises(ValueError):
            list(iter_timeline_source_batches(db_session, **args))
    else:
        cancelled = False

        def check():
            if cancelled:
                raise RuntimeError("cancelled")

        args["check_cancel"] = check
        stream = iter_timeline_source_batches(db_session, **args)
        next(stream)
        if interruption == "close":
            stream.close()
        else:
            if interruption == "source":
                table.live_transaction_id = None
            elif interruption == "schema":
                table.columns = [*table.columns, {"name": "new", "type": "TEXT"}]
            else:
                cancelled = True
            db_session.add(table)
            db_session.commit()
            with pytest.raises((ValueError, RuntimeError)):
                list(stream)
    assert not args["audit"]["complete"]
    assert not args["local_file"].exists()


@pytest.mark.parametrize(
    "identity,position",
    [(None, 0), ("invalid", 0), (str(uuid4()), -1), (str(uuid4()), None), (str(uuid4()), 0.5)],
)
def test_malformed_delete_fails_closed(identity, position):
    with pytest.raises(ValueError, match="malformed"):
        _delete_batch(pa.table({"file_id": [identity], "pos": [position]}))


def test_deleted_filtered_source_collects_only_current_cache_evidence(
    native_case, db_session, tmp_path, monkeypatch
):
    import json
    from datetime import datetime
    from types import SimpleNamespace

    from backend.modules.ontology.tabular_mapping.materialization import (
        recovery_timeline_shadows as native,
    )
    from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_source import (
        iter_timeline_evidence_batches,
    )
    from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_spool import (
        timeline_digest_spool,
    )
    from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_values import (
        timeline_row_digests,
    )
    from backend.modules.ontology.timeseries.cache_source import _timestamp_micros, identity_cell
    from backend.tests.unit.pipelines.test_recovery_timeline_shadows import shared_worker_budget

    monkeypatch.setattr(
        native,
        "materialization_resource_budget",
        shared_worker_budget,
    )
    commit, _, _, table = native_case
    commit("snapshot", [_row("one", "A", active=False), _row("two", "B", active=False)])
    commit("upsert", [_row("one", "C", active=True)])
    args = arguments(table, tmp_path)
    args["columns"].append("observed_at")
    definitions = [
        SimpleNamespace(
            shadow="latest",
            property_name="region",
            value_column="region",
            value_type="string",
            timestamp_column="observed_at",
        )
    ]
    with timeline_digest_spool(
        tmp_path / "proof", max_rows=100, max_bytes=1024**2, check_cancel=lambda: None
    ) as proof:
        observed = iter_timeline_evidence_batches(
            iter_timeline_source_batches(db_session, **args),
            table=table,
            definitions=definitions,
            identity_columns=["account_id"],
            spool=proof,
            source_audit=args["audit"],
            check_cancel=lambda: None,
        )
        result = native.collect_timeline_shadows(
            observed,
            definitions=definitions,
            identity_columns=["account_id"],
            spool=proof,
            scratch_dir=tmp_path,
            max_identities=2,
            check_cancel=lambda: None,
        )
        assert result == {"observations": 1, "identities": 1}
        digest = timeline_row_digests(
            [["NA"]], ["string"], source_values=False, check_cancel=lambda: None
        )[0]
        identity = json.dumps([identity_cell("B")], separators=(",", ":"))
        assert (
            proof.compare(identity, iter([(int(_timestamp_micros(datetime(2026, 1, 1))), digest)]))
            == 1
        )
        representative, shadows = proof.entity_evidence(identity)
        assert representative["record_id"] == "two" and shadows == {"region": "NA"}
        assert proof.require_coverage() == {"identities": 1, "observations": 1}
    assert not (tmp_path / "proof").exists()
    assert not args["local_file"].exists()
    assert not db_session.dirty


def test_file_schema_is_read_once_and_projection_reused(
    native_case, db_session, tmp_path, monkeypatch
):
    from contextlib import contextmanager

    from backend.modules.ontology.tabular_mapping.materialization import (
        recovery_timeline_source as source,
    )

    commit, _, _, table = native_case
    commit("snapshot", [_row("one", "A", active=False), _row("two", "B", active=False)])
    commit("upsert", [_row("one", "C", active=False)])
    original_snapshot = source._snapshot_parquet
    original_conform = source._conform_to_schema
    footers = []
    projections = []

    class ObservedParquet:
        def __init__(self, parquet):
            self.parquet = parquet
            self.reads = 0

        @property
        def schema_arrow(self):
            self.reads += 1
            return self.parquet.schema_arrow

        def __getattr__(self, name):
            return getattr(self.parquet, name)

    @contextmanager
    def snapshot(*args, **kwargs):
        with original_snapshot(*args, **kwargs) as parquet:
            observed = ObservedParquet(parquet)
            footers.append(observed)
            yield observed

    def conform(batch, schema):
        projections.append(schema)
        return original_conform(batch, schema)

    monkeypatch.setattr(source, "_snapshot_parquet", snapshot)
    monkeypatch.setattr(source, "_conform_to_schema", conform)
    args = arguments(table, tmp_path)
    rows = [
        row
        for batch in source.iter_timeline_source_batches(db_session, **args)
        for row in batch.to_pylist()
    ]
    assert {row["account_id"] for row in rows} == {"B", "C"}
    assert len(footers) >= 3  # Data and position-delete objects use the same reader.
    assert all(footer.reads == 1 for footer in footers)
    assert len(projections) >= 2
    assert all(schema is projections[0] for schema in projections)
    assert args["audit"]["complete"]


def test_missing_requested_source_column_fails_closed(native_case, db_session, tmp_path):
    commit, _, _, table = native_case
    commit("snapshot", [_row("one", "A", active=False)])
    args = arguments(table, tmp_path)
    args["columns"].append("missing_source_column")
    with pytest.raises(ValueError, match="definition columns are missing"):
        list(iter_timeline_source_batches(db_session, **args))
    assert not args["audit"]["complete"]
    assert not args["local_file"].exists()
