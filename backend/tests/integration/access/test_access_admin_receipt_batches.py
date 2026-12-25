"""Large authorization batches retain exact targets and transaction scope."""

import uuid

import pytest
from sqlalchemy import text

from backend.modules.permissions.data_access.admin_writes import authorize_admin_transaction
from backend.tests.integration.access.test_access_admin_writes import _runtime
from backend.tests.integration.access.test_access_admin_writes import person as person
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize("unicode_targets", [False, True])
def test_large_exact_target_sets_fit_signed_receipts(engine, person, unicode_targets):
    f = person
    prefix = ":".join(str(uuid.uuid4()) for _ in range(3)) + ":entity:"
    targets = [
        ("界" * 1000 + str(i)) if unicode_targets else prefix + str(uuid.uuid4())
        for i in range(40 if unicode_targets else 1000)
    ]
    with _runtime(engine, f) as session:
        authorize_admin_transaction(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            operation="rules",
            targets=targets,
        )
        assert session.scalar(
            text(
                "SELECT count(*) FROM unnest(CAST(:targets AS text[])) AS t(id) "
                "WHERE lodge_access_admin_write_allowed(:project,'rules',t.id)"
            ),
            {"targets": targets, "project": f.project},
        ) == len(targets)
        assert not session.scalar(
            text("SELECT lodge_access_admin_write_allowed(:project,'rules',:id)"),
            {"project": f.project, "id": prefix + str(uuid.uuid4())},
        )
        session.rollback()
        assert not session.scalar(
            text("SELECT lodge_access_admin_write_allowed(:project,'rules',:id)"),
            {"project": f.project, "id": targets[0]},
        )
