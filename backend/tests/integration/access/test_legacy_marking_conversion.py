"""Legacy decisions survive a real 0703 to 0704 upgrade without new authority."""

import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlmodel import Session

from backend.migrations.legacy_marking_models import (
    AccessMarking,
    AccessMarkingAssignment,
    AccessMarkingAuthority,
    AccessMarkingEligibility,
)
from backend.models.knowledge.entities import Entity
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import (
    at_access_revision,
    insert_at_revision,
    migration_config,
)
from backend.tests.support.legacy_markings import seed_tenant


@at_access_revision("0703")
def test_upgrade_preserves_vocabulary_flags_actor_and_clearance(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        seed_tenant(session, f)
        marking = AccessMarking(
            tenant_id=f.tenant,
            code="CONFIDENTIAL",
            display_name="Contract evidence",
            description="Complete retained description",
            kind="confidential",
            version=7,
            blocks_read=True,
            blocks_export=False,
            blocks_embed=False,
            blocks_agent=True,
            blocks_aggregate=False,
            propagates=False,
            sealed_by_default=True,
        )
        entity = Entity(
            tenant_id=f.tenant,
            project_id=f.project,
            entity_type="record",
            canonical_name="Saved record",
        )
        session.add(marking)
        session.flush()
        insert_at_revision(session, entity)
        authority = AccessMarkingAuthority(
            tenant_id=f.tenant,
            marking_id=marking.id,
            user_id=uuid.UUID(f.principal.principal_id),
            may_grant=False,
            may_assign=True,
            may_remove=False,
            granted_by=None,
        )
        eligibility = AccessMarkingEligibility(
            tenant_id=f.tenant,
            marking_id=marking.id,
            user_id=uuid.UUID(f.principal.principal_id),
            approved_by=uuid.UUID(f.principal.principal_id),
            justification="Original approval",
        )
        assignment = AccessMarkingAssignment(
            tenant_id=f.tenant,
            marking_id=marking.id,
            target_kind="entity",
            target_id=entity.id,
            assigned_by=None,
            sealed=False,
        )
        session.add_all([authority, eligibility, assignment])
        session.flush()
        ids = {"mark": marking.id, "target": entity.id, "assignment": assignment.id}
        old = session.scalar(text("SELECT to_jsonb(m) FROM access_markings m WHERE id=:mark"), ids)
        session.commit()
    command.upgrade(migration_config(owner_engine), "0704")
    with Session(owner_engine) as session:
        mapping = (
            session.execute(
                text(
                    "SELECT * FROM lodge_private.legacy_marking_keys WHERE "
                    "marking_id=:mark AND project_id=:p"
                ),
                {**ids, "p": f.project},
            )
            .mappings()
            .one()
        )
        keys = (
            session.execute(
                text(
                    "SELECT id,category,description,definition_version,propagat"
                    "es,default_operations,sealed FROM access_keys WHERE id "
                    "IN(:plain,:sealed) ORDER BY sealed"
                ),
                {"plain": mapping["plain_key"], "sealed": mapping["sealed_key"]},
            )
            .mappings()
            .all()
        )
        assert len(keys) == 2
        assert all(
            (
                k["category"],
                k["description"],
                k["definition_version"],
                k["propagates"],
                k["default_operations"],
            )
            == ("confidential", "Complete retained description", 7, False, ["agent", "read"])
            for k in keys
        )
        assert mapping["column_key"] == mapping["sealed_key"]
        assert (
            session.scalar(
                text(
                    "SELECT source_snapshot FROM "
                    "lodge_private.marking_retirement_evidence WHERE "
                    "source_kind='vocabulary' AND project_id=:p AND "
                    "source_id=:mark"
                ),
                {**ids, "p": f.project},
            )
            == old
        )
        saved = (
            session.execute(
                text("SELECT * FROM lodge_private.steward_markings WHERE id=:assignment"), ids
            )
            .mappings()
            .one()
        )
        assert saved["assigned_by"] is None
        assert saved["key_id"] == mapping["plain_key"]
        assert (
            session.execute(
                text(
                    "SELECT may_grant,may_assign,may_remove,created_by FROM "
                    "access_key_authorities WHERE key_id IN(:plain,:sealed)"
                ),
                {"plain": mapping["plain_key"], "sealed": mapping["sealed_key"]},
            ).all()
            == [(False, True, False, None)] * 2
        )
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM access_principal_grants WHERE "
                    "project_id=:p AND key_id IN(:plain,:sealed)"
                ),
                {"p": f.project, "plain": mapping["plain_key"], "sealed": mapping["sealed_key"]},
            )
            == 2
        )
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.sealed_requirements WHERE target_id=:target"
                ),
                ids,
            )
            == 0
        )


@pytest.mark.parametrize("canonical", [False, True])
@at_access_revision("0703")
def test_existing_decision_is_registered_and_replayed_during_upgrade(
    engine, owner_engine, access_fixture, canonical
):
    from backend.models.assets.edges import AssetEdge
    from backend.modules.permissions.data_access import marking_operator as operator
    from backend.tests.support.marking_operators import _as, _setup, settle_markings

    f = access_fixture
    root = _setup(owner_engine, f)
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        child = Entity(
            tenant_id=f.tenant,
            project_id=f.project,
            entity_type="record",
            canonical_name="Existing derivation",
        )
        insert_at_revision(session, child)
        child_id = child.id
        session.add(
            AssetEdge(
                tenant_id=f.tenant,
                upstream_kind="entity",
                upstream_id=root,
                downstream_kind="entity",
                downstream_id=child_id,
                edge_type="references",
            )
        )
        session.commit()
    if canonical:
        with _as(engine, f) as session:
            assigned = operator.assign_marking(
                session,
                f.project,
                f.marking,
                actor,
                target_kind="entity",
                target_id=root,
                operations=["agent"],
            )
            session.commit()
    else:
        with Session(owner_engine) as session:
            seed_tenant(session, f)
            marking = AccessMarking(
                tenant_id=f.tenant,
                code="EXISTING",
                display_name="Existing decision",
                kind="confidential",
                blocks_read=False,
                blocks_export=False,
                blocks_embed=False,
                blocks_agent=True,
                blocks_aggregate=False,
            )
            session.add(marking)
            session.flush()
            original = AccessMarkingAssignment(
                tenant_id=f.tenant,
                marking_id=marking.id,
                target_kind="entity",
                target_id=root,
                assigned_by=None,
            )
            session.add(original)
            session.flush()
            assigned = {"id": str(original.id)}
            session.commit()
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM lodge_private.steward_markings WHERE target_id=:id"),
                {"id": child_id},
            )
            == 0
        )
    command.upgrade(migration_config(owner_engine), "0704")
    # The upgrade commits with the derived child already held, before any worker runs.
    with _as(engine, f) as session:
        assert list(
            session.scalars(
                text(
                    "SELECT target_id FROM lodge_denied_access_operations("
                    ":p,'entity',ARRAY[CAST(:id AS uuid)],'agent')"
                ),
                {"p": f.project, "id": child_id},
            )
        ) == [child_id]
    settle_markings(owner_engine)
    with Session(owner_engine) as session:
        provenance = session.execute(
            text(
                "SELECT p.origin,a.assigned_by,p.original_snapshot FROM "
                "lodge_private.marking_source_provenance p JOIN "
                "lodge_private.steward_markings a ON a.id=p.source_id WHERE a.id=:id"
            ),
            {"id": assigned["id"]},
        ).one()
        assert provenance.origin == "manual"
        assert provenance.assigned_by == (actor if canonical else None)
        assert provenance.original_snapshot["assigned_by"] == (str(actor) if canonical else None)
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.steward_markings "
                    "WHERE target_id=:id AND removed_at IS NULL"
                ),
                {"id": child_id},
            )
            == 1
        )
    with _as(engine, f) as session:
        assert list(
            session.scalars(
                text(
                    "SELECT target_id FROM lodge_denied_access_operations("
                    ":p,'entity',ARRAY[CAST(:id AS uuid)],'agent')"
                ),
                {"p": f.project, "id": child_id},
            )
        ) == [child_id]
