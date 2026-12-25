"""Coverage proofs count hidden sources without disclosing them to the caller."""

from contextlib import contextmanager

import pytest
from fastapi import HTTPException
from sqlalchemy import event, text
from sqlmodel import Session, select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef
from backend.modules.ontology.timeseries import summary_integrity
from backend.modules.permissions import add_member
from backend.tests.integration.misc.test_summary_subset_equivalence import (  # noqa: F401
    PROPERTIES,
    _request,
    published,
)
from backend.tests.support.guest_access import define_dimension, owner_role
from backend.tests.support.protected_values import protect_property
from backend.tests.support.read_cache import commit_boundary
from backend.tests.support.worker_job_helpers import client as client
from backend.workers import summary_integrity as worker

pytestmark = pytest.mark.integration


@pytest.fixture
def project(db_session, project, normal_user):
    with owner_role(db_session):
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
            tenant_id=project.tenant_id,
        )
    with tenant_scope(project.tenant_id):
        yield project


@pytest.mark.parametrize(
    "table", ["entity_timeseries_cache", "entity_timeseries_source_ref_coverage"]
)
def test_integrity_version_checks_all_triggers_in_one_read(db_session, project, table):
    commit_boundary(db_session)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        assert summary_integrity.integrity_version(db_session, project.id) is not None
        statements = []

        def record(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        engine = db_session.get_bind()
        event.listen(engine, "before_cursor_execute", record)
        try:
            assert summary_integrity.integrity_version(db_session, project.id) is not None
        finally:
            event.remove(engine, "before_cursor_execute", record)
        assert len(statements) == 1

        with owner_role(db_session):
            db_session.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER trg_lodge_rcv_update"))
        try:
            assert summary_integrity.integrity_version(db_session, project.id) is None
        finally:
            with owner_role(db_session):
                db_session.execute(
                    text(f"ALTER TABLE {table} ENABLE ALWAYS TRIGGER trg_lodge_rcv_update")
                )
        assert summary_integrity.integrity_version(db_session, project.id) is not None


def test_hidden_source_is_counted_and_incomplete_coverage_invalidates_proof(
    db_session: Session,
    project: Project,
    normal_user: User,
    published,  # noqa: F811
    monkeypatch,
    client,
) -> None:
    source = db_session.exec(select(EntityTimeSeriesSourceRef)).first()
    assert source is not None
    keys = define_dimension(db_session, project, "integrity", ["staff"])
    protect_property(db_session, keys, source.entity_id, "points", "staff")
    db_session.commit()
    commit_boundary(db_session)
    redis_client = client

    @contextmanager
    def system_session():
        with owner_role(db_session):
            yield db_session

    monkeypatch.setattr(worker, "cache_client", lambda: redis_client)
    monkeypatch.setattr(summary_integrity, "cache_client", lambda: redis_client)
    monkeypatch.setattr(worker.runtime, "get_session", system_session)

    def proof():
        with (
            tenant_scope(project.tenant_id),
            principal_scope(AccessPrincipal("user", str(normal_user.id))),
        ):
            return summary_integrity.current_integrity_proof(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                branch_id=None,
                property_names=PROPERTIES,
            )

    def verify(item):
        assert item is not None
        redis_client.set(item.lease_key, "test")
        worker.verify_summary_integrity.fn(
            str(project.id),
            str(project.tenant_id),
            None,
            sorted(item.property_names),
            list(map(str, item.mapping_ids)),
            item.version,
            "test",
        )
        return redis_client.get(item.key)

    initial = proof()
    assert verify(initial) == b"complete"
    with owner_role(db_session):
        db_session.execute(
            text(
                "UPDATE entity_timeseries_source_ref_coverage "
                "SET source_count=source_count+1 WHERE project_id=:p"
            ),
            {"p": project.id},
        )
    commit_boundary(db_session)
    broken = proof()
    assert broken is not None and initial is not None and broken.key != initial.key
    from backend.modules.ontology.timeseries.cohort import discover_cached_cohort_sources

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(normal_user.id))),
        pytest.raises(HTTPException) as stale,
    ):
        discover_cached_cohort_sources(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            property_names=PROPERTIES,
            request=_request(PROPERTIES, None),
            group_filters={},
            integrity_proof=initial,
        )
    assert stale.value.detail["code"] == "summary_projection_warming"
    assert verify(broken) == b"incomplete"
    with owner_role(db_session):
        db_session.execute(
            text(
                "UPDATE entity_timeseries_source_ref_coverage "
                "SET source_count=source_count-1 WHERE project_id=:p"
            ),
            {"p": project.id},
        )
    commit_boundary(db_session)
    repaired = proof()
    assert repaired is not None and repaired.key != broken.key
    assert verify(repaired) == b"complete"


def test_invisible_incomplete_mapping_cannot_block_a_visible_mapping(
    db_session: Session,
    project: Project,
    normal_user: User,
    published,  # noqa: F811
    monkeypatch,
    client,
) -> None:
    """A caller's proof covers only mappings that the caller is allowed to read."""
    import uuid

    from backend.models.tables.data_tables import DataTable
    from backend.models.tables.tabular_ontology import TabularOntologyMapping
    from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRefCoverage
    from backend.tests.support.guest_access import grant_principal, restrict_record

    mapping = db_session.exec(select(TabularOntologyMapping)).first()
    coverage = db_session.exec(select(EntityTimeSeriesSourceRefCoverage)).first()
    assert mapping is not None and coverage is not None
    table = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="Hidden mapping",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[],
    )
    db_session.add(table)
    db_session.flush()
    hidden = TabularOntologyMapping(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        name="Hidden mapping",
        mapping_config=mapping.mapping_config,
        schema_fingerprint="schema",
    )
    db_session.add(hidden)
    db_session.flush()
    db_session.add(
        EntityTimeSeriesSourceRefCoverage(
            project_id=project.id,
            tenant_id=project.tenant_id,
            mapping_id=hidden.id,
            materialization_run_id=coverage.materialization_run_id,
            definition_fingerprint=coverage.definition_fingerprint,
            source_count=1,
            definition_count=0,
        )
    )
    keys = define_dimension(db_session, project, "mapping_access", ["staff"])
    restrict_record(db_session, keys, "data_tables", table.id, "staff")
    db_session.commit()
    commit_boundary(db_session)
    cache = client

    @contextmanager
    def system_session():
        with owner_role(db_session):
            yield db_session

    monkeypatch.setattr(worker, "cache_client", lambda: cache)
    monkeypatch.setattr(worker.runtime, "get_session", system_session)

    def get_proof():
        with (
            tenant_scope(project.tenant_id),
            principal_scope(AccessPrincipal("user", str(normal_user.id))),
        ):
            return summary_integrity.current_integrity_proof(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                branch_id=None,
                property_names=PROPERTIES,
            )

    def check(proof):
        assert proof is not None
        cache.set(proof.lease_key, "test")
        worker.verify_summary_integrity.fn(
            str(project.id),
            str(project.tenant_id),
            None,
            sorted(proof.property_names),
            list(map(str, proof.mapping_ids)),
            proof.version,
            "test",
        )
        return cache.get(proof.key)

    initial = get_proof()
    assert initial is not None and hidden.id not in initial.mapping_ids
    assert check(initial) == b"complete"
    grant_principal(db_session, keys, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()
    commit_boundary(db_session)
    granted = get_proof()
    assert granted is not None and hidden.id in granted.mapping_ids
    assert granted.key != initial.key
    assert check(granted) == b"incomplete"


def test_row_restricted_table_disables_the_shared_cohort_response_fence(
    db_session: Session,
    project: Project,
    normal_user: User,
    published,  # noqa: F811
) -> None:
    from backend.api.ontology.entity_cohort_cache import cohort_fence_extensions
    from backend.modules.ontology.read_cache.fence import read_fence

    source = db_session.exec(select(EntityTimeSeriesSourceRef)).first()
    assert source is not None
    commit_boundary(db_session)

    def fence():
        with (
            tenant_scope(project.tenant_id),
            principal_scope(AccessPrincipal("user", str(normal_user.id))),
        ):
            return read_fence(
                db_session,
                project_id=project.id,
                entity_type="person",
                extensions=cohort_fence_extensions(project.tenant_id),
            ).extension_fence

    assert fence() is not None
    with owner_role(db_session):
        db_session.execute(
            text(
                "UPDATE data_tables SET columns=CAST(columns AS jsonb) || "
                '\'[{"name":"__lodge_access_sources","type":"TEXT"}]\'::jsonb '
                "WHERE id=:id"
            ),
            {"id": source.datatable_id},
        )
    commit_boundary(db_session)
    assert fence() is None
