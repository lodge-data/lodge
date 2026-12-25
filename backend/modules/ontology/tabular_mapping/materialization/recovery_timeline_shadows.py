"""One admitted source pass for scalar evidence alongside timeline fingerprints."""

import json
import tempfile
from contextlib import ExitStack
from contextvars import copy_context
from itertools import chain

import duckdb
import pyarrow as pa

from backend.modules.ontology.tabular_mapping.common import _json_safe
from backend.modules.ontology.tabular_mapping.materialization.native_store import quote
from backend.modules.ontology.tabular_mapping.materialization.resource_budget import (
    current_process_rss_bytes,
    materialization_resource_budget,
)
from backend.modules.ontology.tabular_mapping.materialization.shadow_expressions import (
    shadow_aggregate,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow import _order_key
from backend.modules.ontology.timeseries.cache_source import identity_cell

# Includes the 128 MiB native limit plus bounded Arrow/Python buffers. Enforce
# the same incremental RSS allowance while consuming and draining the source.
_REQUIRED_HEADROOM = 384 * 1024**2
_PREFIX = "__recovery_"


def collect_timeline_shadows(
    batches, *, definitions, identity_columns, spool, scratch_dir, max_identities, check_cancel
):
    """Consume observed batches and record first rows plus exact native scalar results.

    Caller reserves scratch_dir and supplies iter_timeline_evidence_batches. The
    source, fingerprint and scalar proofs share one consumer. This never writes
    an entity or certifies a materialization. Admission includes Arrow/Python
    overhead: the native engine limit alone understates wide-query process RSS.
    """
    check_cancel()
    definitions = sorted(definitions, key=lambda item: item.property_name)
    identity_columns = sorted(identity_columns)
    if (
        type(max_identities) is not int
        or not 0 < max_identities <= 4000
        or not 0 < len(definitions) <= 1024
        or len(definitions) * max_identities > 2_000_000
        or len({d.property_name for d in definitions}) != len(definitions)
        or len({d.timestamp_column for d in definitions}) != 1
        or not identity_columns
    ):
        raise ValueError("Scalar verification requires bounded aligned source definitions")
    budget = materialization_resource_budget()
    if not budget.admits(_REQUIRED_HEADROOM):
        raise ValueError("Scalar verification lacks admitted process memory")
    baseline_rss = current_process_rss_bytes()
    seen = set()
    ordinal = 0
    connection = None
    source_context = copy_context()

    def check():
        check_cancel()
        if (
            current_process_rss_bytes() - baseline_rss > _REQUIRED_HEADROOM
            or materialization_resource_budget().process_headroom_bytes <= 0
        ):
            raise ValueError("Scalar verification exhausted admitted process memory")

    try:
        with ExitStack() as resources:
            resources.callback(lambda: source_context.run(batches.close))
            scratch = resources.enter_context(
                tempfile.TemporaryDirectory(prefix="scalar-proof-", dir=scratch_dir)
            )
            first = source_context.run(next, batches, None)
            if first is None:
                raise ValueError("Scalar verification requires a nonempty source")
            schema = first.schema
            if any(name.startswith(_PREFIX) for name in schema.names):
                raise ValueError("Scalar verification source uses reserved helper names")
            for name in identity_columns:
                kind = schema.field(name).type
                if not (
                    pa.types.is_integer(kind)
                    or pa.types.is_string(kind)
                    or pa.types.is_boolean(kind)
                ):
                    raise ValueError("Scalar verification requires primitive exact identities")
            stamp_name = definitions[0].timestamp_column
            extended = pa.schema(
                [
                    *schema,
                    pa.field(_PREFIX + "identity", pa.string()),
                    pa.field(_PREFIX + "ordinal", pa.int64()),
                    pa.field("__lodge_stamp_rank_0", pa.int64()),
                    pa.field("__lodge_stamp_number_0", pa.float64()),
                    pa.field("__lodge_stamp_text_0", pa.string()),
                ]
            )
            if len(set(extended.names)) != len(extended):
                raise ValueError("Scalar verification helper names collide with source")

            def observed():
                nonlocal ordinal
                for batch in chain([first], batches):
                    check()
                    if (
                        batch.schema != schema
                        or batch.num_rows > 1024
                        or batch.nbytes > 16 * 1024**2
                    ):
                        raise ValueError("Scalar verification source batch exceeds its contract")
                    identities = [batch.column(name).to_pylist() for name in identity_columns]
                    keys = []
                    for index, values in enumerate(zip(*identities, strict=True)):
                        if any(
                            value is None or (isinstance(value, str) and not value.strip())
                            for value in values
                        ):
                            raise ValueError("Scalar verification source identity is empty")
                        key = json.dumps(
                            [identity_cell(value) for value in values],
                            ensure_ascii=False,
                            separators=(",", ":"),
                        )
                        keys.append(key)
                        if key not in seen:
                            seen.add(key)
                            if len(seen) > max_identities:
                                raise ValueError("Scalar verification exceeds its identity bound")
                            spool.record_entity_evidence(
                                key, representative=_json_safe(batch.slice(index, 1).to_pylist()[0])
                            )
                    orders = [_order_key(value) for value in batch.column(stamp_name).to_pylist()]
                    helper = [
                        pa.array(keys),
                        pa.array(range(ordinal, ordinal + batch.num_rows), type=pa.int64()),
                        pa.array([v[0] for v in orders]),
                        pa.array([v[1] for v in orders]),
                        pa.array([v[2] for v in orders]),
                    ]
                    ordinal += batch.num_rows
                    yield pa.RecordBatch.from_arrays(
                        [*(column.combine_chunks() for column in batch.columns), *helper],
                        schema=extended,
                    )

            connection = duckdb.connect(
                config={
                    "memory_limit": "128MB",
                    "threads": 1,
                    "temp_directory": scratch,
                    "max_temp_directory_size": "128MB",
                    "preserve_insertion_order": False,
                }
            )
            resources.callback(connection.close)

            def contextual_batches():
                iterator = observed()
                try:
                    while (batch := source_context.run(next, iterator, None)) is not None:
                        yield batch
                finally:
                    source_context.run(iterator.close)

            connection.register(
                "recovery_source", pa.RecordBatchReader.from_batches(extended, contextual_batches())
            )
            kinds = {
                row[0]: row[1] for row in connection.execute("DESCRIBE recovery_source").fetchall()
            }
            expressions = [
                shadow_aggregate(
                    str(d.shadow or "latest"),
                    value=quote(d.value_column),
                    value_kind=kinds[d.value_column],
                    stamp=quote(d.timestamp_column),
                    stamp_kind=kinds[d.timestamp_column],
                    ordinal=quote(_PREFIX + "ordinal"),
                    stamp_key_index=0,
                )
                + f" AS p{i}"
                for i, d in enumerate(definitions)
            ]
            cursor = connection.execute(
                "SELECT "
                + quote(_PREFIX + "identity")
                + ","
                + ",".join(expressions)
                + " FROM recovery_source GROUP BY "
                + quote(_PREFIX + "identity")
            )
            if not spool.sealed or spool.rows != ordinal:
                raise ValueError("Scalar verification did not consume complete source evidence")
            count = 0
            while page := cursor.fetchmany(128):
                check()
                for row in page:
                    shadows = {}
                    for definition, value in zip(definitions, row[1:], strict=True):
                        if value is not None:
                            value = (
                                json.loads(value)
                                if str(definition.shadow or "latest") in {"latest", "first"}
                                else value
                            )
                            if value is not None:
                                shadows[definition.property_name] = value
                    spool.record_entity_evidence(row[0], shadows=_json_safe(shadows))
                    count += 1
            if count != len(seen):
                raise ValueError("Scalar verification has incomplete identity coverage")
            return {"identities": count, "observations": ordinal}
    except BaseException:
        spool.failed = True
        raise
