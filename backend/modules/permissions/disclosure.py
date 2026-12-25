"""Which marking and subject-scope flags a read honours.

A signed-in read asks one disclosure dimension: ``read`` for rows and values,
``aggregate`` for counts, and so on. A read served to an anonymous visitor of a
published app is also a release to the public, which is what ``blocks_embed``
governs. Inside :func:`public_disclosure` every gate therefore asks its own
dimension *and* ``embed``: a marking or a subject policy that blocks either
withholds its target. Nothing a public visitor sees can be wider than what a
signed-in reader with no clearances sees, and nothing marked "not for public
release" reaches them.

The scope is ambient, like the branch and tenant scopes, so the existing read
handlers serve public reads unchanged. Only the public-app routes enter it.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from prometheus_client import Counter

from backend.core.auth.viewer_principal import is_app_viewer

#: The served app's live source projects inside a public read; None outside one.
_public_sources: ContextVar[tuple[uuid.UUID, ...] | None] = ContextVar(
    "lodge_public_sources", default=None
)

#: The dimension every public read honours in addition to the one it asks.
PUBLIC_RELEASE_DIMENSION = "embed"


@contextmanager
def public_disclosure(sources: Iterable[uuid.UUID] = ()) -> Iterator[None]:
    """Serve the reads in this block to the public.

    ``sources`` are the other projects the served app reads right now: its approved
    sources that are still live and releasable. A link from the app's project reaches
    an endpoint in one of them, and in no other project.
    """

    token = _public_sources.set(tuple(sources))
    try:
        yield
    finally:
        _public_sources.reset(token)


def is_public_disclosure() -> bool:
    return _public_sources.get() is not None


def public_source_projects() -> tuple[uuid.UUID, ...]:
    """The served app's live source projects; none outside a public read."""

    return _public_sources.get() or ()


def blocking_dimensions(dimension: str) -> tuple[str, ...]:
    """The dimensions whose blocking flag withholds a target for this read."""

    if is_public_disclosure() and dimension != PUBLIC_RELEASE_DIMENSION:
        return (dimension, PUBLIC_RELEASE_DIMENSION)
    return (dimension,)


_PUBLIC_DECISIONS = Counter(
    "lodge_public_read_decisions_total",
    "Policy and marking decisions made for anonymous public-app reads.",
    labelnames=("gate", "surface", "decision"),
)


def public_read_decisions_counted(
    actor: Any, gate: str, surface: str, decisions: list[dict]
) -> bool:
    """Count a published-app viewer's read decisions instead of writing audit rows.

    True when ``actor`` is a guest or an anonymous visitor. One audit row per
    request would let any link holder flood the deployment-wide audit chain, and
    a signed-in guest's reads are many; the counts keep the evidence without
    that cost.
    """

    if not is_app_viewer(actor):
        return False
    for item in decisions:
        _PUBLIC_DECISIONS.labels(gate, surface, str(item.get("decision"))).inc()
    return True


__all__ = [
    "PUBLIC_RELEASE_DIMENSION",
    "public_read_decisions_counted",
    "blocking_dimensions",
    "is_public_disclosure",
    "public_disclosure",
    "public_source_projects",
]
