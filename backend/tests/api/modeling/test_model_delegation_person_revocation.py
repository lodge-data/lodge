"""A contract waiting on its lineage reports revoked-person authority cleanly."""

import threading
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import Session, select

from backend.core.auth.local import LocalAuthProvider
from backend.core.middleware.authz_memo import AuthzMemoMiddleware
from backend.models.access.users import User
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.identity_resolution.common import lock_resolution_contract_lineage
from backend.tests.integration.access.test_model_snapshot_access import access_fixture as access_fixture
from backend.tests.integration.access.test_model_snapshot_access import iceberg_catalog as iceberg_catalog
from backend.tests.integration.access.test_model_snapshot_access import native_storage as native_storage
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.access.test_model_snapshot_access import world as world
from backend.tests.support.entity_encoder_access import encoder_access as encoder_access
from backend.tests.support.http_fixtures import _token_for

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


def test_native_contract_wait_rejects_revoked_person_without_saving_or_inference(
    app, encoder_access, monkeypatch
):
    f = encoder_access
    from backend.api.auth import dependencies
    from backend.core.db import session as sessions

    def factory():
        return Session(f.world.engine)

    monkeypatch.setattr(sessions, "_session_factory", factory)
    monkeypatch.setattr(dependencies, "_auth_provider", LocalAuthProvider(session_factory=factory))
    app.add_middleware(AuthzMemoMiddleware)
    inference = Mock(side_effect=AssertionError("contract admission cannot spend inference"))
    monkeypatch.setattr("backend.modules.modeling.inference.admit_inference", inference)
    with Session(f.world.owner_engine) as owner:
        person = owner.get(User, f.requester)
        token = _token_for(person)
        before = owner.exec(
            select(EntityResolutionContract).where(
                EntityResolutionContract.project_id == f.world.f.project
            )
        ).all()
        snapshot = [row.model_dump(mode="json") for row in before]
    waiting = threading.Event()
    responses, errors = [], []

    def observe(_connection, _cursor, statement, _params, _context, _many):
        if "pg_try_advisory_xact_lock" in statement:
            waiting.set()

    with TestClient(
        app,
        headers={"Authorization": "Bearer " + token, "X-Tenant-Id": str(f.world.f.tenant)},
    ) as client:

        def save():
            try:
                responses.append(
                    client.patch(
                        f"/api/admin/entity-resolution-contracts/{f.contract.id}",
                        json={"qa_sample_size": 1},
                    )
                )
            except Exception as exc:
                errors.append(exc)

        thread = threading.Thread(target=save)
        event.listen(f.world.engine, "before_cursor_execute", observe)
        try:
            with Session(f.world.owner_engine) as holder:
                lock_resolution_contract_lineage(
                    holder,
                    tenant_id=f.world.f.tenant,
                    project_id=f.world.f.project,
                    entity_type_name=f.contract.entity_type_name,
                )
                thread.start()
                assert waiting.wait(10), "HTTP save never reached the held lineage lock"
                person = holder.get(User, f.requester)
                person.is_active = False
                holder.add(person)
                holder.commit()
            thread.join(15)
            assert not thread.is_alive(), "HTTP save did not complete after lineage release"
        finally:
            event.remove(f.world.engine, "before_cursor_execute", observe)
        assert not errors, repr(errors)
        assert len(responses) == 1
        assert responses[0].status_code == 403, responses[0].text
    with Session(f.world.owner_engine) as owner:
        after = owner.exec(
            select(EntityResolutionContract).where(
                EntityResolutionContract.project_id == f.world.f.project
            )
        ).all()
        assert [row.model_dump(mode="json") for row in after] == snapshot
    inference.assert_not_called()
