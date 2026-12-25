"""Page backfill must retain the database and source access boundaries."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.base import utcnow
from backend.models.documents.documents import Document
from backend.modules.ontology.timeseries import (
    summary_page_cache,
    summary_projection_cache,
    summary_redis_budget,
    summary_result_cache,
    summary_snapshot_store,
)
from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_cache_storage import encode_payload
from backend.modules.ontology.timeseries.summary_projection_cache import summary_shape_id
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.worker_job_helpers import client as client
from tests.integration.tabular.test_normalized_timeseries_cache import prepare

pytestmark = [pytest.mark.integration, pytest.mark.sacred]


def test_worker_backfill_preserves_database_rls_and_revoked_input_access(
    engine, owner_engine, access_fixture, client, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        requirement = intern_requirements(
            session,
            fixture.project,
            AccessRequirements(
                frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.first}))})
            ),
        )
        document = Document(
            project_id=fixture.project,
            tenant_id=fixture.tenant,
            title="Private document",
            source_path="private.txt",
        )
        session.add(document)
        session.flush()
        session.execute(
            text("UPDATE documents SET own_access_tuple_id=:t WHERE id=:id"),
            {"t": requirement, "id": document.id},
        )
        _, _, _, mapping, ref = prepare(session, project, monkeypatch)
        entity_id = ref.entity_id
        rebuild_cache_for_mapping(
            session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
        )
        session.commit()

    monkeypatch.setattr(summary_page_cache, "_client", lambda: client)
    monkeypatch.setattr(summary_projection_cache, "_client", lambda: client)
    monkeypatch.setattr(summary_projection_cache, "_MAX_COHORT_CACHE_BYTES", 1)
    request = HistorySummaryRequest(
        start=datetime(2023, 1, 1, tzinfo=UTC),
        end=datetime(2023, 12, 31, tzinfo=UTC),
        anchor_property="score",
    )
    dimensions = {
        "cohort_entity_type": "person",
        "cohort_property_filters": [],
        "cohort_group_filters": {},
    }
    principal = AccessPrincipal(
        "public_app", f"public-app:{uuid.uuid4()}", viewer_project_id=fixture.project
    )

    def caller_context():
        with (
            tenant_scope(fixture.tenant),
            principal_scope(principal),
            public_disclosure(),
            Session(engine) as session,
        ):
            return summary_result_cache.summary_cache_context(
                session,
                tenant_id=fixture.tenant,
                project_id=fixture.project,
                branch_id=None,
                property_names=frozenset({"score"}),
                request=request,
                shape_dimensions=dimensions,
                allow_open_inputs=True,
            )

    context = caller_context()
    assert context is not None and context.open_inputs and context.revision
    shape_id = summary_shape_id(context.stable_prefix, None)
    summaries = {uuid.UUID(int=i + 1): [{"values": {"score": {"count": i}}}] for i in range(300)}
    with Session(owner_engine) as session:
        summary_snapshot_store.publish(
            session,
            shape_id=shape_id,
            project_id=fixture.project,
            tenant_id=fixture.tenant,
            revision=context.revision,
            cache_prefix=context.prefix,
            index_payload=encode_payload({"owners": {}}),
            summaries_payload=encode_payload(
                {str(owner): rows for owner, rows in summaries.items()}
            ),
        )
    with (
        tenant_scope(fixture.tenant),
        principal_scope(principal),
        public_disclosure(),
        Session(engine) as session,
    ):
        # A snapshot built from open inputs is shared while those inputs stay open (0817).
        assert summary_snapshot_store.revision_of(session, shape_id) == context.revision
        projection = summary_projection_cache.read_cached_cohort_projection(
            context, session=session
        )
        assert projection is not None and projection.summaries == summaries
    # Pages are only written once the scheduled sweep has measured the Redis budget.
    summary_redis_budget.measure_if_due(client)
    with Session(owner_engine) as session:
        summary_page_cache.ensure_pages(context, session)
    pages = summary_page_cache.read_manifest(context)
    assert pages is not None
    assert summary_page_cache.read_pages(pages, pages.owners[:2]) == {
        owner: summaries[owner] for owner in pages.owners[:2]
    }
    with Session(owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO lodge_private.access_record_holds(project_id, target_kind, target_id) "
                "VALUES (:p, 'entity', :id)"
            ),
            {"p": fixture.project, "id": entity_id},
        )
        session.commit()
    with (
        tenant_scope(fixture.tenant),
        principal_scope(principal),
        public_disclosure(),
        Session(engine) as session,
    ):
        assert summary_snapshot_store.revision_of(session, shape_id) is None
    assert caller_context() is None
    assert summary_page_cache.read_manifest(caller_context()) is None
