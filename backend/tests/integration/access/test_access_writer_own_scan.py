"""An open dependent scan refuses no operation, in any transaction.

A write that a related classification rule reads opens a dependent scan. Until
migration 0885 every record the rule covers counted as pending while it was
open, so a person's merge, which archives the retired records (opening scans)
and then admits a write to the survivor, refused itself. 0885 exempted the writer's own
transaction; since 0888 a scan refuses no transaction, because every record
keeps its committed requirement until its reclassification commits.
"""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.dependent_scans import drain_dependent_scans
from backend.modules.permissions.data_access.operation_requirements import denied_operations
from backend.tests.integration.access.test_access_dependent_scans import _as_reviewer, _scans
from backend.tests.integration.access.test_access_dependent_scans import teams as teams  # noqa: F401
from backend.tests.integration.access.test_access_operation_requirements import _denied
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401

pytestmark = pytest.mark.integration


def _note(owner_engine, project: uuid.UUID) -> uuid.UUID:
    with Session(owner_engine) as session:
        return session.execute(
            text("SELECT id FROM entities WHERE project_id = :p AND canonical_name = 'Note'"),
            {"p": project},
        ).scalar_one()


def test_an_open_scan_refuses_neither_its_writer_nor_anyone_else(engine, owner_engine, teams):
    f = teams["f"]
    note = _note(owner_engine, f.project)
    assert _denied(engine, f, note, "write") == {}

    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        with _as_reviewer(session, f, "entity", teams["team"]):
            session.execute(
                text(
                    "UPDATE entities SET properties = jsonb_build_object('team', 'second') "
                    "WHERE id = :id"
                ),
                {"id": teams["team"]},
            )
        assert denied_operations(session, f.project, AssetKind.ENTITY, [note], "write") == {}
        # The admission a merge's profile fold runs on its survivor.
        session.execute(
            text("SELECT lodge_admitted_tuple_evidence(:p, 'entity', :id, 'write', '{}')"),
            {"p": f.project, "id": note},
        )
        session.commit()
    assert _scans(owner_engine, teams["rule"]) == 1

    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert denied_operations(session, f.project, AssetKind.ENTITY, [note], "write") == {}
    drain_dependent_scans(lambda: Session(owner_engine))
    assert _denied(engine, f, note, "write") == {}
