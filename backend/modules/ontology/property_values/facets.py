"""Project-scoped, access-safe property facets over the typed sidecar.

One implementation serves the agent tool's vocabulary discovery AND the
workspace filter UI: canonical keys with their value types and observed
values (top counts for strings/enums, min/max for numbers/dates).

Facets are aggregates. They count only sidecar rows row-level security shows
the caller (which withholds every value row of a record whose protected value
the caller is not cleared for) and that the ``aggregate`` operation admits for
both the record and the property, so restricted values cannot leak through a
count, a bound or a top value. An empty visible set yields empty facets, never
the project population.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlmodel import Session

from backend.modules.ontology.property_filters import PROJECT_ENTITY_IDS_SQL
from backend.modules.ontology.property_values.scope import visible_facet_property_clause
from backend.modules.permissions.data_access.record_admission import required_operations
from backend.modules.permissions.data_access.rules import AccessOperation
from backend.modules.permissions.data_access.shared_reads import unrestricted_project_access
from backend.modules.permissions.disclosure import is_public_disclosure

#: Facets disclose aggregates of property values.
FACET_OPERATION: AccessOperation = "aggregate"


def _selected_property_definitions(
    session: Session,
    project_id: uuid.UUID,
    *,
    property_keys: tuple[str, ...] | None = None,
):
    from backend.core.ontology.registry.reserved_properties import is_reserved_property
    from backend.modules.ontology.property_values.service import (
        property_definitions_for_project,
    )
    from backend.modules.ontology.read_model_entities import project_tenant_id

    tenant_id = project_tenant_id(session, project_id)
    definitions = property_definitions_for_project(
        session, tenant_id=tenant_id, project_id=project_id
    )
    requested = set(property_keys) if property_keys is not None else None
    selected = [
        definition
        for definition in sorted(definitions.values(), key=lambda row: row.name)
        if not is_reserved_property(definition.name)
        and (requested is None or definition.name in requested)
    ][:100]
    return selected


def project_property_facet_schema(
    session: Session,
    project_id: uuid.UUID,
    *,
    operation: AccessOperation = FACET_OPERATION,
) -> dict[str, Any]:
    """Return filter controls without computing observed-value aggregates.

    A key is listed only when the caller has a value of it they may use for
    ``operation``. A caller cleared for every access tuple of the project (and
    not reading publicly) sees every value row, so the probe is skipped.
    """

    selected = _selected_property_definitions(session, project_id)
    if is_public_disclosure() or not unrestricted_project_access(session, project_id):
        from sqlmodel import col as sm_col

        from backend.models.knowledge.ontology_property_values import (
            OntologyPropertyValue,
        )

        _scope, _tenant_id = _property_value_scope(session, project_id, operation=operation)
        name_col = sm_col(OntologyPropertyValue.property_name)
        selected_names = [definition.name for definition in selected]
        visible_names = set(
            session.scalars(
                _scope(sa.select(name_col).where(name_col.in_(selected_names))).distinct()
            ).all()
        )
        selected = [definition for definition in selected if definition.name in visible_names]

    return {
        "filterable_properties": [
            {"key": definition.name, "value_type": definition.value_type} for definition in selected
        ],
        "filter_format": (
            "key:op:value with op in eq|neq|contains|in|gt|gte|lt|lte|between|exists"
        ),
    }


def _property_value_scope(
    session: Session,
    project_id: uuid.UUID,
    *,
    operation: AccessOperation | None,
    precomputed_retired_member_ids: frozenset[uuid.UUID] | None = None,
):
    """The one scoping every property-value aggregate reads through:
    project + tenant bounds, archived entities out, merge-retired members
    folded via the active revision. Returns ``(scope, tenant_id)``.

    Row-level security decides which value rows the caller reads. With an
    ``operation`` (always, for a request), a value row also needs that
    operation admitted for its record and for its property; the denial set is
    computed once per statement. ``None`` is only for the trusted system's
    whole-project summary refresh, whose results are served solely to callers
    cleared for every access tuple of the project.

    ``precomputed_retired_member_ids``: by default (``None``), the
    merge-retired-members fold is a ``NOT IN (WITH RECURSIVE ...)``
    predicate spliced into the returned statement's own text, so it is
    recomputed by Postgres every time ``scope()`` is called -- fine for a
    single live request, but a caller that invokes ``scope()`` once per
    chunk across a chunked scan (``facet_summary._run_chunk``, thousands
    of times per refresh on a large project) would pay for the walk again
    on every chunk regardless of chunk size, dominating the per-chunk
    cost with a project-wide computation. Such a caller instead resolves
    the retired-member id set ONCE per refresh pass (see
    ``facet_summary._resolve_retired_member_ids``) and passes it here: the
    fold becomes a plain ``!= ALL(:retired_member_ids)`` array-membership
    check against the query's own bounded row set, evaluated per row the
    query already touches rather than as a separate project-wide
    computation. An empty set (no active revision, or an active revision
    that has retired nothing) is a no-op, so a caller does not need to
    special-case "no active revision" separately.
    """

    from backend.modules.ontology.read_model_entities import project_tenant_id

    tenant_id = project_tenant_id(session, project_id)
    operation_predicate = (
        _operation_admitted_values(project_id, operation) if operation is not None else None
    )

    retired_members_predicate: Any = None
    if precomputed_retired_member_ids is None:
        from backend.modules.ontology.active_revision_access import (
            active_entity_graph_revision_id,
        )
        from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
            effective_revision_membership_cte,
        )

        # The active graph revision retires merge-duplicate entities, and
        # every list surface folds them away -- but their sidecar rows
        # remain, so raw aggregates here would overcount exactly the rows
        # the reader can never see (observed: 478 retired athletes
        # inflating each coverage bar). Postgres accepts WITH inside a
        # subquery, so the fold rides each aggregate as one NOT IN over
        # the effective-membership CTE.
        active_revision_id = active_entity_graph_revision_id(session, project_id=project_id)
        if active_revision_id is not None:
            # A full textual predicate rather than not_in(text): SQLAlchemy
            # splices a textual IN-subject without parentheses, and the
            # CTE needs them.
            retired_members_predicate = sa.text(
                f"""ontology_property_values.entity_id NOT IN (
                    WITH RECURSIVE {effective_revision_membership_cte()}
                    SELECT member_entity_id FROM effective_revision_memberships
                )"""
            ).bindparams(sa.bindparam("active_revision_id", value=active_revision_id))
    elif precomputed_retired_member_ids:
        from sqlalchemy.dialects.postgresql import ARRAY as PG_ARRAY
        from sqlalchemy.dialects.postgresql import UUID as PG_UUID
        from sqlmodel import col as sm_col

        from backend.models.knowledge.ontology_property_values import OntologyPropertyValue

        retired_array = sa.bindparam(
            None,
            value=list(precomputed_retired_member_ids),
            type_=PG_ARRAY(PG_UUID()),
        )
        retired_members_predicate = sm_col(OntologyPropertyValue.entity_id) != sa.all_(
            retired_array
        )

    scope = PropertyValueScope(
        project_id=project_id,
        tenant_id=tenant_id,
        branch_visibility=visible_facet_property_clause(tenant_id=tenant_id),
        retired_members_predicate=retired_members_predicate,
        operation_predicate=operation_predicate,
    )
    return scope, tenant_id


@dataclass(frozen=True)
class PropertyValueScope:
    """Which value rows a property-value aggregate counts, built by ``_property_value_scope``.

    Calling it applies everything to a statement over ``ontology_property_values``
    in one join. A chunked scan applies the two halves separately instead:
    ``value_row_clauses`` reads only columns of the value row, so the ordered
    covering indexes answer it without the heap, and ``visible_entity_ids``
    checks the chunk's entities in one bounded probe.
    """

    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    branch_visibility: Any
    retired_members_predicate: Any
    operation_predicate: Any

    def __call__(self, stmt: Any) -> Any:
        from sqlmodel import col as sm_col

        from backend.models.knowledge.entities import Entity as EntityModel
        from backend.models.knowledge.ontology_property_values import OntologyPropertyValue

        return stmt.join(
            EntityModel, sm_col(OntologyPropertyValue.entity_id) == EntityModel.id
        ).where(*self.value_row_clauses(), *self._entity_clauses())

    def value_row_clauses(self) -> list[Any]:
        """Project, tenant and branch bounds, merge-retired members out, operation gate."""

        from sqlmodel import col as sm_col

        from backend.models.knowledge.ontology_property_values import OntologyPropertyValue

        pv_tenant = sm_col(OntologyPropertyValue.tenant_id)
        clauses: list[Any] = [
            sm_col(OntologyPropertyValue.project_id) == self.project_id,
            self.branch_visibility,
            pv_tenant.is_(None)
            if self.tenant_id is None
            else sa.or_(pv_tenant.is_(None), pv_tenant == self.tenant_id),
        ]
        if self.retired_members_predicate is not None:
            clauses.append(self.retired_members_predicate)
        if self.operation_predicate is not None:
            clauses.append(self.operation_predicate)
        return clauses

    def _entity_clauses(self) -> list[Any]:
        from sqlmodel import col as sm_col

        from backend.models.knowledge.entities import Entity as EntityModel

        return [
            sm_col(EntityModel.project_id) == self.project_id,
            sm_col(EntityModel.archived_at).is_(None),
        ]

    def visible_entity_ids(self, session: Session, entity_ids: set[uuid.UUID]) -> set[uuid.UUID]:
        """The live entities of the project among ``entity_ids``.

        One arm per tenant a project row can carry (the project's and none),
        the same bound ``value_row_clauses`` puts on value rows, so each arm
        is an index-only probe of ``(project_id, tenant_id, id)`` that also
        carries ``archived_at``. A single ``tenant_id IS NULL OR tenant_id =
        :tenant`` condition would leave the leading tenant column unusable and
        read each entity's heap row instead.
        """

        if not entity_ids:
            return set()
        from sqlalchemy.dialects.postgresql import ARRAY as PG_ARRAY
        from sqlalchemy.dialects.postgresql import UUID as PG_UUID
        from sqlmodel import col as sm_col

        from backend.models.knowledge.entities import Entity as EntityModel

        id_col = sm_col(EntityModel.id)
        tenant_col = sm_col(EntityModel.tenant_id)
        ids = sa.bindparam(None, value=sorted(entity_ids), type_=PG_ARRAY(PG_UUID()))
        tenant_conditions: list[Any] = [tenant_col.is_(None)]
        if self.tenant_id is not None:
            tenant_conditions.append(tenant_col == self.tenant_id)
        arms = [
            sa.select(id_col).where(*self._entity_clauses(), condition, id_col == sa.func.any(ids))
            for condition in tenant_conditions
        ]
        statement = arms[0] if len(arms) == 1 else sa.union_all(*arms)
        return set(session.execute(statement).scalars().all())


def _operation_admitted_values(project_id: uuid.UUID, operation: AccessOperation) -> Any:
    """Exclude value rows whose record or property ``operation`` refuses.

    Both denial sets are uncorrelated subqueries, so PostgreSQL computes each
    once per statement (an InitPlan), never once per value row. ``TRUE`` when
    only row-level security applies.
    """

    operations = list(required_operations(operation))
    if not operations:
        return sa.true()
    denied = (
        "SELECT denied.target_id, denied.property_name "
        "FROM unnest(CAST(:facet_operations AS text[])) AS facet_operation, "
        "LATERAL lodge_denied_access_operations(CAST(:facet_project AS uuid), 'entity', "
        f"ARRAY({PROJECT_ENTITY_IDS_SQL.replace(':project_id', 'CAST(:facet_project AS uuid)')}), "
        "facet_operation) AS denied"
    )
    return sa.text(
        "(ontology_property_values.entity_id <> ALL(ARRAY("
        f"SELECT refused.target_id FROM ({denied}) refused WHERE refused.property_name = ''"
        ")) AND (ontology_property_values.entity_id::text || '/' || "
        "ontology_property_values.property_name) <> ALL(ARRAY("
        "SELECT refused.target_id::text || '/' || refused.property_name "
        f"FROM ({denied}) refused WHERE refused.property_name <> ''"
        ")))"
    ).bindparams(
        sa.bindparam("facet_operations", value=operations),
        sa.bindparam("facet_project", value=project_id),
    )


#: Per-statement bound for the live ranged-bounds / top-values aggregates.
#: A caller-facing request must never hang behind either grouped query the
#: way the ungated version could on a very large project; a timeout degrades the
#: response instead of the connection.
_LIVE_STATEMENT_TIMEOUT_MS = 3_000


def project_property_facets(
    session: Session,
    project_id: uuid.UUID,
    *,
    operation: AccessOperation = FACET_OPERATION,
    top_values_limit: int = 10,
    property_keys: tuple[str, ...] | None = None,
    use_cache: bool = True,
    statement_timeout_ms: int = _LIVE_STATEMENT_TIMEOUT_MS,
) -> dict[str, Any]:
    from backend.core.ontology.branch_scope import current_project_branch_id
    from backend.modules.ontology.property_values.facet_summary import (
        cache_eligible,
        read_cached_facets,
    )

    selected = _selected_property_definitions(session, project_id, property_keys=property_keys)

    if not (
        use_cache
        and cache_eligible(
            session,
            project_id,
            current_project_branch_id=current_project_branch_id(),
        )
    ):
        return _live_property_facets(
            session,
            project_id,
            selected=selected,
            operation=operation,
            top_values_limit=top_values_limit,
            statement_timeout_ms=statement_timeout_ms,
        )

    cached = read_cached_facets(
        session,
        project_id,
        selected=selected,
        top_values_limit=top_values_limit,
    )
    pending_names = [
        entry["key"] for entry in cached["filterable_properties"] if entry.get("pending")
    ]
    if not pending_names:
        return cached

    # A partial cache hit: the cached properties are served as-is; only the
    # ones the cache could not answer (never refreshed or incomplete) take the bounded
    # live path, scoped to just that subset -- never the whole request.
    pending_selected = [d for d in selected if d.name in pending_names]
    live_for_missing = _live_property_facets(
        session,
        project_id,
        selected=pending_selected,
        operation=operation,
        top_values_limit=top_values_limit,
        statement_timeout_ms=statement_timeout_ms,
    )
    served_entries = [
        entry for entry in cached["filterable_properties"] if not entry.get("pending")
    ]
    if not served_entries:
        return live_for_missing
    return {
        "filterable_properties": served_entries + live_for_missing["filterable_properties"],
        "filter_format": _FILTER_FORMAT,
        "source": "mixed",
        # Only true if the LIVE portion itself also degraded; a cache/live
        # split that fully resolved every property is not partial.
        "partial": live_for_missing["partial"],
        "stale": cached["stale"],
        "as_of": cached["as_of"],
    }


_FILTER_FORMAT = "key:op:value with op in eq|neq|contains|in|gt|gte|lt|lte|between|exists"


def _live_property_facets(
    session: Session,
    project_id: uuid.UUID,
    *,
    selected: list[Any],
    operation: AccessOperation,
    top_values_limit: int,
    statement_timeout_ms: int,
) -> dict[str, Any]:
    from sqlalchemy import func
    from sqlalchemy.exc import OperationalError
    from sqlmodel import col as sm_col

    from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
    from backend.modules.project_branches.main_references import (
        bounded_statement,
        is_statement_timeout,
    )

    _scope, _tenant_id = _property_value_scope(session, project_id, operation=operation)
    # One grouped statement per shape rather than one per definition. The
    # scope predicate embeds the recursive effective-revision-membership CTE,
    # and Postgres evaluates that CTE per STATEMENT — measured at 0.2-0.3s on
    # large revision chains. The old per-definition loop ran it up to ~200
    # times per request; grouping runs it twice.
    ranged_names = [d.name for d in selected if d.value_type in ("number", "date")]
    text_names = [d.name for d in selected if d.value_type not in ("number", "date")]
    name_col = sm_col(OntologyPropertyValue.property_name)

    bounds_by_name: dict[str, Any] = {}
    ranged_pending = False
    if ranged_names:
        try:
            with bounded_statement(session, statement_timeout_ms):
                bounds_rows = session.execute(
                    _scope(
                        sa.select(
                            name_col.label("property_name"),
                            func.min(sm_col(OntologyPropertyValue.value_number)).label(
                                "min_number"
                            ),
                            func.max(sm_col(OntologyPropertyValue.value_number)).label(
                                "max_number"
                            ),
                            func.min(sm_col(OntologyPropertyValue.value_date)).label("min_date"),
                            func.max(sm_col(OntologyPropertyValue.value_date)).label("max_date"),
                            func.count().label("n"),
                        ).where(name_col.in_(ranged_names))
                    ).group_by(name_col)
                ).all()
            bounds_by_name = {row.property_name: row for row in bounds_rows}
        except OperationalError as exc:
            if not is_statement_timeout(exc):
                raise
            ranged_pending = True

    top_values_by_name: dict[str, list[Any]] = {}
    text_pending = False
    if text_names:
        rank_limit = max(1, min(top_values_limit, 100))
        # The window total rides the grouped query: evaluated after GROUP BY
        # but before the rank cut, so every surviving row carries the full
        # per-property row count even though only the top values come back.
        # top_values is truncated, so its sum understates coverage for any
        # vocabulary wider than the limit; ``total`` is the honest count.
        grouped = (
            _scope(
                sa.select(
                    name_col.label("property_name"),
                    sm_col(OntologyPropertyValue.value_text).label("value_text"),
                    func.count().label("n"),
                    func.sum(func.count()).over(partition_by=name_col).label("total"),
                    func.row_number()
                    .over(partition_by=name_col, order_by=func.count().desc())
                    .label("value_rank"),
                ).where(
                    name_col.in_(text_names),
                    sm_col(OntologyPropertyValue.value_text).is_not(None),
                )
            )
            .group_by(name_col, sm_col(OntologyPropertyValue.value_text))
            .subquery()
        )
        try:
            with bounded_statement(session, statement_timeout_ms):
                top_rows = session.execute(
                    sa.select(grouped)
                    .where(grouped.c.value_rank <= rank_limit)
                    .order_by(grouped.c.property_name, grouped.c.value_rank)
                ).all()
            for row in top_rows:
                top_values_by_name.setdefault(row.property_name, []).append(row)
        except OperationalError as exc:
            if not is_statement_timeout(exc):
                raise
            text_pending = True

    keys: list[dict[str, Any]] = []
    for definition in selected:
        entry: dict[str, Any] = {
            "key": definition.name,
            "value_type": definition.value_type,
        }
        if definition.value_type in ("number", "date"):
            if ranged_pending:
                entry["pending"] = True
                keys.append(entry)
                continue
            bounds = bounds_by_name.get(definition.name)
            if bounds is None:
                continue
            count = int(bounds.n or 0)
            if count == 0:
                continue
            entry["count"] = count
            if definition.value_type == "number":
                entry["min"] = float(bounds.min_number) if bounds.min_number is not None else None
                entry["max"] = float(bounds.max_number) if bounds.max_number is not None else None
            else:
                entry["min"] = str(bounds.min_date) if bounds.min_date is not None else None
                entry["max"] = str(bounds.max_date) if bounds.max_date is not None else None
        else:
            if text_pending:
                entry["pending"] = True
                keys.append(entry)
                continue
            value_rows = top_values_by_name.get(definition.name)
            if not value_rows:
                continue
            entry["count"] = int(value_rows[0].total)
            entry["top_values"] = [
                {"value": row.value_text, "count": int(row.n)} for row in value_rows
            ]
        keys.append(entry)
    return {
        "filterable_properties": keys,
        "filter_format": (
            "key:op:value with op in eq|neq|contains|in|gt|gte|lt|lte|between|exists"
        ),
        "source": "live",
        "partial": ranged_pending or text_pending,
        "stale": False,
        "as_of": None,
    }


def project_property_values(
    session: Session,
    project_id: uuid.UUID,
    *,
    operation: AccessOperation = FACET_OPERATION,
    key: str,
    query: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """The COMPLETE, searchable value vocabulary for one property.

    Facets truncate to a top-values sample by design; a select control
    needs the whole vocabulary, paged and filterable. Same scoping as the
    facets (revision-folded, access-gated), same window-function total so
    the caller can page without a second count query.
    """

    from sqlalchemy import func
    from sqlmodel import col as sm_col

    from backend.core.security.sql_safety import escape_ilike
    from backend.models.knowledge.ontology_property_values import OntologyPropertyValue

    _scope, _tenant_id = _property_value_scope(session, project_id, operation=operation)
    stmt = _scope(
        sa.select(
            sm_col(OntologyPropertyValue.value_text),
            func.count().label("n"),
            func.count().over().label("total_values"),
        ).where(
            sm_col(OntologyPropertyValue.property_name) == key,
            sm_col(OntologyPropertyValue.value_text).is_not(None),
        )
    ).group_by(sm_col(OntologyPropertyValue.value_text))
    if query:
        stmt = stmt.where(
            sm_col(OntologyPropertyValue.value_text).ilike(
                f"%{escape_ilike(query.strip())}%", escape="\\"
            )
        )
    rows = session.execute(
        stmt.order_by(func.count().desc(), sm_col(OntologyPropertyValue.value_text).asc())
        # Bounds live at the route (Query(ge/le)); the service trusts them.
        .offset(offset)
        .limit(limit)
    ).all()
    # An offset past the end returns an empty page and a zero total; the
    # caller already holds the true total from the page that told it to
    # stop, so no second count query is spent proving emptiness.
    total_values = int(rows[0][2]) if rows else 0
    return {
        "key": key,
        "values": [{"value": row[0], "count": int(row[1])} for row in rows],
        "total_values": total_values,
        "offset": offset,
        "has_more": offset + len(rows) < total_values,
    }


__all__ = [
    "FACET_OPERATION",
    "project_property_facet_schema",
    "project_property_facets",
    "project_property_values",
]
