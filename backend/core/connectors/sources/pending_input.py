"""Whether a live source has input waiting, answered without running a sync.

A live pipeline runs one window after another. A source whose input lands in
Lodge's own storage first (a push gateway, a broker subscription) can answer
"is anything waiting?" with one query, so an idle live run sleeps until its
intake wakes it instead of syncing nothing every few seconds. Sources that
cannot answer without calling their provider do not implement the probe, and
their live runs keep running every window.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from sqlmodel import Session

from backend.core.connectors.sources.registry import SourceRegistry, SourceRegistryError


@runtime_checkable
class PendingInputProbe(Protocol):
    """A source that can tell, from Lodge's database alone, whether input is waiting.

    Answering ``False`` lets a live run sleep, so a source that implements this
    must also wake its runs once new input commits: call
    ``backend.modules.managed_pipelines.runs.stream_idle.wake_idle_runs`` from
    its intake. Without the wake, its windows wait for the idle recheck.
    """

    @classmethod
    def has_pending_input(cls, session: Session, connector: Any) -> bool: ...


def pending_input(session: Session, connector: Any) -> bool | None:
    """``True`` or ``False`` from a probing source; ``None`` when the source cannot tell."""

    try:
        source_cls = SourceRegistry.get(connector.connector_type)
    except SourceRegistryError:
        return None
    if not isinstance(source_cls, PendingInputProbe):
        return None
    return bool(source_cls.has_pending_input(session, connector))


__all__ = ["PendingInputProbe", "pending_input"]
