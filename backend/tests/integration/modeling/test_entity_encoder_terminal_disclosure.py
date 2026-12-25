"""A terminal notification cannot export protected model diagnostics through a webhook."""

import json

import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.models.modeling.serving import ModelInferenceRequest
from backend.modules.modeling import inference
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
from backend.tests.support.entity_encoder_input_runs import ordinary_m2_run
from backend.tests.support.entity_encoder_inputs import (
    _PRIVATE_TEXT,
    _capture_requests,
    _protected_input,
    _provider,
)
from backend.tests.support.entity_encoder_webhooks import dispatch_terminal_webhook

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


@pytest.mark.parametrize("status", ["failed", "completed"])
def test_m2_run_does_not_export_private_results_in_a_terminal_webhook(
    app, encoder_access, monkeypatch, tmp_path, status
):
    f = encoder_access
    _protected_input(f, property_only=False)
    f.grant(f.world.f.first, f.world.f.second, f.world.f.marking)

    class InvalidM2:
        def __init__(self, _config):
            pass

        def predict(self, **kwargs):
            return {
                "request_id": kwargs["payload"]["request_id"],
                "deployment_id": str(f.case.deployment),
                "model_version_id": str(f.case.version),
                "predictions": [
                    {"embedding": [_PRIVATE_TEXT] * 1024} for _ in kwargs["payload"]["rows"]
                ],
                "telemetry": {"cold_start": False, "inference_ms": 1},
            }, "controlled-invalid-output"

    if status == "failed":
        monkeypatch.setattr(inference, "AzureModelInferenceClient", InvalidM2)
        with pytest.raises(ValueError, match="could not convert string to float"):
            ordinary_m2_run(f, monkeypatch)
    else:
        with Session(f.world.owner_engine) as owner:
            owner.add(
                Entity(
                    project_id=f.world.f.project,
                    tenant_id=f.world.f.tenant,
                    entity_type=f.contract.entity_type_name,
                    canonical_name="Other complete event input",
                )
            )
            owner.commit()
        _provider(f, monkeypatch)
        ordinary_m2_run(f, monkeypatch)
    _capture_requests(f, tmp_path)
    with Session(f.world.owner_engine) as owner:
        run = owner.exec(select(EntityResolutionRun)).one()
        request = owner.exec(select(ModelInferenceRequest)).one()
        assert run.status == status
        if status == "failed":
            assert _PRIVATE_TEXT not in run.error_text
            # Failures saved before errors were made public still hold the raw text.
            run.error_text = f"could not convert string to float: {_PRIVATE_TEXT!r}"
            owner.add(run)
        else:
            assert run.counts["entities_scanned"] == 2
        request_id = request.id
        owner.commit()
    f.grant(f.world.f.first, f.world.f.second)
    with tenant_scope(f.world.f.tenant), native_person(f.requester, caller=f.caller):
        with pytest.raises(HTTPException) as denied:
            inference.require_inference_reader(request_id)
        assert denied.value.status_code == 403

    payloads = dispatch_terminal_webhook(app, f, monkeypatch, tmp_path, status=status)
    assert len(payloads) == 1
    payload = payloads[0]
    assert _PRIVATE_TEXT not in json.dumps(payload)
    assert payload["status"] == status
    assert payload["counts"] == {"withheld": True}
    assert payload["results_withheld"] is True
    assert payload["progress"]["results_withheld"] is True
    assert payload["error_text"] == (
        "The job failed. Result details are withheld." if status == "failed" else None
    )
