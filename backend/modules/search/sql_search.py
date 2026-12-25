"""Ranked asset search over complete, live-governed SQL candidates."""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSQUERY, aggregate_order_by
from sqlmodel import Session, col

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.assets.glossary_terms import AssetGlossaryTerm
from backend.models.assets.tags import AssetTag
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind, all_kinds
from backend.modules.assets.workspace_query import _asset_table, _kind_arm_select
from backend.modules.assets.workspace_search import _ilike_pattern
from backend.modules.quality.status import quality_status_rows
from backend.modules.search.service import SearchFilters, SearchHit, SearchResult

_FACETS = ("kind", "project_id", "owner_id", "tags", "glossary_terms", "quality_status")


def _projects(
    filters: SearchFilters, allowed: set[uuid.UUID] | None, tenant: uuid.UUID | None
) -> sa.CTE:
    statement = sa.select(col(Project.id))
    if filters.project_ids:
        statement = statement.where(sa.cast(col(Project.id), sa.Text).in_(filters.project_ids))
    if allowed is not None:
        statement = statement.where(col(Project.id).in_(allowed))
    if tenant is not None:
        statement = statement.where(
            sa.or_(col(Project.tenant_id).is_(None), col(Project.tenant_id) == tenant)
        )
    return statement.cte("search_projects")


def _entity_candidates(projects: sa.CTE, text: str) -> sa.CTE:
    lexemes = sa.select(
        sa.func.unnest(sa.func.tsvector_to_array(sa.func.to_tsvector("simple", text))).label("term")
    ).subquery("search_lexemes")
    escaped = sa.func.replace(
        sa.func.replace(sa.func.replace(lexemes.c.term, "\\", "\\\\"), "%", "\\%"), "_", "\\_"
    )
    patterns = sa.union(
        sa.select(sa.literal(_ilike_pattern(text)).label("pattern")),
        sa.select(sa.literal("%") + escaped + sa.literal("%")),
    ).subquery("search_patterns")
    return (
        sa.select(
            sa.func.lodge_entity_search_candidate_ids(projects.c.id, patterns.c.pattern).label("id")
        )
        .select_from(projects.join(patterns, sa.true()))
        .cte("search_entity_candidates")
        .prefix_with("MATERIALIZED")
    )


def _candidates(
    filters: SearchFilters,
    allowed: set[uuid.UUID] | None,
    tenant: uuid.UUID | None,
    excluded: dict[str, set[uuid.UUID]],
    text: str,
    actor: uuid.UUID,
) -> sa.CTE | None:
    projects = _projects(filters, allowed, tenant)
    # The indexed candidate helper deliberately contains active entities only.
    # Archived text search must apply the same live predicates directly.
    entity_ids = (
        _entity_candidates(projects, text) if text and not filters.include_archived else None
    )
    query = sa.cast(
        sa.func.replace(sa.cast(sa.func.plainto_tsquery("simple", text), sa.Text), " & ", " | "),
        TSQUERY,
    )
    selects = []
    for info in all_kinds():
        if filters.kinds and info.kind.value not in filters.kinds:
            continue
        source = _kind_arm_select(info, None, include_description=True)
        table = _asset_table(info)
        if info.kind is AssetKind.CONVERSATION:
            source = source.where(table.c.user_id == actor)
        elif info.kind is AssetKind.PUBLISHED_DATASET:
            source = source.where(
                sa.or_(table.c.visibility != "personal", table.c.published_by == actor)
            )
        rows = source.subquery()
        name = sa.func.coalesce(rows.c.name, "")
        description = sa.func.coalesce(rows.c.description, "")
        vector = sa.func.setweight(sa.func.to_tsvector("simple", name), "A").op("||")(
            sa.func.setweight(sa.func.to_tsvector("simple", description), "B")
        )
        score = (
            sa.func.ts_rank_cd(
                sa.literal([0.1, 0.1, 1.0 / 3.0, 1.0], type_=ARRAY(sa.REAL)),
                vector,
                query,
                32,  # Bound frequency rank below the fixed exact-name promotion.
            )
            + sa.case(
                (sa.func.lower(name) == text.lower(), 5.0),
                (name.ilike(_ilike_pattern(text), escape="\\"), 1.0),
                else_=0.0,
            )
            if text
            else sa.literal(0.0)
        )
        statement = sa.select(
            rows.c.id,
            rows.c.kind,
            rows.c.name,
            rows.c.description,
            rows.c.project_id,
            rows.c.tenant_id,
            rows.c.owner_id,
            rows.c.archived_at,
            score.label("score"),
        )
        if info.is_project_scoped:
            project_scope: sa.ColumnElement[bool] = rows.c.project_id.in_(sa.select(projects.c.id))
            if allowed is None and not filters.project_ids:
                project_scope = sa.or_(rows.c.project_id.is_(None), project_scope)
            statement = statement.where(project_scope)
        elif filters.project_ids or allowed is not None:
            # Virtual project-backed workspaces have no project_id in the
            # canonical indexed document and cannot match a project filter.
            continue
        if tenant is not None:
            statement = statement.where(
                sa.or_(rows.c.tenant_id.is_(None), rows.c.tenant_id == tenant)
            )
        if not filters.include_archived:
            statement = statement.where(rows.c.archived_at.is_(None))
        if filters.owner_ids:
            statement = statement.where(sa.cast(rows.c.owner_id, sa.Text).in_(filters.owner_ids))
        denied = excluded.get(info.kind.value, ())
        if denied:
            statement = statement.where(rows.c.id.not_in(denied))
        if text:
            statement = statement.where(
                sa.or_(
                    vector.op("@@")(query),
                    name.ilike(_ilike_pattern(text), escape="\\"),
                    description.ilike(_ilike_pattern(text), escape="\\"),
                )
            )
            if info.kind is AssetKind.ENTITY and entity_ids is not None:
                statement = statement.where(rows.c.id.in_(sa.select(entity_ids.c.id)))
        selects.append(statement)
    if not selects:
        return None
    return sa.union_all(*selects).cte("search_candidates").prefix_with("MATERIALIZED")


def _metadata(candidates: sa.CTE) -> sa.Select:
    tag = sa.inspect(AssetTag).local_table
    tags = (
        sa.select(
            tag.c.asset_kind.label("kind"),
            tag.c.asset_id.label("id"),
            sa.func.array_agg(sa.distinct(sa.cast(tag.c.label, sa.Text))).label("tags"),
        )
        .select_from(
            tag.join(
                candidates,
                sa.and_(
                    tag.c.asset_kind == candidates.c.kind,
                    tag.c.asset_id == candidates.c.id,
                    tag.c.project_id == candidates.c.project_id,
                    tag.c.tenant_id.is_not_distinct_from(candidates.c.tenant_id),
                ),
            )
        )
        .where(branch_scope_clause(AssetTag))
        .group_by(tag.c.asset_kind, tag.c.asset_id)
        .subquery("search_tags")
    )
    link = sa.inspect(AssetGlossaryTerm).local_table
    term = sa.inspect(GlossaryTerm).local_table
    terms = (
        sa.select(
            link.c.asset_kind.label("kind"),
            link.c.asset_id.label("id"),
            sa.func.array_agg(sa.distinct(sa.cast(term.c.term, sa.Text))).label("glossary_terms"),
        )
        .select_from(
            link.join(
                candidates,
                sa.and_(
                    link.c.asset_kind == candidates.c.kind,
                    link.c.asset_id == candidates.c.id,
                    link.c.tenant_id.is_not_distinct_from(candidates.c.tenant_id),
                ),
            ).join(
                term,
                sa.and_(
                    term.c.id == link.c.term_id,
                    term.c.tenant_id.is_not_distinct_from(link.c.tenant_id),
                    sa.or_(
                        term.c.project_id.is_(None), term.c.project_id == candidates.c.project_id
                    ),
                ),
            )
        )
        .where(branch_scope_clause(AssetGlossaryTerm))
        .where(branch_scope_clause(GlossaryTerm))
        .group_by(link.c.asset_kind, link.c.asset_id)
        .subquery("search_terms")
    )
    quality = quality_status_rows(candidates).subquery("search_quality")
    joined: sa.FromClause = candidates
    for relation in (tags, terms, quality):
        joined = joined.outerjoin(
            relation,
            sa.and_(relation.c.kind == candidates.c.kind, relation.c.id == candidates.c.id),
        )
    empty = sa.literal([], type_=ARRAY(sa.Text))
    return sa.select(
        candidates,
        sa.func.coalesce(tags.c.tags, empty).label("tags"),
        sa.func.coalesce(terms.c.glossary_terms, empty).label("glossary_terms"),
        quality.c.quality_status,
    ).select_from(joined)


def _facets(rows: sa.CTE) -> sa.ScalarSelect:
    groups = []
    for field in _FACETS:
        source: sa.FromClause
        label: sa.ColumnElement
        if field in ("tags", "glossary_terms"):
            labels = sa.func.unnest(rows.c[field]).table_valued("label").render_derived()
            source = rows.join(labels, sa.true())
            label = labels.c.label
        else:
            source = rows
            label = sa.cast(rows.c[field], sa.Text)
        groups.append(
            sa.select(
                sa.literal(field).label("facet"), label.label("key"), sa.func.count().label("count")
            )
            .select_from(source)
            .where(label.is_not(None))
            .group_by(label)
        )
    grouped = sa.union_all(*groups).subquery("search_facet_counts")
    ranked = sa.select(
        grouped,
        sa.func.row_number()
        .over(
            partition_by=grouped.c.facet,
            order_by=(grouped.c.count.desc(), grouped.c.key.asc()),
        )
        .label("rank"),
    ).subquery("ranked_search_facets")
    buckets = (
        sa.select(
            ranked.c.facet,
            sa.func.jsonb_agg(
                aggregate_order_by(
                    sa.func.jsonb_build_object("key", ranked.c.key, "count", ranked.c.count),
                    ranked.c.count.desc(),
                    ranked.c.key.asc(),
                )
            ).label("buckets"),
        )
        .where(ranked.c.rank <= 50)
        .group_by(ranked.c.facet)
        .subquery("search_facet_buckets")
    )
    return sa.select(
        sa.func.coalesce(
            sa.func.jsonb_object_agg(buckets.c.facet, buckets.c.buckets),
            sa.literal({}, type_=JSONB),
        )
    ).scalar_subquery()


def query_sql(
    session: Session,
    *,
    q: str,
    user_id: uuid.UUID,
    filters: SearchFilters,
    accessible_ids: set[uuid.UUID] | None,
    tenant_id: uuid.UUID | None,
    size: int,
    from_: int,
    excluded_asset_ids_by_kind: dict[str, set[uuid.UUID]] | None = None,
) -> SearchResult:
    """Rank and paginate complete live candidates with exact totals and facets."""
    candidates = _candidates(
        filters, accessible_ids, tenant_id, excluded_asset_ids_by_kind or {}, q.strip(), user_id
    )
    if candidates is None:
        return SearchResult(total=0, hits=(), facets={key: [] for key in _FACETS})
    metadata = _metadata(candidates).cte("search_metadata")
    statement = sa.select(metadata)
    if filters.tags:
        statement = statement.where(
            metadata.c.tags.op("@>")(sa.literal(list(filters.tags), type_=ARRAY(sa.Text)))
        )
    if filters.glossary_terms:
        statement = statement.where(
            metadata.c.glossary_terms.op("@>")(
                sa.literal(list(filters.glossary_terms), type_=ARRAY(sa.Text))
            )
        )
    if filters.quality_statuses:
        statement = statement.where(metadata.c.quality_status.in_(filters.quality_statuses))
    matching = statement.cte("search_matches").prefix_with("MATERIALIZED")
    order = (
        matching.c.score.desc(),
        matching.c.name.asc(),
        matching.c.kind.asc(),
        matching.c.id.asc(),
    )
    page = (
        sa.select(matching)
        .order_by(*order)
        .limit(max(1, min(size, 200)))
        .offset(max(0, from_))
        .subquery("search_page")
    )
    page_order = (page.c.score.desc(), page.c.name.asc(), page.c.kind.asc(), page.c.id.asc())
    hits = sa.select(
        sa.func.coalesce(
            sa.func.jsonb_agg(
                aggregate_order_by(sa.func.to_jsonb(page.table_valued()), *page_order)
            ),
            sa.literal([], type_=JSONB),
        )
    ).scalar_subquery()
    row = session.execute(
        sa.select(
            sa.select(sa.func.count()).select_from(matching).scalar_subquery().label("total"),
            hits.label("hits"),
            _facets(matching).label("facets"),
        )
    ).one()
    return SearchResult(
        total=row.total,
        hits=tuple(
            SearchHit(
                id=value["id"],
                kind=value["kind"],
                name=value["name"] or "",
                description=value["description"] or "",
                project_id=value["project_id"],
                owner_id=value["owner_id"],
                tags=tuple(sorted(value["tags"])),
                glossary_terms=tuple(sorted(value["glossary_terms"])),
                quality_status=value["quality_status"],
                archived_at=value["archived_at"],
                score=value["score"],
            )
            for value in row.hits
        ),
        facets={
            key: [(bucket["key"], bucket["count"]) for bucket in row.facets.get(key, [])]
            for key in _FACETS
        },
    )
