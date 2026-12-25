"""Narrow Azure Container Apps control and authenticated inference clients."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import quote

import httpx

from backend.modules.modeling.azure_container_apps_arm import (
    AzureArmClient,
    AzureArmScope,
    AzureContainerAppsConfigurationError,
    AzureContainerAppsRequestError,
    json_object,
)


class AzureInferenceRequestError(RuntimeError):
    """Live inference failed; complete response bytes remain available for evidence."""

    def __init__(self, status_code: int, response_body: bytes) -> None:
        super().__init__(f"Azure live inference failed with HTTP {status_code}")
        self.status_code = status_code
        self.response_body = response_body


def probe_model_health(
    fqdn: str,
    *,
    timeout_seconds: int = 10,
    transport: httpx.Client | None = None,
) -> dict[str, Any] | None:
    """Return runtime health only after the container can serve its loaded model."""

    hostname = fqdn.strip().lower().rstrip(".")
    if not hostname.endswith(".azurecontainerapps.io") or "/" in hostname:
        raise AzureContainerAppsConfigurationError(
            "Model deployment returned an invalid Azure Container Apps hostname"
        )
    if transport is None:
        with httpx.Client(timeout=timeout_seconds) as client:
            return probe_model_health(
                hostname,
                timeout_seconds=timeout_seconds,
                transport=client,
            )
    try:
        response = transport.get(f"https://{hostname}/health", timeout=timeout_seconds)
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    try:
        payload = response.json()
    except ValueError as exc:
        raise AzureContainerAppsRequestError(
            "probe model health", response.status_code, "non-JSON response"
        ) from exc
    if not isinstance(payload, dict):
        raise AzureContainerAppsRequestError(
            "probe model health", response.status_code, "non-object response"
        )
    return payload


def container_app_state(payload: dict[str, object]) -> tuple[str, str | None]:
    properties = payload.get("properties")
    if not isinstance(properties, dict):
        return "Unknown", None
    state = str(properties.get("provisioningState") or "Unknown")
    configuration = properties.get("configuration")
    if not isinstance(configuration, dict):
        return state, None
    ingress = configuration.get("ingress")
    if not isinstance(ingress, dict):
        return state, None
    fqdn = ingress.get("fqdn")
    return state, str(fqdn) if fqdn else None


@dataclass(frozen=True)
class AzureContainerAppsConfig:
    subscription_id: str
    resource_group: str
    environment_resource_id: str
    registry_server: str
    image: str
    identity_resource_id: str
    identity_client_id: str
    api_version: str
    auth_client_id: str
    auth_audience: str
    auth_tenant_id: str
    auth_allowed_principal_ids: tuple[str, ...]

    def for_runtime(self, runtime: Any, settings: Any) -> "AzureContainerAppsConfig":
        return replace(
            self,
            environment_resource_id=runtime.environment_resource_id(settings),
            image=runtime.image(settings),
        )

    @classmethod
    def from_settings(cls, settings: Any) -> "AzureContainerAppsConfig":
        values = {
            "subscription_id": settings.model_azure_subscription_id,
            "resource_group": settings.model_azure_resource_group,
            "environment_resource_id": settings.model_serving_azure_environment_resource_id,
            "registry_server": settings.model_serving_azure_registry_server,
            "image": settings.model_serving_azure_image,
            "identity_resource_id": settings.model_serving_azure_identity_resource_id,
            "identity_client_id": settings.model_serving_azure_identity_client_id,
            "api_version": settings.model_serving_azure_api_version,
            "auth_client_id": settings.model_serving_auth_client_id,
            "auth_audience": settings.model_serving_auth_audience,
            "auth_tenant_id": settings.model_serving_auth_tenant_id,
        }
        missing = sorted(key for key, value in values.items() if not str(value).strip())
        principal_ids = tuple(
            value.strip()
            for value in settings.model_serving_auth_allowed_principal_ids.split(",")
            if value.strip()
        )
        if not principal_ids:
            missing.append("auth_allowed_principal_ids")
        if missing:
            raise AzureContainerAppsConfigurationError(
                f"Missing Azure Container Apps settings: {', '.join(missing)}"
            )
        if "@sha256:" not in str(values["image"]):
            raise AzureContainerAppsConfigurationError(
                "Model serving image must be pinned by sha256 digest"
            )
        return cls(
            **values,
            auth_allowed_principal_ids=principal_ids,
        )


@dataclass(frozen=True)
class AzureModelInferenceConfig:
    auth_audience: str

    @classmethod
    def from_settings(cls, settings: Any) -> "AzureModelInferenceConfig":
        audience = settings.model_serving_auth_audience.strip()
        if not audience:
            raise AzureContainerAppsConfigurationError(
                "Missing Azure model inference setting: auth_audience"
            )
        return cls(auth_audience=audience)


class AzureContainerAppsClient(AzureArmClient):
    """Synchronous ARM client used only by durable deployment workers."""

    def __init__(
        self,
        config: AzureContainerAppsConfig,
        *,
        credential: Any | None = None,
        transport: httpx.Client | None = None,
    ) -> None:
        scope = AzureArmScope(config.subscription_id, config.resource_group, config.api_version)
        super().__init__(scope, credential=credential, transport=transport)
        self.config = config

    def _app_url(self, app_name: str, suffix: str = "") -> str:
        return self.scope.url(f"containerApps/{quote(app_name, safe='')}{suffix}")

    def create_app(self, app_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request(
            "PUT", self._app_url(app_name), operation="create app", json_body=payload
        )

    def configure_auth(self, app_name: str) -> dict[str, Any]:
        from backend.modules.modeling.azure_container_apps_auth import build_container_app_auth

        payload = build_container_app_auth(self.config)
        return self._request(
            "PUT",
            self._app_url(app_name, "/authConfigs/current"),
            operation="configure auth",
            json_body=payload,
        )

    def get_auth(self, app_name: str) -> dict[str, Any]:
        return self._request(
            "GET", self._app_url(app_name, "/authConfigs/current"), operation="get auth"
        )

    def get_app(self, app_name: str) -> dict[str, Any]:
        return self._request("GET", self._app_url(app_name), operation="get app")

    def get_app_or_none(self, app_name: str) -> dict[str, Any] | None:
        response = self._send(
            "GET", self._app_url(app_name), operation="get app", allowed_statuses={200, 404}
        )
        if response.status_code == 404:
            return None
        return json_object(response, "get app")

    def delete_app(self, app_name: str) -> None:
        self._request(
            "DELETE",
            self._app_url(app_name),
            operation="delete app",
            allowed_statuses={200, 202, 204, 404},
        )


class AzureModelInferenceClient:
    """Managed-identity data-plane client for an Easy Auth-protected model app."""

    def __init__(
        self,
        config: AzureModelInferenceConfig,
        *,
        credential: Any | None = None,
        transport: httpx.Client | None = None,
    ) -> None:
        if credential is None:
            from azure.identity import DefaultAzureCredential

            credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
        self._config = config
        self._credential = credential
        self._transport = transport

    def predict(
        self,
        *,
        fqdn: str,
        payload: dict[str, Any],
        timeout_seconds: float,
    ) -> tuple[dict[str, Any], str | None]:
        hostname = fqdn.strip().lower().rstrip(".")
        if not hostname.endswith(".azurecontainerapps.io") or "/" in hostname:
            raise AzureContainerAppsConfigurationError(
                "Model deployment returned an invalid Azure Container Apps hostname"
            )
        scope = f"{self._config.auth_audience.rstrip('/')}/.default"
        token = self._credential.get_token(scope)
        client = self._transport or httpx.Client(timeout=timeout_seconds)
        response = client.post(
            f"https://{hostname}/predict",
            headers={
                "Authorization": f"Bearer {token.token}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=timeout_seconds,
        )
        if response.status_code >= 400:
            raise AzureInferenceRequestError(response.status_code, response.content)
        try:
            body = response.json()
        except ValueError as exc:
            raise AzureInferenceRequestError(response.status_code, response.content) from exc
        if not isinstance(body, dict):
            raise AzureInferenceRequestError(response.status_code, response.content)
        return body, response.headers.get("x-ms-request-id")


def _format_memory_gib(memory_mib: int) -> str:
    if memory_mib <= 0 or memory_mib % 256:
        raise AzureContainerAppsConfigurationError(
            "Container Apps memory must use positive 256 MiB increments"
        )
    memory_gib = memory_mib / 1024
    return f"{memory_gib:.2f}".rstrip("0").rstrip(".") + "Gi"


#: Seconds a health probe waits for ``/health``. Azure's default of one second
#: is shorter than a busy GPU replica can promise: a T4 scoring M3 batches can
#: miss three liveness probes in a row, and Azure then restarts the replica in
#: the middle of the batch, failing it with no output and starting a long
#: cold start.
HEALTH_PROBE_TIMEOUT_SECONDS = 10
#: Missed liveness probes, 30 s apart, before Azure restarts the replica: a
#: server that has not answered for three minutes is hung, not busy.
LIVENESS_FAILURE_THRESHOLD = 6


def build_container_app_payload(
    *,
    config: AzureContainerAppsConfig,
    location: str,
    app_name: str,
    deployment_id: str,
    model_id: str,
    model_version_id: str,
    project_id: str,
    manifest_url: str,
    manifest_sha256: str,
    cpu_millicores: int,
    memory_mib: int,
    max_replicas: int,
    concurrent_requests: int,
    max_request_rows: int,
    max_request_bytes: int,
    workload_profile_name: str = "Consumption",
    startup_timeout_seconds: int = 300,
) -> dict[str, Any]:
    """Build an immutable, authenticated ACA Consumption revision at scale zero."""

    if not manifest_url.startswith("https://"):
        raise AzureContainerAppsConfigurationError("Serving manifest requires an HTTPS blob URL")
    startup_failure_threshold = 10
    startup_period_seconds = max(
        1,
        min(240, math.ceil(startup_timeout_seconds / startup_failure_threshold)),
    )
    # Keep scale-to-zero cooldown above an M3 GPU cold boot (~10-11 min) so
    # KEDA does not terminate a new revision before ACA promotes it, while
    # CPU apps still scale down after 5 minutes idle.
    cooldown_period_seconds = max(300, min(900, startup_timeout_seconds))
    return {
        "location": location,
        "identity": {
            "type": "UserAssigned",
            "userAssignedIdentities": {config.identity_resource_id: {}},
        },
        "tags": {
            "application": "lodge",
            "runtime": "model-serving",
            "lodge_deployment_id": deployment_id,
            "lodge_model_id": model_id,
            "lodge_model_version_id": model_version_id,
            "lodge_project_id": project_id,
        },
        "properties": {
            "environmentId": config.environment_resource_id,
            "workloadProfileName": workload_profile_name,
            "configuration": {
                "activeRevisionsMode": "Single",
                "maxInactiveRevisions": 2,
                "registries": [
                    {"server": config.registry_server, "identity": config.identity_resource_id}
                ],
                "ingress": {
                    "external": True,
                    "allowInsecure": False,
                    "targetPort": 8080,
                    "transport": "http",
                    "traffic": [{"latestRevision": True, "weight": 100}],
                },
            },
            "template": {
                "revisionSuffix": manifest_sha256[:12],
                "containers": [
                    {
                        "name": "model",
                        "image": config.image,
                        "env": [
                            {"name": "AZURE_CLIENT_ID", "value": config.identity_client_id},
                            {"name": "LODGE_MODEL_DEPLOYMENT_ID", "value": deployment_id},
                            {"name": "LODGE_MODEL_MANIFEST_URL", "value": manifest_url},
                            {
                                "name": "LODGE_MODEL_MANIFEST_SHA256",
                                "value": manifest_sha256,
                            },
                            {"name": "LODGE_MODEL_MAX_ROWS", "value": str(max_request_rows)},
                            {
                                "name": "LODGE_MODEL_MAX_REQUEST_BYTES",
                                "value": str(max_request_bytes),
                            },
                        ],
                        "resources": {
                            "cpu": cpu_millicores / 1000,
                            "memory": _format_memory_gib(memory_mib),
                        },
                        "probes": [
                            {
                                "type": "Startup",
                                "httpGet": {"path": "/health", "port": 8080},
                                "initialDelaySeconds": 1,
                                "periodSeconds": startup_period_seconds,
                                "timeoutSeconds": HEALTH_PROBE_TIMEOUT_SECONDS,
                                "failureThreshold": startup_failure_threshold,
                            },
                            {
                                "type": "Readiness",
                                "httpGet": {"path": "/health", "port": 8080},
                                "initialDelaySeconds": 1,
                                "periodSeconds": 5,
                                "timeoutSeconds": HEALTH_PROBE_TIMEOUT_SECONDS,
                                "failureThreshold": 48,
                            },
                            {
                                "type": "Liveness",
                                "httpGet": {"path": "/health", "port": 8080},
                                "initialDelaySeconds": 30,
                                "periodSeconds": 30,
                                "timeoutSeconds": HEALTH_PROBE_TIMEOUT_SECONDS,
                                "failureThreshold": LIVENESS_FAILURE_THRESHOLD,
                            },
                        ],
                    }
                ],
                "scale": {
                    "minReplicas": 0,
                    "maxReplicas": max_replicas,
                    "cooldownPeriod": cooldown_period_seconds,
                    "rules": [
                        {
                            "name": "http",
                            "http": {"metadata": {"concurrentRequests": str(concurrent_requests)}},
                        }
                    ],
                },
            },
        },
    }
