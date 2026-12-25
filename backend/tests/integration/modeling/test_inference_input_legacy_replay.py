"""Old rows-only requests retain original-first-admission replay semantics."""

import json
import uuid

import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.modeling.serving import ModelInferenceRequest
from backend.modules.modeling import inference, inference_admission
from backend.modules.modeling.errors import ModelInferenceError
from backend.modules.object_storage import get_object_storage, project_storage_scope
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
from backend.tests.support.entity_encoder_inputs import _capture_requests, _provider

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


@pytest.mark.parametrize("change", ["same", "refs", "rows", "revoked"])
def test_legacy_replay_keeps_original_request_authority_and_never_seals_new_refs(
    encoder_access, monkeypatch, tmp_path, change
):
    f = encoder_access
    rows = [{"text": "Complete legacy input preserved without truncation"}]
    canonical = inference_admission._canonical_json
    received = _provider(f, monkeypatch)
    with monkeypatch.context() as old:
        # The actual previous writer hashed/stored rows but separately registered refs.
        old.setattr(
            inference_admission,
            "_canonical_json",
            lambda payload: canonical({"rows": payload["rows"]}),
        )
        with (
            tenant_scope(f.world.f.tenant),
            native_person(f.requester, caller=f.caller),
            Session(f.world.engine) as reader,
        ):
            original = inference.admit_inference(
                reader,
                deployment_id=f.case.deployment,
                actor_id=f.requester,
                idempotency_key="legacy-original-request",
                rows=rows,
                source_refs=[f.input_ref],
            )
            reader.commit()
    with tenant_scope(f.world.f.tenant), native_person(f.requester, caller=f.caller):
        completed = inference.execute_inference(original.request_id)
    _capture_requests(f, tmp_path)
    if change == "revoked":
        f.grant()
    refs = [f.input_ref]
    if change == "refs":
        refs = [{**f.input_ref, "asset_id": str(uuid.uuid4())}]
    requested_rows = [{"text": "Different complete input"}] if change == "rows" else rows
    with (
        tenant_scope(f.world.f.tenant),
        native_person(f.requester, caller=f.caller),
        Session(f.world.engine) as reader,
    ):

        def replay():
            return inference.admit_inference(
                reader,
                deployment_id=f.case.deployment,
                actor_id=f.requester,
                idempotency_key="legacy-original-request",
                rows=requested_rows,
                source_refs=refs,
            )

        if change == "rows":
            with pytest.raises(ModelInferenceError) as error:
                replay()
            assert error.value.code == "idempotency_conflict"
        elif change == "revoked":
            with pytest.raises(HTTPException) as denied:
                replay()
            assert denied.value.status_code in {403, 404}
        else:
            admission = replay()
            assert admission.replay is not None
            assert admission.request_id == original.request_id
            assert admission.replay.model_dump() == completed.model_dump()
    with Session(f.world.owner_engine) as owner:
        request = owner.exec(select(ModelInferenceRequest)).one()
        assert request.id == original.request_id
        with project_storage_scope(f.world.f.tenant, f.world.f.project):
            stored = json.loads(get_object_storage().get(request.input_object_key))
        assert stored == {"rows": rows} and "source_refs" not in stored
    assert received.call_count == 1
