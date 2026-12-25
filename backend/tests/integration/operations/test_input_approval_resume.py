"""An input approval interrupted by lock contention resumes where it stopped.

A large project's approval scans for hours, and contention on the project's
access lock defers it far more often than that. Before resume positions, each
deferral restarted the scan at the first record, so it could never finish.
"""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access import input_approval_work
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.mapping_input_records import (
    mapping_record_positions,
)
from backend.modules.permissions.data_access.record_source import record_page_positions
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import (
    FieldValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
    RelatedValues,
    RelationshipStep,
)
from backend.tests.integration.access.test_access_rules_engine import _review_rule_inputs, _run
from backend.tests.integration.access.test_bundled_relationship_access import Source, _entity
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration

_BLOCKER = 7_204_311


def _ids(page):
    return [str(record["id"]) for record in page]


def _assert_every_position_resumes_the_rest(walk):
    """Resuming from each yielded position yields exactly the pages after it."""
    full = list(walk(None))
    assert full, "the fixture must produce pages"
    for index, (_, position) in enumerate(full):
        rest = [_ids(page) for page, _ in walk(position)]
        assert rest == [_ids(page) for page, _ in full[index + 1 :]]


def test_record_and_mapping_scans_resume_across_physical_rows_and_bundles(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        source = Source(session, f)
        root, target = _entity(f, "contract", "Contract"), _entity(f, "athlete", "Athlete")
        session.add_all([root, target])
        session.flush()
        session.add_all(
            EntityRelationship(
                tenant_id=f.tenant,
                project_id=f.project,
                from_entity_id=root.id,
                to_entity_id=target.id,
                relationship_type="signed_by",
            )
            for _ in range(3)
        )
        source.bundle(session, root.id, [(uuid.uuid4(), target.id) for _ in range(3)])
        session.commit()

        def records(start):
            return record_page_positions(
                session,
                f.project,
                AssetKind.RELATIONSHIP,
                limit=1,
                include_archived=True,
                include_branches=True,
                start=start,
            )

        def mapped(start):
            return mapping_record_positions(
                session, f.project, AssetKind.RELATIONSHIP, source.mapping.id, limit=1, start=start
            )

        # Three physical rows, then three bundle slots: positions cross both stages.
        assert len(list(records(None))) == 6
        _assert_every_position_resumes_the_rest(records)
        _assert_every_position_resumes_the_rest(mapped)


def _approval_job(session, f, owner_engine) -> uuid.UUID:
    """An existing-records approval of a grant rule that reads entities and relationships."""
    parent = Entity(
        project_id=f.project, tenant_id=f.tenant, entity_type="person", canonical_name="Parent"
    )
    session.add(parent)
    session.flush()
    for number in range(6):
        member = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="person",
            canonical_name=f"Member {number}",
            properties={"team": "first"},
        )
        session.add(member)
        session.flush()
        session.add(
            EntityRelationship(
                project_id=f.project,
                tenant_id=f.tenant,
                from_entity_id=parent.id,
                to_entity_id=member.id,
                relationship_type="member_of",
            )
        )
    session.execute(
        text(
            "INSERT INTO access_principal_links(tenant_id,project_id,principal_kind,"
            "principal_id,entity_id) VALUES(:t,:p,'user',:u,:e)"
        ),
        {"t": f.tenant, "p": f.project, "u": f.principal.principal_id, "e": parent.id},
    )
    stored = create_rule(
        session,
        f.project,
        Actor(uuid.UUID(f.principal.principal_id), administrator=True),
        name="Team",
        rule=GrantRule(
            selector=PrincipalSelector(source="linked_entity"),
            scopes=(
                GrantScope(
                    dimension_id=f.dimension,
                    values=RelatedValues(
                        path=(
                            RelationshipStep(relationship_type="member_of", direction="outgoing"),
                        ),
                        value=FieldValues(path=("properties", "team")),
                    ),
                ),
            ),
        ),
    )
    session.commit()
    _run(owner_engine)
    approval = _review_rule_inputs(session, f, stored.id)
    session.commit()
    return approval


def _job(session, approval):
    return session.execute(
        text(
            "SELECT status, processed, cursor, error FROM access_work "
            "WHERE kind='input_approve' AND payload->>'approval_id'=:id"
        ),
        {"id": str(approval)},
    ).one()


def test_deferred_approval_resumes_after_its_last_committed_page(
    owner_engine, access_fixture, monkeypatch
):
    f = access_fixture
    with Session(owner_engine) as session:
        approval = _approval_job(session, f, owner_engine)
        expected = {
            str(identifier)
            for identifier in session.scalars(
                text(
                    "SELECT id FROM entities WHERE project_id=:p "
                    "UNION ALL SELECT id FROM entity_relationships WHERE project_id=:p"
                ),
                {"p": f.project},
            )
        }
    monkeypatch.setattr(input_approval_work, "PAGE", 2)
    attested: list[str] = []
    calls = {"n": 0}
    real_attest = input_approval_work.attest_batch

    def contended_once(session, identifier, kind, records):
        calls["n"] += 1
        if calls["n"] == 3:
            # A real lock timeout (55P03) on the third page, as another writer causes.
            session.execute(text("SET LOCAL lock_timeout = '1ms'"))
            session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _BLOCKER})
        attested.extend(str(record["id"]) for record in records)
        return real_attest(session, identifier, kind, records)

    monkeypatch.setattr(input_approval_work, "attest_batch", contended_once)

    with owner_engine.connect() as blocker:
        blocker.execute(text("SELECT pg_advisory_lock(:key)"), {"key": _BLOCKER})
        _run(owner_engine)
        blocker.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _BLOCKER})
        blocker.commit()

    with Session(owner_engine) as session:
        status, processed, cursor, error = _job(session, approval)
        assert (status, processed, error) == (
            "running",
            4,
            "Waiting for a data update; retrying shortly.",
        )
        assert cursor is not None, "the two committed pages left a resume position"
        assert session.scalar(
            text("SELECT completed_at IS NULL FROM access_input_approvals WHERE id=:id"),
            {"id": approval},
        )
        session.execute(
            text(
                "UPDATE access_work SET lease_until=now()-interval '1 second' "
                "WHERE kind='input_approve' AND payload->>'approval_id'=:id"
            ),
            {"id": str(approval)},
        )
        session.commit()
    committed_before_deferral = list(attested)

    _run(owner_engine)

    with Session(owner_engine) as session:
        status, processed, _, _ = _job(session, approval)
        assert status == "succeeded"
        assert session.scalar(
            text("SELECT completed_at IS NOT NULL FROM access_input_approvals WHERE id=:id"),
            {"id": approval},
        )
    resumed = attested[len(committed_before_deferral) :]
    assert not set(resumed) & set(committed_before_deferral), "resumed pages were rescanned"
    assert len(attested) == len(set(attested)) == len(expected)
    assert set(attested) == expected
    assert processed == len(expected)
