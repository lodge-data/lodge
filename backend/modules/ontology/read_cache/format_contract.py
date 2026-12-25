"""The recorded hash of the code that shapes a cached response.

Stored responses are keyed by ``READ_CACHE_FORMAT_VERSION`` rather than by the
deployed build, so a deploy that does not touch response-shaping code keeps the
whole cache. Without a check, a change that did alter response bytes would keep
serving the old bytes. This module hashes the source of every module that
computes or serializes cached responses; ``format_contract.json`` holds
the hash recorded for the current version, and a unit test compares them.

Record after reviewing a change that touched ``SOURCES``::

    LODGE_SECRET_KEY=<any strong value> \\
        python -m backend.modules.ontology.read_cache.format_contract record "<why>"

Bump ``READ_CACHE_FORMAT_VERSION`` first when the change can alter the bytes of
any response. Recording without a bump is for changes that provably cannot
(a comment, a log line, a refactor with identical output); the justification is
kept in the file's history.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from backend.modules.ontology.read_cache.format_version import READ_CACHE_FORMAT_VERSION

_BACKEND = Path(__file__).resolve().parents[3]
CONTRACT_PATH = Path(__file__).with_name("format_contract.json")

#: Backend-relative paths of the modules that compute or serialize a cached
#: response: the route handlers and their cache glue (the entity page, the cohort
#: summary and the relationship traversal), the entity page query,
#: hydration and projection, the cohort and summary pipeline, the columnar and
#: compact wire encoders, the record rendering and operation gates both apply, and
#: the response models.
SOURCES: tuple[str, ...] = (
    "api/network/entity_brief.py",
    "modules/ontology/insights/brief_read.py",
    "modules/ontology/insights/entity_brief.py",
    "modules/ontology/insights/nearby.py",
    "modules/ontology/insights/nearby_batch.py",
    "modules/ontology/insights/prepared.py",
    "modules/ontology/insights/read_context.py",
    "modules/ontology/insights/refresh.py",
    "modules/ontology/insights/service.py",
    "modules/ontology/insights/signal_candidates.py",
    "modules/ontology/insights/trend_batch.py",
    "api/ontology/entity_query.py",
    "core/ontology/branch_visibility.py",
    "core/ontology/branch_visibility_arms.py",
    "api/ontology/entity_page_compute.py",
    "api/ontology/entity_page_cache.py",
    "api/ontology/entity_hydration.py",
    "api/ontology/entity_schemas.py",
    "api/ontology/entity_batch.py",
    "api/ontology/entity_summary_budget.py",
    "api/ontology/entity_relationships_batch.py",
    "api/ontology/entity_batch_models.py",
    "api/ontology/entity_cohort.py",
    "api/ontology/entity_cohort_restricted.py",
    "api/ontology/entity_cohort_sources.py",
    "api/ontology/restricted_cohort_sources.py",
    "api/ontology/restricted_projection_cache.py",
    "api/ontology/entity_cohort_page.py",
    "api/ontology/entity_cohort_projection.py",
    "api/ontology/entity_cohort_cache.py",
    "api/ontology/cohort_singleflight.py",
    "api/ontology/cohort_visibility_cache.py",
    "api/ontology/cohort_render_cache.py",
    "api/ontology/page_distributed_flight.py",
    "api/ontology/entity_cohort_dispatch.py",
    "api/ontology/timeseries_schemas.py",
    "api/ontology/read_cache.py",
    "api/ontology/relationship_traverse.py",
    "api/ontology/relationship_traverse_compute.py",
    "api/ontology/relationship_traverse_cache.py",
    "api/ontology/relationship_traverse_models.py",
    "modules/ontology/read_models/relationship_traversal.py",
    "modules/ontology/read_models/entity_windows.py",
    "modules/ontology/read_models/revision_relationship_candidates.py",
    "modules/ontology/read_models/relationship_type_filter.py",
    "modules/ontology/read_models/foreign_endpoints_sql.py",
    "modules/ontology/read_models/relationship_hydration.py",
    "modules/ontology/read_models/service.py",
    "modules/ontology/entity_visibility.py",
    "modules/ontology/entity_visibility_page.py",
    "modules/ontology/entity_visibility_models.py",
    "modules/ontology/entity_visibility_ids.py",
    "modules/ontology/entity_ordering.py",
    "modules/ontology/entity_order_candidates.py",
    "modules/ontology/filtered_name_page.py",
    "modules/ontology/entity_projection_visibility.py",
    "modules/ontology/entity_world_scope.py",
    "modules/ontology/entity_revision_scope.py",
    "modules/ontology/entity_branch_scope.py",
    "modules/ontology/property_filter_sql.py",
    "modules/ontology/property_filters.py",
    "modules/ontology/read_model_entities.py",
    "modules/ontology/read_model_entity_summaries.py",
    "modules/ontology/record_rendering.py",
    "modules/permissions/data_access/operation_gate.py",
    "modules/permissions/data_access/record_admission.py",
    "modules/ontology/timeseries/summary.py",
    "modules/ontology/timeseries/summary_columnar.py",
    "modules/ontology/timeseries/summary_index.py",
    "modules/ontology/timeseries/summary_transitions.py",
    "modules/ontology/timeseries/summary_transition_models.py",
    "modules/ontology/timeseries/summary_wire.py",
    "modules/ontology/timeseries/summary_result_cache.py",
    "modules/ontology/timeseries/summary_cache_read.py",
    "modules/ontology/timeseries/summary_cache_storage.py",
    "modules/ontology/timeseries/summary_page_cache.py",
    "modules/ontology/timeseries/summary_page_reclaim.py",
    "modules/ontology/timeseries/summary_redis_budget.py",
    "modules/ontology/timeseries/summary_projection_cache.py",
    "modules/ontology/timeseries/summary_subset.py",
    "modules/ontology/timeseries/summary_subset_index.py",
    "modules/ontology/timeseries/summary_subset_proof.py",
    "modules/ontology/timeseries/summary_window_projection.py",
    "modules/ontology/timeseries/summary_slices.py",
    "modules/ontology/timeseries/summary_slice_cache.py",
    "modules/ontology/timeseries/summary_projection.py",
    "modules/ontology/timeseries/summary_read_activity.py",
    "modules/ontology/timeseries/summary_publication_guard.py",
    "modules/ontology/timeseries/summary_worker_lease.py",
    "modules/ontology/timeseries/cohort.py",
    "modules/ontology/timeseries/cohort_candidate_pages.py",
    "modules/ontology/timeseries/cohort_identity.py",
    "modules/ontology/timeseries/cohort_queries.py",
    "modules/ontology/timeseries/source_admission.py",
    "modules/ontology/timeseries/source_asset_access.py",
    "modules/ontology/timeseries/source_ref_access.py",
    "modules/ontology/timeseries/catalog.py",
    "modules/ontology/timeseries/direct_access.py",
    "modules/ontology/timeseries/direct_observations.py",
    "modules/ontology/timeseries/history_batch.py",
    "modules/ontology/timeseries/observations.py",
    "modules/ontology/timeseries/snapshot.py",
    "modules/ontology/timeseries/service.py",
    "modules/ontology/timeseries/service_types.py",
    "modules/ontology/timeseries/track_support.py",
    "modules/ontology/timeseries/source_tables.py",
    "modules/ontology/timeseries/summary_integrity.py",
    "modules/ontology/timeseries/cohort_execution.py",
    "modules/ontology/timeseries/source_matrix_query.py",
    "modules/ontology/timeseries/cohort_limits.py",
    "modules/ontology/timeseries/visibility.py",
    "modules/ontology/read_cache/identity.py",
)


def sources_hash() -> str:
    """SHA-256 over the path and normalized text of every module in ``SOURCES``."""

    digest = hashlib.sha256()
    for relative in SOURCES:
        text = (_BACKEND / relative).read_bytes().replace(b"\r\n", b"\n")
        digest.update(relative.encode() + b"\0" + hashlib.sha256(text).digest())
    return digest.hexdigest()


def load() -> dict[str, Any]:
    return json.loads(CONTRACT_PATH.read_text())


def record(justification: str) -> dict[str, Any]:
    """Append the current version and hash to the contract's history."""

    if not justification.strip():
        raise ValueError("a justification is required")
    contract = load() if CONTRACT_PATH.exists() else {"history": []}
    contract["history"].append(
        {
            "version": READ_CACHE_FORMAT_VERSION,
            "sources_sha256": sources_hash(),
            "justification": justification.strip(),
        }
    )
    CONTRACT_PATH.write_text(json.dumps(contract, indent=2) + "\n")
    return contract


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "record":
        raise SystemExit(__doc__)
    record(sys.argv[2])
