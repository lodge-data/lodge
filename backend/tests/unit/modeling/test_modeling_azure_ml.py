"""Contract tests for Lodge's narrow Azure ML control-plane client."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

from backend.modules.modeling.azure_ml import (
    AzureMLConfigurationError,
    AzureMLJobConfig,
    AzureMLJobsClient,
    AzureMLQuotaError,
    AzureMLRequestError,
    build_command_job_payload,
)
from backend.modules.modeling.contracts import ModelComputeProfileCreate


class _Credential:
    def get_token(self, scope: str) -> SimpleNamespace:
        assert scope == "https://management.azure.com/.default"
        return SimpleNamespace(token="token")


def _payload(*, tier: str = "standard") -> dict[str, object]:
    return build_command_job_payload(
        display_name="Run",
        experiment_name="lodge-model-id",
        code_id="azureml:/codes/lodge/versions/1",
        environment_id="azureml:/environments/lodge/versions/1",
        runner_module="lodge_model_runner",
        instance_type="Standard_DS3_v2",
        instance_count=1,
        tier=tier,
        identity_resource_id=(
            "/subscriptions/sub/resourceGroups/rg/providers/"
            "Microsoft.ManagedIdentity/userAssignedIdentities/lodge-model-jobs"
        ),
        max_runtime_seconds=3600,
        manifest_uri="azureml://datastores/staging/paths/run/manifest.json",
        input_uris={"train": "azureml://datastores/staging/paths/run/train.parquet"},
        output_uri="azureml://datastores/staging/paths/run/output",
        tags={"lodge_run_id": "run-id"},
    )


def test_serverless_command_job_uses_documented_arm_shape() -> None:
    payload = _payload()
    properties = payload["properties"]

    assert isinstance(properties, dict)
    assert "computeId" not in properties
    assert properties["identity"] == {
        "identityType": "Managed",
        "resourceId": (
            "/subscriptions/sub/resourceGroups/rg/providers/"
            "Microsoft.ManagedIdentity/userAssignedIdentities/lodge-model-jobs"
        ),
    }
    assert properties["limits"] == {"jobLimitsType": "Command", "timeout": "PT3600S"}
    assert properties["queueSettings"] == {"jobTier": "Standard"}
    assert properties["inputs"]["train"]["mode"] == "ReadOnlyMount"
    assert properties["outputs"]["results"]["mode"] == "ReadWriteMount"
    assert properties["resources"] == {
        "instanceType": "Standard_DS3_v2",
        "instanceCount": 1,
    }


def test_spot_is_expressed_as_azure_ml_job_tier() -> None:
    properties = _payload(tier="spot")["properties"]

    assert isinstance(properties, dict)
    assert properties["queueSettings"] == {"jobTier": "Spot"}
    assert "properties" not in properties["resources"]


def test_custom_runner_module_is_explicit_and_shell_safe() -> None:
    payload = build_command_job_payload(
        display_name="Run",
        experiment_name="custom",
        code_id="azureml:custom-code:7",
        environment_id="azureml:custom-environment:4",
        runner_module="customer_runtimes.risk_model",
        instance_type="Standard_NC24ads_A100_v4",
        instance_count=1,
        tier="spot",
        identity_resource_id="/subscriptions/sub/resourceGroups/rg/providers/identity/id",
        max_runtime_seconds=3600,
        manifest_uri="manifest",
        input_uris={},
        output_uri="output",
        tags={},
    )

    assert payload["properties"]["command"].startswith(
        "python -m customer_runtimes.risk_model "
    )
    with pytest.raises(AzureMLConfigurationError, match="runner module"):
        build_command_job_payload(
            display_name="Run",
            experiment_name="custom",
            code_id="azureml:custom-code:7",
            environment_id="azureml:custom-environment:4",
            runner_module="runner; curl attacker.invalid",
            instance_type="Standard_NC24ads_A100_v4",
            instance_count=1,
            tier="standard",
            identity_resource_id="identity",
            max_runtime_seconds=3600,
            manifest_uri="manifest",
            input_uris={},
            output_uri="output",
            tags={},
        )


def test_gpu_requires_versioned_approved_custom_runtime() -> None:
    profile = ModelComputeProfileCreate(
        name="gpu-risk",
        display_name="GPU risk training",
        region="eastus",
        instance_type="Standard_NC24ads_A100_v4",
        quota_name="standardNCA100Family",
        cores_per_instance=24,
        gpu_count_per_instance=1,
        max_instances=2,
        hourly_rate_microusd=4_000_000,
        environment_id="azureml:risk-env:4",
        code_id="azureml:risk-code:7",
        runner_kind="approved_custom",
        runner_module="customer_runtimes.risk_model",
    )

    assert profile.gpu_count_per_instance == 1
    assert profile.runner_kind == "approved_custom"
    with pytest.raises(ValidationError, match="approved_custom"):
        ModelComputeProfileCreate(
            name="unsafe-gpu",
            display_name="Unsafe GPU",
            region="eastus",
            instance_type="Standard_NC24ads_A100_v4",
            quota_name="standardNCA100Family",
            cores_per_instance=24,
            gpu_count_per_instance=1,
            hourly_rate_microusd=4_000_000,
            environment_id="azureml:risk-env:4",
            code_id="azureml:risk-code:7",
        )
    with pytest.raises(ValidationError, match="immutable version"):
        ModelComputeProfileCreate(
            name="mutable-runtime",
            display_name="Mutable runtime",
            region="eastus",
            instance_type="Standard_DS3_v2",
            quota_name="standardDSv2Family",
            cores_per_instance=4,
            hourly_rate_microusd=1_000_000,
            environment_id="azureml:risk-env@latest",
            code_id="azureml:risk-code:7",
        )


def test_command_job_rejects_missing_managed_identity() -> None:
    with pytest.raises(AzureMLConfigurationError, match="managed identity"):
        build_command_job_payload(
            display_name="Run",
            experiment_name="experiment",
            code_id="code",
            environment_id="environment",
            runner_module="lodge_model_runner",
            instance_type="Standard_DS3_v2",
            instance_count=1,
            tier="standard",
            identity_resource_id="",
            max_runtime_seconds=60,
            manifest_uri="manifest",
            input_uris={},
            output_uri="output",
            tags={},
        )


def test_client_encodes_job_name_and_reports_full_azure_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer token"
        assert "/jobs/name%2Fwith%20space" in str(request.url)
        return httpx.Response(409, json={"error": {"code": "Conflict", "message": "exists"}})

    client = AzureMLJobsClient(
        AzureMLJobConfig(
            subscription_id="sub",
            resource_group="rg",
            workspace="workspace",
            api_version="2025-12-01",
            job_identity_resource_id="identity",
        ),
        credential=_Credential(),
        transport=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    with pytest.raises(AzureMLRequestError) as error:
        client.create_job("name/with space", _payload())

    assert error.value.status_code == 409
    assert "Conflict" in error.value.detail


_DEDICATED_USAGE = "Microsoft.MachineLearningServices/vmFamily/dedicatedCores/usages"
_LOW_PRIORITY_USAGE = "Microsoft.MachineLearningServices/vmFamily/lowPriorityCores/usages"


def test_quota_preflight_uses_subscription_vm_family_usage() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "/locations/eastus/usages" in str(request.url)
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "name": {"value": "Standard D Family Cluster Dedicated vCPUs"},
                        "type": "Microsoft.MachineLearningServices/workspace/usages",
                        "currentValue": 31,
                        "limit": 32,
                        "unit": "Count",
                    },
                    {
                        "id": "/subscriptions/sub/usages/standard-d",
                        "name": {"value": "Standard D Family Cluster Dedicated vCPUs"},
                        "type": _DEDICATED_USAGE,
                        "currentValue": 8,
                        "limit": 32,
                        "unit": "Count",
                    },
                    {
                        "id": "/subscriptions/sub/usages/standard-d-low-priority",
                        "name": {"value": "Standard D Family Cluster Dedicated vCPUs"},
                        "type": _LOW_PRIORITY_USAGE,
                        "currentValue": 0,
                        "limit": -1,
                        "unit": "Count",
                    },
                ]
            },
        )

    client = AzureMLJobsClient(
        AzureMLJobConfig("sub", "rg", "workspace", "2025-12-01", "identity"),
        credential=_Credential(),
        transport=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    snapshot = client.check_quota(
        location="eastus",
        quota_name="Standard D Family Cluster Dedicated vCPUs",
        required_cores=16,
    )

    assert snapshot["available_cores"] == 24
    assert snapshot["required_cores"] == 16
    assert snapshot["tier"] == "standard"
    assert snapshot["resource_id"] == "/subscriptions/sub/usages/standard-d"

    with pytest.raises(AzureMLQuotaError, match="no finite numeric usage limit"):
        client.check_quota(
            location="eastus",
            quota_name="Standard D Family Cluster Dedicated vCPUs",
            required_cores=1,
            tier="spot",
        )


def test_quota_preflight_fails_closed_when_capacity_is_insufficient() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "name": {"value": "quota"},
                        "type": _DEDICATED_USAGE,
                        "currentValue": 7,
                        "limit": 8,
                    }
                ]
            },
        )

    client = AzureMLJobsClient(
        AzureMLJobConfig("sub", "rg", "workspace", "2025-12-01", "identity"),
        credential=_Credential(),
        transport=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    with pytest.raises(AzureMLQuotaError, match="1 cores available"):
        client.check_quota(location="eastus", quota_name="quota", required_cores=2)
