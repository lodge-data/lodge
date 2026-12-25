import uuid
from abc import ABC, abstractmethod
from typing import Any, ClassVar

from sqlmodel import Session

from backend.core.auth.base import AuthUser


class UnknownSourceTypeError(KeyError):
    """Raised when a publication is requested for an unregistered source_type."""


class PublishAdapter(ABC):
    """Per-source-type publish strategy.

    Each publishable workspace type registers one adapter
    that freezes the current live state into a JSON-serializable payload
    and reports the source's display name in the same pass. Read paths
    live with the matching agent tool, which consumes the payload shape
    this adapter produced.
    """

    source_type: ClassVar[str]
    schema_version: ClassVar[int] = 1

    @abstractmethod
    def build_snapshot(
        self,
        session: Session,
        source_id: uuid.UUID,
        *,
        project_id: uuid.UUID,
        source_version_id: uuid.UUID | None = None,
        actor: AuthUser | None = None,
    ) -> tuple[dict[str, Any], str]:
        """Return ``(payload, source_name)`` for the given source.

        Implementations MUST verify the source row exists AND belongs to
        ``project_id``, raising LookupError otherwise. This prevents a
        member of project A from freezing workspace content belonging to
        project B by passing its UUID as ``source_id``. The caller
        verifies the user's project access separately.

        ``source_version_id`` is a direct ``AssetVersion`` row id whose
        ``payload_json`` is the snapshot to rebuild from. Adapters
        that do not support version pinning raise ``LookupError``.

        ``actor`` is the person publishing. An adapter whose snapshot reads
        governed rows through the per-person export selection (a
        mapping-backed network reads its tables' rows) admits them as this
        person and refuses without one.
        """


_registry: dict[str, PublishAdapter] = {}


def register_adapter(adapter: PublishAdapter) -> None:
    _registry[adapter.source_type] = adapter


def get_adapter(source_type: str) -> PublishAdapter:
    try:
        return _registry[source_type]
    except KeyError as exc:
        raise UnknownSourceTypeError(source_type) from exc


def registered_source_types() -> frozenset[str]:
    """Return the set of currently-registered ``source_type`` keys.

    Public read-only view of the adapter registry — preferred over
    reaching into ``_registry`` so audit + introspection callers
    don't break if the storage shape ever changes.
    """
    return frozenset(_registry)
