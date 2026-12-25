"""Source registry — maps `connector_type` strings to `Source` classes.

Concrete source modules register themselves at import time via the
`@SourceRegistry.register` decorator. The package-level `__init__.py`
imports every source module eagerly so the registry is populated
before any consumer (the worker, the `/api/connectors/types` endpoint,
etc.) looks up a source class.

Lookup is by the `connector_type` string stored in the
`connector_configs.connector_type` column. Adding a new connector type
is a single file under `backend/core/connectors/sources/` plus an
import line in `__init__.py`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.core.connectors.sources.base import Source


class SourceRegistryError(RuntimeError):
    """Raised when a source lookup or registration fails."""


class _SourceRegistry:
    """Singleton store of registered `Source` subclasses."""

    def __init__(self) -> None:
        self._by_type: dict[str, type[Source]] = {}

    def register(self, source_cls: type[Source]) -> type[Source]:
        """Decorator that registers a Source subclass by its connector_type.

        Usage::

            @SourceRegistry.register
            class GoogleDriveSource(Source):
                connector_type = "google_drive"
                ...

        The decorator returns the class unchanged so it can be chained
        with other decorators and used in class definitions naturally.
        """
        connector_type = getattr(source_cls, "connector_type", None)
        if not connector_type or not isinstance(connector_type, str):
            raise SourceRegistryError(
                f"{source_cls.__name__} must define a non-empty `connector_type` class attribute "
                "before it can be registered."
            )
        output_kinds = getattr(source_cls, "OUTPUT_KINDS", ())
        if not output_kinds:
            raise SourceRegistryError(
                f"{source_cls.__module__}.{source_cls.__name__} must declare "
                "non-empty OUTPUT_KINDS or inherit them from a source base class."
            )
        existing = self._by_type.get(connector_type)
        if existing is not None and existing is not source_cls:
            raise SourceRegistryError(
                f"connector_type={connector_type!r} is already registered by "
                f"{existing.__module__}.{existing.__name__}; cannot register "
                f"{source_cls.__module__}.{source_cls.__name__}"
            )
        self._by_type[connector_type] = source_cls
        return source_cls

    def get(self, connector_type: str) -> type[Source]:
        """Look up a Source class by connector_type. Raises if unknown."""
        try:
            return self._by_type[connector_type]
        except KeyError as exc:
            known = sorted(self._by_type.keys())
            raise SourceRegistryError(
                f"No Source registered for connector_type={connector_type!r}. Known types: {known}"
            ) from exc

    def list_types(self) -> list[str]:
        """Return all registered connector_type strings, sorted."""
        return sorted(self._by_type.keys())

    def clear(self) -> None:
        """Wipe the registry. Tests only."""
        self._by_type.clear()


SourceRegistry = _SourceRegistry()
"""Module-level singleton. Import and use as `SourceRegistry.register(...)`."""
