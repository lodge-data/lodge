"""MQTT delivery mechanics for the Hive ontology bridge."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Callable

from backend.modules.ontology.hive.bridge_protocol import (
    parse_message_identity,
    verify_observation_payload,
)
from backend.modules.ontology.hive.raw_envelopes import RawEnvelopeInput
from edge.hive_message_auth import sign_payload
from edge.hive_mqtt import stable_client_id

TRACKLET_TOPIC = "hive/obs/+/tracklets"
BLE_PRESENCE_TOPIC = "hive/obs/+/presence"


@dataclass(frozen=True)
class AckToken:
    mid: int
    qos: int

    @classmethod
    def from_message(cls, message: Any) -> AckToken:
        return cls(mid=int(message.mid), qos=int(message.qos))


@dataclass(frozen=True)
class PendingDelivery:
    acknowledgement: AckToken
    observer: str
    message_id: str
    topic: str
    modality: str
    captured_at: datetime
    received_at: datetime
    payload: bytes = field(repr=False)
    signing_key: bytes = field(repr=False)
    disposition: str | None = None
    rejection_code: str | None = None

    def with_disposition(
        self, disposition: str, *, rejection_code: str | None = None
    ) -> PendingDelivery:
        if disposition not in {"accepted", "rejected"}:
            raise ValueError("delivery disposition is invalid")
        if disposition == "rejected" and not rejection_code:
            raise ValueError("rejected deliveries require a rejection code")
        if disposition == "accepted" and rejection_code is not None:
            raise ValueError("accepted deliveries cannot carry a rejection code")
        return replace(self, disposition=disposition, rejection_code=rejection_code)

    def raw_envelope(self) -> RawEnvelopeInput:
        if self.disposition is None:
            raise ValueError("delivery needs a disposition before raw retention")
        return RawEnvelopeInput(
            observer=self.observer,
            message_id=uuid.UUID(self.message_id),
            modality=self.modality,
            topic=self.topic,
            captured_at=self.captured_at,
            received_at=self.received_at,
            payload=self.payload,
            signing_key_fingerprint=hashlib.sha256(self.signing_key).hexdigest(),
            initial_disposition=self.disposition,
            rejection_code=self.rejection_code,
        )


def authenticate_delivery(
    payload: dict[str, Any],
    message: Any,
    *,
    signing_key: bytes | None,
    max_future_skew_seconds: float,
) -> PendingDelivery | None:
    if signing_key is None or not verify_observation_payload(
        payload,
        signing_key=signing_key,
        max_future_skew_seconds=max_future_skew_seconds,
    ):
        return None
    identity = parse_message_identity(payload)
    topic_parts = message.topic.split("/")
    if identity is None or len(topic_parts) != 4 or identity[0] != topic_parts[2]:
        return None
    captured_at = datetime.fromisoformat(str(payload["captured_at"]))
    return PendingDelivery(
        acknowledgement=AckToken.from_message(message),
        observer=identity[0],
        message_id=identity[1],
        topic=str(message.topic),
        modality="ble" if message.topic.endswith("/presence") else "camera",
        captured_at=captured_at,
        received_at=datetime.now(timezone.utc),
        payload=bytes(message.payload),
        signing_key=signing_key,
    )


def acknowledge(client: Any, tokens: list[AckToken]) -> None:
    """Acknowledge only messages whose durable bridge transaction committed."""

    for token in tokens:
        if token.qos:
            result = client.ack(token.mid, token.qos)
            if int(result) != 0:
                raise RuntimeError(f"MQTT acknowledgement failed for message {token.mid}: {result}")


def publish_commit_receipts(client: Any, deliveries: list[PendingDelivery]) -> None:
    """Confirm ontology commit to each edge before acknowledging broker delivery."""

    for delivery in deliveries:
        if delivery.disposition is None:
            raise ValueError("cannot receipt a delivery without a durable disposition")
        receipt = sign_payload(
            {
                "message_id": delivery.message_id,
                "observer": delivery.observer,
                "committed_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "outcome": (
                    "normalized" if delivery.disposition == "accepted" else "raw_retained_rejected"
                ),
                "raw_envelope_retained": True,
                "content_hash": hashlib.sha256(delivery.payload).hexdigest(),
            },
            delivery.signing_key,
        )
        info = client.publish(
            f"hive/commit/{delivery.observer}/{delivery.message_id}",
            json.dumps(receipt),
            qos=1,
        )
        if int(info.rc) != 0:
            raise RuntimeError(f"could not publish commit receipt for {delivery.message_id}")
        info.wait_for_publish(timeout=10)
        if not info.is_published():
            raise RuntimeError(f"commit receipt timed out for {delivery.message_id}")
    acknowledge(client, [delivery.acknowledgement for delivery in deliveries])


def create_bridge_client(
    mqtt: Any,
    *,
    project_id: str,
    on_message: Callable[..., None],
) -> Any:
    """Create one stable, reconnecting subscriber with broker-managed backlog."""

    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=stable_client_id("lodge-hive", project_id),
        clean_session=False,
        protocol=mqtt.MQTTv311,
    )
    client.manual_ack_set(True)
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    client.on_message = on_message

    def on_connect(
        connected_client: Any, _userdata: Any, _flags: Any, reason_code: Any, _props: Any
    ) -> None:
        if reason_code.is_failure:
            return
        result, _mid = connected_client.subscribe([(TRACKLET_TOPIC, 1), (BLE_PRESENCE_TOPIC, 1)])
        if int(result) != 0:
            raise RuntimeError(f"MQTT subscription failed: {result}")

    client.on_connect = on_connect
    return client


__all__ = [
    "AckToken",
    "PendingDelivery",
    "acknowledge",
    "authenticate_delivery",
    "create_bridge_client",
    "publish_commit_receipts",
]
