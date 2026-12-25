"""Measure bounded time-series shadow folding on a representative wide stream.

Run with ``uv run --no-project --with-requirements backend/requirements.txt
python backend/benchmarks/time_series_shadow_benchmark.py --rows 100000``.
The output is JSON so it can be checked into a run artifact without relying on
console timing or an unstated machine configuration.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import resource
import time

from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow import (
    time_series_shadow_values,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=100_000)
    args = parser.parse_args()
    rows = [
        {
            "identity": f"entity-{index % max(1, args.rows // 10)}",
            "stamp": index,
            "value": index % 97,
        }
        for index in range(args.rows)
    ]
    callback_count = 0

    def row_key(row: dict[str, object]) -> str:
        nonlocal callback_count
        callback_count += 1
        return str(row["identity"])

    started = time.perf_counter()
    cpu_started = time.process_time()
    shadows = time_series_shadow_values(
        time_series_properties=[
            {"property": "latest", "value_column": "value", "timestamp_column": "stamp"},
            {
                "property": "mean",
                "value_column": "value",
                "timestamp_column": "stamp",
                "shadow": "mean",
            },
            {
                "property": "count",
                "value_column": "value",
                "timestamp_column": "stamp",
                "shadow": "count",
            },
        ],
        rows=RowSource.from_list(rows),
        identity_columns=["identity"],
        row_key_for=row_key,
    )
    payload = json.dumps(shadows, sort_keys=True, separators=(",", ":")).encode()
    usage = resource.getrusage(resource.RUSAGE_SELF)
    print(
        json.dumps(
            {
                "rows": args.rows,
                "identities": len(shadows),
                "checksum": hashlib.sha256(payload).hexdigest(),
                "wall_seconds": time.perf_counter() - started,
                "process_cpu_seconds": time.process_time() - cpu_started,
                "peak_rss_bytes": usage.ru_maxrss,
                "row_key_callback_count": callback_count,
                "cache_bound_entries": 4096,
            },
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
