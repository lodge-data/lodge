"""Whether a read can differ between callers.

Every caller-specific difference in a read now comes from record access: row-level
security matches each row's access tuple against the caller's visible tuples, and
operation-only requirements (export, embed, agent, aggregate) are interned as access
tuples too. Enabled classification rules and transient holds also prevent sharing:
a held record may be hidden before its first immutable tuple exists.
A project whose reads can return another project's records (an edge or relationship
type that names another project, or a projection holding another project's nodes) is
caller-dependent too: whether a caller sees those records depends on that project's
access, which this project's tuples do not describe.

Reads that return only the project's graph (its entities and relationships, their
properties, labels and coordinates, and the projections built from them) ask the
narrower ``GRAPH_DEPENDENCE_COLUMNS``: whether any of those records carries a
requirement now. A tuple is interned for good, so the project-wide probe stays
true once anything (a file, a table, a since-opened record) was ever restricted.
The response cache keeps the project-wide probe: its reads also join mappings,
tables and sources that are not graph records.
Anything that caches a read across callers must ask this module, not re-derive it.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlmodel import Session

_log = logging.getLogger(__name__)

#: The probe, as named boolean columns. Bind name: ``project_id``.
CALLER_DEPENDENCE_COLUMNS: dict[str, str] = {
    "record_access": "lodge_project_has_access_tuples(:project_id)",
    "cross_project_links": "lodge_project_has_cross_project_links(:project_id)",
}

#: The probe of reads that return only the project's graph, as named boolean columns.
#: ``lodge_project_has_graph_restrictions`` is true while an entity, relationship or
#: projection of the project carries an effective requirement, a property of one is
#: protected, an operation is restricted on one, a record is held, or a
#: classification rule is enabled. Bind name: ``project_id``.
GRAPH_DEPENDENCE_COLUMNS: dict[str, str] = {
    "graph_restrictions": "lodge_project_has_graph_restrictions(:project_id)",
    "cross_project_links": CALLER_DEPENDENCE_COLUMNS["cross_project_links"],
}

#: Why a read is caller-dependent, by probe column.
CALLER_DEPENDENCE_REASONS: dict[str, str] = {
    "record_access": "record access",
    "cross_project_links": "relationships link to another project's records",
}

#: Relationships carry access tuples in the same store, so reads that return them
#: need no probe beyond ``CALLER_DEPENDENCE_COLUMNS``.
RELATIONSHIP_DEPENDENCE_COLUMNS: dict[str, str] = {}

RELATIONSHIP_DEPENDENCE_REASONS: dict[str, str] = {}

#: Every table the read-gating SQL consults and how the predicate covers it.
GATING_TABLES: dict[str, str] = {
    "access_tuples": "probed",
    "access_rules": "probed",
    "access_record_holds": "probed",
    "entity_relationships": "probed",
    "relationship_type_definitions": "probed",
    "network_graph_projection_nodes": "probed",
}

RELATIONSHIP_GATING_TABLES: dict[str, str] = {}

#: Probe columns the cache asks apart from the main probe. None scan today.
SCANNING_COLUMNS: frozenset[str] = frozenset()


def summary_inputs_are_open(session: Session, project_id: uuid.UUID) -> bool:
    """Refine project-wide dependence for a summary with exclusively open inputs.

    The database probe is independent of the caller and returns false for
    restricted or unresolved inputs. Other project content may remain private.
    """
    return bool(
        session.execute(
            text("SELECT lodge_summary_inputs_open(:project)"), {"project": project_id}
        ).scalar_one()
    )


def open_summary_and_profile_fence(session: Session, project_id: uuid.UUID) -> str | None:
    """Return a policy version only when summary inputs and profiles are open."""
    return session.execute(
        text("SELECT lodge_open_entity_page_fence(:project)"), {"project": project_id}
    ).scalar_one()


def open_related_page_fence(session: Session, project_id: uuid.UUID) -> str | None:
    """Return a policy version only when related-page inputs and bundle slots are open."""
    # During a rolling release, an earlier activation migration may hold 0835
    # back while the new API is already serving. Bypass sharing until it lands.
    available = session.execute(
        text("SELECT to_regprocedure('public.lodge_open_related_entity_page_fence(uuid)')")
    ).scalar_one()
    if available is None:
        return None
    try:
        # A concurrent downgrade may remove the function after the catalog check.
        # The savepoint keeps the outer read transaction usable in that case.
        with session.begin_nested():
            return session.execute(
                text("SELECT public.lodge_open_related_entity_page_fence(:project)"),
                {"project": project_id},
            ).scalar_one()
    except ProgrammingError as exc:
        if getattr(exc.orig, "pgcode", None) != "42883":
            raise
        _log.warning("Related-page cache proof became unavailable; serving the page uncached")
        return None


def caller_dependence_select(
    *, relationships: bool = False, skip: frozenset[str] = frozenset()
) -> str:
    """The probe as a ``SELECT`` list, ready to join into a larger statement.

    ``relationships`` adds the probes of reads that return relationships; ``skip``
    leaves named columns out (the caller asks them separately).
    """

    columns = {
        name: expression
        for name, expression in {
            **CALLER_DEPENDENCE_COLUMNS,
            **(RELATIONSHIP_DEPENDENCE_COLUMNS if relationships else {}),
        }.items()
        if name not in skip
    }
    return _select_list(columns)


def graph_dependence_select() -> str:
    """The graph probe as a ``SELECT`` list (``GRAPH_DEPENDENCE_COLUMNS``)."""

    return _select_list(GRAPH_DEPENDENCE_COLUMNS)


def _select_list(columns: dict[str, str]) -> str:
    return ",\n      ".join(f"{expression} AS {column}" for column, expression in columns.items())


__all__ = [
    "CALLER_DEPENDENCE_COLUMNS",
    "CALLER_DEPENDENCE_REASONS",
    "GATING_TABLES",
    "GRAPH_DEPENDENCE_COLUMNS",
    "RELATIONSHIP_DEPENDENCE_COLUMNS",
    "RELATIONSHIP_DEPENDENCE_REASONS",
    "RELATIONSHIP_GATING_TABLES",
    "SCANNING_COLUMNS",
    "caller_dependence_select",
    "graph_dependence_select",
    "summary_inputs_are_open",
    "open_related_page_fence",
    "open_summary_and_profile_fence",
]
