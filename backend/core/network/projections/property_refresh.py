"""When a projection run rotates the property revision colour artifacts key on.

Typed property values change colours without changing graph topology, and
fingerprinting the values themselves is far too expensive. So a run rotates
the revision unless it can prove no typed value changed since the last build.

The proof cannot rest on writers declaring their changes: typed values are
written by bulk COPY, branch merges, dedup repoints, foreign-key cascades and
raw SQL. It rests on the read-cache data version instead
(``backend/migrations/read_version_triggers.py``): statement-level triggers on
``ontology_property_values``, ``ontology_property_definitions`` and every other
entity read input append one ``read_cache_changes`` row per project and writing
transaction, and ``(max(id), count(*))`` over a project's rows moves with every
committed write, including one that commits after a later-starting writer and
across log compaction. The version also moves on writes colours do not read
(an entity renamed, a relationship added); those cost one extra colour rebuild,
never a stale colour.

A version proves nothing when the triggers that maintain it are missing, or when
the building transaction has itself written a versioned table: its own row is
shared with whatever it writes later, so the version would not move again.
Either case rotates.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.binary.property_revision import PROPERTY_REVISION_KEY
from backend.modules.ontology.read_cache.fence import triggers_installed

#: Projection metadata: the data version the revision was built against.
PROPERTY_INPUTS_VERSION_KEY = "property_inputs_version"

_VERSION = text(
    """
    SELECT coalesce(max(id), 0) AS top, count(*) AS changes
      FROM read_cache_changes WHERE project_id = :project_id
    """
)

_OWN_WRITES = text(
    """
    SELECT EXISTS (
        SELECT 1 FROM read_cache_changes
         WHERE project_id = :project_id
           AND xact_id = (pg_current_xact_id_if_assigned()::text)::bigint)
    """
)


def read_property_inputs_version(session: Session, *, project_id: uuid.UUID) -> str | None:
    """The project's data version, taken before the build reads any input.

    ``None`` when the version triggers (which cover the typed value and
    definition tables) are not all in force: the version would then not move
    with a typed write.
    """
    if not triggers_installed(session):
        return None
    row = session.execute(_VERSION, {"project_id": project_id}).one()
    return f"{int(row.top)}.{int(row.changes)}"


def wrote_property_inputs(session: Session, *, project_id: uuid.UUID) -> bool:
    """Whether this transaction has written a versioned table of ``project_id``."""
    return bool(session.execute(_OWN_WRITES, {"project_id": project_id}).scalar_one())


def next_property_revision(
    session: Session,
    *,
    project_id: uuid.UUID,
    previous_metadata: dict[str, Any],
    inputs_version: str | None,
    inputs_unchanged: bool,
) -> dict[str, Any]:
    """Revision metadata for this run: kept only on a proven no-op, else rotated."""
    previous_revision = previous_metadata.get(PROPERTY_REVISION_KEY)
    keep = (
        inputs_unchanged
        and bool(previous_revision)
        and inputs_version is not None
        and previous_metadata.get(PROPERTY_INPUTS_VERSION_KEY) == inputs_version
        and not wrote_property_inputs(session, project_id=project_id)
    )
    return {
        PROPERTY_REVISION_KEY: str(previous_revision) if keep else str(uuid.uuid4()),
        PROPERTY_INPUTS_VERSION_KEY: inputs_version,
    }
