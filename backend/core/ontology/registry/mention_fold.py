"""Properties and context an entity shows, as a function of the mentions folded into it.

A mention is one source contribution projected onto the entity (or the
creation of a hand-made record). Mentions are folded in a fixed order, the
contribution's ``(created_at, id)``, so the entity shows the same properties
and context whichever order the mentions were processed in, and a rebuild from
the contributions reaches them exactly: on a conflict the earliest mention wins.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from backend.core.ontology.registry.property_merging import merge_mention_properties

CONTEXT_SEPARATOR = " | "
DOCUMENT_KIND = "document"


def naive_utc(value: datetime) -> datetime:
    """``value`` as naive UTC, the one form a database timestamp and a clock reading share."""

    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


@dataclass(frozen=True)
class Mention:
    """One input to an entity: ``order`` is ``(created_at as naive UTC, id as text)``."""

    order: tuple[datetime, str]
    properties: Mapping[str, Any]
    context: str
    document: str | None


def mention_document(source_asset_kind: str, source_asset_id: Any) -> str | None:
    """The document a contribution counts as, or None for any other source."""

    return str(source_asset_id) if source_asset_kind == DOCUMENT_KIND else None


def fold_properties(
    mentions: Iterable[Mention], base: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Properties after folding ``mentions`` in order, over ``base`` (values of unknown origin).

    Truthy values merge by ``merge_mention_properties`` (the earliest keeps a
    conflict). A falsy value (0, false, an empty string) is kept when no mention
    gave the name a truthy one, the earliest such value first, as a record keeps
    the falsy values it was created with.
    """

    ordered = sorted(mentions, key=lambda mention: mention.order)
    folded: dict[str, Any] = dict(base or {})
    for mention in ordered:
        folded = merge_mention_properties(folded, dict(mention.properties))
    for mention in ordered:
        for name, value in mention.properties.items():
            if name not in folded:
                folded[name] = value
    return folded


def fold_context(mentions: Iterable[Mention], foreign: Iterable[str] = ()) -> str:
    """Context segments of the mentions that are new to their document, in order.

    A mention with no document always counts, one with a document only the
    first time that document appears. ``foreign`` segments (text no mention
    explains) stay in front.
    """

    segments = [segment for segment in foreign if segment]
    seen: set[str] = set()
    for mention in sorted(mentions, key=lambda item: item.order):
        if mention.document is not None:
            if mention.document in seen:
                continue
            seen.add(mention.document)
        if mention.context:
            segments.append(mention.context)
    return CONTEXT_SEPARATOR.join(segments)


def foreign_segments(stored: str, explained: str) -> list[str]:
    """Segments of ``stored`` context that the mentions' own context does not contain."""

    known = set(explained.split(CONTEXT_SEPARATOR)) if explained else set()
    return [s for s in (stored or "").split(CONTEXT_SEPARATOR) if s and s not in known]
