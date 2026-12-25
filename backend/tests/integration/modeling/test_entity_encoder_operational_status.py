"""Missing result context never hides job controls or fabricates result counts."""

import json
import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import event, false, text
from sqlalchemy.orm import with_loader_criteria
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.auth.local import LocalAuthProvider
from backend.core.middleware.authz_memo import AuthzMemoMiddleware
from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    create_queued_resolution_run,
)
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.modules.permissions.members import add_member_with_role_id
from backend.tests.integration.access.test_model_snapshot_access import (
    access_fixture as access_fixture,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    native_storage as native_storage,
)
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.access.test_model_snapshot_access import world as world
from backend.tests.support.entity_encoder_access import encoder_access as encoder_access
from backend.tests.support.entity_encoder_access import native_person
from backend.tests.support.http_fixtures import _token_for

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]
_PRIVATE = "Full private precontext input evidence is never status text"
# Too long to turn up by chance in an id or a timestamp.
_PRIVATE_COUNT = 777_000_777_000_777


@pytest.mark.parametrize("viewer", ["owner", "reader", "owner_unknown_contract"])
def test_actual_status_list_shared_and_cancel_preserve_only_operational_fields(
    encoder_access, monkeypatch, app, viewer
):
    f = encoder_access
    from backend.api.auth import dependencies
    from backend.core.agent.ontology_workspace.query_tool import QueryOntologyWorkspaceTool
    from backend.core.db import session as sessions

    hide_contract = {"active": False}

    def factory():
        session = Session(f.world.engine)
        if hide_contract["active"]:

            def contract_scope(execution):
                if execution.is_select:
                    execution.statement = execution.statement.options(
                        with_loader_criteria(
                            EntityResolutionContract,
                            lambda _row: false(),
                            include_aliases=True,
                        )
                    )

            event.listen(session, "do_orm_execute", contract_scope)
        return session

    monkeypatch.setattr(sessions, "_session_factory", factory)
    monkeypatch.setattr(dependencies, "_auth_provider", LocalAuthProvider(session_factory=factory))
    app.add_middleware(AuthzMemoMiddleware)
    viewer_id, caller = f.requester, f.caller
    with Session(f.world.owner_engine) as owner:
        if viewer == "reader":
            user = User(
                tenant_id=f.world.f.tenant,
                email=f"status-reader-{uuid.uuid4()}@example.test",
                display_name="Ordinary job reader",
                is_active=True,
                is_admin=False,
            )
            owner.add(user)
            owner.flush()
            role_id = owner.scalar(
                text("SELECT role_id FROM project_members WHERE project_id=:p AND user_id=:u"),
                {"p": f.world.f.project, "u": f.requester},
            )
            add_member_with_role_id(
                owner, project_id=f.world.f.project, user_id=user.id, role_id=role_id
            )
            replace_principal_grants(
                owner,
                f.world.f.project,
                AccessPrincipal("user", str(user.id)),
                source_kind="direct",
                source_id=user.id,
                key_ids=[f.world.f.first, f.world.f.second],
            )
            owner.commit()
            viewer_id = user.id
            caller = AuthUser(
                user_id=str(user.id),
                tenant_id=user.tenant_id,
                email=user.email,
                display_name=user.display_name,
            )
        token = _token_for(owner.get(User, viewer_id))
        with native_person(f.requester, caller=f.caller):
            from backend.modules.ontology.identity_resolution.contract_admin import (
                create_resolution_contract,
            )

            contract = create_resolution_contract(
                owner,
                tenant_id=f.world.f.tenant,
                project_id=f.world.f.project,
                entity_type_name=f.contract.entity_type_name,
                strategy="probabilistic_auto",
                splink_blocking_config=f.config,
                actor_id=f.requester,
                metadata_json={
                    "binary_fs_scorer": {
                        "enabled": True,
                        "acknowledged_binary_entity_type": True,
                        "comparisons": [{"field": "canonical_name"}],
                    }
                },
            )
            run = create_queued_resolution_run(
                owner,
                tenant_id=f.world.f.tenant,
                project_id=f.world.f.project,
                contract_id=contract.id,
                actor_id=f.requester,
            )
            owner.commit()
            run_id = run.id
    query = QueryOntologyWorkspaceTool(
        factory, f.world.f.project, user_id=viewer_id, auth_user=caller
    )
    path = f"/api/admin/entity-resolution-runs/{run_id}"
    try:
        with TestClient(
            app, headers={"Authorization": "Bearer " + token, "X-Tenant-Id": str(f.world.f.tenant)}
        ) as client:
            for status in ["queued", "running", "failed", "completed"]:
                with Session(f.world.owner_engine) as owner:
                    row = owner.get(EntityResolutionRun, run_id)
                    row.status = status
                    row.counts = {"private_count": _PRIVATE_COUNT}
                    row.progress = {"stage": "embedding", "detail": {"private_name": _PRIVATE}}
                    row.metadata_json = {
                        **row.metadata_json,
                        "candidate_summary": {"private": _PRIVATE},
                    }
                    row.error_text = _PRIVATE
                    owner.add(row)
                    owner.commit()
                response = client.get(path)
                assert response.status_code == 200, response.text
                payload = response.json()
                assert payload["status"] == status
                assert payload["counts"] == {"withheld": True}
                assert payload["progress"] == {"stage": "embedding", "results_withheld": True}
                assert payload["metadata_json"] == {"results_withheld": True}
                assert _PRIVATE not in response.text and str(_PRIVATE_COUNT) not in response.text
                listing = client.get(
                    f"/api/admin/entity-resolution-runs?project_id={f.world.f.project}"
                )
                assert listing.status_code == 200 and _PRIVATE not in listing.text
                with native_person(viewer_id, caller=caller):
                    shared = query._list_resolution_runs(limit=50, offset=0)
                    assert _PRIVATE not in json.dumps(shared) and str(
                        _PRIVATE_COUNT
                    ) not in json.dumps(shared)
                    assert "results_withheld" in json.dumps(shared)
                    with pytest.raises(HTTPException) as detail:
                        query._get_resolution_run_detail({"run_id": str(run_id)})
                    assert detail.value.status_code == 409
                for suffix in ["candidates", "clusters"]:
                    protected = client.get(f"{path}/{suffix}")
                    assert protected.status_code == 409
            with Session(f.world.owner_engine) as owner:
                row = owner.get(EntityResolutionRun, run_id)
                row.status = "queued"
                owner.add(row)
                owner.commit()
            hide_contract["active"] = viewer == "owner_unknown_contract"
            cancelled = client.post(path + "/cancel")
            assert cancelled.status_code == 200, cancelled.text
            assert cancelled.json()["status"] == "cancelled"
            assert cancelled.json()["counts"] == {"withheld": True}
            assert _PRIVATE not in cancelled.text
            hide_contract["active"] = False
            after = client.get(path)
            assert after.status_code == 200 and after.json()["status"] == "cancelled"
            with Session(f.world.owner_engine) as owner:
                assert owner.get(EntityResolutionRun, run_id).status == "cancelled"
    finally:
        if viewer == "reader":
            with Session(f.world.owner_engine) as owner:
                owner.execute(
                    text("DELETE FROM domain_events WHERE actor_id=:id"), {"id": viewer_id}
                )
                replace_principal_grants(
                    owner,
                    f.world.f.project,
                    AccessPrincipal("user", str(viewer_id)),
                    source_kind="direct",
                    source_id=viewer_id,
                )
                owner.delete(owner.get(User, viewer_id))
                owner.commit()
