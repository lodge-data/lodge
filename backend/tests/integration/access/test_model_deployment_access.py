"""Deployment workers recheck sealed original authority before external actions."""

from unittest.mock import Mock

import pytest
from sqlmodel import Session

from backend.models.modeling.serving import ModelDeployment
from backend.tests.integration.access.test_model_snapshot_access import _worker
from backend.tests.integration.access.test_model_snapshot_access import access_fixture as access_fixture
from backend.tests.integration.access.test_model_snapshot_access import iceberg_catalog as iceberg_catalog
from backend.tests.integration.access.test_model_snapshot_access import native_storage as native_storage
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.access.test_model_snapshot_access import world as world
from backend.tests.support.model_serving_access import serving_case
from backend.workers import model_deployments

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("stage", ["queued", "provisioning", "during_provider", "during_health"])
def test_deployment_authority_loss_enters_cleanup_before_next_action(world, monkeypatch, stage):
    with serving_case(world, monkeypatch) as case:
        with Session(world.owner_engine) as owner:
            deployment = owner.get(ModelDeployment, case.deployment)
            deployment.status = "queued" if stage == "queued" else "provisioning"
            deployment.phase = "waiting_for_provider_creation"
            if stage == "during_health":
                deployment.phase = "waiting_for_provider"
            deployment.lifecycle_claim_token = "dispatch"
            owner.add(deployment)
            owner.commit()
        if stage in {"queued", "provisioning"}:
            world.grant()
        client = Mock()

        def provider_state(_):
            if stage == "during_provider":
                world.grant()
            return {
                "properties": {
                    "provisioningState": "Succeeded",
                    "configuration": {"ingress": {"fqdn": "model.example.test"}},
                }
            }

        client.get_app_or_none.side_effect = provider_state

        def health(_):
            world.grant()
            return {
                "status": "ready",
                "model_version_id": str(case.version),
                "runtime": "builtin_tabular",
            }

        probe = Mock(side_effect=health)
        publish = Mock()
        monkeypatch.setattr(model_deployments, "_client", lambda: client)
        monkeypatch.setattr(model_deployments, "publish_serving_bundle", publish)
        monkeypatch.setattr(model_deployments, "probe_model_health", probe)
        sent = Mock()
        monkeypatch.setattr(model_deployments, "send_model_deployment_message", sent)
        with _worker(monkeypatch, world):
            actor = (
                model_deployments.provision_model_deployment
                if stage == "queued"
                else model_deployments.reconcile_model_deployment
            )
            actor.fn(str(case.deployment), "dispatch")
        publish.assert_not_called()
        client.create_app.assert_not_called()
        client.configure_auth.assert_not_called()
        if stage in {"queued", "provisioning"}:
            client.get_app_or_none.assert_not_called()
        if stage == "during_health":
            probe.assert_called_once()
        with Session(world.owner_engine) as owner:
            deployment = owner.get(ModelDeployment, case.deployment)
            assert deployment.status == "stopping"
            assert deployment.phase == "cleanup_after_failure"
            assert deployment.terminal_error_code == "model_content_unavailable"
        sent.assert_called_once()


def test_revocation_keeps_the_existing_stop_and_cancel_path_available(world, monkeypatch):
    with serving_case(world, monkeypatch) as case:
        with Session(world.owner_engine) as owner:
            deployment = owner.get(ModelDeployment, case.deployment)
            deployment.status = "stopping"
            deployment.lifecycle_claim_token = "dispatch"
            owner.add(deployment)
            owner.commit()
        world.grant()
        client = Mock()
        client.get_app_or_none.return_value = None
        monkeypatch.setattr(model_deployments, "_client", lambda: client)
        monkeypatch.setattr(model_deployments, "send_model_deployment_message", Mock())
        with _worker(monkeypatch, world):
            model_deployments.stop_model_deployment.fn(str(case.deployment), "dispatch")
        with Session(world.owner_engine) as owner:
            assert owner.get(ModelDeployment, case.deployment).status == "stopped"


def test_deployment_http_retains_controls_and_withholds_protected_progress(
    world, monkeypatch, client
):
    import uuid

    from backend.api.auth import set_auth_provider
    from backend.core.auth.local import LocalAuthProvider
    from backend.core.db import session as sessions
    from backend.models.access.users import User
    from backend.tests.support.http_fixtures import _token_for

    def factory():
        return Session(world.engine)

    monkeypatch.setattr(sessions, "_session_factory", factory)
    monkeypatch.setattr(sessions, "_control_session_factory", factory)
    set_auth_provider(LocalAuthProvider(session_factory=factory))
    with serving_case(world, monkeypatch) as case:
        with Session(world.owner_engine) as owner:
            deployment = owner.get(ModelDeployment, case.deployment)
            deployment.progress = {"error": "Original protected score 10"}
            deployment.terminal_error_message = "Original protected score 10"
            owner.add(deployment)
            owner.commit()
            token = _token_for(owner.get(User, uuid.UUID(case.user.user_id)))
        headers = {"Authorization": f"Bearer {token}", "X-Tenant-Id": str(world.f.tenant)}
        url = f"/api/model-deployments/{case.deployment}"
        assert "Original protected score 10" in client.get(url, headers=headers).text
        world.grant()
        for path in (url, f"/api/models/{case.model}/deployments"):
            withheld = client.get(path, headers=headers)
            assert withheld.status_code == 200, withheld.text
            assert "Original protected score 10" not in withheld.text
            item = withheld.json()[0] if isinstance(withheld.json(), list) else withheld.json()
            assert item["progress"]["content_withheld"] is True
            assert item["status"] == "ready" and item["id"] == str(case.deployment)
