"""A change that holds a record does not refuse the rest of its own transaction.

Changing a rule input holds the record until the access worker reclassifies it.
Reads already skip a hold the reader's own transaction placed. Operation checks
must skip it too, or a person's merge, which rewrites the survivor and then
folds the retired records' edits onto it, refuses itself halfway through.
"""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.grant_inputs import grant_input_writer
from backend.modules.permissions.data_access.operation_requirements import denied_operations
from backend.tests.integration.access.test_access_classification_admission import (
    _field_rule,
    _grant,
    _person,
)
from backend.tests.integration.access.test_access_operation_requirements import _denied
from backend.tests.integration.access.test_access_rules_engine import _review_rule_inputs, _run
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def test_a_writer_is_not_refused_by_the_hold_its_own_change_placed(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        target = _person(session, f)
        rule = _field_rule(session, f, operations=("read", "write"))
        # Also lets the principal write the rule's input (the team field).
        _review_rule_inputs(session, f, rule.id)
        _grant(session, f, f.first, f.second)
        session.commit()
    _run(owner_engine)
    assert _denied(engine, f, target, "write") == {}

    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        writer = uuid.UUID(f.principal.principal_id)
        with grant_input_writer(session, f.project, writer, kind="entity", target_ids=[target]):
            session.execute(
                text(
                    "UPDATE entities SET properties=CAST(properties AS jsonb) || "
                    "CAST(:patch AS jsonb) WHERE id=:id"
                ),
                {"patch": '{"team": "second"}', "id": target},
            )
        assert denied_operations(session, f.project, AssetKind.ENTITY, [target], "write") == {}
        # The admission a merge's profile fold runs on its survivor.
        session.execute(
            text("SELECT lodge_admitted_tuple_evidence(:p,'entity',:id,'write','{}')"),
            {"p": f.project, "id": target},
        )
        session.commit()

    # Every other transaction still waits for the reclassification.
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        hidden = session.scalar(text("SELECT id FROM entities WHERE id=:id"), {"id": target})
    assert hidden is None
    _run(owner_engine)
    assert _denied(engine, f, target, "write") == {}
