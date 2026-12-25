"""``network_mapping`` — concrete @asset for NetworkMapping freshness.

Per-NetworkMapping freshness check, partitioned by NetworkMapping
UUID. Unlike chunks/vectors/entities/datatable, network mappings
have **no stored output**: ``build_graph_from_tables`` is a
compute-on-demand function called by the HTTP ``GET /graph``
endpoint and the publish-snapshot adapter. The graph dict
(``{nodes, edges, stats}``) is assembled in memory each call.

So what does "materialize" mean for an asset whose product is
ephemeral? Two answers, both of which this asset delivers:

1. **Validation** — verify the mapping's hard config is still
   computable. ``build_graph_from_tables`` internally runs
   ``ensure_safe_mapping_cols`` + ``resolve_tables``, which
   surface tampered ``pg_table_name``, archived DataTables, FK
   references to a different project, and unsafe column names
   on the mapping itself. The shared ``MappingConfigError`` /
   ``FilterValidationError`` propagate as ``NetworkMappingError``
   so the runner records FAILED with the originating class
   name in the wrapped message. (The mapping's ``filters``
   JSONB field is a *facet catalog*, not a hard constraint —
   filters that reference columns no longer present on the
   underlying tables get lossily skipped at request time by
   ``build_facets``, not flagged as a config error here.)
2. **Freshness signal** — record one row in the
   ``asset_materializations`` stream so downstream consumers
   (UI staleness badges, scheduler freshness SLAs) can answer
   "when was this mapping last known good?". Metadata carries
   node_count + edge_count + truncated.

A side effect (not a goal): pre-warming Postgres buffer-pool
pages for the next user-facing ``/graph`` call. This is real
when shared_buffers is large enough to retain the touched
pages between the asset run and the next request, but it is
not a guarantee and is not the reason the asset runs.

Compute contract:

- ``context.partition_key`` MUST be a NetworkMapping UUID.
- The asset is **side-effect-free against the mapping's storage**
  (no DB writes to the NetworkMapping row). It writes one row
  to ``asset_materializations`` via ``record_materialization``.
- Returns ``{mapping_id, node_count, edge_count, truncated}``.

What this asset does NOT do:

- Persist the graph dict. Today's HTTP path expects the graph
  to be fresh per request; storing a snapshot would either
  diverge from request-time filters or require invalidation
  hooks the architecture doesn't have. Snapshots for citations
  go through the publishing flow, which is a separate concern.
- Replace the imperative ``GET /graph`` path. The imperative-path
  cutover handles that.

Authorization caveat for the cutover: the partition key is
server-controlled today (added by sensors / admin actions). If
the cutover introduces an API that accepts user-supplied partition
keys for materialization dispatch, that endpoint MUST verify
the caller has read access to the mapping's project. The asset
itself does not enforce that — the runtime does.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from backend.core.network.mappings.core import (
    FilterValidationError,
    MappingConfigError,
    build_graph_from_tables,
)
from backend.models.workspaces.network_mappings import NetworkMapping
from backend.modules.asset_graph import DynamicPartitionsSpec, asset
from backend.modules.asset_graph.runtime.runner import RunContext
from backend.modules.assets.types import AssetKind
from backend.modules.lineage.materialization_contract import build_materialization_event_payload
from backend.modules.lineage.service import record_materialization

logger = logging.getLogger(__name__)


class NetworkMappingError(Exception):
    """Raised when the network_mapping compute fn can't proceed —
    missing partition key, mapping not found, mapping config no
    longer computable (referenced table dropped, column gone,
    filter clause invalid). Distinct exception class so per-asset
    handlers can decide retry vs skip semantics."""


#: Per-NetworkMapping partition dimension. New dimension because
#: there's no semantic overlap with ``documents`` (per-doc) or
#: ``datatables`` (per-table) — a network_mapping has its own
#: lifecycle keyed on its row id.
NETWORK_MAPPINGS_PARTITION_SPEC = DynamicPartitionsSpec(name="network_mappings")


_ERROR_TEXT_MAX_LEN = 200


def _safe_error_text(text: str) -> str:
    """Sanitize an upstream exception message before embedding it
    in a ``NetworkMappingError``. ``MappingConfigError`` and
    ``FilterValidationError`` may include attacker-controlled
    column / table names (the upstream tamper this asset is
    designed to surface). The runner's ``AssetRunResult.error``
    field is capped at 500 chars and surfaces in admin UI / audit
    log channels with broader read access than the offending
    NetworkMapping row, so we strip non-printables + cap length
    here to defend against newline injection into structured-log
    records that consume the run summary."""
    cleaned = "".join(c if c.isprintable() and c not in ("\r", "\n") else "?" for c in text)
    if len(cleaned) > _ERROR_TEXT_MAX_LEN:
        cleaned = cleaned[:_ERROR_TEXT_MAX_LEN] + "..."
    return cleaned


def _resolve_mapping(session: Any, partition_key: str | None) -> NetworkMapping:
    """Validate the partition key and load the NetworkMapping
    row. Centralized so future callers (a stats-only @asset, an
    admin re-validation script) share the error shape."""
    if not partition_key:
        raise NetworkMappingError(
            "network_mapping requires a partition_key (NetworkMapping UUID); "
            "got None. Invoke via per-partition dispatch."
        )
    try:
        mapping_id = uuid.UUID(partition_key)
    except (ValueError, AttributeError) as exc:
        raise NetworkMappingError(
            f"network_mapping partition_key {partition_key!r} is not a valid UUID."
        ) from exc

    mapping = session.get(NetworkMapping, mapping_id)
    if mapping is None:
        raise NetworkMappingError(
            f"NetworkMapping {mapping_id} not found — partition key references "
            "a deleted or never-existing row."
        )
    return mapping


_ASSET_REGISTRATION_KWARGS: dict[str, Any] = {
    "key": "network_mapping",
    "description": (
        "Per-NetworkMapping freshness check. Validates the mapping "
        "config against current DataTable schemas, computes the "
        "graph via the shared build_graph_from_tables helper, and "
        "records a materialization event for staleness tracking."
    ),
    "group": "ingestion",
    "partitions": NETWORK_MAPPINGS_PARTITION_SPEC,
}


def materialize_network_mapping(*, context: RunContext) -> dict:
    """Validate one NetworkMapping + record a materialization event.

    Idempotent on stable mapping config: re-running with no DB
    changes produces the same node_count + edge_count (modulo
    new rows in the underlying DataTables, which is what the
    materialization stream is meant to capture).
    """
    session = context.session
    mapping = _resolve_mapping(session, context.partition_key)

    try:
        graph = build_graph_from_tables(session, mapping)
    except (MappingConfigError, FilterValidationError) as exc:
        # Mapping config no longer matches the underlying tables —
        # column dropped, edge table archived, unsafe identifier.
        # Surface as NetworkMappingError so the runner records
        # FAILED. The originating class name lands in the wrapped
        # message because ``str(exc)`` on the wrapper is what
        # ``AssetRunResult.error`` stores; without the prefix,
        # operators reading the run summary cannot distinguish
        # ``MappingConfigError`` from ``FilterValidationError``.
        # The message is truncated + non-printables stripped to
        # defend against attacker-controlled content (e.g. a
        # mapping whose ``node_id_col`` was tampered to embed a
        # newline) corrupting structured-log records that consume
        # the run summary.
        original_msg = _safe_error_text(str(exc))
        raise NetworkMappingError(
            f"NetworkMapping {mapping.id} no longer computable "
            f"({type(exc).__name__}): {original_msg}"
        ) from exc

    stats = graph.get("stats", {})
    node_count = int(stats.get("node_count", 0))
    edge_count = int(stats.get("edge_count", 0))
    truncated = bool(stats.get("truncated", False))

    record_materialization(
        session,
        asset_kind=AssetKind.NETWORK_MAPPING,
        asset_id=mapping.id,
        tenant_id=mapping.tenant_id,
        metadata=build_materialization_event_payload(
            base={
                "node_count": node_count,
                "edge_count": edge_count,
                "truncated": truncated,
            },
            producer_kind="asset_graph",
            producer_id="network_mapping",
            materialization_role="network_mapping_projection",
            target_asset_kind=AssetKind.NETWORK_MAPPING,
            target_asset_id=mapping.id,
            target_mode="commit_existing",
        ),
    )

    logger.info(
        "network_mapping materialized: mapping_id=%s node_count=%d edge_count=%d truncated=%s",
        mapping.id,
        node_count,
        edge_count,
        truncated,
    )
    return {
        "mapping_id": str(mapping.id),
        "node_count": node_count,
        "edge_count": edge_count,
        "truncated": truncated,
    }


def register_network_mapping_asset() -> None:
    """Apply the @asset decorator with canonical kwargs. Called at
    module import; tests re-call after ``_clear_registry()``."""
    asset(**_ASSET_REGISTRATION_KWARGS)(materialize_network_mapping)


# Production-time registration. Tests that wipe the registry
# call ``register_network_mapping_asset()`` from their fixture.
register_network_mapping_asset()


__all__ = [
    "NETWORK_MAPPINGS_PARTITION_SPEC",
    "NetworkMappingError",
    "materialize_network_mapping",
    "register_network_mapping_asset",
]
