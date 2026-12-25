"""Contracts for Lodge's scale-to-zero Azure Container Apps deployment client."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from backend.modules.modeling.azure_container_apps import (
    AzureContainerAppsClient,
    AzureContainerAppsConfig,
    AzureContainerAppsConfigurationError,
    AzureContainerAppsRequestError,
    build_container_app_payload,
    probe_model_health,
)


class _Credential:
    def get_token(self, scope: str) -> SimpleNamespace:
        assert scope == "https://management.azure.com/.default"
        return SimpleNamespace(token="token")


def _config() -> AzureContainerAppsConfig:
    return AzureContainerAppsConfig(
        subscription_id="sub",
        resource_group="rg",
        environment_resource_id="/subscriptions/sub/resourceGroups/rg/providers/Microsoft.App/managedEnvironments/env",
        registry_server="registry.azurecr.io",
        image="registry.azurecr.io/lodge-model-serving@sha256:" + "a" * 64,
        identity_resource_id="/subscriptions/sub/resourceGroups/rg/providers/Microsoft.ManagedIdentity/userAssignedIdentities/serving",
        identity_client_id="00000000-0000-4000-8000-000000000001",
        api_version="2025-07-01",
        auth_client_id="00000000-0000-4000-8000-000000000002",
        auth_audience="api://lodge-model-serving",
        auth_tenant_id="00000000-0000-4000-8000-000000000003",
        auth_allowed_principal_ids=("00000000-0000-4000-8000-000000000004",),
    )


def _payload(*, startup_timeout_seconds: int = 300, memory_mib: int = 1024) -> dict[str, object]:
    return build_container_app_payload(
        config=_config(),
        location="centralus",
        app_name="lodge-md-id",
        deployment_id="deployment-id",
        model_id="model-id",
        model_version_id="version-id",
        project_id="project-id",
        manifest_url="https://account.blob.core.windows.net/container/models/manifest.json",
        manifest_sha256="b" * 64,
        cpu_millicores=500,
        memory_mib=memory_mib,
        max_replicas=3,
        concurrent_requests=10,
        max_request_rows=1000,
        max_request_bytes=1_048_576,
        workload_profile_name="gpu-t4",
        startup_timeout_seconds=startup_timeout_seconds,
    )


def test_payload_is_digest_pinned_authenticated_and_scales_to_zero() -> None:
    payload = _payload()
    properties = payload["properties"]

    assert isinstance(properties, dict)
    assert properties["workloadProfileName"] == "gpu-t4"
    assert properties["template"]["scale"] == {
        "minReplicas": 0,
        "maxReplicas": 3,
        "cooldownPeriod": 300,
        "rules": [{"name": "http", "http": {"metadata": {"concurrentRequests": "10"}}}],
    }
    container = properties["template"]["containers"][0]
    assert "@sha256:" in container["image"]
    assert container["resources"]["memory"] == "1Gi"
    assert container["probes"][0] == {
        "type": "Startup",
        "httpGet": {"path": "/health", "port": 8080},
        "initialDelaySeconds": 1,
        "periodSeconds": 30,
        "timeoutSeconds": 10,
        "failureThreshold": 10,
    }
    assert container["probes"][1]["failureThreshold"] == 48
    assert container["probes"][1]["timeoutSeconds"] == 10
    # A busy GPU replica answers health slowly; it is restarted only after
    # three minutes without an answer, not three one-second misses.
    assert container["probes"][2] == {
        "type": "Liveness",
        "httpGet": {"path": "/health", "port": 8080},
        "initialDelaySeconds": 30,
        "periodSeconds": 30,
        "timeoutSeconds": 10,
        "failureThreshold": 6,
    }
    assert properties["configuration"]["ingress"]["allowInsecure"] is False
    assert payload["tags"]["lodge_deployment_id"] == "deployment-id"
    assert payload["identity"]["type"] == "UserAssigned"


def test_payload_preserves_m3_twenty_minute_startup_budget() -> None:
    payload = _payload(startup_timeout_seconds=1200, memory_mib=57344)
    properties = payload["properties"]

    assert isinstance(properties, dict)
    startup_probe = properties["template"]["containers"][0]["probes"][0]
    assert startup_probe["periodSeconds"] == 120
    assert startup_probe["failureThreshold"] == 10
    assert properties["template"]["containers"][0]["resources"]["memory"] == "56Gi"
    assert properties["template"]["scale"]["cooldownPeriod"] == 900


def test_payload_rejects_memory_azure_cannot_represent_exactly() -> None:
    with pytest.raises(AzureContainerAppsConfigurationError, match="256 MiB increments"):
        build_container_app_payload(
            config=_config(),
            location="centralus",
            app_name="app",
            deployment_id="deployment",
            model_id="model",
            model_version_id="version",
            project_id="project",
            manifest_url="https://account.blob.core.windows.net/container/manifest.json",
            manifest_sha256="b" * 64,
            cpu_millicores=500,
            memory_mib=1000,
            max_replicas=1,
            concurrent_requests=1,
            max_request_rows=1,
            max_request_bytes=1024,
        )


def test_payload_rejects_non_https_manifest() -> None:
    with pytest.raises(AzureContainerAppsConfigurationError, match="HTTPS"):
        build_container_app_payload(
            config=_config(),
            location="centralus",
            app_name="app",
            deployment_id="deployment",
            model_id="model",
            model_version_id="version",
            project_id="project",
            manifest_url="http://storage/manifest.json",
            manifest_sha256="b" * 64,
            cpu_millicores=500,
            memory_mib=1024,
            max_replicas=1,
            concurrent_requests=1,
            max_request_rows=1,
            max_request_bytes=1024,
        )


def test_easy_auth_rejects_anonymous_and_allows_only_lodge_principals() -> None:
    calls: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        assert request.headers["authorization"] == "Bearer token"
        assert request.url.path.endswith("/authConfigs/current")
        return httpx.Response(200, json={"properties": {"platform": {"enabled": True}}})

    client = AzureContainerAppsClient(
        _config(),
        credential=_Credential(),
        transport=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    client.configure_auth("app")

    properties = calls[0]["properties"]
    assert properties["globalValidation"] == {
        "unauthenticatedClientAction": "Return401",
        "excludedPaths": ["/health"],
    }
    azure_ad = properties["identityProviders"]["azureActiveDirectory"]
    assert azure_ad["validation"]["allowedAudiences"] == ["api://lodge-model-serving"]
    assert azure_ad["validation"]["defaultAuthorizationPolicy"]["allowedPrincipals"] == {
        "identities": ["00000000-0000-4000-8000-000000000004"]
    }


def test_delete_is_idempotent_when_app_is_absent() -> None:
    client = AzureContainerAppsClient(
        _config(),
        credential=_Credential(),
        transport=httpx.Client(transport=httpx.MockTransport(lambda _request: httpx.Response(404))),
    )

    client.delete_app("already-gone")


def test_health_probe_requires_loaded_runtime_identity() -> None:
    transport = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={
                    "status": "ready",
                    "model_version_id": "version-id",
                    "runtime": "lodge_m3_resolver",
                },
                request=request,
            )
        )
    )

    assert probe_model_health("model.eastus.azurecontainerapps.io", transport=transport) == {
        "status": "ready",
        "model_version_id": "version-id",
        "runtime": "lodge_m3_resolver",
    }


def _answering(response: httpx.Response) -> AzureContainerAppsClient:
    return AzureContainerAppsClient(
        _config(),
        credential=_Credential(),
        transport=httpx.Client(transport=httpx.MockTransport(lambda _request: response)),
    )


def test_get_app_or_none_returns_the_app_and_none_only_for_404() -> None:
    assert _answering(httpx.Response(200, json={"name": "app"})).get_app_or_none("app") == {
        "name": "app"
    }
    assert _answering(httpx.Response(404)).get_app_or_none("app") is None


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json=["app"]),
        httpx.Response(302, headers={"Location": "https://example.com"}),
        httpx.Response(403, json={"error": {"code": "AuthorizationFailed"}}),
    ],
    ids=["empty", "not-json", "not-an-object", "redirect", "refused"],
)
def test_get_app_or_none_never_reads_a_bad_answer_as_an_absent_app(
    response: httpx.Response,
) -> None:
    with pytest.raises(AzureContainerAppsRequestError) as raised:
        _answering(response).get_app_or_none("app")

    assert raised.value.status_code == response.status_code


def test_a_request_without_a_response_body_returns_an_empty_object() -> None:
    assert _answering(httpx.Response(202)).create_app("app", {}) == {}


def test_a_request_with_a_response_body_returns_that_object() -> None:
    answer = {"name": "app", "properties": {"provisioningState": "Succeeded"}}

    assert _answering(httpx.Response(200, json=answer)).create_app("app", {}) == answer
