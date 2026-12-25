"""``@asset`` decorator + in-process registry.

The decorator registers one :class:`AssetDefinition` at import
time. Asset modules get imported when Python first loads them —
typically from scheduler startup or an explicit runtime import path.

The registry is a module-level dict keyed by ``AssetKey``.
Re-registering the same key raises :class:`AssetAlreadyRegisteredError`
— easy to hit on hot reload during development but never silently
shadow a prior definition, which would be a nasty debugging trap.
Test helpers call :func:`clear_registry` to start from empty.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any, Callable, Iterable, Optional

from backend.modules.asset_graph.core.types import (
    AssetDefinition,
    AssetKey,
    _validate_key,
)

if TYPE_CHECKING:
    pass

# Module-level registry. Cross-process discovery should use a durable
# registry instead of relying on import side effects.
_registry: dict[AssetKey, AssetDefinition] = {}


class AssetGraphError(Exception):
    """Base class for errors raised by the asset-graph module.

    Distinct from built-in exceptions so callers can target
    asset-graph problems specifically without accidentally
    catching the framework's own ``ValueError`` /``KeyError``
    raises from unrelated code paths (a plain ``except KeyError``
    around ``get_asset`` would otherwise silently swallow missing-
    asset errors — exactly the bug class a dedicated registry
    module exists to prevent)."""


class AssetAlreadyRegisteredError(AssetGraphError):
    """Raised when ``@asset`` is applied to a key already in the
    registry. Prevents silent shadowing on double-import or a
    copy-paste typo."""


class AssetNotFoundError(AssetGraphError):
    """Raised by :func:`get_asset` when the key isn't registered."""


def asset(
    *,
    key: Optional[AssetKey] = None,
    deps: Optional[Iterable[AssetKey]] = None,
    description: Optional[str] = None,
    freshness_sla: Optional[timedelta] = None,
    group: Optional[str] = None,
    # Either flavor of partition spec, or None for unpartitioned.
    # Runtime annotation is ``Any`` so the import-cycle-free
    # TYPE_CHECKING shim in types.py stays consistent.
    partitions: Optional[Any] = None,
    resumable: bool = False,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator that registers the wrapped function as a
    software-defined asset.

    ``key`` defaults to the decorated function's ``__name__`` so
    the simple case is ``@asset\ndef my_asset(): ...``. Override
    when the function name clashes or carries noise (leading
    underscore, common verbs).

    The decorator returns the original function unchanged —
    callers can still invoke it directly from tests. The side
    effect is the registry insertion.

    ``resumable`` is the :class:`AssetDefinition` declaration of the same
    name: set it only when an interrupted run, started again, redoes none
    of the work it committed.
    """
    dep_set = frozenset(deps or ())
    for dep in dep_set:
        _validate_key(dep)

    def wrap(func: Callable[..., Any]) -> Callable[..., Any]:
        resolved_key = key or func.__name__
        _validate_key(resolved_key)
        if resolved_key in _registry:
            raise AssetAlreadyRegisteredError(
                f"Asset {resolved_key!r} is already registered. "
                "Use clear_registry() in tests, or pick a distinct key."
            )
        # Guard against self-deps — a later cycle-detection pass in
        # the DAG builder would catch this, but failing early gives
        # a clearer stacktrace anchored on the offending decorator.
        if resolved_key in dep_set:
            raise ValueError(f"Asset {resolved_key!r} cannot declare itself as a dep.")
        _registry[resolved_key] = AssetDefinition(
            key=resolved_key,
            compute=func,
            deps=dep_set,
            description=description,
            freshness_sla=freshness_sla,
            group=group,
            partitions=partitions,
            resumable=resumable,
        )
        return func

    return wrap


def get_asset(key: AssetKey) -> AssetDefinition:
    """Look up a registered asset definition by key."""
    try:
        return _registry[key]
    except KeyError as exc:
        raise AssetNotFoundError(f"No asset registered for key {key!r}") from exc


def all_assets() -> tuple[AssetDefinition, ...]:
    """Return every registered asset in declaration order — the
    order is key-sorted so repeated calls are deterministic even
    across restarts (module import order varies with filesystem
    enumeration)."""
    return tuple(_registry[k] for k in sorted(_registry))


def _clear_registry() -> None:
    """Drop every registered asset. Test-only — the underscore
    prefix signals non-production to every reader. Production
    code has no reason to wipe in-memory asset definitions."""
    _registry.clear()


__all__ = [
    "AssetAlreadyRegisteredError",
    "AssetGraphError",
    "AssetNotFoundError",
    "_clear_registry",
    "all_assets",
    "asset",
    "get_asset",
]
