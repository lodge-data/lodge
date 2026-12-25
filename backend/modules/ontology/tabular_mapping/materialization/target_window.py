"""What a relationship's per-window target lookup provides."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class TargetWindow(Protocol):
    """Targets for exactly one write window of source rows.

    The row path prefetches the window's identities, reads targets with
    ``get``, asks ``unresolved_reason`` for a value that linked to nothing,
    and releases the window before the next one.
    """

    def normalized_identity(self, identity: tuple[Any, ...]) -> tuple[Any, ...] | None: ...

    def prefetch(self, identities: set[tuple[Any, ...]]) -> None: ...

    def get(self, identity: tuple[Any, ...], default: Any = None) -> Any: ...

    def unresolved_reason(self, identity: tuple[Any, ...]) -> str | None: ...

    def release_window(self) -> None: ...


__all__ = ["TargetWindow"]
