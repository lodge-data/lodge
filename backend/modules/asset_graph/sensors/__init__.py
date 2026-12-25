"""Event-driven sensors — schedule assets when domain events fire.

A sensor declares ``(verb_patterns, target_asset_keys)``. When a
:class:`DomainEvent` matching any pattern arrives (via the
event bus), every asset listed in ``target_asset_keys``
gets scheduled on the scheduler's next tick. Sensors complement
the policy evaluator: evaluator fires on time-based triggers
(SLA + upstream-fresher); sensors fire on event-based triggers
(connector sync complete, tag applied, external webhook).

Matching uses ``fnmatch.fnmatchcase`` over verbs (case-sensitive
on every platform, unlike plain ``fnmatch`` which is case-
insensitive on Windows) — same semantics as the notification
subscription matcher — so callers can write
``connector.*.sync_complete`` to catch every connector's sync
completion.

Scope: the decorator + registry + pure matcher. The scheduler-
side integration ("consume DomainEvents in the tick, union
sensor-triggered assets with policy-triggered assets, dispatch
the union") lands in a follow-up. Keeping this primitive narrow lets
it ship with unit tests only.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Optional

from backend.modules.asset_graph.core.registry import AssetGraphError
from backend.modules.asset_graph.core.types import AssetKey, _validate_key


class SensorAlreadyRegisteredError(AssetGraphError):
    """Raised when ``@sensor`` is applied to a name already in the
    registry — same double-register-is-a-bug contract as the
    asset decorator."""


class SensorNotFoundError(AssetGraphError):
    """Raised by :func:`get_sensor` when the name isn't
    registered."""


@dataclass(frozen=True)
class SensorDefinition:
    """One sensor: a pattern → target-assets mapping.

    ``name`` is the admin-visible identifier (log lines, future
    UI). Distinct from the patterns/targets so two sensors can
    watch overlapping verb namespaces with different target sets
    (e.g., "hydrate-cache-on-sync" and "notify-ops-on-sync").

    ``verb_patterns`` is a tuple of fnmatch globs — ``*`` matches
    any char sequence within a verb segment, ``?`` one char.
    Empty tuple means the sensor never fires (useful for
    stubbing during development); the decorator rejects this at
    registration time to prevent accidental dead sensors.

    ``targets`` is the frozenset of asset keys to schedule on
    match. Key FORMAT is validated eagerly at decoration time
    via ``_validate_key`` (catches typos anchored on the
    decorator line). EXISTENCE in the asset registry is
    validated lazily by the scheduler integration to avoid
    import-order traps — sensor modules often register before
    every asset module has been imported.
    """

    name: str
    verb_patterns: tuple[str, ...]
    targets: frozenset[AssetKey]
    description: Optional[str] = None
    # Callable that the scheduler invokes on match. Usually
    # unused (``None`` = "just schedule the targets"); set when
    # the sensor needs to preprocess the event (e.g., extract
    # a partition key from the payload). The scheduler-side
    # dispatch hook lands with the follow-up integration.
    handler: Optional[Callable[..., Any]] = field(default=None)


@dataclass(frozen=True)
class SensorDispatchRequest:
    """One concrete materialization request emitted by a sensor.

    ``include_upstream`` lets event-derived sensors distinguish
    "run this leaf and every declared upstream first" from "the
    event itself proves the upstream is already fresh; run only
    the downstream partition." The latter is the natural shape for
    ``document.chunks.materialized`` → ``entities`` / vectors.
    """

    asset_key: AssetKey
    partition_key: Optional[str] = None
    include_upstream: bool = True
    metadata: Mapping[str, Any] = field(default_factory=dict)


_registry: dict[str, SensorDefinition] = {}


def sensor(
    *,
    name: str,
    triggers: Iterable[str],
    targets: Iterable[AssetKey],
    description: Optional[str] = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator that registers the wrapped function as an
    event-driven sensor. ``name`` must be unique; ``triggers``
    is a non-empty iterable of fnmatch verb globs; ``targets``
    is a non-empty iterable of asset keys to schedule on match.
    Rejects empty triggers or targets — an empty sensor is
    almost certainly a typo, and silent dead sensors are the
    kind of debug trap we don't want to build in.
    """
    trigger_tuple = tuple(triggers)
    target_set = frozenset(targets)
    if not trigger_tuple:
        raise ValueError(f"Sensor {name!r} must declare at least one trigger pattern.")
    if not target_set:
        raise ValueError(f"Sensor {name!r} must declare at least one target asset key.")
    for target in target_set:
        _validate_key(target)

    def wrap(func: Callable[..., Any]) -> Callable[..., Any]:
        if name in _registry:
            raise SensorAlreadyRegisteredError(
                f"Sensor {name!r} is already registered. Use "
                "_clear_sensor_registry() in tests, or pick a distinct name."
            )
        _registry[name] = SensorDefinition(
            name=name,
            verb_patterns=trigger_tuple,
            targets=target_set,
            description=description,
            handler=func,
        )
        return func

    return wrap


def get_sensor(name: str) -> SensorDefinition:
    try:
        return _registry[name]
    except KeyError as exc:
        raise SensorNotFoundError(f"No sensor registered for name {name!r}") from exc


def all_sensors() -> tuple[SensorDefinition, ...]:
    """Every registered sensor, name-sorted for determinism."""
    return tuple(_registry[k] for k in sorted(_registry))


def _clear_sensor_registry() -> None:
    """Test-only. Underscore prefix signals the same non-
    production contract as the asset registry's
    ``_clear_registry``."""
    _registry.clear()


def matches(verb: str, patterns: tuple[str, ...]) -> bool:
    """True iff ``verb`` matches any fnmatch pattern in
    ``patterns``. Case-sensitive. Returns False for an empty
    pattern tuple (defensive — the decorator rejects empty
    triggers, but a direct-construction caller could bypass
    that)."""
    return any(fnmatch.fnmatchcase(verb, pat) for pat in patterns)


def sensors_triggered_by(
    verbs: Iterable[str],
    sensors: Optional[Iterable[SensorDefinition]] = None,
) -> tuple[AssetKey, ...]:
    """Given an iterable of event verbs, return every asset key
    that should be scheduled. Union-ized across sensors + target
    sets; deduplicated; topologically-blind (the scheduler
    topologically sorts via the asset graph before dispatching).

    ``sensors`` defaults to the full registry. Callers that want
    to scope (e.g., run only a tenant's sensors) pass their own
    iterable.
    """
    verb_list = list(verbs)
    if not verb_list:
        return ()
    sensor_list = tuple(sensors) if sensors is not None else all_sensors()
    triggered: set[AssetKey] = set()
    for sensor_defn in sensor_list:
        for verb in verb_list:
            if matches(verb, sensor_defn.verb_patterns):
                triggered.update(sensor_defn.targets)
                # Inner-loop break — one match is enough to fire
                # the sensor. Keep walking the outer loop so
                # other sensors still get their chance.
                break
    return tuple(sorted(triggered))


__all__ = [
    "SensorAlreadyRegisteredError",
    "SensorDefinition",
    "SensorDispatchRequest",
    "SensorNotFoundError",
    "_clear_sensor_registry",
    "all_sensors",
    "get_sensor",
    "matches",
    "sensor",
    "sensors_triggered_by",
]
