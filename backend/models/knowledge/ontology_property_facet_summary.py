"""Cached per-property bounds/counts/top-values for Main's typed sidecar.

``project_property_facets`` (backend/modules/ontology/property_values/facets.py)
aggregates ``ontology_property_values`` live: on a project with hundreds of
millions of rows that statement ran unbounded for 80+ minutes in production
(2026-09-27). This table holds the same shape precomputed for Main, one row
per (property, policy scope). A single property can itself span millions of
rows on a large project, so the refresh is a keyset-paginated, resumable
chunk scan (see ``facet_summary.py``), never one statement per property and
never one statement over every property.

Two rows per property: ``policy_scope='public'`` excludes policy-bearing
entities (what a caller without ``ontology.sensitive.read`` may see) and
``policy_scope='sensitive'`` includes them. A caller whose visibility is
additionally narrowed by an active row-level subject-scope policy cannot be
served from either row. Every non-bypass caller of a project with such a
policy is narrowed, including one holding none of the policy's roles, so the
cache is consulted only for a bypass caller or a project without one (see
``facet_summary.cache_eligible``); the rest take the live,
statement-timeout-bounded path.

Main-only: a branch's edits are not reflected here, so a request scoped to a
branch other than Main never reads this table.

Published vs. staging: ``count``/``min_*``/``max_*``/``top_values`` are the
*complete* aggregate, safe to serve; they are never touched by an in-flight
recompute. ``staging_*`` and ``progress_cursor`` hold that in-flight
accumulator and keyset resume point -- populated while ``complete`` is
false (first-ever computation) or while a dirty row is being recomputed --
and are only copied into the published columns once the chunked scan
reaches the end of the property's range. ``complete=False`` makes a row
behave as absent to a reader (see ``read_cached_facets``): a partial
accumulator is not a stale-but-valid value, it is simply wrong, so it is
never served, partial-hit or otherwise.

``dirty`` marks a *complete* row a write (property-index completion, a
merge) may have invalidated; unlike ``complete=False``, a dirty row's
published columns stay valid to serve (stale-with-as_of) while the sweep or
refresh recomputes it in the staging columns.

``carrier_count``/``carrier_hash`` (public scope only) fingerprint the set
of Main-visible policy-carrier entity ids this row was computed against
(count(*) and an order-independent hash sum, via
``ix_entities_policy_carrier_project``). A branch merge can promote a
policy-carrier entity whose own ``updated_at`` predates this row's
``computed_at`` (the promoted row keeps the branch's original timestamp),
so a timestamp comparison cannot detect it; the id-set fingerprint can, and
is timestamp-independent.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import JSON, Column, Date, DateTime, ForeignKey, Integer, Numeric, Text, text
from sqlmodel import Field, Index, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

POLICY_SCOPE_PUBLIC = "public"
POLICY_SCOPE_SENSITIVE = "sensitive"
FACET_ALGORITHM_VERSION = 2


class OntologyPropertyFacetSummary(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "ontology_property_facet_summary"
    __table_args__ = (
        Index(
            "ix_ontology_prop_facet_summary_lookup",
            "project_id",
            "policy_scope",
            "property_name",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_ontology_prop_facet_summary_project",
            "project_id",
        ),
        # The sweep's whole query: which projects have anything left to
        # refresh. Partial on ``dirty`` so a quiescent project (the common
        # case once caught up) costs the sweep nothing.
        Index(
            "ix_ontology_prop_facet_summary_dirty",
            "project_id",
            postgresql_where=text("dirty"),
        ),
        Index(
            "ix_ontology_prop_facet_summary_old_version",
            "project_id",
            postgresql_where=text("algorithm_version < 2"),
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    property_name: str = Field(max_length=128)
    value_type: str = Field(max_length=16)
    #: ``public`` (policy-bearing entities excluded) or ``sensitive`` (included).
    policy_scope: str = Field(max_length=16)

    # Published, complete-only aggregate.
    count: int = Field(default=0)
    min_number: Optional[float] = Field(default=None, sa_column=Column(Numeric))
    max_number: Optional[float] = Field(default=None, sa_column=Column(Numeric))
    min_date: Optional[date] = Field(default=None, sa_column=Column(Date))
    max_date: Optional[date] = Field(default=None, sa_column=Column(Date))
    #: ``[{"value": str, "count": int}, ...]``, truncated the same way the
    #: live path truncates -- capped, not the full vocabulary.
    top_values: Optional[list] = Field(default=None, sa_column=Column(JSON))
    computed_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    )
    #: The active entity-graph revision this row was computed against.
    #: Informational only -- freshness is carried by ``dirty`` /
    #: ``carrier_count`` / ``carrier_hash``, not this column.
    source_revision_id: Optional[uuid.UUID] = Field(default=None)
    #: Set on a write that may have invalidated a *complete* row
    #: (property-index completion, a merge) and cleared once a recompute
    #: publishes. A dirty row's published columns stay valid to serve.
    dirty: bool = Field(default=False)
    #: Bumped by every dirty-marking write (and only by one), alongside
    #: clearing ``progress_cursor``. A chunked refresh in progress captures
    #: this value when it starts accumulating a property and only publishes
    #: (or persists interim progress) via a compare-and-set on it -- see
    #: ``facet_summary.py``'s module docstring. Without this, a dirty-mark
    #: landing mid-accumulation (a materialization completes, or a merge
    #: invalidates the policy-carrier fingerprint / retired-member set
    #: this pass is using) would be silently overwritten by the refresh's
    #: own persist, publishing a value that mixes pre- and post-write
    #: chunks and clearing ``dirty`` -- serving that stale mix forever.
    dirty_generation: int = Field(default=0)
    #: Non-NULL while a refresh pass is actively accumulating this row
    #: (set to the ``dirty_generation`` value it captured; cleared back to
    #: NULL by whatever write ends that pass's involvement -- a successful
    #: publish, or the final progress write when a pass yields without
    #: finishing). Lets a dirty-mark skip a row that is dirty but genuinely
    #: idle (no lock taken at all) while still always bumping a row that is
    #: -- or was left, by a crashed process -- mid-accumulation, without
    #: guessing: see ``facet_summary.py``'s module docstring and
    #: ``_NEEDS_MARK``.
    accumulating_generation: Optional[int] = Field(default=None)

    #: False until this property's chunked scan has finished at least once.
    #: An incomplete row is never served -- it behaves as absent.
    complete: bool = Field(default=False)
    #: Older algorithms may have counted retired records or lost cursor precision.
    algorithm_version: int = Field(
        default=1, sa_column=Column(Integer, nullable=False, server_default=text("1"))
    )
    #: Keyset resume point for the in-flight chunk scan: the last processed
    #: value_number/value_date (as text) or md5(value_text) hex digest.
    progress_cursor: Optional[str] = Field(default=None, sa_column=Column(Text))
    staging_count: Optional[int] = Field(default=None)
    staging_min_number: Optional[float] = Field(default=None, sa_column=Column(Numeric))
    staging_max_number: Optional[float] = Field(default=None, sa_column=Column(Numeric))
    staging_min_date: Optional[date] = Field(default=None, sa_column=Column(Date))
    staging_max_date: Optional[date] = Field(default=None, sa_column=Column(Date))
    staging_top_values: Optional[list] = Field(default=None, sa_column=Column(JSON))

    #: Policy-carrier id-set fingerprint (public scope only; NULL for
    #: sensitive rows, which already include every carrier).
    carrier_count: Optional[int] = Field(default=None)
    #: Stored/compared as an exact integer (never float: the hash sum can
    #: exceed float64's exact-integer range, and this is compared for exact
    #: equality at read time).
    carrier_hash: Optional[int] = Field(default=None, sa_column=Column(Numeric))


__all__ = [
    "OntologyPropertyFacetSummary",
    "POLICY_SCOPE_PUBLIC",
    "POLICY_SCOPE_SENSITIVE",
]
