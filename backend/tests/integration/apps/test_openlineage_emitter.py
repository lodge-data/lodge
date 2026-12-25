"""Integration tests for OpenLineage emitter dispatch and settings validation."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from backend.config import Settings
from backend.modules.interop import EVENT_TYPE_COMPLETE, OpenLineageEmitter
from backend.tests.integration.apps.openlineage_test_helpers import FakePoster, settings_for_test

pytestmark = pytest.mark.integration


class TestEmitter:
    def test_disabled_flag_short_circuits(self) -> None:
        cfg = settings_for_test(enabled=False)
        poster = FakePoster()
        emitter = OpenLineageEmitter(poster=poster, settings=cfg)
        result = emitter.emit(
            event_type=EVENT_TYPE_COMPLETE,
            run_id=uuid.uuid4(),
            job_name="m",
            tenant_id=None,
        )
        assert result is False
        assert poster.calls == []  # Never dispatched.

    def test_empty_endpoint_does_not_dispatch(self) -> None:
        cfg = settings_for_test(enabled=True, endpoint="")
        poster = FakePoster()
        emitter = OpenLineageEmitter(poster=poster, settings=cfg)
        result = emitter.emit(
            event_type=EVENT_TYPE_COMPLETE,
            run_id=uuid.uuid4(),
            job_name="m",
            tenant_id=None,
        )
        assert result is False
        assert poster.calls == []

    def test_success_path_2xx(self) -> None:
        cfg = settings_for_test(endpoint="https://marquez.test")
        poster = FakePoster(status_code=200)
        emitter = OpenLineageEmitter(poster=poster, settings=cfg)
        run_id = uuid.UUID("77777777-7777-7777-7777-777777777777")
        result = emitter.emit(
            event_type=EVENT_TYPE_COMPLETE,
            run_id=run_id,
            job_name="materialize.entity",
            tenant_id=None,
            output_asset_kind="entity",
            output_asset_id=uuid.UUID("88888888-8888-8888-8888-888888888888"),
        )
        assert result is True
        assert len(poster.calls) == 1
        call = poster.calls[0]
        assert call["url"] == "https://marquez.test/api/v1/lineage"
        assert call["headers"]["Content-Type"] == "application/json"
        assert call["json_body"]["run"]["runId"] == str(run_id)
        # No bearer header when api_key empty.
        assert "Authorization" not in call["headers"]

    def test_api_key_sent_as_bearer(self) -> None:
        cfg = settings_for_test(
            endpoint="https://marquez.test",
            api_key="secret-token",
        )
        poster = FakePoster(status_code=200)
        emitter = OpenLineageEmitter(poster=poster, settings=cfg)
        emitter.emit(
            event_type=EVENT_TYPE_COMPLETE,
            run_id=uuid.uuid4(),
            job_name="m",
            tenant_id=None,
        )
        assert poster.calls[0]["headers"]["Authorization"] == ("Bearer secret-token")

    def test_4xx_treated_as_failure(self) -> None:
        cfg = settings_for_test(endpoint="https://marquez.test")
        poster = FakePoster(status_code=400)
        emitter = OpenLineageEmitter(poster=poster, settings=cfg)
        result = emitter.emit(
            event_type=EVENT_TYPE_COMPLETE,
            run_id=uuid.uuid4(),
            job_name="m",
            tenant_id=None,
        )
        assert result is False

    def test_network_error_fails_open(self) -> None:
        cfg = settings_for_test(endpoint="https://marquez.test")
        poster = FakePoster(status_code=None, error="connection refused")
        emitter = OpenLineageEmitter(poster=poster, settings=cfg)
        # Must NOT raise.
        result = emitter.emit(
            event_type=EVENT_TYPE_COMPLETE,
            run_id=uuid.uuid4(),
            job_name="m",
            tenant_id=None,
        )
        assert result is False

    def test_poster_exception_fails_open(self) -> None:
        # Defense-in-depth: even if a buggy poster raises (the
        # protocol forbids it), the emitter must not propagate.
        class RaisingPoster:
            def post(self, *args: Any, **kwargs: Any) -> Any:
                raise RuntimeError("buggy poster")

        cfg = settings_for_test(endpoint="https://marquez.test")
        emitter = OpenLineageEmitter(poster=RaisingPoster(), settings=cfg)
        # Must not raise.
        result = emitter.emit(
            event_type=EVENT_TYPE_COMPLETE,
            run_id=uuid.uuid4(),
            job_name="m",
            tenant_id=None,
        )
        assert result is False


# ---------------------------------------------------------------------------
# Settings validator
# ---------------------------------------------------------------------------


class TestSettingsValidator:
    def test_javascript_url_rejected(self) -> None:
        # The endpoint reaches an HTTP client; allowing a
        # ``javascript:`` value would be a confusing crash. Reject
        # at config-load time, like every other operator URL.
        with pytest.raises(ValueError):
            Settings(openlineage_endpoint="javascript:alert(1)")

    def test_trailing_slash_stripped(self) -> None:
        cfg = Settings(openlineage_endpoint="https://marquez.test/")
        assert cfg.openlineage_endpoint == "https://marquez.test"

    def test_empty_endpoint_allowed(self) -> None:
        cfg = Settings(openlineage_endpoint="")
        assert cfg.openlineage_endpoint == ""

    def test_missing_host_rejected(self) -> None:
        with pytest.raises(ValueError):
            Settings(openlineage_endpoint="https://")

    def test_aws_imds_rejected(self) -> None:
        # /security: SSRF guard. AWS IMDS endpoint must NOT
        # validate. Without this, a misconfigured env var
        # would silently exfiltrate every materialization to
        # the metadata service.
        with pytest.raises(ValueError, match="private/loopback"):
            Settings(openlineage_endpoint="http://169.254.169.254")

    def test_rfc1918_rejected(self) -> None:
        with pytest.raises(ValueError, match="private/loopback"):
            Settings(openlineage_endpoint="http://10.0.0.1")
        with pytest.raises(ValueError, match="private/loopback"):
            Settings(openlineage_endpoint="http://192.168.1.1")

    def test_loopback_rejected(self) -> None:
        with pytest.raises(ValueError, match="private/loopback"):
            Settings(openlineage_endpoint="http://127.0.0.1")

    def test_dns_name_passes_through(self) -> None:
        # DNS names aren't resolved at config-load time —
        # operator owns env var AND DNS record. The IP-literal
        # block closes the most common misconfiguration vector.
        cfg = Settings(openlineage_endpoint="https://marquez.example.com")
        assert cfg.openlineage_endpoint == "https://marquez.example.com"
