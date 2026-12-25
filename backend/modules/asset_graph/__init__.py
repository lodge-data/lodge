"""Asset graph — Dagster-style declarative materialization.

A software-defined asset graph built on top of the explicit
lineage edges + materialization events. The submodules cover the
``@asset`` decorator + registry, the DAG builder with topological
sort + cycle detection, freshness policies + scheduled
auto-materialization, backfill tooling, and event-driven sensors.
"""

from backend.modules.asset_graph.core.dynamic_partitions import (
    DynamicPartitionsSpec,
    add_partition_key,
    has_partition_key,
    partition_keys,
    remove_partition_key,
)
from backend.modules.asset_graph.core.graph import (
    AssetCycleError,
    AssetGraph,
    UnresolvedDepError,
    build_graph,
)
from backend.modules.asset_graph.core.memoization import (
    compute_signature,
    should_rerun,
)
from backend.modules.asset_graph.core.partitions import (
    DailyPartitionSpec,
    HourlyPartitionSpec,
    PartitionSpec,
    keys_iter,
)
from backend.modules.asset_graph.core.policies import (
    PolicyDecision,
    PolicyPlan,
    StaleReason,
    evaluate_policies,
)
from backend.modules.asset_graph.core.registry import (
    AssetAlreadyRegisteredError,
    AssetGraphError,
    AssetNotFoundError,
    _clear_registry,
    all_assets,
    asset,
    get_asset,
)
from backend.modules.asset_graph.core.types import AssetDefinition, AssetKey
from backend.modules.asset_graph.dispatch import (
    DEFAULT_EVENT_LIMIT,
    DEFAULT_LOOKBACK,
    SensorDispatchResult,
    dispatch_sensor_triggered_assets,
    enqueue_asset_execution,
)
from backend.modules.asset_graph.runtime.backfill import (
    BackfillResult,
    PartitionRunResult,
    backfill_asset,
)
from backend.modules.asset_graph.runtime.runner import (
    AssetRunResult,
    MaterializationRunResult,
    RunContext,
    RunStatus,
    run_plan,
)
from backend.modules.asset_graph.sensors import (
    SensorAlreadyRegisteredError,
    SensorDefinition,
    SensorDispatchRequest,
    SensorNotFoundError,
    _clear_sensor_registry,
    all_sensors,
    get_sensor,
    matches,
    sensor,
    sensors_triggered_by,
)

__all__ = [
    "AssetAlreadyRegisteredError",
    "AssetCycleError",
    "AssetDefinition",
    "AssetGraph",
    "AssetGraphError",
    "AssetKey",
    "AssetNotFoundError",
    "AssetRunResult",
    "BackfillResult",
    "DEFAULT_EVENT_LIMIT",
    "DEFAULT_LOOKBACK",
    "DailyPartitionSpec",
    "DynamicPartitionsSpec",
    "HourlyPartitionSpec",
    "MaterializationRunResult",
    "PartitionRunResult",
    "PartitionSpec",
    "PolicyDecision",
    "PolicyPlan",
    "RunContext",
    "RunStatus",
    "SensorAlreadyRegisteredError",
    "SensorDefinition",
    "SensorDispatchRequest",
    "SensorDispatchResult",
    "SensorNotFoundError",
    "StaleReason",
    "UnresolvedDepError",
    "_clear_registry",
    "_clear_sensor_registry",
    "add_partition_key",
    "all_assets",
    "all_sensors",
    "asset",
    "backfill_asset",
    "build_graph",
    "compute_signature",
    "dispatch_sensor_triggered_assets",
    "enqueue_asset_execution",
    "evaluate_policies",
    "get_asset",
    "get_sensor",
    "has_partition_key",
    "keys_iter",
    "matches",
    "partition_keys",
    "remove_partition_key",
    "run_plan",
    "sensor",
    "sensors_triggered_by",
    "should_rerun",
]
