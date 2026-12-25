"""Real legacy decisions used by isolated predecessor migration scenarios."""

import uuid

from sqlalchemy import text

from backend.migrations.legacy_marking_models import AccessMarking, AccessMarkingAssignment
from backend.models.knowledge.entities import Entity
from backend.models.tenants.tenants import Tenant
from backend.tests.support.historical_access import insert_at_revision


def seed_tenant(session, fixture):
    known = text("SELECT EXISTS (SELECT 1 FROM tenants WHERE id = :id)")
    if fixture.tenant is not None and not session.scalar(known, {"id": fixture.tenant}):
        insert_at_revision(
            session,
            Tenant(
                id=fixture.tenant, name="Marking organization", slug=f"markings-{fixture.tenant}"
            ),
        )


def legacy_marking(session, fixture, **values):
    seed_tenant(session, fixture)
    marking = AccessMarking(
        tenant_id=fixture.tenant,
        code=f"MARK_{uuid.uuid4().hex}",
        display_name="Saved classification",
        kind="confidential",
        **values,
    )
    session.add(marking)
    session.flush()
    return marking


def legacy_entity(session, fixture, name="Saved record", *, project=None):
    entity = Entity(
        tenant_id=fixture.tenant,
        project_id=project or fixture.project,
        entity_type="record",
        canonical_name=name,
        properties={"secret": "Complete original value"},
    )
    insert_at_revision(session, entity)
    return entity


def readable(session, entity_id):
    """Whether this session's person may read the record, on any revision's columns."""
    return session.scalar(
        text("SELECT EXISTS (SELECT 1 FROM entities WHERE id = :id)"), {"id": entity_id}
    )


def legacy_assignment(session, fixture, marking, entity, **values):
    assignment = AccessMarkingAssignment(
        tenant_id=fixture.tenant,
        marking_id=marking.id,
        target_kind="entity",
        target_id=entity.id,
        assigned_by=None,
        **values,
    )
    session.add(assignment)
    session.flush()
    return assignment


def converted_keys(session, fixture, marking_id):
    return (
        session.execute(
            text(
                "SELECT * FROM lodge_private.legacy_marking_keys WHERE "
                "project_id=:p AND marking_id=:m"
            ),
            {"p": fixture.project, "m": marking_id},
        )
        .mappings()
        .one()
    )
