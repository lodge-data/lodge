"""Saved native M2 intent is automatic authority, not key-origin manual run control."""

from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.auth.api_key_origin import api_key_origin_scope
from backend.core.auth.local import LocalAuthProvider
from backend.core.middleware.authz_memo import AuthzMemoMiddleware
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.api_keys import ApiKey
from backend.models.access.users import User
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.modules.api_keys.service import issue_api_key
from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
    MODEL_REQUESTER_KEY,
)
from backend.modules.ontology.identity_resolution.contract_admin import create_resolution_contract
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    create_queued_resolution_run,
)
from backend.tests.integration.access.test_model_snapshot_access import access_fixture as access_fixture
from backend.tests.integration.access.test_model_snapshot_access import iceberg_catalog as iceberg_catalog
from backend.tests.integration.access.test_model_snapshot_access import native_storage as native_storage
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.access.test_model_snapshot_access import world as world
from backend.tests.support.entity_encoder_access import encoder_access as encoder_access
from backend.tests.support.entity_encoder_access import native_person, system_actor
from backend.tests.support.http_fixtures import _token_for
from backend.workers.access_context import system_access_active

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


@pytest.mark.parametrize("control", ["native_http", "key_http", "key_shared_worker"])
def test_existing_native_receipt_cannot_admit_key_origin_manual_retry(
    app, encoder_access, monkeypatch, control
):
    f = encoder_access
    from backend.api.admin_entity.resolution_runs import retry_resolution_run
    from backend.api.auth import dependencies
    from backend.core.db import session as sessions

    def factory():
        return Session(f.world.owner_engine if system_access_active() else f.world.engine)

    monkeypatch.setattr(sessions, "_session_factory", factory)
    monkeypatch.setattr(dependencies, "_auth_provider", LocalAuthProvider(session_factory=factory))
    queued = Mock()
    monkeypatch.setattr(
        "backend.api.admin_entity.resolution_runs.enqueue_entity_resolution_run", queued
    )
    app.add_middleware(AuthzMemoMiddleware)
    with Session(f.world.owner_engine) as owner:
        with native_person(f.requester, caller=f.caller):
            contract = create_resolution_contract(
                owner,
                tenant_id=f.world.f.tenant,
                project_id=f.world.f.project,
                entity_type_name=f.contract.entity_type_name,
                strategy="probabilistic_auto",
                splink_blocking_config=f.config,
                qa_sample_size=0,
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
            run.status = "failed"
            run.metadata_json = {
                **run.metadata_json,
                "operator_note": "Retain this complete audit note",
            }
            owner.add(run)
            owner.commit()
            run_id = run.id
            original_receipt = run.metadata_json[MODEL_REQUESTER_KEY]
        token = _token_for(owner.get(User, f.requester))
        issued = issue_api_key(
            owner,
            name="resolution retry credential regression",
            created_by=f.requester,
            user_id=f.requester,
            tenant_id=f.world.f.tenant,
            scopes=["read:resolution", "write:resolution"],
            project_ids=[f.world.f.project],
        )
        owner.commit()
    try:
        if control == "key_shared_worker":
            key_caller = f.caller.model_copy(
                update={
                    "api_key_id": issued.id,
                    "granted_scopes": ["read:resolution", "write:resolution"],
                    "granted_project_ids": [f.world.f.project],
                }
            )
            with (
                system_actor(monkeypatch, f.world),
                tenant_scope(f.world.f.tenant),
                api_key_origin_scope([issued.id]),
                pytest.raises(HTTPException) as denied,
            ):
                retry_resolution_run(run_id=run_id, user=key_caller)
            assert denied.value.status_code == 403
            assert "signed-in person" in denied.value.detail
        else:
            with TestClient(
                app,
                headers={
                    "Authorization": "Bearer "
                    + (token if control == "native_http" else issued.plaintext),
                    "X-Tenant-Id": str(f.world.f.tenant),
                },
            ) as client:
                response = client.post(f"/api/admin/entity-resolution-runs/{run_id}/retry")
            assert response.status_code == (200 if control == "native_http" else 403), response.text
            if control == "key_http":
                assert "signed-in person" in response.json()["detail"]
            else:
                metadata = response.json()["metadata_json"]
                assert MODEL_REQUESTER_KEY not in metadata
                assert "operator_note" not in metadata
                assert metadata["results_withheld"] is True
        with Session(f.world.owner_engine) as owner:
            run = owner.get(EntityResolutionRun, run_id)
            assert run.status == ("queued" if control == "native_http" else "failed")
            assert run.metadata_json[MODEL_REQUESTER_KEY] == original_receipt
            assert run.metadata_json["operator_note"] == "Retain this complete audit note"
        assert queued.call_count == (1 if control == "native_http" else 0)
    finally:
        with Session(f.world.owner_engine) as owner:
            owner.delete(owner.get(ApiKey, issued.id))
            owner.commit()
