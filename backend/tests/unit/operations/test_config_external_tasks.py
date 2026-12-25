from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.config.external_tasks import ExternalTaskEndpoint, ExternalTaskSettings


def test_external_task_endpoint_requires_tls_off_loopback_and_a_strong_token() -> None:
    for url, token, message in (
        ("http://10.0.0.5:8211", "x" * 32, "must use HTTPS"),
        ("https://isaac.example.test", "short", "at least 32"),
        ("https://user:password@isaac.example.test", "x" * 32, "cannot contain credentials"),
    ):
        with pytest.raises(ValidationError, match=message):
            ExternalTaskEndpoint(url=url, token=token)


def test_external_task_settings_accept_loopback_and_named_https_endpoints() -> None:
    settings = ExternalTaskSettings(
        external_task_endpoints={
            "local-worker": {
                "url": "http://127.0.0.1:8211/",
                "token": "local-token-that-is-at-least-32-characters",
            },
            "remote_worker": {
                "url": "https://tasks.example.test/bridge/",
                "token": "remote-token-that-is-at-least-32-characters",
            },
        }
    )

    assert settings.external_task_endpoints["local-worker"].url == "http://127.0.0.1:8211"
    assert settings.external_task_endpoints["remote_worker"].url.endswith("/bridge")


def test_external_task_settings_reject_unsafe_endpoint_ids() -> None:
    with pytest.raises(ValidationError, match="invalid external task endpoint id"):
        ExternalTaskSettings(
            external_task_endpoints={
                "../../gpu": {
                    "url": "https://tasks.example.test",
                    "token": "remote-token-that-is-at-least-32-characters",
                }
            }
        )


def test_external_task_endpoint_bounds_artifact_transfer_settings() -> None:
    endpoint = ExternalTaskEndpoint(
        url="https://tasks.example.test",
        token="remote-token-that-is-at-least-32-characters",
        max_input_bytes=1024,
        max_output_bytes=2048,
        artifact_transfer_timeout_seconds=45,
    )

    assert endpoint.max_input_bytes == 1024
    assert endpoint.max_output_bytes == 2048
    assert endpoint.artifact_transfer_timeout_seconds == 45

    with pytest.raises(ValidationError, match="greater than or equal to 1"):
        ExternalTaskEndpoint(
            url="https://tasks.example.test",
            token="remote-token-that-is-at-least-32-characters",
            max_input_bytes=0,
        )
