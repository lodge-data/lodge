"""Completed M2 candidate evidence retains the model's original protected-source floor."""

import json
from contextlib import contextmanager

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.local import LocalAuthProvider
from backend.core.middleware.authz_memo import AuthzMemoMiddleware
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.models.access.api_keys import ApiKey
from backend.models.access.users import User
from backend.models.knowledge.identity_resolution import (
    EntityResolutionRun,
)
from backend.models.modeling.lifecycle import ModelVersion
from backend.modules.api_keys.service import issue_api_key
from backend.modules.modeling.snapshot_access import require_version
from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
    MODEL_REQUESTER_KEY,
)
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
from backend.tests.support.entity_encoder_access import native_person, system_actor
from backend.tests.support.http_fixtures import _token_for

pytestmark = [
    pytest.mark.integration,
    pytest.mark.parametrize("world", ["native"], indirect=True),
    pytest.mark.usefixtures("native_scratch_for_small_tests"),
]


@contextmanager
def _reader_token(f, token, *, key):
    if not key:
        yield token
        return
    with Session(f.world.owner_engine) as owner:
        issued = issue_api_key(
            owner,
            name="completed resolution read credential",
            created_by=f.requester,
            user_id=f.requester,
            tenant_id=f.world.f.tenant,
            scopes=["read:resolution", "read:entities", "read:models"],
            project_ids=[f.world.f.project],
        )
        owner.commit()
    try:
        yield issued.plaintext
    finally:
        with Session(f.world.owner_engine) as owner:
            owner.delete(owner.get(ApiKey, issued.id))
            owner.commit()


@pytest.mark.parametrize(
    "lifecycle", ["ready", "stopped_superseded", "infer_revoked", "key_read", "during_read"]
)
def test_persisted_m2_candidate_read_rechecks_the_viewers_original_model_source(
    encoder_access, monkeypatch, app, lifecycle
):
    f = encoder_access
    from backend.api.auth import dependencies
    from backend.core.db import session as sessions

    def factory():
        return Session(f.world.engine)

    from backend.models.knowledge.entities import Entity
    from backend.tests.support.entity_encoder_input_runs import ordinary_m2_run
    from backend.tests.support.entity_encoder_inputs import _provider, _refresh

    monkeypatch.setattr(sessions, "_session_factory", factory)
    monkeypatch.setattr(dependencies, "_auth_provider", LocalAuthProvider(session_factory=factory))
    app.add_middleware(AuthzMemoMiddleware)
    with Session(f.world.owner_engine) as owner:
        owner.add_all(
            [
                Entity(
                    project_id=f.world.f.project,
                    tenant_id=f.world.f.tenant,
                    entity_type=f.contract.entity_type_name,
                    canonical_name=name,
                )
                for name in ["First full result input", "Second full result input"]
            ]
        )
        owner.commit()
    _provider(f, monkeypatch)
    assert _refresh(f, monkeypatch)["embedded"] == 2
    run_id, candidate_ids = ordinary_m2_run(f, monkeypatch)
    candidate_id = candidate_ids[0]
    with Session(f.world.owner_engine) as owner:
        token = _token_for(owner.get(User, f.requester))
        if lifecycle == "stopped_superseded":
            owner.execute(
                text("UPDATE model_deployments SET status='stopped' WHERE id=:id"),
                {"id": f.case.deployment},
            )
            owner.execute(
                text("UPDATE model_releases SET superseded_at=now() WHERE model_version_id=:id"),
                {"id": f.case.version},
            )
        elif lifecycle == "infer_revoked":
            from backend.models.access.role_definitions import RoleDefinition

            role_id = owner.scalar(
                text("SELECT role_id FROM project_members WHERE project_id=:p AND user_id=:u"),
                {"p": f.world.f.project, "u": f.requester},
            )
            role = owner.get(RoleDefinition, role_id)
            role.capabilities = [cap for cap in role.capabilities if cap != "model.infer"]
            owner.add(role)
        owner.commit()
    from backend.core.agent.ontology_workspace.query_tool import QueryOntologyWorkspaceTool

    query = QueryOntologyWorkspaceTool(
        factory, f.world.f.project, user_id=f.requester, auth_user=f.caller
    )

    def shared_reads():
        detail = query._get_resolution_run_detail({"run_id": str(run_id)})
        listing = query._list_resolution_runs(limit=50, offset=0)
        assert detail["id"] == str(run_id)
        assert str(run_id) in json.dumps(listing)

    with (
        _reader_token(f, token, key=lifecycle == "key_read") as reader_token,
        TestClient(
            app,
            headers={
                "Authorization": "Bearer " + reader_token,
                "X-Tenant-Id": str(f.world.f.tenant),
            },
        ) as client,
    ):
        path = f"/api/admin/entity-resolution-runs/{run_id}/candidates"
        before = client.get(path)
        assert before.status_code == 200, before.text
        assert any(row["id"] == str(candidate_id) for row in before.json())
        paths = [
            f"/api/admin/entity-resolution-runs/{run_id}",
            path,
            f"/api/admin/entity-resolution-runs/{run_id}/clusters",
            f"/api/admin/entity-resolution-runs?project_id={f.world.f.project}",
        ]
        for target in paths:
            response = client.get(target)
            assert response.status_code == 200, response.text
            assert MODEL_REQUESTER_KEY not in response.text
        with native_person(f.requester, caller=f.caller):
            shared_reads()
        if lifecycle == "during_read":
            from backend.api.admin_entity import resolution_runs

            serialize = resolution_runs.candidate_to_read

            def revoke_during_payload(row):
                f.grant()
                return serialize(row)

            monkeypatch.setattr(resolution_runs, "candidate_to_read", revoke_during_payload)
            concurrent = client.get(path)
            assert concurrent.status_code in {403, 404}, concurrent.text
        else:
            f.grant()
        with native_person(f.requester, caller=f.caller), Session(f.world.engine) as reader:
            with pytest.raises(HTTPException):
                require_version(reader, reader.get(ModelVersion, f.case.version))
        for target in paths:
            after = client.get(target)
            assert after.status_code in {403, 404}, after.text
        with native_person(f.requester, caller=f.caller):
            with pytest.raises(HTTPException):
                query._get_resolution_run_detail({"run_id": str(run_id)})
            with pytest.raises(HTTPException):
                query._list_resolution_runs(limit=50, offset=0)
    from backend.modules.ontology.identity_resolution.model_result_access import (
        require_resolution_run_model_reads,
    )

    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        run = owner.get(EntityResolutionRun, run_id)
        with principal_scope(AccessPrincipal("user", f.case.user.user_id)):
            with Session(f.world.engine) as creator:
                assert require_version(creator, creator.get(ModelVersion, f.case.version))
            with pytest.raises(HTTPException) as mismatched:
                require_resolution_run_model_reads(owner, [run], user=f.caller)
            assert mismatched.value.status_code == 403
        with pytest.raises(HTTPException) as absent:
            require_resolution_run_model_reads(owner, [run], user=f.caller)
        assert absent.value.status_code == 403
