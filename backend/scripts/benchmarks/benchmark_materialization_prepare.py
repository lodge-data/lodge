"""Reproducible old-vs-native benchmark for aggregate row preparation."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import resource
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast


def _rss_bytes() -> int:
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(value if sys.platform == "darwin" else value * 1024)


def _directory_bytes(path: Path) -> int:
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def _fixture(path: Path, *, rows: int, identities: int, properties: int, conflicts: int) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    value_fields = [(f"value_{index}", pa.string()) for index in range(properties)]
    schema = pa.schema([("identity", pa.string()), *value_fields])
    writer = pq.ParquetWriter(path, schema, compression="zstd")
    try:
        for start in range(0, rows, 5_000):
            stop = min(rows, start + 5_000)
            payload: dict[str, Any] = {
                "identity": [f"entity-{index % identities}" for index in range(start, stop)]
            }
            for column in range(properties):
                payload[f"value_{column}"] = [
                    (
                        f"conflict-{index}"
                        if column < conflicts and index // identities > 0
                        else f"stable-{column}"
                    )
                    for index in range(start, stop)
                ]
            writer.write_table(pa.table(payload, schema=schema))
    finally:
        writer.close()


def _copy_fixture_to_path(key: str, destination: Path) -> int:
    shutil.copyfile(key, destination)
    return destination.stat().st_size


def _source(path: Path, scans: list[list[str]], *, archive: bool = False) -> Any:
    import pyarrow as pa
    import pyarrow.parquet as pq

    archive_context = None
    archive_stream = None
    from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource

    if archive:
        from types import SimpleNamespace

        from backend.core.tables.access.governor import ReadGovernor
        from backend.core.tables.access.scope import TableAccessScope
        from backend.core.tables.storage import archive_stream as archive_storage
        from backend.models.tables.data_tables import DataTable

        if archive_storage.fetch_parquet_blob_to_path is not _copy_fixture_to_path:
            raise RuntimeError("Archive benchmarks require the local fixture reader")
        archive_context = archive_storage.open_archive_arrow_stream(
            cast(DataTable, SimpleNamespace(archived_parquet_key=str(path))),
            governor=ReadGovernor(TableAccessScope.viewer([]), frozenset()),
        )
        archive_stream = archive_context.__enter__()
        columns = archive_stream.column_names
        count = archive_stream.live_row_count

        def _arrow(selected: Sequence[str]):
            scans.append(list(selected))
            yield from archive_stream.iter_batches(columns=selected, max_batch_rows=5_000)

    else:
        parquet = pq.ParquetFile(path)
        columns = parquet.schema_arrow.names
        count = parquet.metadata.num_rows

        def _arrow(selected: Sequence[str]):
            scans.append(list(selected))
            for batch in pq.ParquetFile(path).iter_batches(batch_size=5_000, columns=selected):
                yield pa.Table.from_batches([batch])

    def _rows():
        for table in _arrow(columns):
            yield from table.to_pylist()

    def _tuples(selected: Sequence[str]):
        for table in _arrow(selected):
            values = [column.to_pylist() for column in table.columns]
            yield from zip(*values)

    def _take(positions: Sequence[int]):
        wanted = iter(sorted(positions))
        target = next(wanted, None)
        offset = 0
        result = []
        for table in _arrow(columns):
            end = offset + table.num_rows
            local = []
            while target is not None and target < end:
                local.append(target - offset)
                target = next(wanted, None)
            if local:
                result.extend(table.take(local).to_pylist())
            offset = end
            if target is None:
                break
        return result

    def _close() -> None:
        if archive_context is not None:
            archive_context.__exit__(None, None, None)

    return RowSource(
        count=count,
        columns=columns,
        factory=_rows,
        columns_factory=_tuples,
        arrow_columns_factory=_arrow,
        take=_take,
        close=_close if archive else None,
    )


def _latest_python(source: Any) -> list[dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for row in source:
        identity = row["identity"]
        prior = latest.get(identity)
        if prior is None or row["value_0"] > prior["value_0"]:
            latest[identity] = row
    return list(latest.values())


def _worker(args: argparse.Namespace) -> None:
    if args.archive:
        from backend.core.tables.storage import archive_stream

        setattr(archive_stream, "fetch_parquet_blob_to_path", _copy_fixture_to_path)
    from backend.modules.ontology.tabular_mapping.materialization import (
        native_aggregate,
        native_store,
    )
    from backend.modules.ontology.tabular_mapping.materialization.aggregate import (
        aggregate_row_source,
        aggregate_rows_per_identity,
    )
    from backend.modules.ontology.tabular_mapping.materialization.keys import (
        _dedupe_latest_per_identity,
    )
    from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings

    source_scans: list[list[str]] = []
    source = _source(Path(args.fixture), source_scans, archive=args.archive)
    source._stage_timings = StageTimings()
    scratch_peak = 0
    rss_peak_by_phase: dict[str, int] = {}
    phase = "prepare"
    stop = threading.Event()
    with tempfile.TemporaryDirectory(prefix="lodge-prepare-benchmark-") as scratch_name:
        scratch = Path(scratch_name)
        real_temporary_directory: Any = native_store.tempfile.TemporaryDirectory
        setattr(
            native_store.tempfile,
            "TemporaryDirectory",
            lambda *a, **kw: real_temporary_directory(*a, dir=scratch, **kw),
        )

        def _sample() -> None:
            nonlocal scratch_peak
            import psutil

            process = psutil.Process()
            while not stop.wait(0.01):
                scratch_peak = max(scratch_peak, _directory_bytes(scratch))
                rss_peak_by_phase[phase] = max(
                    rss_peak_by_phase.get(phase, 0), process.memory_info().rss
                )

        sampler = threading.Thread(target=_sample, daemon=True)
        sampler.start()
        if args.variant == "native":
            for method_name in ("_build_base", "_build_partitions", "_build_output"):
                original = getattr(native_aggregate._NativeAggregateRows, method_name)

                def _profiled(self, *values, _name=method_name, _original=original, **kwargs):
                    nonlocal phase
                    previous = phase
                    phase = _name.removeprefix("_build_")
                    try:
                        return _original(self, *values, **kwargs)
                    finally:
                        phase = previous

                setattr(native_aggregate._NativeAggregateRows, method_name, _profiled)
            original_materialize = native_store.NativeReductionStore.materialize_source

            def _profiled_materialize(self, *values, **kwargs):
                nonlocal phase
                previous = phase
                phase = "source_materialize"
                try:
                    return original_materialize(self, *values, **kwargs)
                finally:
                    phase = previous

            setattr(
                native_store.NativeReductionStore,
                "materialize_source",
                _profiled_materialize,
            )
        usage_before = resource.getrusage(resource.RUSAGE_SELF)
        started = time.perf_counter()
        prepare_started = time.perf_counter()
        projection_counts: list[int]
        if args.variant == "python":
            python_output = (
                _latest_python(source)
                if args.mode == "latest"
                else aggregate_rows_per_identity(
                    source,
                    identity_columns=["identity"],
                    allow_blank_identity_values=False,
                )
            )
            prepare_seconds = time.perf_counter() - prepare_started
            pass_seconds = []
            counts = []
            for _pass in range(args.passes):
                phase = "full_output_pass"
                pass_started = time.perf_counter()
                counts.append(sum(1 for _row in python_output))
                pass_seconds.append(time.perf_counter() - pass_started)
            phase = "projected_output_pass"
            projection_started = time.perf_counter()
            projection_counts = [
                sum(1 for row in python_output if "identity" in row)
                for _pass in range(args.projected_passes)
            ]
            projection_seconds = time.perf_counter() - projection_started
            phase = "take_rows"
            [python_output[position] for position in (0, len(python_output) - 1)]
        else:
            native_output = (
                _dedupe_latest_per_identity(
                    source,
                    identity_columns=["identity"],
                    recency_column="value_0",
                )
                if args.mode == "latest"
                else aggregate_row_source(
                    source,
                    identity_columns=["identity"],
                    allow_blank_identity_values=False,
                )
            )
            prepare_seconds = time.perf_counter() - prepare_started
            try:
                pass_seconds = []
                counts = []
                for _pass in range(args.passes):
                    phase = "full_output_pass"
                    pass_started = time.perf_counter()
                    counts.append(sum(1 for _row in native_output))
                    pass_seconds.append(time.perf_counter() - pass_started)
                phase = "projected_output_pass"
                projection_started = time.perf_counter()
                projection_counts = [
                    sum(1 for _row in native_output.iter_columns(["identity"]))
                    for _pass in range(args.projected_passes)
                ]
                projection_seconds = time.perf_counter() - projection_started
                phase = "take_rows"
                native_output.take_rows([0, native_output.count - 1])
            finally:
                native_output.close()
        source.close()
        wall = time.perf_counter() - started
        stop.set()
        sampler.join()
        scratch_peak = max(scratch_peak, _directory_bytes(scratch))
        usage_after = resource.getrusage(resource.RUSAGE_SELF)
    print(
        json.dumps(
            {
                "variant": args.variant,
                "mode": args.mode,
                "wall_seconds": wall,
                "prepare_seconds": prepare_seconds,
                "full_pass_seconds": pass_seconds,
                "projected_passes": projection_counts,
                "projected_seconds": projection_seconds,
                "max_rss_bytes": _rss_bytes(),
                "rss_peak_by_phase": rss_peak_by_phase,
                "cpu_user_seconds": usage_after.ru_utime - usage_before.ru_utime,
                "cpu_system_seconds": usage_after.ru_stime - usage_before.ru_stime,
                "filesystem_input_blocks": usage_after.ru_inblock - usage_before.ru_inblock,
                "filesystem_output_blocks": usage_after.ru_oublock - usage_before.ru_oublock,
                "scratch_peak_bytes": scratch_peak,
                "pass_counts": counts,
                "source_scans": source_scans,
                "stage_timings": source._stage_timings.payload(),
            },
            sort_keys=True,
        )
    )


def _run(args: argparse.Namespace) -> None:
    if args.fixture:
        fixture = Path(args.fixture)
    else:
        temporary = tempfile.NamedTemporaryFile(suffix=".parquet", delete=False)
        fixture = Path(temporary.name)
        temporary.close()
    generated = not args.fixture
    try:
        if generated:
            _fixture(
                fixture,
                rows=args.rows,
                identities=args.identities,
                properties=args.properties,
                conflicts=args.conflicts,
            )
        common = [
            sys.executable,
            __file__,
            "--worker",
            "--fixture",
            str(fixture),
            "--passes",
            str(args.passes),
            "--mode",
            args.mode,
            "--projected-passes",
            str(args.projected_passes),
        ]
        if args.archive:
            common.append("--archive")
        measurements = []
        for variant in ("python", "native"):
            environment = os.environ.copy()
            repository_root = str(Path(__file__).resolve().parents[3])
            environment["PYTHONPATH"] = os.pathsep.join(
                value for value in (repository_root, environment.get("PYTHONPATH", "")) if value
            )
            completed = subprocess.run(
                [*common, "--variant", variant],
                check=True,
                capture_output=True,
                text=True,
                env=environment,
            )
            measurements.append(json.loads(completed.stdout))
        concurrent_measurements = []
        if args.concurrent_native > 1:
            processes = [
                subprocess.Popen(
                    [
                        *common,
                        "--worker",
                        "--variant",
                        "native",
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=environment,
                )
                for _ in range(args.concurrent_native)
            ]
            for process in processes:
                stdout, stderr = process.communicate()
                if process.returncode != 0:
                    raise subprocess.CalledProcessError(
                        process.returncode,
                        process.args,
                        output=stdout,
                        stderr=stderr,
                    )
                concurrent_measurements.append(json.loads(stdout))
        import duckdb
        import pyarrow

        digest = hashlib.sha256()
        with fixture.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
        result = {
            "schema_version": 1,
            "fixture": {
                "rows": args.rows,
                "identities": args.identities,
                "properties": args.properties,
                "conflict_columns": args.conflicts,
                "parquet_bytes": fixture.stat().st_size,
                "sha256": digest.hexdigest(),
            },
            "passes": args.passes,
            "mode": args.mode,
            "projected_passes": args.projected_passes,
            "archive_input": args.archive,
            "concurrent_native": args.concurrent_native,
            "runtime": {
                "python": platform.python_version(),
                "platform": platform.platform(),
                "duckdb": duckdb.__version__,
                "pyarrow": pyarrow.__version__,
            },
            "measurements": measurements,
            "concurrent_measurements": concurrent_measurements,
        }
        encoded = json.dumps(result, indent=2, sort_keys=True) + "\n"
        if args.output:
            Path(args.output).write_text(encoded)
        print(encoded, end="")
    finally:
        if generated:
            fixture.unlink(missing_ok=True)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=450_000)
    parser.add_argument("--identities", type=int, default=66_348)
    parser.add_argument("--properties", type=int, default=72)
    parser.add_argument("--conflicts", type=int, default=4)
    parser.add_argument("--passes", type=int, default=1)
    parser.add_argument("--mode", choices=("aggregate", "latest"), default="aggregate")
    parser.add_argument("--projected-passes", type=int, default=2)
    parser.add_argument("--archive", action="store_true")
    parser.add_argument("--concurrent-native", type=int, default=0)
    parser.add_argument("--fixture")
    parser.add_argument("--output")
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--variant", choices=("python", "native"))
    return parser


if __name__ == "__main__":
    arguments = _parser().parse_args()
    if arguments.worker:
        _worker(arguments)
    else:
        _run(arguments)
