"""Streamed timeline evidence agrees with the existing cache row permutation."""

import json
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import numpy as np
import pyarrow as pa
import pytest

from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_source import (
    collect_timeline_evidence,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_spool import (
    timeline_digest_spool,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_values import (
    timeline_row_digests,
)
from backend.modules.ontology.timeseries.cache_source import _timestamp_micros, prepare_series


@pytest.mark.parametrize("batch_size", [1, 3, 1024])
@pytest.mark.parametrize("damage", [None, "partial", "count", "timestamp", "tie"])
def test_collection_matches_normal_cache_order_and_requires_exhaustion(
    tmp_path, batch_size, damage
):
    table = pa.table(
        {
            "team": ["A", "B", "A", "A", "A"],
            "when": ["2020", "2021", "2019", "2019", None],
            "score": [1.0, 2.0, 3.0, 4.0, None],
        }
    )
    datatable = SimpleNamespace(columns=[{"name": "when", "type": "TEXT"}])
    definitions = [
        SimpleNamespace(
            property_name="points",
            value_column="SCORE",
            value_type="number",
            timestamp_column="when",
        )
    ]
    audit = {}
    closed = False

    def batches():
        nonlocal closed
        try:
            for offset in range(0, table.num_rows, batch_size):
                yield table.slice(offset, batch_size)
            audit.update(complete=damage != "partial", matching_rows=4 if damage == "count" else 5)
        finally:
            closed = True

    with timeline_digest_spool(
        tmp_path / "proof", max_rows=100, max_bytes=1024**2, check_cancel=lambda: None
    ) as proof:
        if damage in {"partial", "count"}:
            with pytest.raises(ValueError, match="fully verified"):
                collect_timeline_evidence(
                    batches(),
                    table=datatable,
                    definitions=definitions,
                    identity_columns=["team"],
                    spool=proof,
                    source_audit=audit,
                    check_cancel=lambda: None,
                )
            assert closed and proof.failed and not proof.sealed
            return
        result = collect_timeline_evidence(
            batches(),
            table=datatable,
            definitions=definitions,
            identity_columns=["team"],
            spool=proof,
            source_audit=audit,
            check_cancel=lambda: None,
        )
        assert result == {"observations": 5, "properties": 1}
        assert closed
        order, starts, ends, groups, literals = prepare_series(table, datatable, "when", ["team"])
        for identity, group in groups.items():
            values = table.column("score").take(order[starts[group] : ends[group]]).to_pylist()
            digests = timeline_row_digests(
                [values], ["number"], source_values=False, check_cancel=lambda: None
            )
            timestamps = [
                None if value == "NULL" else int(_timestamp_micros(datetime.fromisoformat(value)))
                for value in literals[group].strip("{}").split(",")
            ]
            observations = list(zip(timestamps, digests, strict=True))
            if identity == ('"A"',) and damage:
                if damage == "timestamp":
                    observations[0] = (0, observations[0][1])
                else:
                    observations[0], observations[1] = observations[1], observations[0]
                with pytest.raises(ValueError, match="differ"):
                    proof.compare(
                        json.dumps(identity, ensure_ascii=False, separators=(",", ":")),
                        iter(observations),
                    )
                assert proof.failed
                return
            proof.compare(
                json.dumps(identity, ensure_ascii=False, separators=(",", ":")), iter(observations)
            )
        assert proof.require_coverage() == {"identities": 2, "observations": 5}


@pytest.mark.parametrize(
    "values,kind,native",
    [
        ([None, float("nan"), -0.0, float("inf"), -float("inf"), 1.25], pa.float64(), True),
        ([None, -0.0, 1.1], pa.float32(), True),
        ([None, -(2**63), 2**53 + 1], pa.int64(), True),
        ([None, 2**64 - 1, 2**53 + 1], pa.uint64(), True),
        ([None, True, False], pa.bool_(), True),
        ([None, "1.25", "NaN", "invalid"], pa.string(), False),
        ([None, Decimal("1.25"), Decimal("-2.50")], pa.decimal128(8, 2), False),
    ],
)
def test_numeric_arrow_proof_preserves_writer_values_without_python_boxing(
    tmp_path, monkeypatch, values, kind, native
):
    from backend.modules.ontology.tabular_mapping.materialization import recovery_timeline_values

    arrays = [pa.array(values[:1], type=kind), pa.array(values[1:], type=kind)]
    column = pa.chunked_array(arrays)
    expected = timeline_row_digests(
        [column.to_pylist()], ["number"], source_values=True, check_cancel=lambda: None
    )
    observed = []

    def checked(columns, *args, **kwargs):
        observed.append(isinstance(columns[0], np.ndarray))
        return timeline_row_digests(columns, *args, **kwargs)

    monkeypatch.setattr(recovery_timeline_values, "timeline_row_digests", checked)
    table = pa.table({"team": ["A"] * len(values), "when": [None] * len(values), "score": column})
    audit = {}

    def batches():
        yield table
        audit.update(complete=True, matching_rows=len(values))

    with timeline_digest_spool(
        tmp_path / "proof", max_rows=100, max_bytes=1024**2, check_cancel=lambda: None
    ) as proof:
        collect_timeline_evidence(
            batches(),
            table=SimpleNamespace(columns=[{"name": "when", "type": "TEXT"}]),
            definitions=[
                SimpleNamespace(
                    property_name="points",
                    value_column="SCORE",
                    value_type="number",
                    timestamp_column="when",
                )
            ],
            identity_columns=["team"],
            spool=proof,
            source_audit=audit,
            check_cancel=lambda: None,
        )
        proof.compare(json.dumps(['"A"'], separators=(",", ":")), iter((None, d) for d in expected))
        assert proof.require_coverage() == {"identities": 1, "observations": len(values)}
    assert observed == [native]
