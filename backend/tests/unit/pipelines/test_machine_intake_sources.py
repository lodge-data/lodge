"""Broker address policy, receive-endpoint health and machine telemetry connector config."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from backend.config import settings
from backend.models.connectors.machine_intake import MachineIntakeSource
from backend.modules.machine_intake import broker_policy
from backend.modules.machine_intake.broker_policy import (
    BrokerNotAllowed,
    assert_broker_host_allowed,
    normalize_host,
    peer_allowed,
)
from backend.modules.machine_intake.sources import (
    TOKEN_PREFIX,
    MqttSettings,
    assess_health,
    issue_token,
    telemetry_config,
)

pytestmark = pytest.mark.unit

NOW = datetime(2026, 3, 2, 12, 0, tzinfo=timezone.utc)


def _source(**changes) -> MachineIntakeSource:
    values = dict(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        connector_config_id=uuid.uuid4(),
        token_hash="0" * 64,
        token_prefix="mti_abc123",
        connection_state="not_configured",
    )
    return MachineIntakeSource(**{**values, **changes})


def test_a_token_is_long_random_prefixed_and_only_its_hash_is_derivable() -> None:
    plaintext, digest, prefix = issue_token()
    other, other_digest, _ = issue_token()

    assert plaintext.startswith(TOKEN_PREFIX) and len(plaintext) >= 48
    assert len(digest) == 64 and digest != other_digest and plaintext != other
    assert plaintext.startswith(prefix) and plaintext != prefix


@pytest.mark.parametrize("host", ["", "http://broker", "broker/path", "user@broker", "a b", "-x"])
def test_a_broker_host_must_be_a_bare_hostname_or_address(host: str) -> None:
    with pytest.raises(BrokerNotAllowed):
        normalize_host(host)


def test_a_broker_that_resolves_to_internal_addresses_is_refused(monkeypatch) -> None:
    monkeypatch.setattr(broker_policy, "resolve_is_public", lambda host: False)

    with pytest.raises(BrokerNotAllowed, match="PRIVATE_BROKER_HOSTS"):
        assert_broker_host_allowed("db")


def test_a_public_broker_is_accepted_and_normalized(monkeypatch) -> None:
    monkeypatch.setattr(broker_policy, "resolve_is_public", lambda host: True)

    assert assert_broker_host_allowed(" Broker.Example.com ") == "broker.example.com"


def test_the_operator_can_allow_a_private_plant_broker_by_exact_name(monkeypatch) -> None:
    monkeypatch.setattr(settings, "machine_intake_private_broker_hosts", "mqtt.plant.lan, 10.1.2.3")
    monkeypatch.setattr(broker_policy, "resolve_is_public", lambda host: False)

    assert assert_broker_host_allowed("MQTT.plant.lan") == "mqtt.plant.lan"
    assert assert_broker_host_allowed("10.1.2.3") == "10.1.2.3"
    with pytest.raises(BrokerNotAllowed):
        assert_broker_host_allowed("10.1.2.4")


def test_the_connected_peer_is_held_to_the_same_rule(monkeypatch) -> None:
    monkeypatch.setattr(settings, "machine_intake_private_broker_hosts", "mqtt.plant.lan")

    assert peer_allowed("mqtt.plant.lan", "10.1.2.3")
    assert peer_allowed("broker.example.com", "93.184.216.34")
    assert not peer_allowed("broker.example.com", "169.254.169.254")
    assert not peer_allowed("broker.example.com", "127.0.0.1")


@pytest.mark.parametrize(
    "changes",
    [{"port": 0}, {"port": 70000}, {"client_id": "bad id!"}, {"topic_filters": ["a/#/b"]}],
)
def test_mqtt_settings_reject_unusable_values(changes) -> None:
    with pytest.raises(ValidationError):
        MqttSettings(host="broker.example.com", **changes)


def test_mqtt_settings_refuse_unknown_keys() -> None:
    with pytest.raises(ValidationError):
        MqttSettings(host="broker.example.com", password="x")  # type: ignore[call-arg]


def test_health_for_a_source_that_has_never_heard_anything_is_waiting() -> None:
    assert assess_health(_source(), transport="https_push", now=NOW).status == "waiting"


def test_health_for_an_http_source_follows_its_last_message() -> None:
    fresh = _source(last_message_at=NOW - timedelta(seconds=30))
    stale = _source(last_message_at=NOW - timedelta(minutes=45))

    assert assess_health(fresh, transport="https_push", now=NOW).status == "healthy"
    assert assess_health(stale, transport="https_push", now=NOW).status == "quiet"


def test_health_for_a_broker_source_requires_a_live_worker_and_connection() -> None:
    live = dict(
        connection_state="connected",
        worker_heartbeat_at=NOW - timedelta(seconds=5),
        last_message_at=NOW - timedelta(seconds=2),
    )

    def status(**changes) -> str:
        return assess_health(_source(**{**live, **changes}), transport="mqtt", now=NOW).status

    assert status() == "healthy"
    assert status(worker_heartbeat_at=None) == "stalled"
    assert status(worker_heartbeat_at=NOW - timedelta(minutes=5)) == "stalled"
    assert status(connection_state="error") == "disconnected"


def test_a_failed_batch_reads_as_failing_until_a_later_batch_succeeds() -> None:
    failing = _source(
        last_error="OperationalError: database down",
        last_error_at=NOW - timedelta(seconds=10),
        last_flush_at=NOW - timedelta(minutes=2),
        last_message_at=NOW,
    )
    recovered = _source(
        last_error="OperationalError: database down",
        last_error_at=NOW - timedelta(minutes=1),
        last_flush_at=NOW - timedelta(seconds=5),
        last_message_at=NOW,
    )

    assert assess_health(failing, transport="https_push", now=NOW).status == "failing"
    assert assess_health(recovered, transport="https_push", now=NOW).status == "healthy"


def _mqtt(**settings_) -> dict:
    return {"transport": "mqtt", "mqtt": {"host": "broker.example.com", **settings_}}


@pytest.mark.parametrize(
    ("config", "has_password"),
    [(_mqtt(username="lodge"), False), (_mqtt(), True)],
)
def test_broker_credentials_without_tls_are_refused(config, has_password) -> None:
    with pytest.raises(ValueError, match="plaintext"):
        telemetry_config(config, has_password=has_password)


def test_credentials_over_tls_and_anonymous_plaintext_are_accepted() -> None:
    secure = telemetry_config(_mqtt(username="u", tls=True), has_password=True)
    anonymous = telemetry_config(_mqtt())

    assert secure.mqtt is not None and secure.mqtt.tls
    assert anonymous.mqtt is not None and not anonymous.mqtt.tls


def test_the_operator_may_allow_plaintext_credentials_to_a_listed_plant_broker(monkeypatch) -> None:
    monkeypatch.setattr(settings, "machine_intake_private_broker_hosts", "mqtt.plant.lan")

    config = telemetry_config(
        {"transport": "mqtt", "mqtt": {"host": "MQTT.plant.lan", "username": "u"}},
        has_password=True,
    )

    assert config.mqtt is not None and config.mqtt.host == "mqtt.plant.lan"


@pytest.mark.parametrize(
    "raw",
    [
        {"transport": "mqtt"},
        {"transport": "https_push", "mqtt": {"host": "broker.example.com"}},
        {"transport": "carrier_pigeon"},
        {"mapping": {"streams": []}},
        {"mapping_config": {}},
        {"max_messages_per_window": 0},
    ],
)
def test_a_connector_config_that_cannot_run_is_refused_at_save_time(raw) -> None:
    with pytest.raises(ValueError):
        telemetry_config(raw)


def test_an_empty_config_is_an_https_gateway_with_the_default_profile() -> None:
    config = telemetry_config({})

    assert config.transport == "https_push" and config.mqtt is None
    assert [stream.name for stream in config.intake_mapping().streams][0] == "machines"


def test_the_connector_source_validates_its_config_without_any_io() -> None:
    from backend.core.connectors.sources import SourceRegistry

    source_cls = SourceRegistry.get("machine_telemetry")

    with pytest.raises(ValueError):
        source_cls(credentials={}, config={"transport": "mqtt"})
    assert source_cls.predict_table_names({})[0] == "Machine readings"


def test_a_throttled_source_says_which_ceiling_it_hit() -> None:
    reason = "Throttled: this source exceeded 10 messages per minute."
    source = _source(last_error=reason, last_error_at=NOW, last_flush_at=NOW - timedelta(minutes=1))

    health = assess_health(source, transport="https_push", now=NOW)

    assert (health.status, health.detail) == ("throttled", reason)
