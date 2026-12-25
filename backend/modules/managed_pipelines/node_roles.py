"""One place that knows which output role a node type emits, and which
roles a node type reads from upstream.

Before this module the mapping lived as literals scattered across the
runtimes: the emitted role was a string at each ``mark_node_succeeded``
call site, and the consumed set was a string at each
``upstream_output_rows`` call site. That was survivable while only the real
runtimes produced output, because a producer and its consumer were written
in the same change and reviewed together.

Test mocks break that assumption. A mock stands in for a node's execution,
so it has to emit the role the real node would have emitted. Emit anything
else and the consumer's role filter drops the rows, the consumer skips on
"no incoming rows", and the scenario reports a PASS for a chain that never
ran -- worse than no test at all. A second copy of the mapping maintained
alongside the mock layer would drift into exactly that failure, so the
runtimes and the mock layer both read the constants defined here.

``consumed_roles`` returning ``None`` means the node type reads every role
its upstream offers; only propose/execute/report filter today.
"""

from __future__ import annotations

from typing import Any, Optional

from backend.models.pipelines.enums import ManagedPipelineNodeType
from backend.modules.managed_pipelines.typed_io.common import UPSTREAM_OUTPUT_ROLE_KEY

# Roles emitted by the ontology operation runtimes.
ONTOLOGY_ENTITIES_ROLE = "ontology_entities"
ONTOLOGY_OPERATION_RUNS_ROLE = "ontology_operation_runs"
ONTOLOGY_OPERATION_RESULTS_ROLE = "ontology_operation_results"
ONTOLOGY_OPERATION_REPORT_ROLE = "ontology_operation_report"

# Roles emitted by the enrichment, transform, connector, and table runtimes.
GEOCODED_ROWS_ROLE = "geocoded_rows"
WEB_ENRICHED_ROWS_ROLE = "web_enriched_rows"
DATATABLE_MATERIALIZATION_ROLE = "datatable_materialization"
TRANSFORM_OUTPUT_ROLE = "transform_output"
CONNECTOR_OUTPUT_ROLE = "connector_output"
CONNECTOR_PASSTHROUGH_DATATABLE_ROLE = "connector_passthrough_datatable"
CONNECTOR_SYNC_JOB_ROLE = "connector_sync_job"
FUNCTION_OUTPUT_ROLE = "function_output"
MODEL_PREDICTIONS_ROLE = "model_predictions"
MODEL_CANDIDATE_VERSION_ROLE = "model_candidate_version"
PROPERTY_WRITEBACK_ROWS_ROLE = "property_writeback_rows"
VIDEO_MARKERS_ROLE = "video_markers"

# The rows a downstream operation consumer will accept. Any of
# the three carries an ``operation_run_id``, which is what those nodes read.
OPERATION_RUN_ROLES = frozenset(
    {
        ONTOLOGY_OPERATION_RUNS_ROLE,
        ONTOLOGY_OPERATION_RESULTS_ROLE,
        ONTOLOGY_OPERATION_REPORT_ROLE,
    }
)

# Config key an agent_run node uses to name the role it publishes under.
# Private: the canonical spelling of this key is the literal used by the
# agent runtimes (agent_task_runtime, agent_task_runtime_contracts,
# typed_io.service). This module does not set itself up as a competing
# definition of it -- see UPSTREAM_OUTPUT_ROLE_KEY, imported above from
# typed_io.common rather than redeclared.
_ROW_OUTPUT_ROLE_KEY = "row_output_role"

# Ordered by primacy: a node that emits several assets lists them in the order
# a mock should prefer. Some nodes really do publish two (their runs AND
# the entities it created) and connector_sync three, so a single-role mapping
# would make those types unmockable for a consumer wired to the second output.
_EMITTED_ROLES: dict[str, tuple[str, ...]] = {
    ManagedPipelineNodeType.ONTOLOGY_QUERY.value: (ONTOLOGY_ENTITIES_ROLE,),
    ManagedPipelineNodeType.GEOCODE.value: (GEOCODED_ROWS_ROLE,),
    ManagedPipelineNodeType.WEB_ENRICH.value: (WEB_ENRICHED_ROWS_ROLE,),
    ManagedPipelineNodeType.DATATABLE_MATERIALIZATION.value: (DATATABLE_MATERIALIZATION_ROLE,),
    ManagedPipelineNodeType.TRANSFORM_RUN.value: (TRANSFORM_OUTPUT_ROLE,),
    ManagedPipelineNodeType.CONNECTOR_SYNC.value: (
        CONNECTOR_OUTPUT_ROLE,
        CONNECTOR_PASSTHROUGH_DATATABLE_ROLE,
        CONNECTOR_SYNC_JOB_ROLE,
    ),
    ManagedPipelineNodeType.FUNCTION_RUN.value: (FUNCTION_OUTPUT_ROLE,),
    ManagedPipelineNodeType.MODEL_PREDICT.value: (MODEL_PREDICTIONS_ROLE,),
    ManagedPipelineNodeType.MODEL_TRAIN.value: (MODEL_CANDIDATE_VERSION_ROLE,),
    ManagedPipelineNodeType.PROPERTY_WRITEBACK.value: (PROPERTY_WRITEBACK_ROWS_ROLE,),
    ManagedPipelineNodeType.VIDEO_ANNOTATIONS.value: (VIDEO_MARKERS_ROLE,),
}


def propose_input_role(config: dict[str, Any]) -> str:
    """The upstream output role an operation-consuming node reads.

    Shared by the runtime's row filter, the zero-row skip diagnostic, and
    the mock role check so the three cannot drift.
    """

    configured_role = str((config or {}).get(UPSTREAM_OUTPUT_ROLE_KEY) or "").strip()
    return configured_role or ONTOLOGY_ENTITIES_ROLE


def emitted_roles(node_type: str, config: dict[str, Any] | None = None) -> tuple[str, ...]:
    """Every role a real node of this type publishes output under, best first.

    Empty for node types that emit no rows a consumer would filter on
    (notification, external_webhook, stream_analytics), and for ``agent_run``
    when the node does not configure one -- the agent case falls back to what
    its consumer reads, which the mock layer resolves from the live typed
    contracts.
    """

    if node_type == ManagedPipelineNodeType.AGENT_RUN.value:
        configured = str((config or {}).get(_ROW_OUTPUT_ROLE_KEY) or "").strip()
        return (configured,) if configured else ()
    if (
        node_type == ManagedPipelineNodeType.ONTOLOGY_QUERY.value
        and (config or {}).get("record_kind") == "actions"
    ):
        return (ONTOLOGY_OPERATION_RUNS_ROLE,)
    return _EMITTED_ROLES.get(node_type, ())


def emitted_role(node_type: str, config: dict[str, Any] | None = None) -> Optional[str]:
    """The role a mock should default to for this node type: the primary one.

    Prefer :func:`emitted_roles` where a consumer's preference can be taken
    into account; a node with several outputs is only correctly mocked by
    picking the one its consumer actually reads.
    """

    roles = emitted_roles(node_type, config)
    return roles[0] if roles else None


def consumed_roles(
    node_type: str, config: dict[str, Any] | None = None
) -> Optional[frozenset[str]]:
    """The upstream roles a node of this type reads.

    ``None`` means unfiltered: it reads every role its upstream offers, which
    matches ``upstream_output_rows``' own ``roles: Optional[set[str]] = None``.
    Every remaining node type is unfiltered now that the operation nodes,
    which were the only ones that narrowed, are gone.
    """

    return None


__all__ = [
    "CONNECTOR_OUTPUT_ROLE",
    "CONNECTOR_PASSTHROUGH_DATATABLE_ROLE",
    "CONNECTOR_SYNC_JOB_ROLE",
    "DATATABLE_MATERIALIZATION_ROLE",
    "GEOCODED_ROWS_ROLE",
    "ONTOLOGY_ENTITIES_ROLE",
    "ONTOLOGY_OPERATION_REPORT_ROLE",
    "ONTOLOGY_OPERATION_RESULTS_ROLE",
    "ONTOLOGY_OPERATION_RUNS_ROLE",
    "FUNCTION_OUTPUT_ROLE",
    "OPERATION_RUN_ROLES",
    "TRANSFORM_OUTPUT_ROLE",
    "UPSTREAM_OUTPUT_ROLE_KEY",
    "WEB_ENRICHED_ROWS_ROLE",
    "consumed_roles",
    "emitted_role",
    "emitted_roles",
    "propose_input_role",
]
