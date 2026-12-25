#!/usr/bin/env python3
"""Publish allow-listed Bluetooth presence without exporting nearby devices.

The allowlist stays on the scanner host. Sightings publish immediately; absence
publishes only after repeated completed misses. Messages use a chosen Lodge key
and label instead of the raw CoreBluetooth UUID or MAC address.

Run with optional edge dependencies rather than installing them in the API:

    uv run --with bleak --with paho-mqtt services/edge/hive_ble_observer.py \
        --observer bedroom-ble --place bedroom --allowlist ble-devices.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import platform
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if __package__:
    from edge.hive_message_auth import load_signing_key, sign_payload
    from edge.hive_mqtt import (
        SqliteOutbox,
        add_security_arguments,
        configure_commit_receipts,
        configure_security,
        default_outbox_path,
        stable_client_id,
    )
else:
    from hive_message_auth import load_signing_key, sign_payload  # type: ignore[no-redef]
    from hive_mqtt import (  # type: ignore[no-redef]
        SqliteOutbox,
        add_security_arguments,
        configure_commit_receipts,
        configure_security,
        default_outbox_path,
        stable_client_id,
    )

MAX_ALLOWLIST_DEVICES = 64
SAFE_DEVICE_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.@'-]{0,119}$")
SAFE_OBSERVER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


@dataclass(frozen=True)
class AllowlistedDevice:
    identifier: str
    device_key: str
    label: str


@dataclass(frozen=True)
class ScanResult:
    identifier: str
    rssi: float
    name: str | None = None


class PresenceTracker:
    """Debounce intermittent advertisements without inventing presence."""

    def __init__(self, allowlist: list[AllowlistedDevice], *, misses_before_absent: int) -> None:
        if misses_before_absent <= 0:
            raise ValueError("misses_before_absent must be positive")
        self.allowlist = allowlist
        self.misses_before_absent = misses_before_absent
        self.misses = {device.identifier: 0 for device in allowlist}

    def observe(self, scan: dict[str, ScanResult]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for device in self.allowlist:
            observed = scan.get(device.identifier)
            if observed is not None:
                self.misses[device.identifier] = 0
                rows.extend(presence_rows([device], scan))
                continue
            self.misses[device.identifier] += 1
            if self.misses[device.identifier] >= self.misses_before_absent:
                rows.extend(presence_rows([device], scan))
        return rows


def load_allowlist(path: Path) -> list[AllowlistedDevice]:
    """Load the local identifier map; this file must never be published."""

    try:
        payload = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"could not read BLE allowlist {path}: {exc}") from exc
    devices = payload.get("devices") if isinstance(payload, dict) else None
    if not isinstance(devices, list) or not devices:
        raise ValueError("BLE allowlist must contain a non-empty devices array")
    if len(devices) > MAX_ALLOWLIST_DEVICES:
        raise ValueError(f"BLE allowlist is capped at {MAX_ALLOWLIST_DEVICES} devices")

    rows: list[AllowlistedDevice] = []
    identifiers: set[str] = set()
    keys: set[str] = set()
    for index, raw in enumerate(devices):
        if not isinstance(raw, dict):
            raise ValueError(f"BLE allowlist devices[{index}] must be an object")
        identifier = str(raw.get("identifier") or "").strip()
        device_key = str(raw.get("device_key") or "").strip()
        label = str(raw.get("label") or "").strip()
        if not identifier or not device_key or not label:
            raise ValueError(
                f"BLE allowlist devices[{index}] needs identifier, device_key and label"
            )
        if len(identifier) > 128 or len(device_key) > 120 or len(label) > 120:
            raise ValueError(f"BLE allowlist devices[{index}] contains an oversized value")
        if not SAFE_DEVICE_KEY.fullmatch(device_key):
            raise ValueError(f"BLE allowlist devices[{index}] has an invalid device_key")
        if identifier in identifiers or device_key in keys:
            raise ValueError("BLE allowlist identifiers and device keys must be unique")
        identifiers.add(identifier)
        keys.add(device_key)
        rows.append(AllowlistedDevice(identifier=identifier, device_key=device_key, label=label))
    return rows


def presence_rows(
    allowlist: list[AllowlistedDevice], scan: dict[str, ScanResult]
) -> list[dict[str, Any]]:
    """Return every allowed device and nothing learned about any other device."""

    rows: list[dict[str, Any]] = []
    for configured in allowlist:
        observed = scan.get(configured.identifier)
        rows.append(
            {
                "device_key": configured.device_key,
                "label": configured.label,
                "present": observed is not None,
                "rssi": None if observed is None else observed.rssi,
            }
        )
    return rows


async def scan_once(seconds: float) -> dict[str, ScanResult]:
    from bleak import BleakScanner

    advertisements = await BleakScanner.discover(timeout=seconds, return_adv=True)
    results: dict[str, ScanResult] = {}
    for identifier, (device, advertisement) in advertisements.items():
        rssi = float(advertisement.rssi)
        if math.isfinite(rssi) and -127.0 <= rssi <= 20.0:
            results[identifier] = ScanResult(
                identifier=identifier,
                rssi=rssi,
                name=device.name or advertisement.local_name,
            )
    return results


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--observer", help="stable id for this BLE scanner")
    parser.add_argument("--place", help="room or site this scanner covers")
    parser.add_argument("--allowlist", type=Path)
    parser.add_argument("--signing-key-file", type=Path)
    parser.add_argument(
        "--discover",
        action="store_true",
        help="print one transient scan for allowlist setup; publish and store nothing",
    )
    parser.add_argument("--broker", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=1883)
    add_security_arguments(parser)
    parser.add_argument(
        "--outbox",
        type=Path,
        help="durable MQTT queue; defaults to the user state directory",
    )
    parser.add_argument("--scan-seconds", type=float, default=5.0)
    parser.add_argument("--interval-seconds", type=float, default=5.0)
    parser.add_argument(
        "--misses-before-absent",
        type=int,
        default=3,
        help="completed misses required before publishing absence",
    )
    parser.add_argument("--seconds", type=float, default=0.0, help="0 runs until stopped")
    parser.add_argument("--device", default=None, help="scanner hardware label")
    args = parser.parse_args()
    if (
        args.scan_seconds <= 0
        or args.interval_seconds < 0
        or args.seconds < 0
        or args.misses_before_absent <= 0
    ):
        parser.error(
            "scan-seconds and misses-before-absent must be positive; "
            "interval-seconds and seconds cannot be negative"
        )

    try:
        import bleak  # noqa: F401
    except ImportError:
        parser.error("bleak is required; run with --with bleak")
    if args.discover:
        scan = asyncio.run(scan_once(args.scan_seconds))
        print(
            json.dumps(
                [
                    {"identifier": row.identifier, "name": row.name, "rssi": row.rssi}
                    for row in scan.values()
                ],
                indent=2,
            )
        )
        return 0
    if not args.observer or not args.place:
        parser.error("--observer and --place are required when publishing")
    if not SAFE_OBSERVER.fullmatch(args.observer):
        parser.error("--observer must be a 1-64 character MQTT-safe identifier")
    if args.allowlist is None:
        parser.error("--allowlist is required unless --discover is used")
    if args.signing_key_file is None:
        parser.error("--signing-key-file is required when publishing")
    try:
        allowlist = load_allowlist(args.allowlist)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        signing_key = load_signing_key(args.signing_key_file)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        import paho.mqtt.client as mqtt
    except ImportError:
        parser.error("paho-mqtt is required; run with --with paho-mqtt")

    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=stable_client_id("hive-ble", args.observer),
        clean_session=False,
        protocol=mqtt.MQTTv311,
    )
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    try:
        configure_security(client, args)
    except ValueError as exc:
        parser.error(str(exc))
    topic = f"hive/obs/{args.observer}/presence"
    outbox = SqliteOutbox(args.outbox or default_outbox_path(args.observer))
    configure_commit_receipts(
        client,
        observer=args.observer,
        signing_key=signing_key,
        outbox=outbox,
    )
    client.connect_async(args.broker, args.port, 60)
    client.loop_start()
    scanner_device = args.device or f"{platform.system()} {platform.machine()} Bluetooth"
    tracker = PresenceTracker(allowlist, misses_before_absent=args.misses_before_absent)
    started = time.monotonic()
    scans = queued = confirmed = 0
    try:
        while True:
            scan = asyncio.run(scan_once(args.scan_seconds))
            scans += 1
            message_id = str(uuid.uuid4())
            outbox_stats = outbox.stats()
            payload = {
                "message_id": message_id,
                "observer": args.observer,
                "captured_at": now_iso(),
                "place": args.place,
                "device": scanner_device,
                "modality": "ble",
                "sensor_outbox_pending": outbox_stats.pending_count + 1,
                "sensor_outbox_oldest_age_seconds": outbox_stats.oldest_age_seconds or 0.0,
                "sensor_broker_connected": client.is_connected(),
                "presences": tracker.observe(scan),
            }
            outbox.enqueue(
                message_id,
                topic,
                json.dumps(sign_payload(payload, signing_key)),
            )
            queued += 1
            confirmed += outbox.publish_pending(client, max_messages=8)
            if args.seconds and time.monotonic() - started >= args.seconds:
                break
            time.sleep(args.interval_seconds)
    except KeyboardInterrupt:
        pass
    finally:
        confirmed += outbox.publish_pending(client, max_messages=8)
        client.loop_stop()
        client.disconnect()
        pending_count = outbox.pending_count()
        outbox.close()

    print(
        f"{args.observer}: {scans} completed scan(s), {queued} message(s) queued, "
        f"{confirmed} broker-confirmed attempt(s), "
        f"{pending_count} awaiting ontology commit"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
