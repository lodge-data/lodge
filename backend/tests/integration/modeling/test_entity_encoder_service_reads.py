"""Completed model reads retain existing service credential restrictions."""

import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.models.access.api_keys import ApiKey
from backend.models.access.service_accounts import ServiceAccount
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.models.modeling.serving import ModelInferenceRequest
from backend.modules.api_keys.service import issue_api_key
from backend.modules.modeling.serving_intents import require_serving_intent
from backend.modules.ontology.identity_resolution.model_result_access import (
    require_resolution_run_model_reads,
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
from backend.tests.integration.modeling.test_entity_encoder_consumed_context import _setup
from backend.tests.support.entity_encoder_access import encoder_access as encoder_access
from backend.tests.support.entity_encoder_input_runs import ordinary_m2_run

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


def test_service_completed_resolution_read_matches_existing_canonical_serving_denial(
    encoder_access, monkeypatch
):
    f = encoder_access
    _setup(f, monkeypatch)
    run_id, _ = ordinary_m2_run(f, monkeypatch)
    scopes = ["read:models", "read:entities", "read:resolution"]
    with Session(f.world.owner_engine) as owner:
        service = ServiceAccount(
            tenant_id=f.world.f.tenant,
            name="Saved result reader",
            created_by=f.requester,
            scopes=scopes,
        )
        owner.add(service)
        owner.flush()
        key = issue_api_key(
            owner,
            name="Actual saved service credential",
            created_by=f.requester,
            service_account_id=service.id,
            tenant_id=f.world.f.tenant,
            scopes=scopes,
            project_ids=[f.world.f.project],
        )
        owner.commit()
        service_id, key_id = service.id, key.id
        request = owner.exec(select(ModelInferenceRequest)).one()
        owner.expunge(request)
    caller = AuthUser(
        user_id=str(service_id),
        email="service@example.test",
        display_name="Service",
        tenant_id=f.world.f.tenant,
        principal_kind="service_account",
        api_key_id=key_id,
        granted_scopes=scopes,
        granted_project_ids=[f.world.f.project],
    )
    try:
        with (
            principal_scope(AccessPrincipal("service_account", str(service_id))),
            Session(f.world.engine) as reader,
        ):
            with pytest.raises(HTTPException) as baseline:
                require_serving_intent(reader, request)
            assert baseline.value.status_code == 403
            assert "current person" in str(baseline.value.detail)
            with pytest.raises(HTTPException) as result:
                require_resolution_run_model_reads(
                    reader, [reader.get(EntityResolutionRun, run_id)], user=caller
                )
            assert result.value.status_code in {403, 404}
    finally:
        with Session(f.world.owner_engine) as owner:
            owner.delete(owner.get(ApiKey, key_id))
            owner.delete(owner.get(ServiceAccount, service_id))
            owner.commit()
