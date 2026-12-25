"""Durable open-input summaries remain usable without opening other project content."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.summary_projection_partitions import SummaryProjectionPartition
from backend.models.summary_projection_snapshots import SummaryProjectionSnapshot
from backend.modules.ontology.timeseries import summary_partition_store, summary_snapshot_store
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = [pytest.mark.integration, pytest.mark.sacred]


def test_open_snapshot_and_partitions_require_open_inputs_and_matching_scope(
    engine, owner_engine, access_fixture: AccessFixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        requirement = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        doc = Document(
            project_id=f.project, tenant_id=f.tenant, title="Private", source_path="private.txt"
        )
        entity = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="Player", canonical_name="Player"
        )
        session.add_all([doc, entity])
        session.flush()
        session.execute(
            text("UPDATE documents SET own_access_tuple_id=:t WHERE id=:id"),
            {"t": requirement, "id": doc.id},
        )
        entity_id = entity.id
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="other branch")
        session.add(branch)
        session.flush()
        branch_id = branch.id
        for shape, prefix in (
            ("open", "ontology:timeseries-summary:v12-open:tenant:project:revision:shape"),
            ("private", "ontology:timeseries-summary:v12:tenant:project:revision:shape"),
        ):
            session.add(
                SummaryProjectionSnapshot(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    shape_id=shape,
                    revision="r1",
                    cache_prefix=prefix,
                    index_payload=b"index",
                    summaries_payload=b"summaries",
                )
            )
        for shape, revision in (("open", "r1"), ("private", "r1"), ("orphan", "r1"), ("old", "r0")):
            session.add(
                SummaryProjectionPartition(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    shape_id=shape,
                    revision=revision,
                    dimension="team",
                    value="",
                    payload=b"",
                )
            )
        session.add(
            SummaryProjectionSnapshot(
                project_id=f.project,
                tenant_id=f.tenant,
                shape_id="old",
                revision="r1",
                cache_prefix="ontology:timeseries-summary:v12-open:tenant:project:revision:shape",
                index_payload=b"index",
                summaries_payload=b"summaries",
            )
        )
        session.commit()
    # A slice from another branch must not match the Main snapshot of the same shape.
    with selected_branch_scope(branch_id), Session(owner_engine) as session:
        session.add(
            SummaryProjectionPartition(
                project_id=f.project,
                tenant_id=f.tenant,
                project_branch_id=branch_id,
                shape_id="open",
                revision="r1",
                dimension="team",
                value="",
                payload=b"",
            )
        )
        session.commit()

    def visible(principal, tenant):
        with tenant_scope(tenant), principal_scope(principal), Session(engine) as session:
            snapshots = set(
                session.execute(
                    text("SELECT shape_id FROM summary_projection_snapshots WHERE project_id=:p"),
                    {"p": f.project},
                ).scalars()
            )
            partitions = set(
                session.execute(
                    text("SELECT shape_id FROM summary_projection_partitions WHERE project_id=:p"),
                    {"p": f.project},
                ).scalars()
            )
            return snapshots, partitions

    public = AccessPrincipal("public_app", f"public-app:{uuid.uuid4()}")
    assert visible(f.principal, f.tenant) == ({"open", "old"}, {"open"})
    assert visible(public, f.tenant) == ({"open", "old"}, {"open"})
    worker = AccessPrincipal("guest", "system:summary-refresh")
    assert visible(worker, f.tenant) == ({"open", "old"}, {"open"})
    with tenant_scope(f.tenant), principal_scope(worker), Session(engine) as session:
        assert session.execute(
            text("SELECT count(*) FROM summary_projection_partitions WHERE project_id=:p"),
            {"p": f.project},
        ).scalar_one() == 1
    assert visible(f.principal, uuid.uuid4()) == (set(), set())
    assert visible(None, f.tenant) == (set(), set())

    with tenant_scope(f.tenant), principal_scope(worker), Session(engine) as session:
        assert summary_snapshot_store.revision_of(session, "open") == "r1"
        assert summary_partition_store.load(session, "open", []).revision == "r1"
        summary_snapshot_store.publish(
            session,
            shape_id="open",
            project_id=f.project,
            tenant_id=f.tenant,
            revision="r1",
            cache_prefix="ontology:timeseries-summary:v12-open:tenant:project:revision:shape",
            index_payload=b"index",
            summaries_payload=b"summaries",
        )

    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE entities SET own_access_tuple_id=:t WHERE id=:id"),
            {"t": requirement, "id": entity_id},
        )
        session.commit()
    assert visible(f.principal, f.tenant) == (set(), set())
    assert visible(public, f.tenant) == (set(), set())
