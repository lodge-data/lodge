"""One source pass produces the same scalars as the normal native reducer."""

import json
from contextvars import ContextVar
from dataclasses import replace
from types import SimpleNamespace

import pyarrow as pa
import pytest

from backend.modules.ontology.tabular_mapping.materialization import (
    recovery_timeline_shadows as native,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_source import (
    iter_timeline_evidence_batches,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_spool import (
    timeline_digest_spool,
)
from backend.modules.ontology.tabular_mapping.materialization.resource_budget import (
    materialization_resource_budget,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_native import (
    NativeTimeSeriesShadowLookup,
)
from backend.modules.ontology.timeseries.cache_source import identity_cell

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


def shared_worker_budget():
    """Use actual admission arithmetic for a 4 GiB worker with eight job slots."""
    return materialization_resource_budget(
        config=SimpleNamespace(
            materialization_worker_memory_mib=4096,
            materialization_worker_memory_reserve_mib=768,
            worker_processes=2,
            worker_threads=4,
        ),
        current_rss_bytes=256 * 1024**2,
        cgroup_limit_bytes=4 * 1024**3,
        cgroup_usage_bytes=1024**3,
        detect_cgroup_limit=False,
    )


@pytest.mark.parametrize("composite", [False, True])
@pytest.mark.parametrize("batch_size", [1, 3])
@pytest.mark.parametrize(
    "damage", [None, "admission", "rss", "identity_bound", "partial", "cancel"]
)
def test_native_source_evidence_matches_normal_reducer(
    tmp_path, monkeypatch, batch_size, damage, composite
):
    rows = [
        dict(team="A", stamp="2020-01-02", value=1.0),
        dict(team="A", stamp="2020-01-02", value=2.0),
        dict(team="B", stamp=None, value=None),
        dict(team="A", stamp="2019-01-01", value=4.0),
        dict(team="A", stamp="", value=100.0),
    ]
    identities = ["team", "country"] if composite else ["team"]
    if composite:
        rows = [{**row, "country": "US"} for row in rows]
    specs = [
        dict(
            property=fn,
            value_column="value",
            timestamp_column="stamp",
            value_type="number",
            shadow=fn,
        )
        for fn in ("latest", "first", "count", "mean", "sum", "min", "max")
    ]
    arrow = pa.Table.from_pylist(rows)
    reference_source = RowSource(
        count=len(rows),
        columns=arrow.column_names,
        factory=lambda: iter(rows),
        arrow_columns_factory=lambda columns: iter([arrow.select(columns)]),
    )
    lookup = NativeTimeSeriesShadowLookup(
        time_series_properties=specs,
        rows=reference_source,
        identity_columns=identities,
        row_key_for=lambda row: row["team"],
    )
    try:
        lookup.prefetch({"A", "B"})
        expected = {identity: dict(lookup.get(identity) or {}) for identity in ("A", "B")}
    finally:
        lookup.close()
    monkeypatch.setattr(
        native,
        "materialization_resource_budget",
        lambda: (
            replace(shared_worker_budget(), per_job_limit_bytes=128 * 1024**2)
            if damage == "admission"
            else shared_worker_budget()
        ),
    )
    if damage == "rss":
        readings = iter([0, 384 * 1024**2 + 1])
        monkeypatch.setattr(native, "current_process_rss_bytes", lambda: next(readings))
    definitions = [
        SimpleNamespace(
            property_name=spec["property"], **{k: v for k, v in spec.items() if k != "property"}
        )
        for spec in specs
    ]
    arrow = pa.Table.from_pylist(rows)
    audit = {}
    reads = 0
    marker = ContextVar("source-proof-context", default="owner")

    def check():
        if damage == "cancel" and reads >= 2:
            raise RuntimeError("cancelled source verification")

    def batches():
        nonlocal reads
        token = marker.set("source")
        try:
            for offset in range(0, len(rows), batch_size):
                assert marker.get() == "source"
                reads += 1
                yield arrow.slice(offset, batch_size)
            audit.update(complete=damage != "partial", matching_rows=len(rows))
        finally:
            marker.reset(token)

    with timeline_digest_spool(
        tmp_path / "proof", max_rows=100, max_bytes=1024**2, check_cancel=check
    ) as spool:
        stream = iter_timeline_evidence_batches(
            batches(),
            table=SimpleNamespace(columns=[dict(name="stamp", type="TEXT")]),
            definitions=definitions,
            identity_columns=identities,
            spool=spool,
            source_audit=audit,
            check_cancel=check,
        )
        args = dict(
            definitions=definitions,
            identity_columns=identities,
            spool=spool,
            scratch_dir=tmp_path,
            max_identities=1 if damage == "identity_bound" else 2,
            check_cancel=check,
        )
        if damage:
            with pytest.raises(
                Exception,
                match={
                    "admission": "memory",
                    "rss": "memory",
                    "identity_bound": "identity bound",
                    "partial": "fully verified",
                    "cancel": "cancelled",
                }[damage],
            ):
                native.collect_timeline_shadows(stream, **args)
            assert not spool.sealed or spool.failed
        else:
            assert native.collect_timeline_shadows(stream, **args) == dict(
                identities=2, observations=5
            )
            assert reads == (len(rows) + batch_size - 1) // batch_size
            for identity in ("A", "B"):
                key = json.dumps(
                    [identity_cell("US"), identity_cell(identity)]
                    if composite
                    else [identity_cell(identity)],
                    separators=(",", ":"),
                )
                representative, shadows = spool.entity_evidence(key)
                assert representative == next(row for row in rows if row["team"] == identity)
                assert shadows == expected[identity]
    assert marker.get() == "owner"
    assert list(tmp_path.iterdir()) == []


def test_change_reader_thread_handoff_is_explicit(tmp_path):
    import sqlite3
    from concurrent.futures import ThreadPoolExecutor

    from backend.core.tables.transactions.change_rows import ChangeRows

    root = tmp_path / "reader"
    root.mkdir()
    reader = ChangeRows(root, ["id"], 100, lambda: None, 1024**2)
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            with pytest.raises(sqlite3.ProgrammingError, match="same thread"):
                executor.submit(reader.db.execute, "SELECT 1").result(timeout=5)
        assert reader.db.execute("SELECT 1").fetchone() == (1,)
    finally:
        reader.close()
