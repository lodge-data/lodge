"""Contracts for the ARM client that starts, reads, and stops runner Job executions."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from backend.config.modeling import ModelingSettings
from backend.modules.modeling.azure_container_apps_arm import (
    AzureArmScope,
    AzureContainerAppsConfigurationError,
    AzureContainerAppsRequestError,
)
from backend.modules.modeling.azure_container_apps_jobs import (
    AzureContainerAppsJobsClient,
    shared_jobs_client,
)

JOB = "lodge-model-runner-gpu"
EXECUTION = "lodge-model-runner-gpu-abc12"
JOBS = (
    "https://management.azure.com/subscriptions/sub/resourceGroups/rg/providers/"
    f"Microsoft.App/jobs/{JOB}"
)


class _Credential:
    def get_token(self, scope: str) -> SimpleNamespace:
        assert scope == "https://management.azure.com/.default"
        return SimpleNamespace(token="token")


def _client(handler) -> tuple[AzureContainerAppsJobsClient, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    client = AzureContainerAppsJobsClient(
        AzureArmScope(subscription_id="sub", resource_group="rg", api_version="2025-07-01"),
        credential=_Credential(),
        transport=httpx.Client(transport=httpx.MockTransport(record)),
    )
    return client, requests


def test_start_posts_to_the_job_and_returns_the_execution_name() -> None:
    client, requests = _client(
        lambda _request: httpx.Response(
            202, json={"id": f"{JOBS}/executions/{EXECUTION}", "name": EXECUTION}
        )
    )

    assert client.start_execution(JOB) == EXECUTION
    assert requests[0].method == "POST"
    assert str(requests[0].url) == f"{JOBS}/start?api-version=2025-07-01"
    assert requests[0].headers["Authorization"] == "Bearer token"


@pytest.mark.parametrize("body", [{"id": "x"}, {"name": "../other"}, {"name": "Exec One"}])
def test_start_without_a_valid_execution_name_reports_the_real_status(body: dict) -> None:
    client, _ = _client(lambda _request: httpx.Response(200, json=body))

    with pytest.raises(AzureContainerAppsRequestError, match="did not name") as raised:
        client.start_execution(JOB)

    assert raised.value.status_code == 200


@pytest.mark.parametrize("body", [b"", b"<html>", b"[]"])
def test_an_accepted_start_with_an_unreadable_body_is_not_a_network_failure(body: bytes) -> None:
    client, _ = _client(lambda _request: httpx.Response(202, content=body))

    with pytest.raises(AzureContainerAppsRequestError) as raised:
        client.start_execution(JOB)

    assert raised.value.status_code == 202


def test_refusals_carry_status_detail_and_retry_after() -> None:
    client, _ = _client(
        lambda _request: httpx.Response(
            429, headers={"Retry-After": "30"}, json={"error": {"code": "TooManyRequests"}}
        )
    )

    with pytest.raises(AzureContainerAppsRequestError) as raised:
        client.start_execution(JOB)

    assert raised.value.status_code == 429
    assert raised.value.retry_after_seconds == 30
    assert "TooManyRequests" in raised.value.detail


def test_execution_status_is_read_from_the_exact_execution() -> None:
    client, requests = _client(
        lambda _request: httpx.Response(200, json={"properties": {"status": "Succeeded"}})
    )

    assert client.get_execution_status(JOB, EXECUTION) == "Succeeded"
    assert requests[0].method == "GET"
    assert str(requests[0].url) == f"{JOBS}/executions/{EXECUTION}?api-version=2025-07-01"


def test_execution_without_a_status_is_an_error() -> None:
    client, _ = _client(lambda _request: httpx.Response(200, json={"properties": {}}))

    with pytest.raises(AzureContainerAppsRequestError, match="no execution status"):
        client.get_execution_status(JOB, EXECUTION)


def test_a_non_object_response_is_an_error() -> None:
    client, _ = _client(lambda _request: httpx.Response(200, json=["Running"]))

    with pytest.raises(AzureContainerAppsRequestError, match="non-object"):
        client.get_execution_status(JOB, EXECUTION)


def test_stop_posts_to_the_execution() -> None:
    client, requests = _client(lambda _request: httpx.Response(202))

    client.stop_execution(JOB, EXECUTION)

    assert requests[0].method == "POST"
    assert str(requests[0].url) == f"{JOBS}/executions/{EXECUTION}/stop?api-version=2025-07-01"


@pytest.mark.parametrize("job", ["../other", "jobs/x", "", "-leading", "Upper"])
def test_unsafe_job_names_never_reach_azure(job: str) -> None:
    client, requests = _client(lambda _request: httpx.Response(200, json={}))

    with pytest.raises(AzureContainerAppsConfigurationError):
        client.start_execution(job)
    with pytest.raises(AzureContainerAppsConfigurationError):
        client.stop_execution(job, EXECUTION)
    assert requests == []


def test_execution_names_are_quoted_into_one_path_segment() -> None:
    client, requests = _client(lambda _request: httpx.Response(202))

    client.stop_execution(JOB, "../../jobs/other")

    assert "/executions/..%2F..%2Fjobs%2Fother/stop" in str(requests[0].url)


def test_scope_requires_subscription_group_and_api_version() -> None:
    with pytest.raises(AzureContainerAppsConfigurationError, match="subscription_id"):
        AzureArmScope(subscription_id=" ", resource_group="rg", api_version="2025-07-01")


def test_one_client_per_process_and_scope() -> None:
    shared_jobs_client.cache_clear()
    try:
        first = shared_jobs_client("sub", "rg", "2025-07-01")
        assert shared_jobs_client("sub", "rg", "2025-07-01") is first
        assert shared_jobs_client("sub", "other", "2025-07-01") is not first
    finally:
        shared_jobs_client.cache_clear()


def test_runner_job_mapping_is_keyed_by_runner_id() -> None:
    runner_id = "8E3C6B7A-0000-4000-8000-000000000001"

    settings = ModelingSettings(model_runner_aca_jobs={runner_id: JOB})

    assert settings.model_runner_aca_jobs == {runner_id.lower(): JOB}
    with pytest.raises(ValueError, match="runner id"):
        ModelingSettings(model_runner_aca_jobs={"gpu-t4": JOB})
    with pytest.raises(ValueError, match="Job name"):
        ModelingSettings(model_runner_aca_jobs={runner_id: "Lodge_Runner"})


def test_without_a_credential_the_client_uses_azure_default_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[dict[str, object]] = []

    class DefaultCredential(_Credential):
        def __init__(self, **kwargs: object) -> None:
            created.append(kwargs)

    monkeypatch.setattr("azure.identity.DefaultAzureCredential", DefaultCredential)

    client = AzureContainerAppsJobsClient(
        AzureArmScope(subscription_id="sub", resource_group="rg", api_version="2025-07-01"),
        transport=httpx.Client(
            transport=httpx.MockTransport(
                lambda _request: httpx.Response(200, json={"properties": {"status": "Running"}})
            )
        ),
    )

    assert client.get_execution_status(JOB, EXECUTION) == "Running"
    assert created == [{"exclude_interactive_browser_credential": True}]
