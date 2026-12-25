#!/usr/bin/env python3
"""Bridge authenticated camera and allow-listed BLE observations into the ontology."""

from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from edge.hive_message_auth import load_signing_key
from edge.hive_mqtt import add_security_arguments, configure_security
from sqlmodel import Session

import backend.modules.ontology  # noqa: F401 -- initialize ontology imports first
from backend.core.db.session import set_control_session_factory
from backend.models.access.users import User
from backend.models.registry import register_models
from backend.modules.ontology.hive.ble_presence import (
    BLEPresenceObservation,
    ingest_ble_presence,
)
from backend.modules.ontology.hive.bridge_ingest import handle_ble_payload, handle_camera_payload
from backend.modules.ontology.hive.bridge_protocol import MAX_CROP_BYTES, MAX_TRACKLETS_PER_MESSAGE
from backend.modules.ontology.hive.copresence import (
    CoPresenceTracker,
    CoPresenceWindow,
    record_copresence,
)
from backend.modules.ontology.hive.covisibility import (
    CoVisibilityWindow,
    record_covisibility,
)
from backend.modules.ontology.hive.evidence import CropEvidence, attach_crop_evidence
from backend.modules.ontology.hive.mqtt_transport import (
    AckToken,
    PendingDelivery,
    acknowledge,
    authenticate_delivery,
    create_bridge_client,
    publish_commit_receipts,
)
from backend.modules.ontology.hive.observations import (
    HiveObservation,
    ingest_hive_observations,
    prior_beliefs,
)
from backend.modules.ontology.hive.raw_envelopes import retain_raw_envelopes
from backend.modules.ontology.hive.resolver import HiveResolver
from backend.modules.ontology.hive.sensors import SensorHeartbeat, ingest_sensor_heartbeats
from backend.scripts.ontology.ontology_cli_db import (
    create_ontology_cli_engine,
    operator_by_email,
    operator_scope,
)

MAX_BLE_PAYLOAD_BYTES = 64 * 1024
MAX_CAMERA_PAYLOAD_BYTES = MAX_TRACKLETS_PER_MESSAGE * MAX_CROP_BYTES + 256 * 1024


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, required=True)
    parser.add_argument(
        "--actor-email",
        required=True,
        help="the person the bridge writes as; they need edit access to the project",
    )
    parser.add_argument("--broker", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=1883)
    add_security_arguments(parser)
    parser.add_argument("--flush-seconds", type=float, default=5.0)
    parser.add_argument("--seconds", type=float, default=0.0, help="0 runs until interrupted")
    parser.add_argument(
        "--camera-signing-key-file",
        type=Path,
        required=True,
        help="private HMAC key shared with camera observers (mode 0600)",
    )
    parser.add_argument(
        "--camera-max-future-skew-seconds",
        type=float,
        default=60.0,
        help="maximum future skew accepted for signed camera messages",
    )
    parser.add_argument(
        "--ble-device-key",
        action="append",
        default=[],
        help="allowed BLE alias; repeat for each edge allowlist device",
    )
    parser.add_argument(
        "--ble-signing-key-file",
        type=Path,
        help="private HMAC key shared with the BLE observer (mode 0600)",
    )
    parser.add_argument(
        "--ble-max-future-skew-seconds",
        type=float,
        default=60.0,
        help="maximum future skew accepted for signed BLE scans",
    )
    parser.add_argument(
        "--co-presence-seconds",
        type=float,
        default=15.0,
        help="maximum camera/BLE observation skew for co-present evidence",
    )
    args = parser.parse_args()
    if (
        args.flush_seconds <= 0
        or args.seconds < 0
        or args.co_presence_seconds <= 0
        or args.camera_max_future_skew_seconds <= 0
        or args.ble_max_future_skew_seconds <= 0
    ):
        parser.error("flush/co-presence durations must be positive; seconds cannot be negative")
    allowed_ble_keys = frozenset(
        str(value).strip() for value in args.ble_device_key if value.strip()
    )
    if allowed_ble_keys and args.ble_signing_key_file is None:
        parser.error("--ble-signing-key-file is required when BLE devices are allowed")
    try:
        camera_signing_key = load_signing_key(args.camera_signing_key_file)
    except (OSError, ValueError) as exc:
        parser.error(f"cannot load camera signing key: {exc}")
    ble_signing_key: bytes | None = None
    if args.ble_signing_key_file is not None:
        try:
            ble_signing_key = load_signing_key(args.ble_signing_key_file)
        except (OSError, ValueError) as exc:
            parser.error(f"cannot load BLE signing key: {exc}")
    try:
        import paho.mqtt.client as mqtt
    except ImportError:
        print("paho-mqtt is required: pip install paho-mqtt", file=sys.stderr)
        return 2
    register_models()
    engine = create_ontology_cli_engine()
    # Object storage records each write through this factory.
    set_control_session_factory(lambda: Session(engine))
    actor = operator_by_email(engine, args.actor_email, parser)
    resolver = HiveResolver()
    with operator_scope(actor, actor.tenant_id), Session(engine) as session:
        seeded = resolver.remember(prior_beliefs(session, project_id=args.project_id))
    if seeded:
        print(f"recovered {seeded} known object(s) from the ontology")

    pending: list[HiveObservation] = []
    ble_pending: list[BLEPresenceObservation] = []
    heartbeats: dict[tuple[str, datetime], SensorHeartbeat] = {}
    open_windows: dict[tuple[str, str, str], list[datetime]] = {}
    closed_windows: list[CoVisibilityWindow] = []
    copresence = CoPresenceTracker(max_skew_seconds=args.co_presence_seconds)
    copresence_windows: list[CoPresenceWindow] = []
    pending_deliveries: list[PendingDelivery] = []
    stats = {
        "messages": 0,
        "observations": 0,
        "ble_observations": 0,
        "written": 0,
        "new_entities": 0,
        "media": 0,
        "dropped_crops": 0,
        "sensors": 0,
        "seen_with_edges": 0,
        "co_present_edges": 0,
        "rejected_ble_messages": 0,
        "rejected_camera_messages": 0,
        "raw_envelopes": 0,
        "raw_envelope_replays": 0,
    }
    lock = threading.Lock()
    running = True

    def stop(*_args) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    def on_message(connected_client, _userdata, message) -> None:
        is_ble = message.topic.endswith("/presence")
        token = AckToken.from_message(message)
        payload_limit = MAX_BLE_PAYLOAD_BYTES if is_ble else MAX_CAMERA_PAYLOAD_BYTES
        with lock:
            stats["messages"] += 1
        if len(message.payload) > payload_limit:
            with lock:
                stats["rejected_ble_messages" if is_ble else "rejected_camera_messages"] += 1
            acknowledge(connected_client, [token])
            return
        try:
            payload = json.loads(message.payload.decode())
        except (RecursionError, ValueError, UnicodeDecodeError):
            acknowledge(connected_client, [token])
            return
        if not isinstance(payload, dict):
            acknowledge(connected_client, [token])
            return
        with lock:
            signing_key = ble_signing_key if is_ble else camera_signing_key
            delivery = authenticate_delivery(
                payload,
                message,
                signing_key=signing_key,
                max_future_skew_seconds=(
                    args.ble_max_future_skew_seconds
                    if is_ble
                    else args.camera_max_future_skew_seconds
                ),
            )
            if delivery is None:
                stats["rejected_ble_messages" if is_ble else "rejected_camera_messages"] += 1
                acknowledge(connected_client, [token])
                return
            if is_ble:
                accepted = handle_ble_payload(
                    payload,
                    allowed_ble_keys=allowed_ble_keys,
                    pending=ble_pending,
                    heartbeats=heartbeats,
                    copresence=copresence,
                    stats=stats,
                )
            else:
                accepted = handle_camera_payload(
                    payload,
                    source_message_id=uuid.UUID(delivery.message_id),
                    resolver=resolver,
                    pending=pending,
                    heartbeats=heartbeats,
                    open_windows=open_windows,
                    closed_windows=closed_windows,
                    copresence=copresence,
                    stats=stats,
                )
            if not accepted:
                stats["rejected_ble_messages" if is_ble else "rejected_camera_messages"] += 1
                rejection_code = "invalid_ble_scan" if is_ble else "invalid_camera_report"
                print(
                    f"authenticated {('BLE' if is_ble else 'camera')} message "
                    f"{delivery.message_id} had no valid report; retaining raw envelope",
                    file=sys.stderr,
                )
                pending_deliveries.append(
                    delivery.with_disposition("rejected", rejection_code=rejection_code)
                )
                return
            pending_deliveries.append(delivery.with_disposition("accepted"))

    client = create_bridge_client(
        mqtt,
        project_id=str(args.project_id),
        on_message=on_message,
    )
    try:
        configure_security(client, args)
    except ValueError as exc:
        parser.error(str(exc))
    client.connect_async(args.broker, args.port, 60)
    client.loop_start()
    print(
        f"bridging camera and BLE observations from {args.broker}:{args.port}; "
        f"{len(allowed_ble_keys)} BLE key(s) allowed"
    )

    started = time.time()
    last_flush = started
    try:
        while running:
            time.sleep(0.2)
            now = time.time()
            if now - last_flush >= args.flush_seconds:
                with lock:
                    copresence.expire(datetime.now(timezone.utc))
                    copresence_windows.extend(copresence.drain_closed())
                    batches = _drain(
                        pending,
                        ble_pending,
                        heartbeats,
                        closed_windows,
                        copresence_windows,
                        pending_deliveries,
                    )
                if any(batches):
                    _flush(engine, args.project_id, batches, stats, actor)
                    publish_commit_receipts(client, batches[-1])
                last_flush = now
            if args.seconds and now - started >= args.seconds:
                break
    finally:
        client.loop_stop()
        with lock:
            for window_key, (first_seen, last_seen) in open_windows.items():
                closed_windows.append(
                    CoVisibilityWindow(
                        observer=window_key[0],
                        entity_key_a=window_key[1],
                        entity_key_b=window_key[2],
                        first_seen=first_seen,
                        last_seen=last_seen,
                    )
                )
            open_windows.clear()
            copresence_windows.extend(copresence.close_all())
            batches = _drain(
                pending,
                ble_pending,
                heartbeats,
                closed_windows,
                copresence_windows,
                pending_deliveries,
            )
        if any(batches):
            _flush(engine, args.project_id, batches, stats, actor)
            publish_commit_receipts(client, batches[-1])
            client.loop(timeout=1.0)
        client.disconnect()

    print("bridge totals: " + ", ".join(f"{name}={value}" for name, value in stats.items()))
    return 0


def _drain(
    camera: list[HiveObservation],
    ble: list[BLEPresenceObservation],
    heartbeats: dict[tuple[str, datetime], SensorHeartbeat],
    seen_with: list[CoVisibilityWindow],
    co_present: list[CoPresenceWindow],
    deliveries: list[PendingDelivery],
) -> tuple[
    list[HiveObservation],
    list[BLEPresenceObservation],
    list[SensorHeartbeat],
    list[CoVisibilityWindow],
    list[CoPresenceWindow],
    list[PendingDelivery],
]:
    batches = (
        list(camera),
        list(ble),
        list(heartbeats.values()),
        list(seen_with),
        list(co_present),
        list(deliveries),
    )
    camera.clear()
    ble.clear()
    heartbeats.clear()
    seen_with.clear()
    co_present.clear()
    deliveries.clear()
    return batches


def _flush(engine, project_id: uuid.UUID, batches, stats: dict[str, int], actor: User) -> None:
    camera, ble, heartbeats, seen_with, co_present, deliveries = batches
    evidence = {"media": 0, "skipped": 0}
    written = 0
    with operator_scope(actor, actor.tenant_id), Session(engine) as session:
        raw = retain_raw_envelopes(
            session,
            project_id=project_id,
            envelopes=[delivery.raw_envelope() for delivery in deliveries],
        )
        if camera:
            result = ingest_hive_observations(
                session, project_id=project_id, observations=camera, actor_id=actor.id
            )
            written += result.observation_count
            evidence = attach_crop_evidence(
                session,
                project_id=project_id,
                crops=[
                    CropEvidence(
                        entity_key=row.entity_key,
                        observer=row.observer,
                        local_id=row.local_id,
                        observed_at=row.observed_at,
                        crop_jpeg_b64=row.crop_jpeg_b64,
                    )
                    for row in camera
                    if row.crop_jpeg_b64
                ],
                actor_id=actor.id,
            )
        if ble:
            result = ingest_ble_presence(
                session, project_id=project_id, observations=ble, actor_id=actor.id
            )
            written += result.observation_count
        if heartbeats:
            ingest_sensor_heartbeats(
                session, project_id=project_id, heartbeats=heartbeats, actor_id=actor.id
            )
            stats["sensors"] += len(heartbeats)
        if seen_with:
            edges = record_covisibility(
                session, project_id=project_id, windows=seen_with, actor_id=actor.id
            )
            stats["seen_with_edges"] += edges["written"]
        if co_present:
            edges = record_copresence(
                session, project_id=project_id, windows=co_present, actor_id=actor.id
            )
            stats["co_present_edges"] += edges["written"]
        session.commit()
    stats["raw_envelopes"] += raw.inserted
    stats["raw_envelope_replays"] += raw.deduplicated
    stats["written"] += written
    stats["media"] += evidence["media"]
    stats["dropped_crops"] += evidence["skipped"]
    print(
        f"  wrote {written} observation(s), {evidence['media']} image(s) attached, "
        f"{evidence['skipped']} crop(s) dropped, {raw.inserted} raw envelope(s) retained, "
        f"{raw.deduplicated} replay(s) verified"
    )


if __name__ == "__main__":
    raise SystemExit(main())
