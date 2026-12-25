from __future__ import annotations

import hashlib
import json
import uuid
from argparse import Namespace
from datetime import datetime, timezone
from pathlib import Path

import pytest
from edge.hive_message_auth import sign_payload, verify_payload
from edge.hive_mqtt import (
    SqliteOutbox,
    configure_commit_receipts,
    configure_security,
    stable_client_id,
)

from backend.modules.ontology.hive.mqtt_transport import (
    AckToken,
    PendingDelivery,
    acknowledge,
    authenticate_delivery,
    publish_commit_receipts,
)


class PublishResult:
    def __init__(self, *, published: bool) -> None:
        self.rc = 0
        self._published = published

    def wait_for_publish(self, *, timeout: float) -> None:
        assert timeout > 0

    def is_published(self) -> bool:
        return self._published


class Publisher:
    def __init__(self, outcomes: list[bool]) -> None:
        self.outcomes = outcomes
        self.messages: list[tuple[str, bytes, int]] = []

    def is_connected(self) -> bool:
        return True

    def publish(self, topic: str, payload: bytes, qos: int) -> PublishResult:
        self.messages.append((topic, payload, qos))
        return PublishResult(published=self.outcomes.pop(0))


def _pending_delivery(*, key: bytes, disposition: str = "accepted") -> PendingDelivery:
    return PendingDelivery(
        acknowledgement=AckToken(mid=12, qos=1),
        observer="cam-a",
        message_id="a0000131-0000-4000-8000-000000000131",
        topic="hive/obs/cam-a/tracklets",
        modality="camera",
        captured_at=datetime(2026, 8, 21, 12, tzinfo=timezone.utc),
        received_at=datetime(2026, 8, 21, 12, 0, 1, tzinfo=timezone.utc),
        payload=b'{"signed":"source"}',
        signing_key=key,
        disposition=disposition,
        rejection_code="invalid_camera_report" if disposition == "rejected" else None,
    )


def test_outbox_survives_restart_and_deletes_only_pubacked_rows(tmp_path: Path) -> None:
    path = tmp_path / "observer.sqlite3"
    first = SqliteOutbox(path)
    first.enqueue("message-1", "hive/obs/cam/tracklets", "first")
    first.enqueue("message-2", "hive/obs/cam/tracklets", "second")
    first.close()

    reopened = SqliteOutbox(path)
    publisher = Publisher([True, False])

    assert reopened.publish_pending(publisher) == 1
    assert reopened.pending_count() == 2
    assert [payload for _topic, payload, _qos in publisher.messages] == [b"first", b"second"]
    assert reopened.acknowledge("message-1")
    assert reopened.pending_count() == 1
    reopened.close()


def test_outbox_drain_is_bounded_and_reports_retained_backlog(tmp_path: Path) -> None:
    outbox = SqliteOutbox(tmp_path / "observer.sqlite3")
    for index in range(5):
        outbox.enqueue(f"message-{index}", "hive/obs/cam/tracklets", str(index))
    publisher = Publisher([True] * 5)

    stats = outbox.stats()
    assert stats.pending_count == 5
    assert stats.oldest_age_seconds is not None
    assert stats.oldest_age_seconds >= 0
    assert outbox.publish_pending(publisher, max_messages=2) == 2
    assert [payload for _topic, payload, _qos in publisher.messages] == [b"0", b"1"]
    assert outbox.pending_count() == 5
    outbox.close()


def test_outbox_rejects_an_unbounded_zero_sized_drain(tmp_path: Path) -> None:
    outbox = SqliteOutbox(tmp_path / "observer.sqlite3")

    with pytest.raises(ValueError, match="max_messages must be positive"):
        outbox.publish_pending(Publisher([]), max_messages=0)

    outbox.close()


def test_stable_client_id_does_not_expose_or_vary_with_identity() -> None:
    first = stable_client_id("hive-edge", "apartment/camera one")

    assert first == stable_client_id("hive-edge", "apartment/camera one")
    assert "apartment" not in first


def test_authenticated_delivery_keeps_exact_signed_source_bytes() -> None:
    key = b"k" * 32
    payload = sign_payload(
        {
            "message_id": "a0000131-0000-4000-8000-000000000131",
            "observer": "cam-a",
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "tracklets": [],
        },
        key,
    )
    encoded = json.dumps(payload, indent=2).encode()
    message = type(
        "Message",
        (),
        {
            "mid": 7,
            "qos": 1,
            "topic": "hive/obs/cam-a/tracklets",
            "payload": encoded,
        },
    )()

    delivery = authenticate_delivery(
        payload,
        message,
        signing_key=key,
        max_future_skew_seconds=60,
    )

    assert delivery is not None
    retained = delivery.with_disposition("accepted").raw_envelope()
    assert retained.payload == encoded
    assert retained.modality == "camera"
    assert retained.message_id == uuid.UUID(payload["message_id"])
    assert retained.signing_key_fingerprint == hashlib.sha256(key).hexdigest()


def test_bridge_acknowledges_each_committed_qos_message() -> None:
    calls: list[tuple[int, int]] = []

    class Client:
        def ack(self, mid: int, qos: int) -> int:
            calls.append((mid, qos))
            return 0

    acknowledge(Client(), [AckToken(mid=12, qos=1), AckToken(mid=13, qos=0)])

    assert calls == [(12, 1)]


def test_bridge_publishes_signed_commit_receipt_before_broker_ack() -> None:
    key = b"k" * 32
    events: list[tuple] = []

    class Info:
        rc = 0

        def wait_for_publish(self, *, timeout: float) -> None:
            assert timeout == 10

        def is_published(self) -> bool:
            return True

    class Client:
        def publish(self, topic: str, payload: str, qos: int) -> Info:
            events.append(("receipt", topic, json.loads(payload), qos))
            return Info()

        def ack(self, mid: int, qos: int) -> int:
            events.append(("ack", mid, qos))
            return 0

    publish_commit_receipts(
        Client(),
        [_pending_delivery(key=key)],
    )

    assert events[0][0] == "receipt"
    assert verify_payload(events[0][2], key)
    assert events[0][2]["outcome"] == "normalized"
    assert events[0][2]["raw_envelope_retained"] is True
    assert events[0][2]["content_hash"] == hashlib.sha256(b'{"signed":"source"}').hexdigest()
    assert events[1] == ("ack", 12, 1)


def test_rejected_report_receipt_truthfully_names_raw_only_outcome() -> None:
    key = b"k" * 32
    receipts: list[dict] = []

    class Info:
        rc = 0

        def wait_for_publish(self, *, timeout: float) -> None:
            assert timeout == 10

        def is_published(self) -> bool:
            return True

    class Client:
        def publish(self, _topic: str, payload: str, qos: int) -> Info:
            assert qos == 1
            receipts.append(json.loads(payload))
            return Info()

        def ack(self, _mid: int, _qos: int) -> int:
            return 0

    publish_commit_receipts(Client(), [_pending_delivery(key=key, disposition="rejected")])

    assert receipts[0]["outcome"] == "raw_retained_rejected"
    assert verify_payload(receipts[0], key)


def test_authenticated_commit_receipt_removes_outbox_row(tmp_path: Path) -> None:
    key = b"k" * 32
    outbox = SqliteOutbox(tmp_path / "outbox.sqlite3")
    message_id = "a0000131-0000-4000-8000-000000000131"
    outbox.enqueue(message_id, "hive/obs/cam-a/tracklets", "payload")

    class Client:
        on_connect = None
        on_message = None

    client = Client()
    configure_commit_receipts(client, observer="cam-a", signing_key=key, outbox=outbox)
    receipt = {
        "message_id": message_id,
        "observer": "cam-a",
        "committed_at": "2026-08-21T12:00:00+00:00",
        "outcome": "normalized",
        "raw_envelope_retained": True,
        "content_hash": hashlib.sha256(b"payload").hexdigest(),
    }

    forged = type("Message", (), {"payload": json.dumps(receipt).encode()})()
    client.on_message(client, None, forged)
    assert outbox.pending_count() == 1

    legacy = dict(receipt)
    legacy.pop("raw_envelope_retained")
    legacy.pop("outcome")
    legacy.pop("content_hash")
    signed_legacy = type(
        "Message", (), {"payload": json.dumps(sign_payload(legacy, key)).encode()}
    )()
    client.on_message(client, None, signed_legacy)
    assert outbox.pending_count() == 1

    message = type("Message", (), {"payload": json.dumps(sign_payload(receipt, key)).encode()})()
    client.on_message(client, None, message)

    assert outbox.pending_count() == 0

    outbox.enqueue(message_id, "hive/obs/cam-a/tracklets", "rejected payload")
    mismatched_receipt = sign_payload(receipt, key)
    mismatched_message = type("Message", (), {"payload": json.dumps(mismatched_receipt).encode()})()
    client.on_message(client, None, mismatched_message)
    assert outbox.pending_count() == 1

    rejected_receipt = sign_payload(
        {
            **receipt,
            "outcome": "raw_retained_rejected",
            "content_hash": hashlib.sha256(b"rejected payload").hexdigest(),
        },
        key,
    )
    rejected_message = type("Message", (), {"payload": json.dumps(rejected_receipt).encode()})()
    client.on_message(client, None, rejected_message)
    assert outbox.pending_count() == 0
    outbox.close()


def test_mqtt_password_must_come_from_a_private_file(tmp_path: Path) -> None:
    password_file = tmp_path / "password"
    password_file.write_text("secret")
    password_file.chmod(0o644)
    args = Namespace(
        mqtt_username="observer",
        mqtt_password_file=password_file,
        mqtt_ca_file=tmp_path / "ca.crt",
        mqtt_cert_file=None,
        mqtt_key_file=None,
    )

    with pytest.raises(ValueError, match="must not be accessible"):
        configure_security(object(), args)


def test_mqtt_password_cannot_be_sent_without_tls(tmp_path: Path) -> None:
    password_file = tmp_path / "password"
    password_file.write_text("secret")
    password_file.chmod(0o600)

    with pytest.raises(ValueError, match="required with MQTT password"):
        configure_security(
            object(),
            Namespace(
                mqtt_username="observer",
                mqtt_password_file=password_file,
                mqtt_ca_file=None,
                mqtt_cert_file=None,
                mqtt_key_file=None,
            ),
        )


def test_mqtt_security_configures_credentials_and_tls(tmp_path: Path) -> None:
    password_file = tmp_path / "password"
    key_file = tmp_path / "client.key"
    ca_file = tmp_path / "ca.crt"
    cert_file = tmp_path / "client.crt"
    password_file.write_text("secret")
    key_file.write_text("private key")
    ca_file.write_text("ca")
    cert_file.write_text("certificate")
    password_file.chmod(0o600)
    key_file.chmod(0o600)
    calls: list[tuple] = []

    class Client:
        def username_pw_set(self, username: str, *, password: str) -> None:
            calls.append(("credentials", username, password))

        def tls_set(self, **kwargs: str | None) -> None:
            calls.append(("tls", kwargs))

    configure_security(
        Client(),
        Namespace(
            mqtt_username="observer",
            mqtt_password_file=password_file,
            mqtt_ca_file=ca_file,
            mqtt_cert_file=cert_file,
            mqtt_key_file=key_file,
        ),
    )

    assert calls[0] == ("credentials", "observer", "secret")
    assert calls[1][0] == "tls"
