"""Current public-compatible summaries can narrow without recomputing sources."""

from __future__ import annotations

import uuid

import pytest

from backend.modules.ontology.timeseries import summary_slice_cache, summary_slices, summary_subset
from backend.modules.ontology.timeseries import summary_subset_proof as proof
from backend.modules.ontology.timeseries.cohort import discover_cached_cohort_sources
from backend.modules.ontology.timeseries.summary_cache_storage import project_value_fields
from backend.modules.ontology.timeseries.summary_projection_cache import summary_shape_id
from backend.modules.ontology.timeseries.summary_result_cache import (
    SummaryCacheContext,
    context_for_shape,
    write_cached_cohort_summaries,
)
from backend.modules.ontology.timeseries.summary_subset import read_superset_projection
from backend.modules.ontology.timeseries.summary_subset_index import index_shape
from tests.integration.misc.test_summary_subset_equivalence import (
    ALL_FIELDS,
    PROPERTIES,
    _build,
    _encoded,
    _shape,
    client,  # noqa: F401
    published,  # noqa: F401
)

pytestmark = pytest.mark.integration


def test_current_open_input_superset_matches_a_real_narrow_build(
    db_session,
    project,
    published,  # noqa: F811
    client,  # noqa: F811
    monkeypatch,
):
    broad = _shape(project, {"season": ["2025-26"]}, fields=ALL_FIELDS)
    narrow = _shape(project, {"season": ["2025-26"], "team": ["T1"]}, PROPERTIES, ALL_FIELDS)
    base = SummaryCacheContext(
        "base",
        stable_prefix="stable",
        revision="revision",
        project_id=project.id,
        tenant_id=project.tenant_id,
        open_inputs=True,
    )

    def context(shape):
        return context_for_shape(
            base,
            property_names=shape.property_names,
            request=shape.request,
            shape_dimensions=shape.shape_dimensions,
        )

    stored = context(broad)
    broad_summaries = _build(db_session, project, broad)
    write_cached_cohort_summaries(
        stored,
        broad_summaries,
        value_fields=broad.request.value_fields,
        request=broad.request,
        session=db_session,
    )
    shape_id = summary_shape_id(stored.stable_prefix, None)
    index_shape(client, shape_id, broad, ttl_seconds=600)
    requested = []
    monkeypatch.setattr(summary_slice_cache, "cache_client", lambda: client)
    monkeypatch.setattr(summary_subset, "request_proof", lambda *args: requested.append(args[-1]))
    assert read_superset_projection(db_session, base=context(narrow), read=narrow) is None
    assert requested == [shape_id]
    sources = discover_cached_cohort_sources(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        request=broad.request,
        property_names=list(broad.property_names),
        group_filters=broad.group_filters,
    )
    assert len(sources) == len({source.owner_id for source in sources})
    proof.record_proof(client, stored, sources)
    # A proof alone cannot make a whole-projection decode count as a fast read.
    assert read_superset_projection(db_session, base=context(narrow), read=narrow) is None
    monkeypatch.setattr(summary_slice_cache, "cache_client", lambda: client)
    monkeypatch.setattr(
        summary_slice_cache.summary_redis_budget,
        "write",
        lambda client, entries, *, ttl: all(client.set(k, v, ex=ttl) for k, v in entries.items()),
    )
    slices = summary_slices.build_slices(
        {
            owner: project_value_fields(rows, broad.request.value_fields)
            for owner, rows in broad_summaries.items()
        },
        "team",
    )
    assert slices and summary_slice_cache.publish(stored, "team", slices)
    monkeypatch.setattr(
        summary_subset.summary_result_cache, "summary_cache_context", lambda *a, **k: base
    )
    served = read_superset_projection(db_session, base=context(narrow), read=narrow)
    assert served is not None and served.fresh
    direct = {
        owner: project_value_fields(rows, narrow.request.value_fields)
        for owner, rows in _build(db_session, project, narrow).items()
    }
    narrow_sources = discover_cached_cohort_sources(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        request=narrow.request,
        property_names=list(narrow.property_names),
        group_filters=narrow.group_filters,
    )
    # Each source may match different filter values at different timestamps.
    # The direct route still returns that owner with an empty summary.
    owners = {source.owner_id for source in narrow_sources}
    assert owners - direct.keys()
    for owner in owners:
        direct.setdefault(owner, [])
    assert _encoded(served.summaries) == _encoded(direct)

    # A concurrent access or data change must not disclose the old slice.
    from fastapi import HTTPException

    monkeypatch.setattr(
        summary_subset.summary_result_cache, "summary_cache_context", lambda *a, **k: None
    )
    with pytest.raises(HTTPException) as rejected:
        read_superset_projection(db_session, base=context(narrow), read=narrow)
    assert rejected.value.status_code == 503

    # An owner with multiple sources is never served from this optimization.
    duplicate = type(sources[0])(uuid.uuid4(), uuid.uuid4(), sources[0].owner_id)
    proof.record_proof(client, stored, [*sources, duplicate])
    assert read_superset_projection(db_session, base=context(narrow), read=narrow) is None


def test_anchor_proof_detects_merged_owners_and_refuses_branch_backfill(
    db_session,
    project,
    published,  # noqa: F811
    client,  # noqa: F811
):
    from sqlalchemy import text

    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.knowledge.identity_resolution_constants import GRAPH_REVISION_ACTIVE
    from backend.models.knowledge.identity_resolution_graph import EntityGraphRevision
    from backend.tests.support.database_roles import owner_role

    broad = _shape(project, {"season": ["2025-26"]}, fields=ALL_FIELDS)
    parsed = {"project_id": project.id, "tenant_id": project.tenant_id, "request": broad.request}
    assert proof.anchor_owners_unique(db_session, parsed)
    with selected_branch_scope(uuid.uuid4()):
        assert not proof.anchor_owners_unique(db_session, parsed)
    sources = discover_cached_cohort_sources(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        request=broad.request,
        property_names=list(broad.property_names),
        group_filters=broad.group_filters,
    )
    assert len(sources) >= 2
    revision = EntityGraphRevision(
        project_id=project.id,
        tenant_id=project.tenant_id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
    )
    db_session.add(revision)
    db_session.flush()
    with owner_role(db_session):
        db_session.execute(
            text("""INSERT INTO entity_graph_effective_memberships
                (id, tenant_id, revision_id, canonical_entity_id, member_entity_id,
                 created_at, updated_at, membership_status)
                VALUES (gen_random_uuid(), :tenant, :revision, :owner, :source,
                        now(), now(), 'merged')"""),
            {
                "tenant": project.tenant_id,
                "revision": revision.id,
                "owner": sources[0].owner_id,
                "source": sources[1].owner_id,
            },
        )
        db_session.execute(
            text("UPDATE projects SET active_entity_graph_revision_id=:revision WHERE id=:project"),
            {"revision": revision.id, "project": project.id},
        )
    db_session.commit()
    assert not proof.anchor_owners_unique(db_session, parsed)
