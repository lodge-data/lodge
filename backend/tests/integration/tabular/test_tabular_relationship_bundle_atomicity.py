"""Transactional visibility guards for concurrent relationship bundles."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import event, func, text
from sqlmodel import Session, select

from backend.core.runtime import Claimed, RunLeaseLost
from backend.models.access.users import User
from backend.models.knowledge.tabular_relationship_bundles import TabularRelationshipBundle
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.projection.async_runs import (
    RUN_KIND,
    claim_materialization_run,
    enqueue_materialization_run,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    append_relationship_bundle_observation,
    delete_stale_relationship_bundles,
    new_relationship_bundle_value,
    persist_relationship_bundle_values,
)
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _datatable,
)
from backend.tests.support.acting_person import acting_as
from backend.workers.materialization_side_write import commit_materialization_side_write


@pytest.fixture
def owner_id(engine) -> Iterator[uuid.UUID]:
    """A committed organization member; the whole test acts as them."""
    user = User(
        id=uuid.uuid4(),
        email=f"bundle-owner-{uuid.uuid4().hex[:8]}@test.local",
        display_name="Bundle owner",
        is_admin=True,
        tenant_id=DEFAULT_TEST_TENANT_ID,
    )
    owner = user.id
    with Session(engine) as session:
        session.add(user)
        session.commit()
    with acting_as(owner, DEFAULT_TEST_TENANT_ID):
        yield owner


def _bundle_mapping(session: Session, project: Project) -> TabularOntologyMapping:
    table = _datatable(
        session,
        project,
        name="Bundle source",
        columns=_columns("source_id", "target_id"),
        pk_columns=["source_id"],
        row_count=1,
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Bundle source mapping",
        schema_fingerprint="0" * 64,
        mapping_config={
            "entity_type": "source",
            "identity_columns": ["source_id"],
            "relationship_mappings": [
                {
                    "relationship_type": "source_to_target",
                    "source_columns": ["target_id"],
                }
            ],
        },
    )
    session.add(mapping)
    session.commit()
    return mapping


def test_committed_side_bundle_is_invisible_without_primary_outputs(engine, owner_id) -> None:
    with Session(engine) as setup_session:
        project = Project(
            tenant_id=DEFAULT_TEST_TENANT_ID,
            name="Bundle atomicity project",
            description="bundle visibility integration fixture",
            owner_id=owner_id,
        )
        setup_session.add(project)
        setup_session.commit()
        setup_session.refresh(project)
        mapping = _bundle_mapping(setup_session, project)
        tenant_id = project.tenant_id
        project_id = project.id
        mapping_id = mapping.id
    bundle = new_relationship_bundle_value(
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=None,
        mapping_id=mapping_id,
        projection_run_id=uuid.uuid4(),
        relationship_projection_run_id=uuid.uuid4(),
        source_entity_id=uuid.uuid4(),
        row_key="source-1",
    )
    append_relationship_bundle_observation(
        bundle,
        relationship_id=uuid.uuid4(),
        target_entity_id=uuid.uuid4(),
        evidence_id=uuid.uuid4(),
        mapping_ordinal=0,
        valid_from=None,
        valid_to=None,
    )
    with Session(engine) as side_session:
        persist_relationship_bundle_values(side_session, [bundle])
        side_session.commit()

    with Session(engine) as check_session:
        assert (
            check_session.scalar(
                select(func.count())
                .select_from(TabularRelationshipBundle)
                .where(TabularRelationshipBundle.mapping_id == mapping_id)
            )
            == 1
        )
        assert check_session.scalar(text("SELECT count(*) FROM ontology_relationship_edges")) == 0
        assert (
            check_session.scalar(text("SELECT count(*) FROM ontology_relationship_evidence")) == 0
        )

        stale_bundle = {**bundle, "bundle_id": uuid.uuid4(), "row_key": "source-2"}
        persist_relationship_bundle_values(check_session, [stale_bundle])
        assert (
            delete_stale_relationship_bundles(
                check_session,
                tenant_id=tenant_id,
                project_id=project_id,
                project_branch_id=None,
                mapping_id=mapping_id,
                active_row_keys={"source-1"},
            )
            == 1
        )
        assert (
            check_session.scalar(
                select(func.count())
                .select_from(TabularRelationshipBundle)
                .where(TabularRelationshipBundle.mapping_id == mapping_id)
            )
            == 1
        )


def test_stale_bundle_cleanup_uses_bounded_checkpointed_pages(engine, owner_id) -> None:
    with Session(engine) as setup_session:
        project = Project(
            tenant_id=DEFAULT_TEST_TENANT_ID,
            name="Bundle page project",
            description="bounded bundle cleanup integration fixture",
            owner_id=owner_id,
        )
        setup_session.add(project)
        setup_session.commit()
        setup_session.refresh(project)
        mapping = _bundle_mapping(setup_session, project)

        setup_session.execute(
            text(
                """
                INSERT INTO tabular_relationship_bundles (
                    branch_scope_id, bundle_id, created_at, updated_at,
                    tenant_id, project_id, project_branch_id, mapping_id,
                    projection_run_id, relationship_projection_run_id,
                    source_entity_id, row_key, relationship_ids,
                    target_entity_ids, evidence_ids, mapping_ordinals,
                    valid_from_values, valid_to_values
                )
                SELECT
                    :branch_scope_id, gen_random_uuid(), now(), now(),
                    :tenant_id, :project_id, NULL, :mapping_id,
                    NULL, NULL, gen_random_uuid(), 'stale-' || series,
                    ARRAY[gen_random_uuid()], ARRAY[gen_random_uuid()],
                    ARRAY[gen_random_uuid()], ARRAY[0::smallint],
                    ARRAY[NULL::timestamptz], ARRAY[NULL::timestamptz]
                FROM generate_series(1, 5001) series
                """
            ),
            {
                "branch_scope_id": uuid.UUID(int=0),
                "tenant_id": project.tenant_id,
                "project_id": project.id,
                "mapping_id": mapping.id,
            },
        )
        setup_session.commit()
        tenant_id = project.tenant_id
        project_id = project.id
        mapping_id = mapping.id

    statements: list[tuple[str, object]] = []

    def capture(_connection, _cursor, statement, parameters, _context, _executemany) -> None:
        if "DELETE FROM tabular_relationship_bundles" in statement:
            statements.append((statement, parameters))

    checkpoints = 0
    with Session(engine) as check_session:
        bind = check_session.get_bind()
        event.listen(bind, "before_cursor_execute", capture)
        try:

            def checkpoint() -> None:
                nonlocal checkpoints
                checkpoints += 1
                check_session.commit()

            assert (
                delete_stale_relationship_bundles(
                    check_session,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    project_branch_id=None,
                    mapping_id=mapping_id,
                    active_row_keys=set(),
                    phase_checkpoint=checkpoint,
                )
                == 5_001
            )
        finally:
            event.remove(bind, "before_cursor_execute", capture)

        assert checkpoints == 2
        assert len(statements) == 3
        assert all("ORDER BY bundle.ctid" in statement for statement, _ in statements)
        assert all("FOR UPDATE OF bundle SKIP LOCKED" in statement for statement, _ in statements)
        assert all("LIMIT" in statement for statement, _ in statements)
        assert all(
            isinstance(parameters, dict) and parameters["page_size"] == 5_000
            for _, parameters in statements
        )
        assert (
            check_session.scalar(
                select(func.count())
                .select_from(TabularRelationshipBundle)
                .where(TabularRelationshipBundle.mapping_id == mapping_id)
            )
            == 0
        )


def test_side_bundle_commit_is_fenced_by_exact_materialization_lease(engine, owner_id) -> None:
    with Session(engine) as setup_session:
        project = Project(
            tenant_id=DEFAULT_TEST_TENANT_ID,
            name="Bundle fence project",
            description="bundle lease fence integration fixture",
            owner_id=owner_id,
        )
        setup_session.add(project)
        setup_session.commit()
        setup_session.refresh(project)
        mapping = _bundle_mapping(setup_session, project)
        table = setup_session.get(DataTable, mapping.datatable_id)
        assert table is not None
        queued = enqueue_materialization_run(
            setup_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=None,
        )
        setup_session.commit()
        claim = claim_materialization_run(setup_session, run_id=queued.id)
        assert isinstance(claim, Claimed)
        setup_session.commit()
        tenant_id = project.tenant_id
        project_id = project.id
        mapping_id = mapping.id
        run_id = queued.id

    def bundle(row_key: str, observations: int = 1) -> dict[str, object]:
        value = new_relationship_bundle_value(
            tenant_id=tenant_id,
            project_id=project_id,
            project_branch_id=None,
            mapping_id=mapping_id,
            projection_run_id=uuid.uuid4(),
            relationship_projection_run_id=uuid.uuid4(),
            source_entity_id=uuid.uuid4(),
            row_key=row_key,
        )
        for _ in range(observations):
            append_relationship_bundle_observation(
                value,
                relationship_id=uuid.uuid4(),
                target_entity_id=uuid.uuid4(),
                evidence_id=uuid.uuid4(),
                mapping_ordinal=0,
                valid_from=None,
                valid_to=None,
            )
        return value

    get_session = lambda: Session(engine)  # noqa: E731 - injected session factory
    commit_materialization_side_write(
        get_session=get_session,
        tenant_id=tenant_id,
        run_kind=RUN_KIND,
        run_id=run_id,
        lease_token=claim.lease_token,
        check_lease=lambda: None,
        operation=lambda session: persist_relationship_bundle_values(session, [bundle("owned")]),
    )
    with pytest.raises(RunLeaseLost):
        commit_materialization_side_write(
            get_session=get_session,
            tenant_id=tenant_id,
            run_kind=RUN_KIND,
            run_id=run_id,
            lease_token=uuid.uuid4(),
            check_lease=lambda: None,
            operation=lambda session: persist_relationship_bundle_values(
                session, [bundle("superseded", observations=5_001)]
            ),
        )

    with Session(engine) as check_session:
        assert (
            check_session.scalar(
                select(func.count())
                .select_from(TabularRelationshipBundle)
                .where(TabularRelationshipBundle.mapping_id == mapping_id)
            )
            == 1
        )
