"""Direct writer fragment identity, boundedness, and replacement regressions."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    append_relationship_bundle_observation,
    new_relationship_bundle_value,
    persist_relationship_bundle_values,
)
from backend.tests.integration.ontology.test_relationship_bundle_publisher import _run

pytestmark = pytest.mark.integration


def test_direct_writer_keeps_fragment_evidence_and_replaces_old_chunks(db_session, project):
    run = _run(db_session, project)
    base = new_relationship_bundle_value(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=None,
        mapping_id=run.mapping_id,
        projection_run_id=uuid.uuid4(),
        relationship_projection_run_id=uuid.uuid4(),
        source_entity_id=uuid.uuid4(),
        row_key="row",
    )
    edge = uuid.uuid4()
    target = uuid.uuid4()

    def fragment(start, end):
        value = {
            **base,
            **{
                key: []
                for key in (
                    "relationship_ids",
                    "target_entity_ids",
                    "evidence_ids",
                    "mapping_ordinals",
                    "valid_from_values",
                    "valid_to_values",
                )
            },
        }
        for index in range(start, end):
            append_relationship_bundle_observation(
                value,
                relationship_id=edge,
                target_entity_id=target,
                evidence_id=uuid.UUID(int=index + 1),
                mapping_ordinal=index % 2,
                valid_from=datetime(2026, 1, 1, tzinfo=UTC),
                valid_to=None,
            )
        return value

    first, second = fragment(0, 2500), fragment(2500, 5001)
    persist_relationship_bundle_values(db_session, [first, second])

    def read():
        return db_session.execute(
            text(
                "SELECT observation.* FROM tabular_relationship_bundles bundle "
                "CROSS JOIN LATERAL unnest(relationship_ids, target_entity_ids, evidence_ids, "
                "mapping_ordinals, valid_from_values, valid_to_values) observation("
                "relationship_id, target_entity_id, evidence_id, mapping_ordinal, "
                "valid_from, valid_to) "
                "WHERE mapping_id=:mapping_id ORDER BY evidence_id"
            ),
            {"mapping_id": run.mapping_id},
        ).all()

    expected = read()
    assert len(expected) == 5001
    assert {row.evidence_id for row in expected} == {uuid.UUID(int=i + 1) for i in range(5001)}
    assert all(row.relationship_id == edge and row.target_entity_id == target for row in expected)
    assert all(row.mapping_ordinal == (row.evidence_id.int - 1) % 2 for row in expected)
    chunks = (
        db_session.execute(
            text(
                "SELECT cardinality(relationship_ids) FROM tabular_relationship_bundles "
                "WHERE mapping_id=:mapping_id ORDER BY chunk_ordinal"
            ),
            {"mapping_id": run.mapping_id},
        )
        .scalars()
        .all()
    )
    assert chunks == [5000, 1]
    before = db_session.execute(
        text(
            "SELECT ctid::text FROM tabular_relationship_bundles "
            "WHERE mapping_id=:mapping_id ORDER BY chunk_ordinal"
        ),
        {"mapping_id": run.mapping_id},
    ).all()
    persist_relationship_bundle_values(db_session, [second, first])
    assert read() == expected
    assert (
        db_session.execute(
            text(
                "SELECT ctid::text FROM tabular_relationship_bundles "
                "WHERE mapping_id=:mapping_id ORDER BY chunk_ordinal"
            ),
            {"mapping_id": run.mapping_id},
        ).all()
        == before
    )

    extra = fragment(5001, 5002)
    persist_relationship_bundle_values(db_session, [extra])
    assert len(read()) == 5002
    same_evidence_other_ordinal = fragment(0, 1)
    same_evidence_other_ordinal["mapping_ordinals"] = [1]
    persist_relationship_bundle_values(db_session, [same_evidence_other_ordinal])
    assert len(read()) == 5003
    repeated = fragment(0, 1)
    repeated["valid_from_values"] = [datetime(2025, 1, 1, tzinfo=UTC)]
    repeated["valid_to_values"] = [datetime(2027, 1, 1, tzinfo=UTC)]
    persist_relationship_bundle_values(db_session, [repeated])
    observations = [row for row in read() if row.evidence_id == uuid.UUID(int=1)]
    assert len(observations) == 2
    assert {row.mapping_ordinal: (row.valid_from, row.valid_to) for row in observations} == {
        0: (datetime(2025, 1, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC)),
        1: (datetime(2026, 1, 1, tzinfo=UTC), None),
    }
    new_run = {
        **fragment(0, 1),
        "relationship_projection_run_id": uuid.uuid4(),
        "source_entity_id": uuid.uuid4(),
    }
    persist_relationship_bundle_values(db_session, [new_run])
    assert len(read()) == 1
    assert read()[0].evidence_id == uuid.UUID(int=1)
    zero = {**fragment(0, 0), "relationship_projection_run_id": uuid.uuid4()}
    persist_relationship_bundle_values(db_session, [zero])
    assert read() == []


@pytest.mark.parametrize("writer", ["direct", "queued"])
def test_bundle_writers_wait_for_mapping_lock_before_reading(engine, writer):
    from sqlalchemy.exc import OperationalError
    from sqlmodel import Session

    from backend.modules.ontology.tabular_mapping.materialization import (
        relationship_bundle_publisher as publisher,
    )

    mapping_id = uuid.uuid4()
    with Session(engine) as owner, Session(engine) as contender:
        publisher.lock_relationship_bundle_mappings(owner, [mapping_id])
        contender.execute(text("SET LOCAL lock_timeout='100ms'"))
        with pytest.raises(OperationalError) as caught:
            if writer == "direct":
                # The mapping lock precedes even input decoding/staging.
                persist_relationship_bundle_values(contender, [{"mapping_id": mapping_id}])
            else:
                publisher.finalize_relationship_bundle_observations(
                    contender,
                    run_id=uuid.uuid4(),
                    generation=uuid.uuid4(),
                    tenant_id=None,
                    project_id=uuid.uuid4(),
                    project_branch_id=None,
                    mapping_id=mapping_id,
                )
        assert caught.value.orig.pgcode == "55P03"
        contender.rollback()
        owner.rollback()
        contender.execute(text("SET LOCAL lock_timeout='100ms'"))
        publisher.lock_relationship_bundle_mappings(contender, [mapping_id])
