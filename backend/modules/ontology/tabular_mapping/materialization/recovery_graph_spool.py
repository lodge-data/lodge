"""Build disposable source-pair evidence inside the caller's scratch reservation."""

import sqlite3
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path


@contextmanager
def staged_relationship_graph(
    batches,
    *,
    mapping,
    table,
    validation,
    resolved,
    root,
    single_kinds=frozenset(),
    max_graph_bytes,
    max_rows,
    check_cancel,
    source_complete,
    progress_callback=None,
    rows_total=lambda: None,
):
    """Consume one bounded source stream; leave all output certification to callers.

    The caller must pin the source and own total memory, elapsed-time and scratch
    limits shared with other evidence. This graph's SQLite file also has its own
    hard size bound. Staged source batches permit reuse of one immutable download.
    Rows of a single-valued kind are staged row by row and folded once the
    source is complete, keeping only the latest row per (source, interval).
    """
    from backend.modules.ontology.tabular_mapping.materialization.latest_relationship_rows import (
        LATEST_ROW_RANK_SQL,
    )
    from backend.modules.ontology.tabular_mapping.materialization.recovery_graph_source import (
        SourceRelationshipGraph,
        _definition,
        _observations,
    )

    with closing(batches):
        if (
            type(max_graph_bytes) is not int
            or not 16 * 1024 <= max_graph_bytes <= 2 * 1024**3
            or type(max_rows) is not int
            or not 0 < max_rows <= 4_000_000
            or not callable(source_complete)
            or not callable(check_cancel)
        ):
            raise ValueError("Staged relationship graph requires explicit resource bounds")
        columns = _definition(mapping, validation, resolved)
        kinds = tuple(sorted(item.relationship["relationship_type"] for item in resolved))
        kind_ids = {kind: index for index, kind in enumerate(kinds)}
        # The admitted caller validates definitions; all batches still have to
        # contain every column used by the canonical observation compiler.
        check_cancel()
        with tempfile.TemporaryDirectory(prefix="source-graph-", dir=root) as temporary:
            with closing(sqlite3.connect(Path(temporary) / "graph.sqlite")) as db:
                db.execute("PRAGMA synchronous=OFF")
                db.execute("PRAGMA journal_mode=OFF")
                db.execute("PRAGMA page_size=4096")
                db.execute(f"PRAGMA max_page_count={max_graph_bytes // 4096}")
                db.execute("PRAGMA cache_size=-8192")
                db.execute("PRAGMA temp_store=FILE")
                db.execute("""CREATE TABLE sources(
                    key BLOB PRIMARY KEY, first_row INTEGER UNIQUE NOT NULL
                ) WITHOUT ROWID""")
                db.execute("""CREATE TABLE observations(
                    source BLOB, kind INTEGER, target BLOB, low INTEGER, high INTEGER,
                    unresolved BLOB, seen INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(source,kind,target)) WITHOUT ROWID""")
                db.execute("""CREATE TABLE candidates(
                    source BLOB, kind INTEGER, target BLOB, low INTEGER, high INTEGER,
                    unresolved BLOB, order_group INTEGER, order_value REAL, order_text TEXT,
                    position INTEGER)""")
                source_rows = 0
                for batch in batches:
                    check_cancel()
                    source_rows += batch.num_rows
                    if (
                        source_rows > max_rows
                        or batch.num_rows > 65_536
                        or batch.nbytes > 64 * 1024**2
                        or not set(columns).issubset(batch.schema.names)
                    ):
                        raise ValueError(
                            "Staged relationship source exceeds its row or batch bound"
                        )
                    candidates = []
                    sources, observations = _observations(
                        table,
                        validation,
                        resolved,
                        batch,
                        single_kinds=single_kinds,
                        candidates=candidates,
                        first_row=source_rows - batch.num_rows,
                    )
                    db.executemany(
                        "INSERT INTO candidates VALUES (?,?,?,?,?,?,?,?,?,?)",
                        [(row[0], kind_ids[row[1]], *row[2:]) for row in candidates],
                    )
                    db.executemany(
                        "INSERT OR IGNORE INTO sources VALUES (?,?)",
                        [(key, source_rows - batch.num_rows + ordinal) for key, ordinal in sources],
                    )
                    for offset in range(0, len(observations), 1024):
                        check_cancel()
                        db.executemany(
                            """INSERT INTO observations
                            (source,kind,target,low,high,unresolved) VALUES (?,?,?,?,?,?)
                            ON CONFLICT(source,kind,target) DO UPDATE SET
                            low=min(low,excluded.low),high=max(high,excluded.high)""",
                            [
                                (source, kind_ids[kind], target, low, high, unresolved)
                                for source, kind, target, low, high, unresolved in observations[
                                    offset : offset + 1024
                                ]
                            ],
                        )
                    db.commit()
                    if progress_callback is not None:
                        progress_callback("recovery.verify_graph_source", source_rows, rows_total())
                if not source_rows or not source_complete():
                    raise ValueError("Recovery graph source scan is incomplete")
                check_cancel()
                rank = LATEST_ROW_RANK_SQL.format(partition="source, kind, low, high")
                db.execute(f"""INSERT INTO observations
                    (source,kind,target,low,high,unresolved)
                    SELECT source,kind,target,low,high,unresolved FROM (
                        SELECT source,kind,target,low,high,unresolved,{rank} AS rank
                        FROM candidates
                    ) WHERE rank = 1
                    ON CONFLICT(source,kind,target) DO UPDATE SET
                    low=min(low,excluded.low),high=max(high,excluded.high)""")
                db.execute("DROP TABLE candidates")
                db.commit()
                check_cancel()
                yield SourceRelationshipGraph(db, check_cancel, kinds)
