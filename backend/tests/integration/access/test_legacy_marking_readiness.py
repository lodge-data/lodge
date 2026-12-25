"""Cutover refuses changes to captured decisions rather than silently losing them."""

import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.migrations.legacy_marking_models import (
    AccessMarkingAuthority,
    AccessMarkingEligibility,
)
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import at_access_revision, migration_config
from backend.tests.support.legacy_markings import legacy_assignment, legacy_entity, legacy_marking


@pytest.mark.parametrize("source", ["vocabulary", "assignment", "authority", "clearance"])
@at_access_revision("0703")
def test_readiness_requires_the_complete_captured_old_decisions(
    owner_engine, access_fixture, source
):
    f = access_fixture
    with Session(owner_engine) as session:
        marking = legacy_marking(session, f)
        assignment = legacy_assignment(session, f, marking, legacy_entity(session, f))
        person = uuid.UUID(f.principal.principal_id)
        authority = AccessMarkingAuthority(
            tenant_id=f.tenant,
            marking_id=marking.id,
            user_id=person,
            may_assign=True,
            may_remove=True,
        )
        eligibility = AccessMarkingEligibility(
            tenant_id=f.tenant, marking_id=marking.id, user_id=person, approved_by=person
        )
        session.add_all([authority, eligibility])
        session.flush()
        ids = {
            "vocabulary": marking.id,
            "assignment": assignment.id,
            "authority": authority.id,
            "clearance": eligibility.id,
        }
        session.commit()
    command.upgrade(migration_config(owner_engine), "0704")
    changes = {
        "vocabulary": (
            "UPDATE access_markings SET display_name='Changed original meaning' WHERE id=:id"
        ),
        "assignment": "UPDATE access_marking_assignments SET origin='import' WHERE id=:id",
        "authority": "UPDATE access_marking_authorities SET may_remove=false WHERE id=:id",
        "clearance": "DELETE FROM access_marking_eligibilities WHERE id=:id",
    }
    with Session(owner_engine) as session:
        session.execute(text("SELECT lodge_private.assert_legacy_marking_sources_ready()"))
        session.execute(text(changes[source]), {"id": ids[source]})
        with pytest.raises(DBAPIError, match="decisions changed"):
            with session.begin_nested():
                session.execute(text("SELECT lodge_private.assert_legacy_marking_sources_ready()"))
