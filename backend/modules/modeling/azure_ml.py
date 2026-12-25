"""Narrow Azure Machine Learning control-plane client.

Lodge owns admission, cost reservations, and audit state. Azure ML owns the
ephemeral execution resource. This client deliberately exposes only the three
operations the run reconciler needs: create, inspect, and cancel one command
job. Authentication is managed identity/DefaultAzureCredential.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from backend.core.connectors.sources.errors import parse_retry_after


class AzureMLConfigurationError(RuntimeError):
    """Required Azure ML control-plane configuration is absent."""


class AzureMLRequestError(RuntimeError):
    """Azure rejected or failed a control-plane request."""

    def __init__(
        self,
        operation: str,
        status_code: int,
        detail: str,
        *,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(f"Azure ML {operation} failed ({status_code}): {detail}")
        self.operation = operation
        self.status_code = status_code
        self.detail = detail
        #: How long Azure asked the caller to wait (``Retry-After``), when it said.
        self.retry_after_seconds = retry_after_seconds


class AzureMLQuotaError(RuntimeError):
    """The selected Azure region/VM family cannot admit the requested cores."""


# Azure reports each VM family twice: dedicated cores bound Standard-tier jobs,
# low-priority cores bound Spot-tier jobs.
_QUOTA_USAGE_TYPES = {
    "standard": "Microsoft.MachineLearningServices/vmFamily/dedicatedCores/usages",
    "spot": "Microsoft.MachineLearningServices/vmFamily/lowPriorityCores/usages",
}


@dataclass(frozen=True)
class AzureMLJobConfig:
    subscription_id: str
    resource_group: str
    workspace: str
    api_version: str
    job_identity_resource_id: str

    @classmethod
    def from_settings(cls, settings: Any) -> "AzureMLJobConfig":
        values = {
            "subscription_id": settings.model_azure_subscription_id,
            "resource_group": settings.model_azure_resource_group,
            "workspace": settings.model_azure_workspace,
            "api_version": settings.model_azure_api_version,
            "job_identity_resource_id": settings.model_azure_job_identity_resource_id,
        }
        missing = sorted(key for key, value in values.items() if not str(value).strip())
        if missing:
            raise AzureMLConfigurationError(f"Missing Azure ML settings: {', '.join(missing)}")
        return cls(**values)


class AzureMLJobsClient:
    """Synchronous ARM client suitable for short-lived worker actors."""

    def __init__(
        self,
        config: AzureMLJobConfig,
        *,
        credential: Any | None = None,
        transport: httpx.Client | None = None,
    ) -> None:
        if credential is None:
            from azure.identity import DefaultAzureCredential

            credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
        self._config = config
        self._credential = credential
        self._transport = transport or httpx.Client(timeout=30.0)

    def _job_url(self, job_name: str, suffix: str = "") -> str:
        cfg = self._config
        encoded_name = quote(job_name, safe="")
        return (
            "https://management.azure.com/subscriptions/"
            f"{quote(cfg.subscription_id, safe='')}/resourceGroups/"
            f"{quote(cfg.resource_group, safe='')}/providers/"
            "Microsoft.MachineLearningServices/workspaces/"
            f"{quote(cfg.workspace, safe='')}/jobs/{encoded_name}{suffix}"
            f"?api-version={quote(cfg.api_version, safe='')}"
        )

    def _usages_url(self, location: str) -> str:
        cfg = self._config
        return (
            "https://management.azure.com/subscriptions/"
            f"{quote(cfg.subscription_id, safe='')}/providers/"
            "Microsoft.MachineLearningServices/locations/"
            f"{quote(location, safe='')}/usages"
            f"?api-version={quote(cfg.api_version, safe='')}"
        )

    def _headers(self) -> dict[str, str]:
        token = self._credential.get_token("https://management.azure.com/.default")
        return {"Authorization": f"Bearer {token.token}", "Content-Type": "application/json"}

    def _request(
        self,
        method: str,
        url: str,
        *,
        operation: str,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        response = self._transport.request(
            method,
            url,
            headers=self._headers(),
            json=json_body,
        )
        if response.status_code >= 400:
            try:
                payload = response.json()
                detail = str(payload.get("error", payload))
            except ValueError:
                detail = response.text[:2000]
            raise AzureMLRequestError(
                operation,
                response.status_code,
                detail,
                retry_after_seconds=parse_retry_after(response.headers),
            )
        if not response.content:
            return {}
        payload = response.json()
        if not isinstance(payload, dict):
            raise AzureMLRequestError(operation, response.status_code, "non-object response")
        return payload

    def create_job(self, job_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request(
            "PUT",
            self._job_url(job_name),
            operation="create job",
            json_body=payload,
        )

    def get_job(self, job_name: str) -> dict[str, Any]:
        return self._request("GET", self._job_url(job_name), operation="get job")

    def cancel_job(self, job_name: str) -> dict[str, Any]:
        return self._request(
            "POST",
            self._job_url(job_name, "/cancel"),
            operation="cancel job",
        )

    def check_quota(
        self,
        *,
        location: str,
        quota_name: str,
        required_cores: int,
        tier: str = "standard",
    ) -> dict[str, Any]:
        """Return an auditable AML usage snapshot or fail before job creation."""

        usage_type = _QUOTA_USAGE_TYPES.get(tier)
        if usage_type is None:
            raise ValueError(f"Unsupported Azure ML job tier: {tier}")
        payload = self._request(
            "GET",
            self._usages_url(location),
            operation="list regional usages",
        )
        values = payload.get("value")
        if not isinstance(values, list):
            raise AzureMLQuotaError("Azure ML usage response does not contain a value list")
        matches = [
            value
            for value in values
            if isinstance(value, dict)
            and isinstance(value.get("name"), dict)
            and value["name"].get("value") == quota_name
            and value.get("type") == usage_type
        ]
        if len(matches) != 1:
            raise AzureMLQuotaError(
                f"Expected one {tier} subscription VM-family usage named {quota_name!r}; "
                f"Azure returned {len(matches)}"
            )
        usage = matches[0]
        current = usage.get("currentValue")
        limit = usage.get("limit")
        if not isinstance(current, int) or not isinstance(limit, int) or limit < 0:
            raise AzureMLQuotaError(
                f"Azure ML quota {quota_name!r} has no finite numeric usage limit"
            )
        available = max(0, limit - current)
        snapshot = {
            "location": location,
            "quota_name": quota_name,
            "tier": tier,
            "current_cores": current,
            "limit_cores": limit,
            "available_cores": available,
            "required_cores": required_cores,
            "unit": usage.get("unit"),
            "resource_id": usage.get("id"),
        }
        if required_cores > available:
            raise AzureMLQuotaError(
                f"Azure ML quota {quota_name!r} has {available} cores available; "
                f"the run requires {required_cores}"
            )
        return snapshot


def build_command_job_payload(
    *,
    display_name: str,
    experiment_name: str,
    code_id: str,
    environment_id: str,
    runner_module: str,
    instance_type: str,
    instance_count: int,
    tier: str,
    identity_resource_id: str,
    max_runtime_seconds: int,
    manifest_uri: str,
    input_uris: dict[str, str],
    output_uri: str,
    tags: dict[str, str],
) -> dict[str, Any]:
    """Build the documented Azure ML command-job ARM representation."""

    if not identity_resource_id.strip():
        raise AzureMLConfigurationError(
            "Azure ML serverless jobs require a user-assigned managed identity resource ID"
        )
    if tier not in {"standard", "spot"}:
        raise ValueError(f"Unsupported Azure ML job tier: {tier}")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*", runner_module):
        raise AzureMLConfigurationError("Azure ML runner module is invalid")
    resources: dict[str, Any] = {
        "instanceType": instance_type,
        "instanceCount": instance_count,
    }
    inputs: dict[str, Any] = {
        "manifest": {
            "jobInputType": "uri_file",
            "uri": manifest_uri,
        }
    }
    command_parts = [
        f"python -m {runner_module}",
        "--manifest ${{inputs.manifest}}",
        "--output ${{outputs.results}}",
    ]
    for role, uri in sorted(input_uris.items()):
        inputs[role] = {
            "jobInputType": "uri_file",
            "uri": uri,
            "mode": "ReadOnlyMount",
        }
        command_parts.append(f"--{role} ${{{{inputs.{role}}}}}")
    return {
        "properties": {
            "jobType": "Command",
            "displayName": display_name,
            "experimentName": experiment_name,
            "codeId": code_id,
            "environmentId": environment_id,
            "identity": {
                "identityType": "Managed",
                "resourceId": identity_resource_id,
            },
            "command": " ".join(command_parts),
            "inputs": inputs,
            "outputs": {
                "results": {
                    "jobOutputType": "uri_folder",
                    "uri": output_uri,
                    "mode": "ReadWriteMount",
                }
            },
            "resources": resources,
            "limits": {
                "jobLimitsType": "Command",
                "timeout": f"PT{max_runtime_seconds}S",
            },
            "queueSettings": {
                "jobTier": "Spot" if tier == "spot" else "Standard",
            },
            "tags": tags,
        }
    }
