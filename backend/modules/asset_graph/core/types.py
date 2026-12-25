"""Core types for the asset graph.

``AssetKey`` is the stable string identifier for one software-
defined asset. It is distinct from the polymorphic ``AssetKind``
registry in ``backend/modules/assets`` — that enumerates the eight
user-facing asset tables (entity/document/…) a user sees in the
workspace; this is the key space for declarative materializations
(jobs that produce data). A single ``AssetKey`` may materialize
into any of those tables or into nothing at all (e.g. a
metrics asset that writes to Prometheus).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Callable, Optional

if TYPE_CHECKING:
    # Either flavor of partition spec is acceptable on @asset:
    # time-based for batch/SLA-driven assets, dynamic for per-entity
    # assets where the key set is whatever rows exist now.
    PartitionsSlot = "PartitionSpec | DynamicPartitionsSpec"

#: ``AssetKey`` is a type alias for clarity. Keys are plain strings
#: under the hood — no opaque type — so Python introspection, error
#: messages, and serialization stay simple. The validator runs at
#: decoration time to catch typos and illegal characters.
AssetKey = str

# Letters, digits, underscore, dot, hyphen. No slashes or spaces.
# The dot is allowed so groups can namespace (``billing.invoices``).
_VALID_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _validate_key(key: str) -> None:
    if not key or not _VALID_KEY.match(key):
        raise ValueError(
            f"Invalid asset key {key!r}. Keys must start with a letter or "
            "digit and contain only letters, digits, ``_``, ``.``, or ``-``."
        )


@dataclass(frozen=True)
class AssetDefinition:
    """One declarative asset.

    ``compute`` is the materialization function the runtime calls.
    Later layers (the DAG builder, scheduler, memoization cache)
    add kwargs the decorator can forward into the call — deps, a
    run context, partition keys. The signature is kept loose
    (``Callable[..., Any]``) so those additions don't require a
    schema migration on saved asset definitions (if later
    persisted).

    ``deps`` is the set of ``AssetKey``s this asset reads from.
    The DAG builder uses it to resolve materialization
    order + detect cycles. Deps are validated against the registry
    lazily at DAG-build time rather than at decoration time so
    out-of-order module imports don't trigger spurious
    ``AssetNotFoundError``s.

    ``freshness_sla`` is an advisory timedelta — "this asset should
    be no older than N". Consumed by the auto-materialization
    policy + the staleness badge; ignored by this dataclass
    itself. Stored here so the SLA lives next to its asset definition
    and the decorator stays a single source of truth.

    ``group`` is a display bucket for the admin UI (e.g., "etl",
    "reporting"). Optional.

    ``partitions`` makes the asset partitioned — compute runs
    once per partition key with the key injected via
    ``RunContext.partition_key``. None means the asset is a
    "single partition" (the default): it has one output and
    compute runs once per tick. The slot accepts either a
    time-based :class:`PartitionSpec` (daily/hourly,
    enumerable from a window) or a :class:`DynamicPartitionsSpec`
    (per-entity, key set persists in the DB and grows as
    new entities arrive).

    ``resumable`` declares that a run interrupted mid-compute and started
    again keeps everything the interrupted run committed and does not redo
    it: the compute commits its work in units and skips units already done.
    Only such an execution hands itself back to the queue when the worker
    shuts down, and only it may tell the deployer it can be restarted
    through (``resume=handoff``). An asset that replays from the start, or
    reads upstream results passed in memory, must leave it False.
    """

    key: AssetKey
    compute: Callable[..., Any]
    deps: frozenset[AssetKey] = field(default_factory=frozenset)
    description: Optional[str] = None
    freshness_sla: Optional[timedelta] = None
    group: Optional[str] = None
    # Runtime type is "PartitionSpec | DynamicPartitionsSpec | None"
    # but TYPE_CHECKING-only imports keep the module import-cycle
    # free; ``Any`` is the runtime annotation.
    partitions: Optional[Any] = None
    resumable: bool = False
